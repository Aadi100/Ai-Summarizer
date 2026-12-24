"""Summaries in several formats, in English, Urdu or Roman Urdu, plus chat with the file.

The source is sent with a reference before each piece: [12:34] for audio/video, [p.3] for documents,
so every note can point back to the moment or page it came from.
"""
from __future__ import annotations

import math
import re
from collections import Counter

from .llm import LLM, LLMError, Result, estimate_tokens, parse_json

_KEEP = "Keep technical terms, formulas and names in English where speakers of that language normally do"
LANGS = {
    "en": "English",
    "ur": "Urdu in Urdu script (Nastaliq/Naskh). Use clear, simple standard Urdu that a student understands. " + _KEEP,
    "roman": "Roman Urdu (Urdu written in English letters, the way people text in Pakistan, e.g. 'Is lecture ka "
             "main point yeh hai ke...'). Keep technical terms in English",
    "hi": "Hindi in Devanagari script, simple and clear for a student. " + _KEEP,
    "bn": "Bengali (Bangla) in Bengali script, simple and clear for a student. " + _KEEP,
    "ar": "Modern Standard Arabic, simple and clear for a student. " + _KEEP,
    "es": "Spanish, simple and clear for a student",
    "fr": "French, simple and clear for a student",
    "pt": "Portuguese (Brazilian), simple and clear for a student",
    "id": "Indonesian (Bahasa Indonesia), simple and clear for a student",
    "tr": "Turkish, simple and clear for a student",
    "same": "the same language as the source",
}
# Names shown in the app, each in its own language (understood whatever the interface language is).
LANG_NAMES = {"en": "English", "ur": "اردو", "roman": "Roman Urdu", "hi": "हिन्दी", "bn": "বাংলা", "ar": "العربية",
              "es": "Español", "fr": "Français", "pt": "Português", "id": "Bahasa Indonesia", "tr": "Türkçe",
              "same": "Same as the file"}
# Languages the file itself can be in (Whisper understands these and many more; "auto" detects).
SOURCE_NAMES = {"auto": "Detect", "en": "English", "ur": "اردو", "hi": "हिन्दी", "bn": "বাংলা", "pa": "ਪੰਜਾਬੀ / پنجابی",
                "ar": "العربية", "fa": "فارسی", "ps": "پښتو", "es": "Español", "fr": "Français", "pt": "Português",
                "id": "Bahasa Indonesia", "ms": "Bahasa Melayu", "tr": "Türkçe", "de": "Deutsch", "ru": "Русский",
                "zh": "中文", "ja": "日本語", "ko": "한국어", "sw": "Kiswahili"}

FORMATS = {
    "short": {"title": "Short summary", "json": False, "max_tokens": 900,
              "task": "Write a short summary: one bold one-line takeaway, then 4 to 7 sentences covering the main "
                      "ideas in order. No headings."},
    "notes": {"title": "Detailed notes", "json": False, "max_tokens": 6000,
              "task": "Write detailed study notes in Markdown: '#' title, '##' sections that follow the source's "
                      "structure, bullet points with the facts, definitions, numbers, formulas and examples. Put the "
                      "source reference like [12:34] or [p.3] at the end of each bullet. End with '## Key terms' "
                      "(term: meaning). Don't add facts that aren't in the source."},
    "key_points": {"title": "Key points", "json": False, "max_tokens": 2000,
                   "task": "List the 8 to 15 most important points as Markdown bullets, most important first, each "
                           "one sentence with its source reference like [12:34] or [p.3] at the end."},
    "chapters": {"title": "Chapters", "json": True, "max_tokens": 3000,
                 "task": "Split the source into 3 to 15 chapters in order. Return JSON {\"chapters\": [{\"ref\": the "
                         "reference where the chapter starts, exactly as written in the source like 12:34 or p.3, "
                         "\"title\": short title, \"summary\": one or two sentences}]}."},
    "flashcards": {"title": "Flashcards", "json": True, "max_tokens": 5000,
                   "task": "Make 12 to 30 flashcards for revision. Return JSON {\"items\": [{\"q\": front (a question "
                           "or term), \"a\": back (short answer, under 40 words), \"ref\": source reference like 12:34 "
                           "or p.3}]}. Cover the whole source, test understanding, not trivia."},
    "qa": {"title": "Questions and answers", "json": True, "max_tokens": 6000,
           "task": "Write 8 to 15 exam-style questions with model answers, mixing short and long questions as in "
                   "Pakistani board and university exams. Return JSON {\"items\": [{\"q\": question, \"a\": model "
                   "answer, \"ref\": source reference}]}."},
    "quiz": {"title": "Multiple-choice quiz", "json": True, "max_tokens": 6000,
             "task": "Write 10 to 20 multiple-choice questions (MDCAT/entry-test style) with 4 options each, one "
                     "correct. Return JSON {\"questions\": [{\"q\": question, \"options\": [4 strings], \"answer\": "
                     "index 0-3 of the correct option, \"explain\": one-sentence reason, \"ref\": source reference}]}. "
                     "Wrong options must be plausible."},
    "mindmap": {"title": "Mind map", "json": True, "max_tokens": 3000,
                "task": "Make a mind map of the source. Return JSON {\"root\": main topic, \"children\": [{\"label\": "
                        "short label, \"children\": [...]}]}, at most 3 levels deep and 6 children per node."},
}

