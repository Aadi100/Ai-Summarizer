"""Speech to text with timestamps. faster-whisper on your own server's CPU (int8).
DeepSeek, the only AI the app uses, has no audio input, so all transcription happens on the server for free.

Every engine returns {"language": str, "segments": [{"start", "end", "text"}], "engine": str}.
"""
from __future__ import annotations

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
    if p == "none":
        return None
    try:
        import faster_whisper  # noqa: F401

        return WhisperASR(s)
    except ImportError:
        return None
