"""Turn an uploaded file into audio for transcription, or into text segments for documents.

Only files the user uploads are processed. There is no downloading from links on purpose.
"""
from __future__ import annotations

import functools
import io
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

AUDIO_EXT = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".flac", ".wma", ".amr", ".3gp", ".weba"}
VIDEO_EXT = {".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4v", ".mpeg", ".mpg", ".wmv", ".flv", ".ts"}
IMG_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}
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


def photos_to_pdf(items: list, max_photos: int = 40, max_photo_mb: int = 30) -> tuple[str, io.BytesIO]:
    """Photos of notes, board or book pages -> one multi-page PDF of cleaned-up grayscale pages, which then goes
    through the same OCR path as any scanned PDF. items: [(filename, binary stream)]."""
    from PIL import Image, ImageOps, UnidentifiedImageError

    if not items:
        raise IngestError("No photos were sent.")
    if len(items) > max_photos:
        raise IngestError(f"Send up to {max_photos} photos at a time.")
    pages = []
    for fname, stream in items:
        shown = Path(fname).name
        stream.seek(0, 2)
        if stream.tell() > max_photo_mb * 1048576:
            raise IngestError(f"The photo {shown} is bigger than {max_photo_mb} MB.")
        stream.seek(0)
        try:
            im = Image.open(stream)
            im.load()
            im = ImageOps.exif_transpose(im)                  # phones store the rotation in the file, not the pixels
            if im.mode in ("RGBA", "LA", "P"):
                bg = Image.new("RGB", im.size, "white")
                bg.paste(im.convert("RGBA"), mask=im.convert("RGBA").split()[-1])
                im = bg
            im = ImageOps.autocontrast(im.convert("L"), cutoff=1)
        except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as e:
            raise IngestError(f"Couldn't read the photo {shown}. Use JPG, PNG or WebP.") from e
        # about 300 dpi on an A4-wide page: sharper than a small screenshot, lighter than a 12-megapixel photo
        scale = min(3.0, 2480 / im.width)
        if abs(scale - 1) > 0.05:
            im = im.resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))), Image.LANCZOS)
        pages.append(im)
    out = io.BytesIO()
    pages[0].save(out, "PDF", save_all=True, append_images=pages[1:], resolution=300.0, quality=90)
    out.seek(0)
    stem = Path(items[0][0]).stem[:80] or "Photos"
    return (f"{stem}.pdf" if len(pages) == 1 else f"{stem} (+{len(pages) - 1} photos).pdf"), out


@functools.lru_cache(maxsize=1)
def _installed_ocr_langs() -> frozenset:
    try:
        r = subprocess.run(["tesseract", "--list-langs"], capture_output=True, text=True, timeout=20)
        return frozenset(x.strip() for x in r.stdout.splitlines()[1:] if x.strip())
    except (OSError, subprocess.SubprocessError):
        return frozenset()


OCR_LANG = {"en": "eng", "ur": "urd+eng", "ar": "ara+eng", "hi": "hin+eng", "bn": "ben+eng", "fa": "fas+eng",
            "es": "spa", "fr": "fra", "pt": "por", "id": "ind", "tr": "tur", "de": "deu", "ru": "rus"}


def ocr_lang(source_lang: str = "auto") -> str:
    """Tesseract language string for what the user said the file is in, limited to the languages installed.
    English-only files are read with just English (faster and more accurate than English plus Urdu)."""
    have = _installed_ocr_langs()
    want = OCR_LANG.get(source_lang, "eng+urd")
    parts = [p for p in want.split("+") if not have or p in have]
    return "+".join(parts) or "eng"


def ocr_available() -> bool:
    return bool(shutil.which("tesseract") and shutil.which("pdftoppm"))


def ocr_pdf(path: Path, lang: str = "eng+urd", timeout: int = 1800, skip_pages=frozenset(),
            progress=None) -> list[dict] | None:
    """OCR for scanned PDFs (needs `tesseract` and `pdftoppm`). Returns None when they aren't installed.

    One page at a time is rendered to a small temporary image and read, several pages in parallel (about one per
    CPU core, at most 4; RSUM_OCR_WORKERS changes it), so a long scan neither fills the disk nor leaves cores idle.
    Pages in `skip_pages` already have real text and are not read. RSUM_OCR_DPI (default 300) trades speed for
    accuracy; progress(fraction) is called as pages finish."""
    if not ocr_available():
        return None
    import concurrent.futures as cf
    import tempfile

    import pypdfium2 as pdfium

    dpi = int(os.environ.get("RSUM_OCR_DPI", "300"))
    workers = max(1, int(os.environ.get("RSUM_OCR_WORKERS", min(4, os.cpu_count() or 2))))
    pdf = pdfium.PdfDocument(str(path))
    total = len(pdf)
    pdf.close()
    todo = [p for p in range(1, total + 1) if p not in skip_pages]
    env = {**os.environ, "OMP_THREAD_LIMIT": "1"}   # one thread per tesseract; the parallelism is across pages

    def one(page: int, td: str) -> list[dict]:
        base = Path(td) / f"p{page}"
        png = base.with_suffix(".png")
        try:
            subprocess.run(["pdftoppm", "-r", str(dpi), "-gray", "-f", str(page), "-l", str(page), "-singlefile",
                            "-png", str(path), str(base)], check=True, timeout=180, capture_output=True)
            out = subprocess.run(["tesseract", str(png), "-", "-l", lang, "--oem", "1", "--psm", "3"],
                                 capture_output=True, timeout=300, text=True, encoding="utf-8", errors="replace",
                                 env=env)
            return _paragraphs(_clean(out.stdout), page)
        except (subprocess.SubprocessError, OSError):
            return []   # one bad page must not lose the whole file
        finally:
            png.unlink(missing_ok=True)

    segs: list[dict] = []
    done, t0 = 0, time.time()
    with tempfile.TemporaryDirectory() as td, cf.ThreadPoolExecutor(workers) as pool:
        futures = [pool.submit(one, p, td) for p in todo]
        try:
            for fut in cf.as_completed(futures, timeout=timeout):
                segs.extend(fut.result())
                done += 1
                if progress:
                    progress(done / len(todo))
        except cf.TimeoutError:
            for fut in futures:
                fut.cancel()
    segs.sort(key=lambda s: s["page"])
    return segs
