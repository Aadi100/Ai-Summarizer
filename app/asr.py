"""Speech to text with timestamps. Default: faster-whisper on CPU (int8). Optional: Gemini audio (cloud).

Every engine returns {"language": str, "segments": [{"start", "end", "text"}], "engine": str}.
"""
from __future__ import annotations

import base64
import json
import os
import threading
import wave
from collections import OrderedDict
from pathlib import Path
from typing import Callable

Progress = Callable[[float, str], None]


class ASRError(Exception):
    pass


class WhisperASR:
    name = "whisper"

    def __init__(self, s):
        self.s = s
        self._models: OrderedDict = OrderedDict()
        self._lock = threading.Lock()

    def _model(self, size: str):
        with self._lock:
            if size in self._models:
                self._models.move_to_end(size)
                return self._models[size]
            from faster_whisper import WhisperModel  # import here: heavy, and optional in tests

            m = WhisperModel(size, device="cpu", compute_type="int8",
                             cpu_threads=self.s.asr_threads or (os.cpu_count() or 4),
                             download_root=str(self.s.data_dir / "models"))
            self._models[size] = m
            while len(self._models) > 2:  # keep at most two models in RAM (small + medium is about 3 GB)
                self._models.popitem(last=False)
            return m

    def transcribe(self, wav: Path, language: str, duration: float, progress: Progress) -> dict:
        lang = None if language in ("", "auto") else language
        size = self.s.asr_model_urdu if lang == "ur" else self.s.asr_model
        model = self._model(size)
        if lang is None:
            # Urdu speech is often detected as Hindi and then written in Devanagari script. Radixyn users
            # read Urdu script, so treat Hindi as Urdu (switch off with RSUM_HINDI_AS_URDU=0).
            try:
                from faster_whisper.audio import decode_audio

                audio = decode_audio(str(wav), sampling_rate=16000)[: 16000 * 30]
                det, prob, _ = model.detect_language(audio)
                if det == "hi" and os.environ.get("RSUM_HINDI_AS_URDU", "1") == "1":
                    det = "ur"
                if det == "ur" and self.s.asr_model_urdu != size:
                    size = self.s.asr_model_urdu
                    model = self._model(size)
                lang = det
            except Exception:  # noqa: BLE001  (older faster-whisper: let transcribe detect)
                lang = None
        progress(0.02, f"Transcribing with Whisper {size}")
        kw = dict(language=lang, beam_size=self.s.asr_beam, vad_filter=True, condition_on_previous_text=False)
        if lang == "ur":
            # A short Urdu-script prompt nudges Whisper to keep Urdu script and punctuation.
            kw["initial_prompt"] = "یہ اردو میں ایک لیکچر ہے۔"
        if self.s.asr_batch > 0:
            from faster_whisper import BatchedInferencePipeline

            segs_iter, info = BatchedInferencePipeline(model=model).transcribe(
                str(wav), batch_size=self.s.asr_batch, **kw)
        else:
            segs_iter, info = model.transcribe(str(wav), **kw)
        segs = []
        for seg in segs_iter:
            t = seg.text.strip()
            if t:
                segs.append({"start": round(seg.start, 2), "end": round(seg.end, 2), "text": t})
                if duration:
                    progress(min(0.99, seg.end / duration), "Transcribing")
        return {"language": info.language or lang or "", "segments": segs, "engine": f"whisper-{size}"}


