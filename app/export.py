"""Exports: PDF (with proper Urdu shaping and right-to-left lines), Word, Markdown, text, SRT/VTT, Anki CSV."""
from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path

from .summarize import FORMATS, ref_of

FONT_DIR = Path(__file__).parent / "fonts"
_AR = re.compile(r"[\u0600-\u06ff\u0750-\u077f\ufb50-\ufdff\ufe70-\ufeff]")
_DEVA = re.compile(r"[\u0900-\u097f\ua8e0-\ua8ff\u1cd0-\u1cff]")
_BENG = re.compile(r"[\u0980-\u09ff]")
_SHAPED = {"Deva", "Beng"}  # scripts whose letters must be joined by HarfBuzz (reportlab + uharfbuzz)


def detect_script_lang(text: str) -> str | None:
    """Guess the language of a document from its script: Urdu, Arabic, Hindi or Bengali; None for Latin."""
    ar = len(_AR.findall(text))
    if ar > len(re.findall(r"[A-Za-z]", text)):
        # Urdu uses letters Arabic doesn't (ٹ ڈ ڑ ں ے ۓ) and the Persian forms of k and y (ک ی)
        return "ur" if re.search(r"[ٹڈڑںےۓپچگکی]", text) else "ar"
    if len(_DEVA.findall(text)) > 20:
        return "hi"
    if len(_BENG.findall(text)) > 20:
        return "bn"
    return None
_LATIN = re.compile(r"[A-Za-z]")


def is_rtl(text: str) -> bool:
    return len(_AR.findall(text)) > len(_LATIN.findall(text))


def fmt_time(sec: float, sep: str = ",") -> str:
    ms = int(round(sec * 1000))
    h, ms = divmod(ms, 3600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"


# ---- structured outputs -> Markdown ------------------------------------------------------------
LABELS = {
    "en": {"answer": "Answer", "key": "Answer key", "q": "Q", "a": "A", "transcript": "Transcript"},
    "ur": {"answer": "جواب", "key": "جوابات", "q": "سوال", "a": "جواب", "transcript": "تحریر"},
    "roman": {"answer": "Jawab", "key": "Jawabat", "q": "Sawal", "a": "Jawab", "transcript": "Transcript"},
    "hi": {"answer": "उत्तर", "key": "उत्तर कुंजी", "q": "प्रश्न", "a": "उत्तर", "transcript": "ट्रांसक्रिप्ट"},
    "bn": {"answer": "উত্তর", "key": "উত্তরমালা", "q": "প্রশ্ন", "a": "উত্তর", "transcript": "ট্রান্সক্রিপ্ট"},
    "ar": {"answer": "الإجابة", "key": "مفتاح الإجابات", "q": "س", "a": "ج", "transcript": "النص المفرّغ"},
    "es": {"answer": "Respuesta", "key": "Soluciones", "q": "P", "a": "R", "transcript": "Transcripción"},
    "fr": {"answer": "Réponse", "key": "Corrigé", "q": "Q", "a": "R", "transcript": "Transcription"},
    "pt": {"answer": "Resposta", "key": "Gabarito", "q": "P", "a": "R", "transcript": "Transcrição"},
    "id": {"answer": "Jawaban", "key": "Kunci jawaban", "q": "T", "a": "J", "transcript": "Transkrip"},
    "tr": {"answer": "Cevap", "key": "Cevap anahtarı", "q": "S", "a": "C", "transcript": "Döküm"},
}
_LOCALES = Path(__file__).resolve().parent.parent / "web" / "locales"


def format_title(fmt: str, lang: str) -> str:
    """The note type's name in the notes' language (from the web app's translations)."""
    title = FORMATS.get(fmt, {}).get("title", fmt)
    f = _LOCALES / f"{lang}.json"
    if lang not in ("en", "roman", "same") and f.is_file():
        import json

        try:
            return json.loads(f.read_text(encoding="utf-8")).get(title, title)
        except ValueError:
            pass
    return title


def to_markdown(fmt: str, data: dict, lang: str = "en") -> str:
    L = LABELS.get(lang, LABELS["en"])
    title = format_title(fmt, lang)
    if "markdown" in data:
        md = data["markdown"]
        return md if md.lstrip().startswith("#") else f"# {title}\n\n{md}"
    out = [f"# {title}", ""]
    if fmt == "chapters":
        for c in data.get("chapters", []):
            ref = f"[{c['ref']}] " if c.get("ref") else ""
            out += [f"## {ref}{c['title']}", c.get("summary", ""), ""]
    elif fmt == "quiz":
        key = []
        for i, q in enumerate(data.get("questions", []), 1):
            out.append(f"**{i}. {q['q']}**")
            for j, o in enumerate(q["options"]):
                out.append(f"- {'ABCDEF'[j]}) {o}")
            out.append("")
            ref = f" [{q['ref']}]" if q.get("ref") else ""
            key.append(f"{i}. {'ABCDEF'[q['answer']]}: {q.get('explain', '')}{ref}")
        out += [f"## {L['key']}", ""] + key
    elif fmt == "mindmap":
        out[0] = f"# {data.get('root') or title}"

        def walk(nodes, depth):
            for n in nodes:
                out.append("  " * depth + f"- {n['label']}")
                walk(n.get("children", []), depth + 1)
        walk(data.get("children", []), 0)
    else:  # flashcards, qa
        for i, it in enumerate(data.get("items", []), 1):
            ref = f" [{it['ref']}]" if it.get("ref") else ""
            out += [f"**{i}. {it['q']}**", f"{L['a']}: {it['a']}{ref}", ""]
    return "\n".join(out).strip() + "\n"


def transcript_markdown(segments: list[dict], title: str, lang: str = "en") -> str:
    L = LABELS.get(lang, LABELS["en"])
    lines = [f"# {title}: {L['transcript']}", ""]
    for s in segments:
        lines.append(f"[{ref_of(s)}] {s['text']}")
        lines.append("")
    return "\n".join(lines)


def to_srt(segments: list[dict]) -> str:
    out = []
    for i, s in enumerate([s for s in segments if s.get("start") is not None], 1):
        out += [str(i), f"{fmt_time(s['start'])} --> {fmt_time(s['end'])}", s["text"], ""]
    return "\n".join(out)


def to_vtt(segments: list[dict]) -> str:
    out = ["WEBVTT", ""]
    for s in segments:
        if s.get("start") is not None:
            out += [f"{fmt_time(s['start'], '.')} --> {fmt_time(s['end'], '.')}", s["text"], ""]
    return "\n".join(out)


def flashcards_csv(data: dict) -> str:
    """Tab-separated front/back: imports into Anki and Quizlet as is."""
    buf = io.StringIO()
    w = csv.writer(buf, delimiter="\t", lineterminator="\n")
    for it in data.get("items", []):
        w.writerow([it["q"].replace("\t", " "), it["a"].replace("\t", " ")])
    return buf.getvalue()


# ---- Markdown -> blocks --------------------------------------------------------------------------
def parse_table(lines: list[str]) -> list[list[str]]:
    """Rows of a Markdown table (header first); the |---|---| separator row is dropped."""
    rows = []
    for ln in lines:
        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
        if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c) and any(cells):
            continue
        rows.append(cells)
    return rows


