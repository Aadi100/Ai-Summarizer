"""Turn an uploaded file into audio for transcription, or into text segments for documents.

Only files the user uploads are processed. There is no downloading from links on purpose.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

AUDIO_EXT = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".flac", ".wma", ".amr", ".3gp", ".weba"}
VIDEO_EXT = {".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4v", ".mpeg", ".mpg", ".wmv", ".flv", ".ts"}
DOC_EXT = {".pdf", ".docx", ".txt", ".md", ".srt", ".vtt", ".pptx"}

# Leading bytes for a light sanity check (extension alone is easy to fake).
_MAGIC = {
    ".pdf": [b"%PDF"],
    ".docx": [b"PK\x03\x04"], ".pptx": [b"PK\x03\x04"],
}


class IngestError(Exception):
    pass


def kind_of(name: str) -> tuple[str, str]:
    ext = Path(name).suffix.lower()
    if ext in AUDIO_EXT:
        return "audio", ext
    if ext in VIDEO_EXT:
        return "video", ext
    if ext in DOC_EXT:
        return "doc", ext
    raise IngestError(f"This file type ({ext or 'none'}) isn't supported. Upload audio, video, PDF, Word, PowerPoint or text.")


def check_magic(path: Path, ext: str) -> None:
    sigs = _MAGIC.get(ext)
    if not sigs:
        return
    head = path.open("rb").read(8)
    if not any(head.startswith(s) for s in sigs):
        raise IngestError("The file doesn't look like a real " + ext[1:].upper() + " file")


def have_ffmpeg() -> bool:
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def probe_duration(path: Path, timeout: int = 60) -> float:
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
            capture_output=True, timeout=timeout, check=True).stdout
        return float(json.loads(out)["format"]["duration"])
    except Exception as e:  # noqa: BLE001
        raise IngestError("Couldn't read this audio or video file. It may be damaged.") from e


def has_audio_stream(path: Path, timeout: int = 60) -> bool:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
                          "-of", "csv=p=0", str(path)], capture_output=True, timeout=timeout).stdout
    return bool(out.strip())


def to_wav16k(src: Path, dst: Path, timeout: int = 900) -> Path:
    """Mono 16 kHz WAV: what Whisper wants. Loudness is evened out so quiet lectures transcribe better."""
    if not has_audio_stream(src):
        raise IngestError("This video has no sound track, so there's nothing to transcribe.")
    cmd = ["ffmpeg", "-nostdin", "-y", "-v", "error", "-i", str(src), "-vn", "-ac", "1", "-ar", "16000",
           "-af", "highpass=f=60,dynaudnorm=f=250:g=15", "-c:a", "pcm_s16le", str(dst)]
    try:
        subprocess.run(cmd, check=True, timeout=timeout, capture_output=True)
    except subprocess.TimeoutExpired as e:
        raise IngestError("Converting this file took too long.") from e
    except subprocess.CalledProcessError as e:
        raise IngestError("Couldn't read the sound in this file.") from e
    return dst


def to_opus(src: Path, dst: Path, timeout: int = 900) -> Path:
    """Small file (about 7 MB an hour) for cloud transcription."""
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-i", str(src), "-vn", "-ac", "1", "-ar", "16000",
                    "-c:a", "libopus", "-b:a", "16k", str(dst)], check=True, timeout=timeout, capture_output=True)
    return dst


def _clean(t: str) -> str:
    t = t.replace("\x00", "").replace("\u00ad", "")
    t = re.sub(r"[ \t\u00a0]+", " ", t)
    t = re.sub(r"-\n(?=[a-z])", "", t)            # join words hyphenated across lines
    t = re.sub(r"(?<![.!?:؟۔\n])\n(?!\n)", " ", t)  # single line breaks inside paragraphs
    return re.sub(r"\n{3,}", "\n\n", t).strip()


def _paragraphs(text: str, page: int | None) -> list[dict]:
    segs = []
    for para in re.split(r"\n\s*\n", text):
        para = para.strip()
        if len(para) > 1:
            segs.append({"page": page, "start": None, "end": None, "text": para})
    return segs


def read_pdf(path: Path, max_pages: int) -> tuple[list[dict], int, int]:
    """Returns (segments, total_pages, pages_without_text)."""
    import pypdfium2 as pdfium

    try:
        pdf = pdfium.PdfDocument(str(path))
    except Exception as e:  # noqa: BLE001
        msg = str(e).lower()
        if "password" in msg:
            raise IngestError("This PDF is locked with a password. Remove the password and upload it again.") from e
        raise IngestError("Couldn't open this PDF. It may be damaged.") from e
    total = len(pdf)
    if total > max_pages:
        raise IngestError(f"This PDF has {total} pages; your plan allows {max_pages} pages per file.")
    segs, empty = [], 0
    for i in range(total):
        page = pdf[i]
        txt = page.get_textpage().get_text_range()
        txt = _clean(txt)
        if len(txt) < 20:
            empty += 1
        segs.extend(_paragraphs(txt, i + 1))
    pdf.close()
    return segs, total, empty


def read_docx(path: Path) -> tuple[list[dict], int]:
    import docx

    d = docx.Document(str(path))
    segs, chars = [], 0
    for p in d.paragraphs:
        t = p.text.strip()
        if t:
            # Word has no fixed pages; count roughly 3,000 characters as one page for limits and references
            segs.append({"page": chars // 3000 + 1, "start": None, "end": None, "text": t})
            chars += len(t)
    for table in d.tables:
        for row in table.rows:
            t = " | ".join(c.text.strip() for c in row.cells if c.text.strip())
            if t:
                segs.append({"page": chars // 3000 + 1, "start": None, "end": None, "text": t})
                chars += len(t)
    return segs, max(1, chars // 3000 + 1)


def read_pptx(path: Path) -> tuple[list[dict], int]:
    try:
        from pptx import Presentation
    except ImportError as e:
        raise IngestError("PowerPoint support needs python-pptx on the server.") from e
    pres = Presentation(str(path))
    segs = []
    for i, slide in enumerate(pres.slides, 1):
        parts = []
        for shape in slide.shapes:
            if shape.has_text_frame:
                parts.append(shape.text_frame.text.strip())
        if slide.has_notes_slide:
            parts.append(slide.notes_slide.notes_text_frame.text.strip())
        t = "\n".join(p for p in parts if p)
        if t:
            segs.append({"page": i, "start": None, "end": None, "text": t})
    return segs, len(pres.slides)


_TS = re.compile(r"(\d+):(\d\d):(\d\d)[,.](\d+)\s*-->\s*(\d+):(\d\d):(\d\d)[,.](\d+)")


def read_subtitles(text: str) -> list[dict]:
    segs, cur = [], None
    for line in text.splitlines():
        m = _TS.search(line)
        if m:
            g = [int(x) for x in m.groups()]
            cur = {"start": g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000,
                   "end": g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000, "page": None, "text": ""}
            segs.append(cur)
        elif cur is not None and line.strip() and not line.strip().isdigit():
            cur["text"] = (cur["text"] + " " + re.sub(r"<[^>]+>", "", line.strip())).strip()
    return [s for s in segs if s["text"]]


def read_text_file(path: Path, ext: str) -> tuple[list[dict], int]:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-16", "cp1256", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if ext in (".srt", ".vtt"):
        segs = read_subtitles(text)
        return segs, 0
    segs = []
    chars = 0
    for s in _paragraphs(_clean(text), None):
        s["page"] = chars // 3000 + 1
        chars += len(s["text"])
        segs.append(s)
    return segs, max(1, chars // 3000 + 1)


def ocr_pdf(path: Path, lang: str = "eng+urd", timeout: int = 1800) -> list[dict] | None:
    """Optional OCR for scanned PDFs when `pdftoppm` and `tesseract` are installed on the server."""
    if not (shutil.which("tesseract") and shutil.which("pdftoppm")):
        return None
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        subprocess.run(["pdftoppm", "-r", "200", "-gray", "-png", str(path), f"{td}/p"], check=True, timeout=timeout)
        segs = []
        for img in sorted(Path(td).glob("p-*.png")):
            page = int(img.stem.split("-")[-1])
            out = subprocess.run(["tesseract", str(img), "-", "-l", lang], capture_output=True, timeout=300,
                                 text=True)
            segs.extend(_paragraphs(_clean(out.stdout), page))
        return segs
