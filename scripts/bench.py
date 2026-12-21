"""Measure transcription speed on this server, without the web app.

    python scripts/bench.py lecture.mp3                 # default model (small)
    python scripts/bench.py lecture.mp3 --model medium --lang ur
    python scripts/bench.py lecture.mp3 --batch 0       # no batching (less RAM)

Prints the speed as "x real time": x10 means one hour of audio takes 6 minutes.
"""
from __future__ import annotations

import argparse
import os
import resource
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import ingest  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("file", type=Path)
    ap.add_argument("--model", default=os.environ.get("RSUM_ASR_MODEL", "small"))
    ap.add_argument("--lang", default="auto")
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--beam", type=int, default=1)
    ap.add_argument("--threads", type=int, default=0)
    a = ap.parse_args()
    from faster_whisper import BatchedInferencePipeline, WhisperModel

    dur = ingest.probe_duration(a.file)
    t = time.time()
    wav = ingest.to_wav16k(a.file, Path("/tmp/bench.wav"))
    conv = time.time() - t
    t = time.time()
    model = WhisperModel(a.model, device="cpu", compute_type="int8", cpu_threads=a.threads or os.cpu_count())
    load = time.time() - t
    kw = dict(language=None if a.lang == "auto" else a.lang, beam_size=a.beam, vad_filter=True)
    t = time.time()
    if a.batch:
        segs, info = BatchedInferencePipeline(model=model).transcribe(str(wav), batch_size=a.batch, **kw)
    else:
        segs, info = model.transcribe(str(wav), **kw)
    segs = list(segs)
    asr = time.time() - t
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    print(f"audio {dur / 60:.1f} min | convert {conv:.1f}s | model load {load:.1f}s | transcribe {asr:.1f}s "
          f"(x{dur / asr:.1f} real time) | peak RAM {rss:.0f} MB | language {info.language} "
          f"({info.language_probability:.2f}) | {len(segs)} segments | cores {os.cpu_count()}")
    for s in segs[:5]:
        print(f"  [{s.start:6.1f}] {s.text.strip()}")


if __name__ == "__main__":
    main()