def md_tables(md: str) -> list[list[list[str]]]:
    """Every table found in a Markdown text, each as a list of rows."""
    return [json.loads(t) for k, t, _ in md_blocks(md) if k == "table"]


def md_blocks(md: str) -> list[tuple[str, str, int]]:
    """Very small Markdown reader: (kind, text, indent) for h1/h2/h3/li/num/p/hr/table (table text is JSON rows)."""
    blocks = []
    para: list[str] = []

    def flush():
        if para:
            blocks.append(("p", " ".join(para), 0))
            para.clear()

    lines = md.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i].rstrip()
        i += 1
        if not line.strip():
            flush()
            continue
        if line.lstrip().startswith("|") and line.count("|") >= 2:
            tbl = [line]
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                tbl.append(lines[i].rstrip())
                i += 1
            rows = parse_table(tbl)
            if rows:
                flush()
                blocks.append(("table", json.dumps(rows, ensure_ascii=False), 0))
                continue
        m = re.match(r"^(#{1,6})\s+(.*)", line)
        if m:
            flush()
            blocks.append((f"h{min(3, len(m.group(1)))}", m.group(2), 0))
            continue
        m = re.match(r"^(\s*)[-*•]\s+(.*)", line)
        if m:
            flush()
            blocks.append(("li", m.group(2), len(m.group(1).replace("\t", "  ")) // 2))
            continue
        m = re.match(r"^(\s*)(\d+)[.)]\s+(.*)", line)
        if m:
            flush()
            blocks.append(("num", f"{m.group(2)}. {m.group(3)}", len(m.group(1)) // 2))
            continue
        if re.match(r"^\s*(---|\*\*\*|___)\s*$", line):
            flush()
            blocks.append(("hr", "", 0))
            continue
        para.append(line.strip())
    flush()
    return blocks


def tables_csv(md: str) -> str:
    """All Markdown tables in a text as CSV (a blank line between tables); BOM so Excel reads Urdu correctly."""
    out = io.StringIO()
    w = csv.writer(out)
    for n, rows in enumerate(md_tables(md)):
        if n:
            w.writerow([])
        for r in rows:
            w.writerow([inline_plain(c) for c in r])
    return "\ufeff" + out.getvalue()


def inline_plain(t: str) -> str:
    t = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: m.group(1) or m.group(2), t)
    t = re.sub(r"(?<!\w)\*(?!\s)(.+?)(?<!\s)\*(?!\w)", r"\1", t)
    t = re.sub(r"`([^`]+)`", r"\1", t)
    t = re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r"\1 (\2)", t)
    return t


def _bold_spans(t: str) -> list[tuple[str, bool]]:
    parts, pos = [], 0
    for m in re.finditer(r"\*\*(.+?)\*\*", t):
        if m.start() > pos:
            parts.append((t[pos:m.start()], False))
        parts.append((m.group(1), True))
        pos = m.end()
    if pos < len(t):
        parts.append((t[pos:], False))
    return [(inline_plain(p), b) for p, b in parts if p]


# ---- PDF ---------------------------------------------------------------------------------------
_fonts_ready = False


def _register_fonts():
    global _fonts_ready
    if _fonts_ready:
        return
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    pdfmetrics.registerFont(TTFont("Latin", str(FONT_DIR / "DejaVuSans.ttf")))
    pdfmetrics.registerFont(TTFont("Latin-Bold", str(FONT_DIR / "DejaVuSans-Bold.ttf")))
    pdfmetrics.registerFont(TTFont("Urdu", str(FONT_DIR / "NotoNaskhArabic-Regular.ttf")))
    pdfmetrics.registerFont(TTFont("Deva", str(FONT_DIR / "NotoSansDevanagari-Regular.ttf")))
    pdfmetrics.registerFont(TTFont("Beng", str(FONT_DIR / "NotoSansBengali-Regular.ttf")))
    _fonts_ready = True


def _can_shape() -> bool:
    try:
        import uharfbuzz  # noqa: F401
        return True
    except ImportError:
        return False


STYLE = {"h1": (18, True, 14), "h2": (14.5, True, 10), "h3": (12.5, True, 8), "p": (10.5, False, 5),
         "li": (10.5, False, 3), "num": (10.5, False, 3)}


class _PDF:
    def __init__(self, footer: str = "", landscape_pages: bool = False):
        from reportlab.lib.pagesizes import A4, landscape
        from reportlab.pdfgen import canvas

        _register_fonts()
        size = landscape(A4) if landscape_pages else A4
        self.buf = io.BytesIO()
        self.c = canvas.Canvas(self.buf, pagesize=size)
        self.W, self.H = size
        side = 36 if landscape_pages else 54
        self.ml, self.mr, self.mt, self.mb = side, side, 54 if landscape_pages else 60, 54 if landscape_pages else 60
        self.y = self.H - self.mt
        self.page = 1
        self.footer = footer

    def _runs(self, text: str, bold: bool):
        """Split visual text into runs that each use one font (Urdu glyphs vs Latin)."""
        runs, cur, cur_font = [], "", None
        for ch in text:
            if _AR.match(ch):
                f = "Urdu"
            elif _DEVA.match(ch):
                f = "Deva"   # also the danda (।), which Bengali text uses and the Bengali font lacks
            elif _BENG.match(ch):
                f = "Beng"
            else:
                f = "Latin-Bold" if bold else "Latin"
            if (ch == " " or ch in "\u200c\u200d") and cur_font:
                f = cur_font
            if f != cur_font and cur:
                runs.append((cur, cur_font))
                cur = ""
            cur_font = f
            cur += ch
        if cur:
            runs.append((cur, cur_font))
        return runs

    @staticmethod
    def _run_width(t: str, f: str, size: float) -> float:
        from reportlab.pdfbase.pdfmetrics import stringWidth

        if f in _SHAPED and _can_shape():
            from reportlab.pdfbase.ttfonts import ShapedStr, shapeStr

            ss = shapeStr(t, f, size)
            if isinstance(ss, ShapedStr):
                return sum(d.x_advance for d in ss.__shapeData__) * size / 1000
        return stringWidth(t, f, size)

    def _width(self, text: str, size: float, bold: bool) -> float:
        return sum(self._run_width(t, f, size) for t, f in self._runs(text, bold))

    def _new_page(self):
        self._draw_footer()
        self.c.showPage()
        self.page += 1
        self.y = self.H - self.mt

    def _draw_footer(self):
        self.c.setFont("Latin", 8)
        self.c.setFillGray(0.45)
        self.c.drawString(self.ml, 30, self.footer)
        self.c.drawRightString(self.W - self.mr, 30, str(self.page))
        self.c.setFillGray(0)

    def table(self, rows: list[list[str]]):
        """A ruled table. Each column is at least as wide as its longest word, the spare width is shared by how much
        text each column holds, the font shrinks if there are very many columns, and the header repeats on new pages."""
        ncols = max(len(r) for r in rows)
        rows = [r + [""] * (ncols - len(r)) for r in rows]
        plain = [[inline_plain(c) for c in r] for r in rows]
        total = self.W - self.ml - self.mr
        pad = 3
        desired = [min(150, max(4, max(len(r[c]) for r in plain))) for c in range(ncols)]
        for size in (9.5, 8.5, 7.5, 6.5):
            minw = [min(total * 0.4, max(self._width(w, size, ri == 0) for ri, r in enumerate(plain)
                                         for w in (r[c].split() or [""])) + 2 * pad) for c in range(ncols)]
            if sum(minw) <= total:
                break
        if sum(minw) > total:                      # still too many columns: share evenly; long words get broken
            k = total / sum(minw)
            minw = [m * k for m in minw]
        free = total - sum(minw)
        widths = [m + free * d / sum(desired) for m, d in zip(minw, desired)]

        def prepare(ri):
            return [(self._wrap(plain[ri][c], size, ri == 0, widths[c] - 2 * pad, is_rtl(rows[ri][c])),
                     is_rtl(rows[ri][c])) for c in range(ncols)]

        def height(cells):
            lead = 1.6 if any(rtl for _, rtl in cells) else 1.3
            return max(len(lines) for lines, _ in cells) * size * lead + 2 * pad, lead

        def draw(cells, header):
            h, lead = height(cells)
            top, x = self.y, self.ml
            for c, (lines, rtl) in enumerate(cells):
                if header:
                    self.c.setFillGray(0.92)
                    self.c.rect(x, top - h, widths[c], h, stroke=0, fill=1)
                    self.c.setFillGray(0)
                self.c.setStrokeGray(0.6)
                self.c.rect(x, top - h, widths[c], h, stroke=1, fill=0)
                for j, (vis, w) in enumerate(lines):
                    self.y = top - pad - size * (j * lead + 1)
                    self._draw(vis, x + widths[c] - pad - w if rtl else x + pad, size, header)
                x += widths[c]
            self.y = top - h

        self.y -= 6
        head = prepare(0)
        for ri in range(len(rows)):
            cells = head if ri == 0 else prepare(ri)
            if self.y - height(cells)[0] < self.mb:
                self._new_page()
                if ri:
                    draw(head, True)
            draw(cells, ri == 0)
        self.y -= 8

    def block(self, kind: str, text: str, indent: int = 0):
        if kind == "table":
            self.table(json.loads(text))
            return
        if kind == "hr":
            self.y -= 6
            self.c.setStrokeGray(0.75)
            self.c.line(self.ml, self.y, self.W - self.mr, self.y)
            self.y -= 8
            return
        size, bold, space = STYLE.get(kind, STYLE["p"])
        rtl = is_rtl(text)
        if kind == "h1" and self.y < self.H - self.mt - 1:
            space += 6
        plain = inline_plain(text)
        bullet = ""
        ind = 14 * indent
        if kind == "li":
            bullet = "•"
            ind += 14
        lead = 1.75 if rtl else 1.35
        width = self.W - self.ml - self.mr - ind
        lines = self._wrap(plain, size, bold, width, rtl)
        self.y -= space
        for i, (vis, w) in enumerate(lines):
            if self.y - size * lead < self.mb:
                self._new_page()
            self.y -= size * lead
            if rtl:
                x = self.W - self.mr - ind - w
                if bullet and i == 0:
                    self._draw("•", self.W - self.mr - ind + 5, size, False)
            else:
                x = self.ml + ind
                if bullet and i == 0:
                    self._draw("•", self.ml + ind - 10, size, False)
            self._draw(vis, x, size, bold)

    def _draw(self, vis: str, x: float, size: float, bold: bool):
        for t, f in self._runs(vis, bold):
            if f in _SHAPED and _can_shape():
                from reportlab.pdfbase.ttfonts import shapeStr

                obj = self.c.beginText(x, self.y)
                obj.setFont(f, size)
                obj.textOut(shapeStr(t, f, size))
                self.c.drawText(obj)
            else:
                self.c.setFont(f, size)
                self.c.drawString(x, self.y, t)
            x += self._run_width(t, f, size)

    def _wrap(self, text: str, size: float, bold: bool, width: float, rtl: bool):
        import arabic_reshaper
        from bidi.algorithm import get_display

        def visual(s):
            if not _AR.search(s):
                return s
            return get_display(arabic_reshaper.reshape(s), base_dir="R" if rtl else "L")

        words = text.split()
        lines, cur = [], []
        for wd in words:
            trial = " ".join(cur + [wd])
            if cur and self._width(visual(trial), size, bold) > width:
                lines.append(" ".join(cur))
                cur = [wd]
            else:
                cur.append(wd)
        if cur:
            lines.append(" ".join(cur))
        out = []
        for ln in lines:
            v = visual(ln)
            while self._width(v, size, bold) > width and len(ln) > 1:  # break words wider than the line
                lo, hi = 1, len(ln)
                while lo < hi:                       # longest piece that still fits
                    mid = (lo + hi + 1) // 2
                    if self._width(visual(ln[:mid]), size, bold) <= width:
                        lo = mid
                    else:
                        hi = mid - 1
                out.append((visual(ln[:lo]), self._width(visual(ln[:lo]), size, bold)))
                ln = ln[lo:]
                v = visual(ln)
            out.append((v, self._width(v, size, bold)))
        return out or [("", 0)]

    def done(self) -> bytes:
        self._draw_footer()
        self.c.save()
        return self.buf.getvalue()


def markdown_pdf(md: str, footer: str = "") -> bytes:
    blocks = md_blocks(md)
    wide = any(k == "table" and max(len(r) for r in json.loads(t)) >= 6 for k, t, _ in blocks)
    pdf = _PDF(footer, landscape_pages=wide)   # many columns need a landscape page
    for kind, text, indent in blocks:
        pdf.block(kind, text, indent)
    return pdf.done()


# ---- Word --------------------------------------------------------------------------------------
def markdown_docx(md: str, footer: str = "", cs_font: str = "Arial") -> bytes:
    import docx
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn
    from docx.oxml import OxmlElement
    from docx.shared import Pt

    d = docx.Document()
    st = d.styles["Normal"]
    st.font.name = "Calibri"
    st.font.size = Pt(11)
    rpr = st.element.get_or_add_rPr()
    fonts = rpr.find(qn("w:rFonts"))
    if fonts is None:
        fonts = OxmlElement("w:rFonts")
        rpr.append(fonts)
    fonts.set(qn("w:cs"), cs_font)  # font for Urdu text ("complex script")

    def make_rtl(p, runs):
        ppr = p._p.get_or_add_pPr()
        ppr.append(OxmlElement("w:bidi"))
        p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        for r in runs:
            r._r.get_or_add_rPr().append(OxmlElement("w:rtl"))
            r.font.size = Pt(13)

    for kind, text, indent in md_blocks(md):
        if kind == "table":
            rows = json.loads(text)
            ncols = max(len(r) for r in rows)
            tb = d.add_table(rows=len(rows), cols=ncols)
            tb.style = "Table Grid"
            for ri, row in enumerate(rows):
                for ci in range(ncols):
                    cell = row[ci] if ci < len(row) else ""
                    p = tb.cell(ri, ci).paragraphs[0]
                    r = p.add_run(inline_plain(cell))
                    r.bold = ri == 0
                    if is_rtl(cell):
                        make_rtl(p, [r])
            d.add_paragraph()
            continue
        rtl = is_rtl(text)
        if kind in ("h1", "h2", "h3"):
            p = d.add_heading(level=int(kind[1]))
            runs = [p.add_run(inline_plain(text))]
        elif kind == "hr":
            d.add_paragraph("―" * 20)
            continue
        else:
            style = "List Bullet" if kind == "li" else None
            p = d.add_paragraph(style=style)
            if indent:
                p.paragraph_format.left_indent = Pt(18 * indent)
            runs = []
            for t, b in _bold_spans(text):
                r = p.add_run(t)
                r.bold = b
                runs.append(r)
        if rtl:
            make_rtl(p, runs)
    if footer:
        sec = d.sections[0]
        fp = sec.footer.paragraphs[0]
        fp.text = footer
        fp.runs[0].font.size = Pt(8)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()