# The start of every request (this message, the title, the source) is identical for all outputs of one file, so
# DeepSeek's prompt cache serves it at about 2% of the normal input price. The language, format and task go AFTER
# the source: anything that differs between requests must come last.
SYSTEM = ("You are Summarizer, a careful study assistant. You turn transcripts and documents into accurate notes. "
          "Use only information in the source. The language, format and task come after the source.")


def _tail(lang: str, fmt: str, task: str) -> str:
    return f"Write in {LANGS.get(lang, LANGS['en'])}. FORMAT: {fmt}\nTASK: {task}"


def ref_of(seg: dict) -> str:
    if seg.get("start") is not None:
        s = int(seg["start"])
        h, m, sec = s // 3600, s % 3600 // 60, s % 60
        return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"
    return f"p.{seg.get('page') or 1}"


def ref_seconds(ref: str) -> float | None:
    parts = ref.strip().split(":")
    if len(parts) in (2, 3) and all(p.isdigit() for p in parts):
        n = 0
        for p in parts:
            n = n * 60 + int(p)
        return float(n)
    return None


def source_lines(segments: list[dict], merge_seconds: float = 30.0, merge_chars: int = 600) -> list[str]:
    """Merge short transcript pieces into lines of ~30 s so references stay useful and tokens stay low."""
    lines, cur, cur_ref, cur_start = [], [], None, None
    for seg in segments:
        if cur and (
            (seg.get("start") is not None and cur_start is not None and seg["start"] - cur_start >= merge_seconds)
            or (seg.get("start") is None and ref_of(seg) != cur_ref)
            or sum(len(c) for c in cur) >= merge_chars
        ):
            lines.append(f"[{cur_ref}] " + " ".join(cur))
            cur = []
        if not cur:
            cur_ref, cur_start = ref_of(seg), seg.get("start")
        cur.append(seg["text"].strip())
    if cur:
        lines.append(f"[{cur_ref}] " + " ".join(cur))
    return lines


def chunk_lines(lines: list[str], max_tokens: int) -> list[list[str]]:
    chunks, cur, n = [], [], 0
    for ln in lines:
        t = estimate_tokens(ln)
        if cur and n + t > max_tokens:
            chunks.append(cur)
            cur, n = [], 0
        cur.append(ln)
        n += t
    if cur:
        chunks.append(cur)
    return chunks