class GeminiASR:
    """Cloud transcription through Gemini's audio input (about 32 tokens a second of audio).

    Much better than small Whisper models for Urdu, at roughly $0.01-0.04 an hour of audio on Flash-Lite.
    """
    name = "gemini"

    def __init__(self, s, model: str = ""):
        self.s = s
        self.model = model or os.environ.get("RSUM_ASR_GEMINI_MODEL", "gemini-flash-lite-latest")

    chunk_seconds = 900  # 15-minute pieces keep each answer well inside the output limit

    def transcribe(self, opus: Path, language: str, duration: float, progress: Progress) -> dict:
        import subprocess
        import tempfile

        from . import llm as _llm

        lang_hint = {"ur": "Urdu (write it in Urdu script)", "en": "English"}.get(language, "the spoken language")
        prompt = ("Transcribe this audio in " + lang_hint + ". Return JSON: {\"language\": ISO code, \"segments\": "
                  "[{\"start\": seconds from the start of this audio, \"end\": seconds, \"text\": ...}]} with "
                  "segments of about 10-30 seconds. Write exactly what is said; don't summarize or translate.")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        segs, langs, tokens = [], [], 0
        with tempfile.TemporaryDirectory() as td:
            subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-i", str(opus), "-f", "segment",
                            "-segment_time", str(self.chunk_seconds), "-reset_timestamps", "1", "-c", "copy", f"{td}/c%03d.ogg"],
                           check=True, timeout=600, capture_output=True)
            pieces = sorted(Path(td).glob("c*.ogg"))
            offset = 0.0
            for i, piece in enumerate(pieces):
                progress(0.05 + 0.9 * i / len(pieces), f"Transcribing in the cloud ({i + 1} of {len(pieces)})")
                body = {"contents": [{"role": "user", "parts": [
                    {"inline_data": {"mime_type": "audio/ogg", "data": base64.b64encode(piece.read_bytes()).decode()}},
                    {"text": prompt}]}],
                    "generationConfig": {"responseMimeType": "application/json", "maxOutputTokens": 65000,
                                         "temperature": 0}}
                r = _llm._post(url, body, {"x-goog-api-key": self.s.gemini_key}, timeout=900)
                try:
                    text = "".join(p.get("text", "") for p in r["candidates"][0]["content"]["parts"])
                    data = _llm.parse_json(text)
                except Exception as e:  # noqa: BLE001
                    raise ASRError("Cloud transcription returned an unreadable answer") from e
                tokens += (r.get("usageMetadata") or {}).get("candidatesTokenCount", 0)  # text written back
                if isinstance(data, list):
                    data = {"segments": data}
                langs.append(data.get("language", ""))
                for x in data.get("segments", []):
                    t = str(x.get("text", "")).strip()
                    if t:
                        segs.append({"start": round(offset + _secs(x.get("start")), 2),
                                     "end": round(offset + _secs(x.get("end", x.get("start"))), 2), "text": t})
                try:
                    from .ingest import probe_duration
                    offset += probe_duration(piece)
                except Exception:  # noqa: BLE001
                    offset += self.chunk_seconds
        lang = max(set(langs), key=langs.count) if langs else language
        return {"language": lang or language, "segments": segs, "engine": f"gemini-{self.model}", "tokens": tokens}


def _secs(v) -> float:
    """Gemini sometimes writes times as 'MM:SS' or 'HH:MM:SS' instead of seconds."""
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v or "0").strip()
    if ":" in s:
        n = 0.0
        for part in s.split(":"):
            n = n * 60 + float(part or 0)
        return n
    try:
        return float(s)
    except ValueError:
        return 0.0


class MockASR:
    """For tests: reads the WAV length and returns one numbered sentence per 10 seconds."""
    name = "mock"

    def transcribe(self, wav: Path, language: str, duration: float, progress: Progress) -> dict:
        with wave.open(str(wav)) as w:
            secs = w.getnframes() / w.getframerate()
        segs = []
        t = 0.0
        i = 1
        while t < secs:
            end = min(secs, t + 10)
            segs.append({"start": round(t, 2), "end": round(end, 2),
                         "text": f"Sentence {i} explains topic {i % 3} in the lecture."})
            progress(end / secs, "Transcribing")
            t, i = end, i + 1
        return {"language": language if language not in ("", "auto") else "en", "segments": segs, "engine": "mock"}


def make_asr(s):
    p = s.asr_provider
    if p == "mock":
        return MockASR()
    if p == "gemini":
        return GeminiASR(s)
    if p == "none":
        return None
    try:
        import faster_whisper  # noqa: F401

        return WhisperASR(s)
    except ImportError:
        if s.gemini_key:
            return GeminiASR(s)
        return None