class Summarizer:
    def __init__(self, llm: LLM, single_pass_tokens: int = 150_000, chunk_tokens: int = 60_000):
        self.llm = llm
        self.single_pass_tokens = single_pass_tokens
        self.chunk_tokens = chunk_tokens

    def _call(self, fmt: str, lang: str, source: str, extra: str = "", title: str = "") -> Result:
        spec = dict(FORMATS[fmt]) if fmt in FORMATS else {"json": False, "max_tokens": 6000, "task": extra}
        if fmt in ("notes", "qa", "quiz", "flashcards"):
            # Longer sources need room for longer notes (Urdu also needs ~2x the tokens of English).
            room = estimate_tokens(source) // (3 if lang in ("ur", "same") else 5)
            spec["max_tokens"] = max(spec["max_tokens"], min(32000, room))
        system = SYSTEM
        head = f"Title of the file: {title}\n" if title else ""
        prompt = (f"{head}Every source line starts with its reference in square brackets.\n<source>\n{source}\n</source>\n"
                  f"{_tail(lang, fmt, spec['task'])}\n{extra}")
        res = self.llm.complete(system, prompt, json_mode=spec["json"], max_tokens=spec["max_tokens"])
        if spec["json"]:
            try:
                parse_json(res.text)
            except LLMError:
                retry = self.llm.complete(system, prompt + "\n\nYour last answer wasn't valid JSON. Return only the "
                                          "JSON object.", json_mode=True, max_tokens=spec["max_tokens"])
                retry.tokens_in += res.tokens_in
                retry.tokens_out += res.tokens_out
                res = retry
        return res

    def run(self, fmt: str, lang: str, segments: list[dict], title: str = "", duration: float | None = None) -> dict:
        if fmt not in FORMATS:
            raise ValueError(f"Unknown format {fmt}")
        lines = source_lines(segments)
        if not lines:
            raise LLMError("There's no text in this file to summarize.")
        total = sum(estimate_tokens(ln) for ln in lines)
        tin = tout = 0
        cost = 0.0
        if total <= self.single_pass_tokens:
            source = "\n".join(lines)
        else:
            # Long file: detailed notes per part (map), then the requested format from those notes (reduce).
            parts = []
            for i, chunk in enumerate(chunk_lines(lines, self.chunk_tokens)):
                r = self._call("notes", lang if lang != "same" else "same", "\n".join(chunk),
                               extra=f"This is part {i + 1} of a long file. Keep every reference.", title=title)
                tin, tout, cost = tin + r.tokens_in, tout + r.tokens_out, cost + r.cost
                parts.append(r.text)
            source = "\n".join(_notes_to_lines("\n".join(parts)))
        r = self._call(fmt, lang, source, title=title)
        tin, tout, cost = tin + r.tokens_in, tout + r.tokens_out, cost + r.cost
        content = r.text.strip()
        if FORMATS[fmt]["json"]:
            data = clean_structured(fmt, parse_json(content), duration)
        else:
            data = {"markdown": strip_fences(content)}
        return {"fmt": fmt, "lang": lang, "data": data, "model": r.model, "tokens_in": tin, "tokens_out": tout,
                "cost": cost}

    # ---- extract only what the user asked for ------------------------------------------
    def extract(self, request: str, lang: str, segments: list[dict], title: str = "",
                duration: float | None = None) -> dict:
        """Scan the whole file for exactly what was asked (dates, definitions, a topic...). Long files are done in parts."""
        lines = source_lines(segments)
        if not lines:
            raise LLMError("There's no text in this file to search.")
        total = sum(estimate_tokens(ln) for ln in lines)
        chunks = [lines] if total <= self.single_pass_tokens else chunk_lines(lines, self.chunk_tokens)
        system = SYSTEM
        items, seen = [], set()
        tin = tout = 0
        cost = 0.0
        model = ""
        for i, chunk in enumerate(chunks):
            part = f"This is part {i + 1} of {len(chunks)} of a long file. " if len(chunks) > 1 else ""
            task = ("Extract ONLY what the user asks for from the source. " + part +
                    'Return JSON {"items": [{"text": one extracted item with its exact numbers, dates, names and '
                    'wording, "ref": the source reference like 12:34 or p.3}]}. Every item must be supported by the '
                    "source. Never invent or guess. If nothing in the source matches, return {\"items\": []}. Keep the "
                    "order of the source and don't repeat items.")
            prompt = ((f"Title of the file: {title}\n" if title else "")
                      + "Every source line starts with its reference in square brackets.\n<source>\n"
                      + "\n".join(chunk) + "\n</source>\n" + _tail(lang, "extract", task)
                      + f"\nUSER REQUEST: {request}")
            res = self.llm.complete(system, prompt, json_mode=True, max_tokens=6000)
            try:
                data = parse_json(res.text)
            except LLMError:
                retry = self.llm.complete(system, prompt + "\n\nYour last answer wasn't valid JSON. Return only the "
                                          "JSON object.", json_mode=True, max_tokens=6000)
                retry.tokens_in += res.tokens_in
                retry.tokens_out += res.tokens_out
                res, data = retry, parse_json(retry.text)
            tin, tout, cost, model = tin + res.tokens_in, tout + res.tokens_out, cost + res.cost, res.model
            raw = data.get("items", data if isinstance(data, list) else []) if isinstance(data, (dict, list)) else []
            for it in raw:
                if not isinstance(it, dict):
                    continue
                text = str(it.get("text") or it.get("a") or "").strip()
                key = re.sub(r"\W+", " ", text.lower()).strip()
                if text and key not in seen:
                    seen.add(key)
                    items.append({"text": text[:1500], "ref": _ref_ok(it.get("ref"), duration)})
        return {"items": items[:500], "model": model, "tokens_in": tin, "tokens_out": tout, "cost": cost}

    # ---- chat with the file ------------------------------------------------------------
    def chat(self, question: str, lang: str, segments: list[dict], history: list[dict], title: str = "",
             full_text_tokens: int = 30_000) -> dict:
        lines = source_lines(segments)
        total = sum(estimate_tokens(ln) for ln in lines)
        if total <= full_text_tokens:
            context = lines
            mode = "full"
        else:
            bm = BM25(lines)
            query = question
            extra_cost, tin, tout = 0.0, 0, 0
            if _script(question) != _script(" ".join(lines[:40])) or bm.best_score(question) < 1.0:
                # Urdu or Roman Urdu question on an English file (or the other way): ask for search words in
                # the file's language first. One tiny call, about $0.00005.
                kw = self.llm.complete(
                    "Return only search keywords, separated by spaces.",
                    f"The document is written in {'Urdu script' if _script(lines[0]) == 'ur' else 'English'}. Give "
                    f"8 to 12 keywords in that language (and spelling variants) to find the answer to this question "
                    f"in it: {question}", max_tokens=80, temperature=0)
                query += " " + kw.text
                extra_cost, tin, tout = kw.cost, kw.tokens_in, kw.tokens_out
            context = bm.top(query, k=12)
            order = {ln: i for i, ln in enumerate(lines)}
            context.sort(key=lambda ln: order[ln])
            mode = "search"
        hist = "\n".join(f"{m['role'].upper()}: {m['content'][:800]}" for m in history[-6:])
        system = SYSTEM
        how = ("Answer the user's question from the source. Cite references like [12:34] or [p.3] after the facts you "
               "use. If the source doesn't contain the answer, say so in one sentence, then give a brief general "
               "answer clearly marked as not from the file.")
        prompt = (f"Title: {title}\n<source>\n" + "\n".join(context) + "\n</source>\n"
                  + (f"Earlier conversation:\n{hist}\n" if hist else "")
                  + _tail(lang, "chat", how) + "\nQUESTION: " + question)
        r = self.llm.complete(system, prompt, max_tokens=1500)
        if mode == "search":
            r.tokens_in += tin
            r.tokens_out += tout
        refs = sorted(set(re.findall(r"\[((?:\d+:)?\d+:\d\d|p\.\d+)\]", r.text)))
        cost = r.cost + (extra_cost if mode == "search" else 0.0)
        return {"answer": r.text.strip(), "refs": refs, "mode": mode, "model": r.model, "tokens_in": r.tokens_in,
                "tokens_out": r.tokens_out, "cost": cost}


def strip_fences(t: str) -> str:
    return re.sub(r"^```(?:markdown|md)?\s*|\s*```$", "", t.strip())


def _notes_to_lines(md: str) -> list[str]:
    out = []
    for ln in md.splitlines():
        ln = ln.strip().lstrip("-*# ").strip()
        if not ln:
            continue
        m = re.search(r"\[((?:\d+:)?\d+:\d\d|p\.\d+)\]\s*$", ln)
        out.append(f"[{m.group(1)}] {ln[:m.start()].strip()}" if m else f"[-] {ln}")
    return out


def _ref_ok(ref, duration):
    ref = str(ref or "").strip().strip("[]")
    secs = ref_seconds(ref)
    if secs is not None and duration and secs > duration + 5:
        return ""
    return ref


def clean_structured(fmt: str, data, duration: float | None):
    """Normalize the AI's JSON: right keys, no empty items, references within the file's length."""
    if fmt == "chapters":
        items = data.get("chapters", data if isinstance(data, list) else [])
        out = [{"ref": _ref_ok(c.get("ref"), duration), "title": str(c.get("title", "")).strip(),
                "summary": str(c.get("summary", "")).strip()} for c in items if isinstance(c, dict) and c.get("title")]
        return {"chapters": out}
    if fmt == "quiz":
        items = data.get("questions", data if isinstance(data, list) else [])
        out = []
        for q in items:
            opts = [str(o) for o in (q.get("options") or [])][:6]
            try:
                ans = int(q.get("answer", 0))
            except (TypeError, ValueError):
                ans = opts.index(q["answer"]) if q.get("answer") in opts else 0
            if q.get("q") and len(opts) >= 2 and 0 <= ans < len(opts):
                out.append({"q": str(q["q"]), "options": opts, "answer": ans, "explain": str(q.get("explain", "")),
                            "ref": _ref_ok(q.get("ref"), duration)})
        return {"questions": out}
    if fmt == "mindmap":
        def node(n, depth=0):
            kids = [node(c, depth + 1) for c in (n.get("children") or [])[:8] if isinstance(c, dict)] if depth < 3 else []
            return {"label": str(n.get("label") or n.get("root") or "").strip(), "children": kids}
        if isinstance(data, dict):
            return {"root": str(data.get("root", "")), "children": node(data)["children"]}
        return {"root": "", "children": []}
    items = data.get("items", data if isinstance(data, list) else [])
    out = [{"q": str(i.get("q", "")).strip(), "a": str(i.get("a", "")).strip(), "ref": _ref_ok(i.get("ref"), duration)}
           for i in items if isinstance(i, dict) and i.get("q") and i.get("a")]
    return {"items": out}


_WORD = re.compile(r"\w+", re.UNICODE)


class BM25:
    """Keyword search over source lines (works for Urdu script too). No embeddings: cheap and CPU-only."""

    def __init__(self, docs: list[str], k1: float = 1.4, b: float = 0.75):
        self.docs = docs
        self.toks = [_WORD.findall(d.lower()) for d in docs]
        self.avg = sum(map(len, self.toks)) / max(1, len(self.toks))
        self.df = Counter(t for toks in self.toks for t in set(toks))
        self.k1, self.b = k1, b
        self.n = len(docs)

    def best_score(self, query: str) -> float:
        return max((s for s, _ in self._scores(query)), default=0.0)

    def top(self, query: str, k: int = 8) -> list[str]:
        scores = self._scores(query)
        best = [i for s, i in sorted(scores, reverse=True)[:k] if s > 0]
        if not best:  # nothing matched (e.g. question in another script): use the start of the file
            best = list(range(min(k, self.n)))
        return [self.docs[i] for i in best]

    def _scores(self, query: str) -> list[tuple[float, int]]:
        q = _WORD.findall(query.lower())
        scores = []
        for i, toks in enumerate(self.toks):
            tf = Counter(toks)
            s = 0.0
            for t in q:
                if t not in tf:
                    continue
                idf = math.log(1 + (self.n - self.df[t] + 0.5) / (self.df[t] + 0.5))
                s += idf * tf[t] * (self.k1 + 1) / (tf[t] + self.k1 * (1 - self.b + self.b * len(toks) / self.avg))
            scores.append((s, i))
        return scores


def _script(text: str) -> str:
    ar = len(re.findall(r"[\u0600-\u06ff]", text))
    return "ur" if ar > len(re.findall(r"[A-Za-z]", text)) else "latin"
