#!/usr/bin/env python3
"""promptslim core: offline, zero-dependency prompt optimizer.

This one file works on its own (it is also bundled in the Agent Skill as
scripts/promptslim.py). It does four things without any model or network:

  count     estimate tokens (heuristic; use a real tokenizer for exact counts)
  optimize  deterministic rewrites that remove filler and repetition
  check     preservation check: did the rewrite keep placeholders, numbers,
            URLs, quoted strings, code, tags and hard constraints?
  analyze   find token waste and cost levers (caching layout, output
            length, few-shot count, verbose reasoning, routing) as a report

Run:  python3 promptslim.py optimize prompt.txt
      python3 promptslim.py check original.txt optimized.txt
      python3 promptslim.py analyze prompt.txt --report report.md
"""
from __future__ import annotations

import argparse
import difflib
import json
import math
import re
import sys
from dataclasses import asdict, dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

__version__ = "0.6.0"

# ---------------------------------------------------------------------------
# Token estimation
# ---------------------------------------------------------------------------

_TOKEN_PIECE = re.compile(
    r"[A-Za-z]+|\d+|[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]|[^\W\d_]+|[^\s\w]+|_+|\n"
)


def estimate_tokens(text: str) -> int:
    """Heuristic token count calibrated against OpenAI's o200k_base tokenizer.

    On English prose, prompts, Markdown and code it lands within about 5% of
    o200k_base (mean error 3.4% on the calibration set). Other tokenizers
    (Claude, Gemini, Llama) differ, so use a provider tokenizer for exact,
    billing-grade counts. Relative savings between two versions of the same
    prompt are reliable either way.
    """
    if not text:
        return 0
    total = 0.0
    for m in _TOKEN_PIECE.finditer(text):
        p = m.group(0)
        c = p[0]
        if p == "\n":
            total += 0.1
        elif c.isascii() and c.isalpha():
            total += 0.95 + 0.2 * max(0, len(p) - 6)
        elif c.isdigit() and c.isascii():
            total += math.ceil(len(p) / 3)
        elif "\u3040" <= c <= "\u30ff" or "\u3400" <= c <= "\u9fff" or "\uac00" <= c <= "\ud7af":
            total += 1
        elif c.isalpha():  # other scripts: roughly 2.5 characters per token
            total += max(1, len(p) / 2.5)
        else:  # punctuation runs merge: "```", "**", "->", "),"
            total += 1 + 0.1 * (len(p) - 1)
    return int(math.floor(total + 0.5))  # half-up, same as JS Math.round


# ---------------------------------------------------------------------------
# Protection of spans that must never be rewritten
# ---------------------------------------------------------------------------

_FENCE = re.compile(r"```[\s\S]*?```|~~~[\s\S]*?~~~")
# Content inside these tags is data or examples: never rewrite it.
_DATA_TAGS = re.compile(
    r"<(doc|document|documents|data|context|example|examples|input|output|quote|text|transcript|email|"
    r"article|code|sample|samples|reference|source|invoice|record|passage|query|question)\b[^>]*>[\s\S]*?</\1\s*>",
    re.I,
)
_PROTECT = re.compile(
    "|".join(
        [
            r"`[^`\n]+`",  # inline code
            r"\{\{[^{}\n]+\}\}",  # {{var}}
            r"\$\{[^}\n]+\}",  # ${var}
            r"\{[A-Za-z_][\w.\-]*\}",  # {var}
            r"<<[^<>\n]+>>",  # <<var>>
            r"\[\[[^\[\]\n]+\]\]",  # [[var]]
            r"https?://[^\s)\]>\"']+",  # URLs
            r"[\w.+-]+@[\w-]+\.[\w.-]+",  # emails
            r"</?[A-Za-z][\w\-]*(?:\s[^<>\n]*)?/?>",  # XML/HTML tags
            r"\"[^\"\n]{1,200}\"",  # "quoted"
            r"\u201c[^\u201d\n]{1,200}\u201d",  # curly quotes
        ]
    )
)


def _protect(text: str) -> Tuple[str, List[str]]:
    saved: List[str] = []

    def keep(m: "re.Match[str]") -> str:
        g = m.group(0)
        saved.append(g)
        # Bare tags get a different marker: text right after a tag starts a sentence.
        sentence_start = g.startswith("---\n") or (g.startswith("<") and g.endswith(">") and not g.startswith("<<"))
        mark = "\x01" if sentence_start else "\x00"
        return f"{mark}{len(saved) - 1}{mark}"

    text = re.sub(r"^---\n[\s\S]*?\n---(?:\n|$)", keep, text)  # YAML frontmatter
    text = _FENCE.sub(keep, text)
    text = _DATA_TAGS.sub(keep, text)
    text = _PROTECT.sub(keep, text)
    return text, saved


def _restore(text: str, saved: List[str]) -> str:
    # Fenced blocks may themselves contain sentinels only if nested; restore
    # repeatedly until stable.
    for _ in range(3):
        new = re.sub(r"[\x00\x01](\d+)[\x00\x01]", lambda m: saved[int(m.group(1))], text)
        if new == text:
            break
        text = new
    return text


# ---------------------------------------------------------------------------
# Rewrite rules
# ---------------------------------------------------------------------------

@dataclass
class Rule:
    id: str
    level: str  # "safe" or "aggressive"
    description: str
    fn: Callable[[str], Tuple[str, int]]


def _sub(pattern: str, repl, text: str, flags: int = 0) -> Tuple[str, int]:
    return re.subn(pattern, repl, text, flags=flags)


def _cap_after(text: str) -> str:
    """Capitalize a word only where a removal (marked \x02) left it starting a
    sentence, then drop the markers. Identifiers (snake_case, digits) are left alone."""
    text = re.sub(
        r"(^|[.!?][ \t]+|[.!?:][ \t]*\n[ \t]*|\n[ \t]*\n[ \t]*|\x01|\n[ \t]*(?:[-*]|\d+[.)])[ \t]+)\x02[\x02 \t]*([a-z])(?=[a-z']*(?:[\s,.;:!?)]|$))",
        lambda m: m.group(1) + m.group(2).upper(),
        text,
    )
    return text.replace("\x02", "")


def rule_whitespace(text: str) -> Tuple[str, int]:
    n = 0
    text, k = _sub(r"[ \t]+\n", "\n", text)
    n += k
    text, k = _sub(r"\n{3,}", "\n\n", text)
    n += k
    text, k = _sub(r"(?<=\S)[ \t]{2,}(?=\S)", " ", text)
    n += k
    text, k = _sub(r"(?<=\w) +([,.;:!?])(?=\s|$)", r"\1", text)
    n += k
    return text.strip() + ("\n" if text.endswith("\n") else ""), n


_FILLER_SENTENCES = [
    r"thank(?:s| you)(?: (?:so|very) much)?(?: in advance)?(?: for (?:your|the) (?:help|assistance|time))?[.!]*",
    r"i (?:really )?appreciate (?:your|the) (?:help|assistance|time)[.!]*",
    r"i hope (?:this|that) (?:makes sense|is clear|helps)[.!]*",
    r"let me know if you (?:have any questions|need (?:anything|more)[^.!\n]*)[.!]*",
    r"good luck[.!]*",
]

_FILLER_PREFIXES = [
    r"(?:as an ai(?: language model)?|as a large language model),\s*",
    r"it is (?:very |really )?important to (?:note|remember|keep in mind) that\s+",
    r"it should be noted that\s+",
    r"it is (?:very |really |extremely )?(?:important|essential|crucial|critical|vital) (?:that you|for you to|to)\s+",
    r"please note that\s+",
    r"i would (?:like|love) (?:for )?you to\s+",
    r"i want you to\s+",
    r"i need you to\s+",
    r"your (?:task|job|goal|role|mission) is to\s+",
    r"you (?:should|need to|will need to)\s+(?!not\b|never\b|have\b|n't\b)",
    r"(?:be sure|make sure|remember|don't forget|do not forget) to\s+",
    r"(?:keep|bear) in mind that\s+",
    r"(?:please\s+)?kindly\s+",
    r"please\s+(?=[a-z])",
]


def rule_filler(text: str) -> Tuple[str, int]:
    n = 0
    def drop(m: "re.Match[str]") -> str:
        nonlocal n
        # Text right after a colon is content to reproduce ("Sign off with:\nThank you!").
        if m.string[: m.start()].rstrip(" \t\n").endswith(":"):
            return m.group(0)
        n += 1
        return " "

    for pat in _FILLER_SENTENCES:
        text = re.sub(r"(?:(?<=^)|(?<=[.!?\n\x01]))[ \t]*" + pat + r"[ \t]*", drop, text, flags=re.I)
    # "Can you (please) summarize X?" -> "Summarize X."
    text, k = _sub(
        r"(?:(?<=^)|(?<=[.!?\n]\s)|(?<=\n)|(?<=\x01))(?:could|can|would|will) you(?: please)?\s+([a-z][^?\n\x00]*)\?",
        lambda m: "\x02" + m.group(1) + ".",
        text,
        re.I,
    )
    n += k
    for pat in _FILLER_PREFIXES:
        text, k = _sub(r"(?:(?<=^)|(?<=[.!?]\s)|(?<=\n)|(?<=\x01)|(?<=\x02)|(?<=\n[-*] )|(?<=\n\d\. ))" + pat, "\x02", text, re.I)
        n += k
    text = _cap_after(text)
    if n:
        text = re.sub(r"[ \t]{2,}", " ", text)
        text = re.sub(r"[ \t]+\n", "\n", text)
        text = re.sub(r"^\s+(?=\S)", "", text)
    return text, n


_PHRASES: List[Tuple[str, str]] = [
    (r"in order to", "to"),
    (r"so as to", "to"),
    (r"due to the fact that", "because"),
    (r"owing to the fact that", "because"),
    (r"in spite of the fact that", "although"),
    (r"despite the fact that", "although"),
    (r"in the event that", "if"),
    (r"in the case that", "if"),
    (r"at this point in time", "now"),
    (r"at the present time", "now"),
    (r"for the purpose of", "for"),
    (r"with regard to", "about"),
    (r"in regard to", "about"),
    (r"prior to", "before"),
    (r"subsequent to", "after"),
    (r"a large number of", "many"),
    (r"a great deal of", "much"),
    (r"the majority of", "most"),
    (r"a small number of", "a few"),
    (r"each and every", "every"),
    (r"first and foremost", "first"),
    (r"is able to", "can"),
    (r"are able to", "can"),
    (r"has the ability to", "can"),
    (r"have the ability to", "can"),
    (r"make sure that", "ensure"),
    (r"take into account", "consider"),
    (r"take into consideration", "consider"),
    (r"in a timely manner", "promptly"),
    (r"on a daily basis", "daily"),
    (r"on a regular basis", "regularly"),
    (r"until such time as", "until"),
    (r"in the near future", "soon"),
    (r"it is possible that", "possibly"),
    (r"the reason why is that", "because"),
    (r"provide a summary of", "summarize"),
    (r"give a summary of", "summarize"),
    (r"provide an explanation of", "explain"),
    (r"provide a description of", "describe"),
    (r"come to a conclusion", "conclude"),
    (r"in addition to that", "also"),
    (r"in addition,", "also,"),
    (r"as well as", "and"),
    (r"ensure that", "ensure"),
    (r"a variety of", "various"),
    (r"in the form of", "as"),
    (r"on the basis of", "based on"),
    (r"in the absence of", "without"),
    (r"with the exception of", "except"),
    (r"each one of", "each of"),
    (r"any and all", "all"),
    (r"in excess of", "more than"),
]


def rule_phrases(text: str) -> Tuple[str, int]:
    n = 0
    for pat, repl in _PHRASES:

        def keep_case(m: "re.Match[str]", repl: str = repl) -> str:
            s = m.group(0)
            return repl[0].upper() + repl[1:] if s[0].isupper() else repl

        text, k = _sub(r"\b" + pat + r"\b", keep_case, text, re.I)
        n += k
    return text, n


def rule_emphasis(text: str) -> Tuple[str, int]:
    n = 0
    text, k = _sub(r"(?<=[A-Za-z)])!{2,}(?=\s|$)", "!", text)
    n += k
    text, k = _sub(r"(?<=[A-Za-z)])\?{2,}(?=\s|$)", "?", text)
    n += k
    text, k = _sub(r"\b(very|really|extremely|super)( \1\b)+", r"\1", text, re.I)
    n += k
    text, k = _sub(r"\b(IMPORTANT|NOTE|CRITICAL|WARNING):\s*\1:", r"\1:", text)
    n += k
    return text, n


def _norm_sentence(s: str) -> str:
    key = re.sub(r"[^a-z0-9\x00]+", " ", s.lower()).strip()
    return re.sub(r"^(?:(?:important|note|critical|warning|reminder|remember) )+", "", key)


_SENT_SPLIT = re.compile(r"(?<=[.!?])[ \t]+(?=[A-Z\x00\x01\"'(])")


_CODE_LINE = re.compile(
    r"[;{}]\s*$|^\s{4,}\S|\b(?:def|const|let|var|import|return|function|class|if|elif|for|while)\b.*[:({=]|\w\(.*\)\s*$|^\s*[a-z_][\w-]*:\s"
)


def rule_dedupe(text: str) -> Tuple[str, int]:
    """Drop repeated sentences (6+ words) and repeated lines, keeping the first.
    Lines that look like code or key: value data are never touched."""
    seen = set()
    removed = 0
    out_lines = []
    for line in text.split("\n"):
        if _CODE_LINE.search(line):
            out_lines.append(line)
            continue
        parts = _SENT_SPLIT.split(line)
        kept = []
        for p in parts:
            key = _norm_sentence(p)
            if len(key.split()) >= 6:
                if key in seen:
                    removed += 1
                    continue
                seen.add(key)
            kept.append(p)
        new_line = " ".join(kept).rstrip()
        if line.strip() and not new_line.strip():
            continue  # whole line was a duplicate
        out_lines.append(new_line if kept else line)
    return "\n".join(out_lines), removed


_INTENSIFIERS = r"\b(?:really|basically|actually|literally|totally|definitely|certainly|essentially|of course),?\s+"


def rule_intensifiers(text: str) -> Tuple[str, int]:
    text, n = _sub(_INTENSIFIERS, "\x02", text, re.I)
    return _cap_after(text), n


def rule_markdown(text: str) -> Tuple[str, int]:
    n = 0
    text, k = _sub(r"\*\*(?=\S)([^*\n]+?)(?<=\S)\*\*", r"\1", text)
    n += k
    text, k = _sub(r"(?m)^[ \t]*(?:-{3,}|\*{3,}|_{3,}|={3,})[ \t]*\n", "", text)
    n += k
    return text, n


def _json_compact(body: str) -> str:
    """Remove whitespace outside strings; keeps numbers and key order as written."""
    out, in_str, esc = [], False, False
    for ch in body:
        if in_str:
            out.append(ch)
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
            out.append(ch)
        elif ch not in " \t\r\n":
            out.append(ch)
    return "".join(out)


def rule_json_minify(text: str) -> Tuple[str, int]:
    """Minify JSON inside ```json fences (aggressive: changes example layout)."""
    n = 0

    def mini(m: "re.Match[str]") -> str:
        nonlocal n
        body = m.group(2)
        try:
            json.loads(body)
        except Exception:
            return m.group(0)
        small = _json_compact(body)
        if len(small) < len(body.strip()):
            n += 1
            return f"{m.group(1)}{small}\n```"
        return m.group(0)

    text = re.sub(r"(```json[ \t]*\n)([\s\S]*?)\n?```", mini, text)
    return text, n


def rule_generic_role(text: str) -> Tuple[str, int]:
    """Drop role lines that carry no information ('You are an AI assistant.')."""
    text, n = _sub(
        r"(?im)(?:^|(?<=[.!?]\s))you are (?:a |an )?(?:helpful |friendly |smart |useful )*(?:ai |artificial intelligence )?(?:assistant|chatbot|language model)\.[ \t]*",
        "",
        text,
    )
    return text, n


RULES: List[Rule] = [
    Rule("filler", "safe", "Remove politeness, preambles and sign-offs", rule_filler),
    Rule("phrases", "safe", "Replace wordy phrases with short ones", rule_phrases),
    Rule("emphasis", "safe", "Collapse repeated punctuation and doubled words", rule_emphasis),
    Rule("dedupe", "safe", "Remove repeated sentences and lines", rule_dedupe),
    Rule("generic-role", "aggressive", "Drop information-free role lines", rule_generic_role),
    Rule("intensifiers", "aggressive", "Drop empty intensifiers (really, basically...)", rule_intensifiers),
    Rule("markdown", "aggressive", "Drop bold markers and horizontal rules", rule_markdown),
    Rule("whitespace", "safe", "Normalize spaces and blank lines", rule_whitespace),
]

LEVELS = {"safe": {"safe"}, "aggressive": {"safe", "aggressive"}}


@dataclass
class OptimizeResult:
    original: str
    optimized: str
    level: str
    tokens_before: int
    tokens_after: int
    applied: Dict[str, int] = field(default_factory=dict)
    check: Optional[dict] = None

    @property
    def saved(self) -> int:
        return self.tokens_before - self.tokens_after

    @property
    def saved_pct(self) -> float:
        return 100.0 * self.saved / self.tokens_before if self.tokens_before else 0.0

    def to_dict(self) -> dict:
        d = asdict(self)
        d["saved"] = self.saved
        d["saved_pct"] = round(self.saved_pct, 1)
        return d


def optimize(
    text: str,
    level: str = "safe",
    counter: Callable[[str], int] = estimate_tokens,
    skip: Optional[List[str]] = None,
) -> OptimizeResult:
    """Apply deterministic rules. `level` is "safe" or "aggressive"."""
    if level not in LEVELS:
        raise ValueError(f"level must be one of {sorted(LEVELS)}")
    allowed = LEVELS[level]
    skip = set(skip or [])
    work = text.replace("\r\n", "\n")
    applied: Dict[str, int] = {}
    if level == "aggressive" and "json" not in skip:
        work, k = rule_json_minify(work)
        if k:
            applied["json"] = k
    work, saved = _protect(work)
    for rule in RULES:
        if rule.level not in allowed or rule.id in skip:
            continue
        work, k = rule.fn(work)
        if k:
            applied[rule.id] = applied.get(rule.id, 0) + k
    out = _restore(work, saved)
    res = OptimizeResult(text, out, level, counter(text), counter(out), applied)
    res.check = check_preservation(text, out).to_dict()
    return res


# ---------------------------------------------------------------------------
# Preservation check (offline quality guard)
# ---------------------------------------------------------------------------

_MODAL = re.compile(
    r"\b(?:must|never|always|only|do not|don't|dont|not|no|avoid|unless|except|required?|forbidden|cannot|can't|shall|should)\b",
    re.I,
)
_NEG = re.compile(r"\b(?:never|not|no|don't|dont|avoid|cannot|can't|forbidden|without|except|unless)\b", re.I)
_STOP = set(
    "a an the and or of to in on at for with by from as is are be this that it its your you we our "
    "will shall should must can may please if then than so do does "
    "important note make sure order event very really basically actually above below listed provided following any just simply kindly would like want need should could them they their there which what when where who how into also always only".split()
)


def _extract(pattern: str, text: str, flags: int = 0) -> List[str]:
    return [m.group(0) for m in re.finditer(pattern, text, flags)]


def _stem(w: str) -> str:
    for suf, min_len in (("ing", 6), ("ed", 5), ("es", 5), ("s", 4)):
        if len(w) >= min_len and w.endswith(suf) and not w.endswith("ss"):
            return w[: -len(suf)]
    return w


def _content_words(s: str) -> set:
    return {_stem(w) for w in re.findall(r"[a-z0-9]+", s.lower()) if w not in _STOP and len(w) > 2}


def _sentences(text: str) -> List[str]:
    out = []
    for line in text.split("\n"):
        out.extend(p.strip() for p in re.split(r"(?<=[.!?;])\s+", line) if p.strip())
    return out


@dataclass
class CheckResult:
    passed: bool
    missing: Dict[str, List[str]]
    warnings: List[str]

    def to_dict(self) -> dict:
        return asdict(self)


def check_preservation(original: str, optimized: str) -> CheckResult:
    """Hard check: every placeholder, number, URL, email, quoted string, code
    block and tag in the original must still be in the optimized prompt.
    Soft check: every constraint sentence (must/never/only/...) must still have
    a close match, and a negated rule must stay negated. Hard misses fail;
    soft misses are warnings for a human or an A/B test to settle."""
    missing: Dict[str, List[str]] = {}

    def need(kind: str, items: List[str], hay: str, norm: Callable[[str], str] = lambda s: s) -> None:
        h = norm(hay)
        lost = sorted({i for i in items if norm(i) not in h})
        if lost:
            missing[kind] = lost

    ws = lambda s: re.sub(r"\s+", " ", s).strip()
    fences = _extract(r"```[\s\S]*?```|~~~[\s\S]*?~~~", original)
    fence_bodies = []
    for f in fences:
        body = re.sub(r"^(```|~~~)[^\n]*\n?|(```|~~~)$", "", f)
        fence_bodies.append(body)
    opt_fences = " ".join(_extract(r"```[\s\S]*?```|~~~[\s\S]*?~~~", optimized))
    lost_code = []
    for body in fence_bodies:
        if ws(body) in ws(optimized):
            continue
        try:  # JSON blocks may be minified: compare parsed values
            want = json.loads(body)
            found = False
            for ob in re.findall(r"```json[ \t]*\n([\s\S]*?)\n?```", opt_fences):
                try:
                    if json.loads(ob) == want:
                        found = True
                        break
                except Exception:
                    pass
            if found:
                continue
        except Exception:
            pass
        lost_code.append(body.strip()[:80])
    if lost_code:
        missing["code"] = lost_code

    plain = _FENCE.sub(" ", original)
    need("placeholders", _extract(r"\{\{[^{}\n]+\}\}|\$\{[^}\n]+\}|\{[A-Za-z_][\w.\-]*\}|<<[^<>\n]+>>|\[\[[^\[\]\n]+\]\]|%\(\w+\)s", plain), optimized)
    need("urls", _extract(r"https?://[^\s)\]>\"']+", plain), optimized)
    need("emails", _extract(r"[\w.+-]+@[\w-]+\.[\w.-]+", plain), optimized)
    tags = {re.sub(r"[</>\s].*$", "", t[1:].lstrip("/")) for t in _extract(r"</?[A-Za-z][\w\-]*", plain)}
    need("tags", sorted(tags), optimized, lambda s: s)
    need("quoted", _extract(r"\"[^\"\n]{1,200}\"|\u201c[^\u201d\n]{1,200}\u201d|`[^`\n]+`", plain), optimized, ws)
    # Ordinals that only label examples or list items ("Example 3:", "2.") are not content.
    no_ordinals = re.sub(r"(?im)\b(?:example|step|case|sample|rule|item|part|question)\s+\d+\b|^\s*\d+[.)]\s", " ", plain)
    nums = [n for n in _extract(r"(?<![\w.])\d+(?:[.,:]\d+)*%?", no_ordinals)]
    need("numbers", nums, re.sub(r"```json[\s\S]*?```", " ", optimized) + " " + optimized)

    warnings: List[str] = []
    opt_sents = _sentences(_FENCE.sub(" ", optimized))
    opt_words = [(_content_words(s), bool(_NEG.search(s)), s) for s in opt_sents]
    opt_all = _content_words(_FENCE.sub(" ", optimized))
    seen = set()
    for s in _sentences(plain):
        if not _MODAL.search(s):
            continue
        cw = _content_words(s)
        if len(cw) < 2:
            continue
        key = frozenset(cw)
        if key in seen:
            continue
        seen.add(key)
        best, best_neg, best_ow = 0.0, False, set()
        for ow, oneg, _ in opt_words:
            if not ow:
                continue
            recall = len(cw & ow) / len(cw)
            if recall > best:
                best, best_neg, best_ow = recall, oneg, ow
        if best < 0.6:
            gone = sorted(w for w in cw if w not in opt_all)
            hint = f" (words not found anywhere: {', '.join(gone[:6])})" if gone else " (reworded; words still present)"
            warnings.append(f"Constraint may be lost or reworded: {s[:120]!r}{hint}")
        elif _NEG.search(s) and not best_neg:
            warnings.append(f"Negation may be lost: {s[:120]!r}")
    return CheckResult(passed=not missing, missing=missing, warnings=warnings)


# ---------------------------------------------------------------------------
# Analyzer (advanced mode)
# ---------------------------------------------------------------------------

# Prompt-caching facts per provider (from provider docs; check for updates).
CACHE_MIN_TOKENS = {"anthropic": 512, "openai": 1024, "gemini": 1024, "other": 1024}

CACHE_FACTS = {
    "anthropic": "explicit or automatic cache_control; reads 0.1x input (0.05x on Opus 5.5 / Sonnet 5.5), writes 1.25x (5 min) or 2x (1 h); min prefix 512 tokens on current models; order tools -> system -> messages",
    "openai": "automatic on supported models; min prefix 1,024 tokens; cached input up to 90-95% cheaper; static content first",
    "gemini": "implicit caching on 2.5+ models: 75% discount; min 1,024 (Flash) / 2,048 (Pro) tokens; explicit caching also available",
    "other": "most providers cache only an exact shared prefix: put stable text first, changing text last",
}

_DYNAMIC = [
    (r"\b\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?)?", "ISO date/time"),
    (r"\b(?:today is|current date|current time|the date is|now is)\b", "current date wording"),
    (r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.? \d{1,2},? \d{4}\b", "calendar date"),
    (r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", "UUID"),
    (r"\b(?:request|session|trace|user)[ _-]?id\s*[:=]\s*\S+", "request/user id"),
    (r"\{\{\s*[A-Za-z_][\w.]*\s*\}\}|\$\{[^}\n]+\}|\{[A-Za-z_][\w.\-]*\}", "template placeholder (changes per request)"),
]


@dataclass
class Finding:
    id: str
    severity: str  # high / medium / low
    title: str
    detail: str
    est_input_saving: int = 0  # tokens per call
    est_output_saving: int = 0  # tokens per call (rough)
    evidence: List[str] = field(default_factory=list)
    source: str = ""


def _line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def analyze(
    text: str,
    counter: Callable[[str], int] = estimate_tokens,
    provider: str = "other",
    expected_output_tokens: Optional[int] = None,
) -> dict:
    """Return findings that cut tokens or cost, ranked by estimated saving."""
    findings: List[Finding] = []
    total = counter(text)
    lower = text.lower()

    safe = optimize(text, "safe", counter)
    aggr = optimize(text, "aggressive", counter)
    if safe.saved > 0:
        findings.append(Finding(
            "rules-safe", "medium" if safe.saved_pct >= 5 else "low",
            f"Filler and repetition: about {safe.saved} tokens ({safe.saved_pct:.0f}%) can go with safe rewrites",
            "Run `optimize --level safe`. Rules applied: " + ", ".join(f"{k} x{v}" for k, v in safe.applied.items()),
            est_input_saving=safe.saved,
        ))
    if aggr.saved > safe.saved:
        findings.append(Finding(
            "rules-aggressive", "low",
            f"Aggressive rewrites save {aggr.saved - safe.saved} more tokens",
            "Drops intensifiers, bold markers, rules and minifies JSON examples. Check examples still steer format; run the A/B guard.",
            est_input_saving=aggr.saved - safe.saved,
        ))

    # Near-duplicate instructions (not caught by exact dedupe)
    sents = [s for s in _sentences(_FENCE.sub(" ", safe.optimized)) if len(_content_words(s)) >= 4]
    near = []
    for i in range(len(sents)):
        a = _content_words(sents[i])
        for j in range(i + 1, len(sents)):
            b = _content_words(sents[j])
            jac = len(a & b) / len(a | b)
            if 0.6 <= jac < 1.0:
                near.append((sents[i], sents[j]))
    if near:
        cost = sum(counter(b) for _, b in near)
        findings.append(Finding(
            "near-duplicates", "medium",
            f"{len(near)} instruction(s) say nearly the same thing twice",
            "Merge each pair into one sentence. Restated rules cost tokens every call and rarely add compliance.",
            est_input_saving=cost,
            evidence=[f"{a[:70]!r} ~ {b[:70]!r}" for a, b in near[:5]],
        ))

    # Dynamic content early in the prompt breaks prefix caching
    dyn = []
    unfenced = _FENCE.sub(lambda m: " " * len(m.group(0)), text)  # examples in code are static
    for pat, label in _DYNAMIC:
        for m in re.finditer(pat, unfenced, re.I):
            frac = m.start() / max(1, len(text))
            if frac < 0.8:
                dyn.append((label, _line_of(text, m.start()), frac))
    min_cache = CACHE_MIN_TOKENS.get(provider, 1024)
    stable_share = min((frac for _, _, frac in dyn), default=1.0)
    if dyn:
        cacheable_after_fix = total >= min_cache
        findings.append(Finding(
            "cache-breaker", "high" if cacheable_after_fix else "medium",
            "Content that changes per request sits early in the prompt",
            "Prompt caches match an exact prefix, so anything that changes (dates, ids, template variables, user data) ends caching at that point. "
            "Move it to the end, after all stable instructions and examples, so the stable part can be billed at the cache rate on repeat calls. "
            + ("" if cacheable_after_fix else f"At ~{total} tokens this prompt is below the ~{min_cache}-token minimum cache size for this provider, so this matters once the prompt grows or shares a prefix with tools/docs. ")
            + "Provider notes: " + CACHE_FACTS.get(provider, CACHE_FACTS["other"]) + ".",
            est_input_saving=int(total * (1 - stable_share) * 0.9) if cacheable_after_fix else 0,
            evidence=[f"line {ln}: {label} at {frac:.0%} of the prompt" for label, ln, frac in dyn[:6]],
            source="Anthropic, OpenAI and Gemini prompt-caching docs",
        ))
    elif total >= min_cache:
        findings.append(Finding(
            "cache-enable", "high",
            f"Prompt is ~{total} tokens and looks stable: make sure prompt caching is on",
            "Provider notes: " + CACHE_FACTS.get(provider, CACHE_FACTS["other"]) + ". On repeat calls the cached part is billed at a small fraction of input price.",
            est_input_saving=int(total * 0.9),
            source="Provider prompt-caching docs",
        ))

    # Output length control
    shape_words = re.search(
        r"\b(?:words?|sentences?|paragraphs?|bullets?|bullet points|lines?|characters|tokens|concise|brief|short|terse|max(?:imum)?|at most|no more than|limit|json|yaml|csv|format|schema|one word|only the|one of|exactly|only (?:output|return|respond|answer|reply|print)|respond with|reply with)\b",
        lower,
    )
    if not shape_words:
        findings.append(Finding(
            "output-shape", "high",
            "No output length or format is specified",
            "Output tokens usually cost 4-5x input tokens. State the exact shape and length (for example: '3 bullets, max 15 words each' or a JSON schema) and show one short example. "
            "Don't rely on max_tokens to shorten answers: it cuts responses off mid-thought.",
            est_output_saving=int((expected_output_tokens or 400) * 0.4),
            source="Provider price lists (e.g. Claude Opus 5.5: $4 in / $20 out per 1M tokens)",
        ))

    # Verbose visible reasoning
    m = re.search(r"step[- ]by[- ]step|explain your reasoning|show your (?:work|reasoning)|chain[- ]of[- ]thought|think out loud|reason through", lower)
    if m:
        findings.append(Finding(
            "verbose-reasoning", "medium",
            "Prompt asks for visible step-by-step reasoning",
            "If the reasoning isn't needed by the reader, use the model's built-in reasoning/effort setting and ask only for the answer, "
            "or ask for terse drafts ('keep each step to 5 words or fewer', Chain of Draft). Measured: Chain of Draft used as little as 7.6% of "
            "chain-of-thought tokens with matching or better accuracy on its benchmarks. Test on your own cases.",
            est_output_saving=int((expected_output_tokens or 600) * 0.5),
            evidence=[f"line {_line_of(text, m.start())}"],
            source="Chain of Draft, arXiv 2502.18600",
        ))

    # Asks for long output
    vm = re.search(r"\b(?:in (?:great |full )?detail|detailed|comprehensive|thorough(?:ly)?|elaborate|as much detail|exhaustive|explain every)\b", lower)
    if vm:
        findings.append(Finding(
            "verbose-output", "medium",
            f"Prompt asks for long output ('{vm.group(0)}')",
            "Detail costs output tokens on every call. Ask for the detail the reader actually uses, with a length (for example 'one line per change, max 15 words').",
            est_output_saving=int((expected_output_tokens or 400) * 0.4),
            evidence=[f"line {_line_of(text, vm.start())}"],
        ))

    # Question placed before the documents it is about
    qm = re.search(r"\{\{?\s*(?:question|query|task|request)\s*\}?\}|^\s*(?:question|query)\s*:", text, re.I | re.M)
    dm = re.search(r"<(?:documents?|context|data|sources?)\b|\{\{?\s*(?:documents?|context|sources?|data|chunks|passages)\s*\}?\}", text, re.I)
    if qm and dm and qm.start() < dm.start():
        findings.append(Finding(
            "question-first", "medium",
            "The question comes before the documents",
            "Put documents first and the question last: models use the start and end of long inputs best, and the documents then form a shared prefix that can cache.",
            evidence=[f"question at line {_line_of(text, qm.start())}, documents at line {_line_of(text, dm.start())}"],
            source="Lost in the Middle, TACL 2024",
        ))

    # Tool list restated in the prompt
    tools = re.findall(r"(?m)^\s*[-*]?\s*`?[a-z_][a-z0-9_]*\([^)\n]*\)`?\s*:", text)
    if len(tools) >= 2:
        block = "\n".join(l for l in text.splitlines() if re.match(r"\s*[-*]?\s*`?[a-z_][a-z0-9_]*\([^)\n]*\)`?\s*:", l))
        findings.append(Finding(
            "tool-recap", "medium",
            f"{len(tools)} tools are described in the prompt text",
            "If these tools are also sent as tool definitions, delete this list: the definitions already reach the model, so the prose is paid for twice. "
            "If they are not, keep each description to what the name doesn't already say.",
            est_input_saving=counter(block),
        ))

    # JSON with reasoning order
    if re.search(r"\bjson\b", lower) and re.search(r"reason|explanation|rationale|justif", lower):
        rpos = min((p.start() for p in re.finditer(r"\"(?:reason\w*|explanation|rationale|thoughts?)\"", text)), default=-1)
        apos = min((p.start() for p in re.finditer(r"\"(?:answer|label|result|output|decision|verdict|score)\"", text)), default=-1)
        if rpos > apos >= 0:
            findings.append(Finding(
                "json-order", "medium",
                "JSON puts the answer before the reasoning",
                "When a model must write the answer field first, it decides before reasoning. Put the reasoning field first, or drop it and use built-in reasoning. "
                "Measured: strict JSON formats lowered reasoning accuracy in 'Let Me Speak Freely' largely for this reason; for pure classification, JSON helped.",
                source="arXiv 2408.02442",
            ))

    # Few-shot count
    ex = len(re.findall(r"<example\b|^\s*(?:example|input)\s*\d*\s*:|^#+\s*example", text, re.I | re.M))
    if ex > 3:
        per = total // max(1, ex) // 2
        findings.append(Finding(
            "few-shot", "medium",
            f"{ex} examples in the prompt",
            "Two or three varied examples usually steer format as well as many. Keep the most different ones and A/B test the cut.",
            est_input_saving=per * (ex - 3),
        ))

    # Long persona / role boilerplate
    pm = re.search(r"you are (?:a|an) [^.\n]{60,}\.", text, re.I)
    if pm:
        findings.append(Finding(
            "persona", "low",
            "Long role description",
            "One short role line ('You are a tax accountant.') steers as well as a paragraph of adjectives. Keep only details that change answers.",
            est_input_saving=max(0, counter(pm.group(0)) - 8),
            evidence=[pm.group(0)[:100]],
        ))

    # Shouting
    caps = re.findall(r"\b(?:MUST|NEVER|ALWAYS|IMPORTANT|CRITICAL|DO NOT)\b", text)
    if len(caps) >= 4:
        findings.append(Finding(
            "shouting", "low",
            f"{len(caps)} all-caps emphasis words",
            "Recent models follow plain instructions closely; heavy emphasis can make them over-apply a rule. Use calm wording and say why a rule matters. Small token saving, mainly a quality fix.",
            est_input_saving=len(caps),
        ))

    # Big inline documents
    for f in _extract(r"```[\s\S]*?```|<(document|context|data)[^>]*>[\s\S]*?</\1>", text):
        n = counter(f)
        if n > 2000:
            findings.append(Finding(
                "big-context", "medium",
                f"A {n}-token block of reference text is sent on every call",
                "If most calls don't need all of it, retrieve only the relevant part (search, a tool, or a smaller summary). If every call needs it, keep it at the top so it caches.",
                est_input_saving=int(n * 0.6),
            ))
            break

    # Instruction placement in long prompts
    if total > 3000:
        tail = lower[int(len(lower) * 0.85):]
        if not re.search(r"\?|\b(?:answer|respond|return|output|task|question|instructions?)\b", tail):
            findings.append(Finding(
                "placement", "low",
                "Long prompt doesn't restate the task near the end",
                "Models use information at the start and end of long inputs best. Put long documents first and the question or task last.",
                source="Lost in the Middle, TACL 2024",
            ))

    # Routing hint
    simple = re.search(r"\b(classify|categorize|label|extract|tag|detect language|translate|format|convert|rewrite|summarize|yes or no)\b", lower)
    hard = re.search(r"\b(prove|plan|debug|refactor|architect|multi-step|agent|tool|research|analy[sz]e deeply|write code|implement)\b", lower)
    if simple and not hard:
        findings.append(Finding(
            "routing", "medium",
            f"Task looks simple ('{simple.group(0)}'): a smaller, cheaper model may do it as well",
            "Try the smaller model in the same family (or a lower reasoning/effort setting) on your test cases with the A/B guard, and switch only if quality holds. "
            "RouteLLM reported over 2x cost cuts in some settings by routing easy queries to a weaker model.",
            source="RouteLLM, arXiv 2406.18665",
        ))

    order = {"high": 0, "medium": 1, "low": 2}
    findings.sort(key=lambda f: (order[f.severity], -(f.est_input_saving + 3 * f.est_output_saving)))
    return {
        "tokens": total,
        "safe_optimized_tokens": safe.tokens_after,
        "aggressive_optimized_tokens": aggr.tokens_after,
        "findings": [asdict(f) for f in findings],
    }


def render_report(result: dict, calls_per_day: int = 0, price_in: float = 0.0, price_out: float = 0.0) -> str:
    """Markdown report. Prices are per million tokens."""
    lines = ["# Prompt optimization report", ""]
    lines.append(f"- Prompt size: ~{result['tokens']} tokens (estimate unless a tokenizer was used)")
    lines.append(f"- After safe rewrites: ~{result['safe_optimized_tokens']} tokens")
    lines.append(f"- After aggressive rewrites: ~{result['aggressive_optimized_tokens']} tokens")
    tin = sum(f["est_input_saving"] for f in result["findings"] if f["id"] != "rules-aggressive")
    tout = sum(f["est_output_saving"] for f in result["findings"])
    if calls_per_day and (price_in or price_out):
        daily = calls_per_day * (tin * price_in + tout * price_out) / 1e6
        lines.append(f"- Rough upper bound if every finding is applied: ${daily:,.2f}/day, ${daily * 30:,.0f}/month "
                     f"({calls_per_day} calls/day). Savings overlap, so treat this as a ceiling and measure.")
    lines += ["", "## Findings", ""]
    if not result["findings"]:
        lines.append("Nothing obvious to cut. The prompt is already lean.")
    for i, f in enumerate(result["findings"], 1):
        sav = []
        if f["est_input_saving"]:
            sav.append(f"~{f['est_input_saving']} input tokens/call")
        if f["est_output_saving"]:
            sav.append(f"~{f['est_output_saving']} output tokens/call")
        lines.append(f"### {i}. [{f['severity']}] {f['title']}")
        if sav:
            lines.append(f"Estimated saving: {', '.join(sav)}")
        lines.append("")
        lines.append(f["detail"])
        for e in f["evidence"]:
            lines.append(f"- {e}")
        if f["source"]:
            lines.append(f"\nSource: {f['source']}")
        lines.append("")
    lines.append("Every change that rewrites meaning should pass an A/B test on real inputs before it ships.")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Project scan: find the prompts in a codebase and rank them by size
# ---------------------------------------------------------------------------

_SKIP_DIRS = {
    ".git", ".hg", ".svn", "node_modules", ".venv", "venv", "env", ".env", "__pycache__", ".promptslim",
    "dist", "build", "out", ".next", ".nuxt", "target", ".tox", ".mypy_cache", ".pytest_cache", "site-packages",
    "coverage", ".idea", ".gradle", "vendor",
}
# Instruction files that AI tools load into every session.
_ALWAYS_LOADED = {
    "claude.md", "agents.md", "gemini.md", ".cursorrules", ".windsurfrules", "copilot-instructions.md",
    "claude.local.md", "conventions.md",
}
_PROMPT_EXT = {".prompt", ".prompty", ".j2", ".jinja", ".jinja2", ".hbs", ".mustache", ".tmpl", ".txt", ".md", ".yaml", ".yml"}
_PROMPT_DIRS = {"prompts", "prompt", "templates", "instructions", "agents", "system_prompts", "system-prompts", "personas", "rules"}
_PROMPT_NAME = re.compile(r"(?i)(?:prompt|system|instruction|persona|template|preamble|guideline|rules?)")
_PROMPT_WORDS = re.compile(
    r"(?i)\b(?:you are|you will|your (?:task|job|goal|role)|act as|respond|reply|answer|do not|don't|never|always|"
    r"return (?:only|the|a|json)|output|assistant|instructions?|the user|step by step|format)\b"
)
_CODE_EXT = {".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx"}
_KEY_NAMES = re.compile(r"(?i)^(?:system|system_prompt|systemprompt|prompt|prompt_template|instructions?|template|preamble|persona|content|developer)$|prompt|instruction")
_OWN_FILES = {"prompt-optimizer.md", "prompt-optimizer.agent.md"}


def _looks_like_prompt(text: str, named: bool) -> bool:
    words = len(_PROMPT_WORDS.findall(text))
    if named:
        return len(text) >= 40 and (words >= 1 or len(text) >= 200)
    return len(text) >= 200 and words >= 2 and not re.search(r"(?i)^\s*(?:select|insert|update|delete|<!doctype|<html|<div|\{|\[)", text)


def _py_strings(src: str) -> List[Tuple[int, str, str]]:
    """(line, name, text) for string literals in Python source that look like prompts."""
    import ast

    try:
        tree = ast.parse(src)
    except SyntaxError:
        return []

    def text_of(node) -> Optional[str]:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.JoinedStr):  # f-string: keep {placeholders}
            parts = []
            for v in node.values:
                if isinstance(v, ast.Constant):
                    parts.append(str(v.value))
                else:
                    try:
                        parts.append("{" + ast.unparse(v.value) + "}")
                    except Exception:
                        parts.append("{...}")
            return "".join(parts)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            a, b = text_of(node.left), text_of(node.right)
            return a + b if a is not None and b is not None else None
        return None

    found: Dict[int, Tuple[int, str, str]] = {}

    def add(node, name: str) -> None:
        t = text_of(node)
        if t is not None and _looks_like_prompt(t, bool(_KEY_NAMES.search(name or ""))):
            found.setdefault(id(node), (node.lineno, name or "(string)", t))

    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            name = next((t.id if isinstance(t, ast.Name) else getattr(t, "attr", "") for t in targets), "")
            if node.value is not None:
                add(node.value, name)
        elif isinstance(node, ast.keyword) and node.arg:
            add(node.value, node.arg)
        elif isinstance(node, ast.Dict):
            for k, v in zip(node.keys, node.values):
                if isinstance(k, ast.Constant) and isinstance(k.value, str):
                    add(v, k.value)
        elif isinstance(node, ast.Return) and node.value is not None:
            add(node.value, "return")
    for node in ast.walk(tree):  # long unnamed strings (docstrings excluded)
        if isinstance(node, (ast.Constant, ast.JoinedStr)) and id(node) not in found:
            t = text_of(node)
            if t and _looks_like_prompt(t, False):
                found[id(node)] = (getattr(node, "lineno", 0), "(string)", t)
    # Bare string statements (docstrings, attribute docs) are never sent to a model.
    docstrings = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr) and isinstance(n.value, (ast.Constant, ast.JoinedStr))}
    return sorted(v for k, v in found.items() if k not in docstrings)


_JS_STRING = re.compile(r"`(?:\\[\s\S]|\$\{[^}]*\}|[^`\\])*`|\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'")


def _js_strings(src: str) -> List[Tuple[int, str, str]]:
    out = []
    for m in _JS_STRING.finditer(src):
        raw = m.group(0)
        body = raw[1:-1]
        if raw[0] != "`":
            body = body.replace("\\n", "\n").replace('\\"', '"').replace("\\'", "'")
        before = src[max(0, m.start() - 60): m.start()]
        km = re.search(r"([A-Za-z_$][\w$]*)\s*[:=]\s*(?:\(?\s*)?$", before)
        name = km.group(1) if km else ""
        if _looks_like_prompt(body, bool(name and _KEY_NAMES.search(name))):
            out.append((src.count("\n", 0, m.start()) + 1, name or "(string)", body))
    return out


@dataclass
class FoundPrompt:
    path: str
    line: int
    kind: str  # always-loaded / prompt-file / code-string
    name: str
    tokens: int
    safe_saving: int
    aggressive_saving: int
    top_findings: List[str]
    preview: str


def scan_project(root: str, counter: Callable[[str], int] = estimate_tokens, max_files: int = 20000) -> List[FoundPrompt]:
    """Find prompts in a project: instruction files tools load every session,
    prompt/template files, and prompt-like strings in Python/JS/TS code."""
    import os

    results: List[FoundPrompt] = []
    seen_files = 0
    root = os.path.abspath(root)
    skill_parts = {"skills"}

    def record(path: str, line: int, kind: str, name: str, text: str) -> None:
        if not text.strip():
            return
        a = analyze(text, counter)
        skip = {"routing"} | ({"cache-breaker", "cache-enable"} if a["tokens"] < 512 else set())
        if kind == "always-loaded":
            skip |= {"output-shape", "verbose-output"}  # instructions for a tool, not a single answer
        top = [f["id"] for f in a["findings"]
               if f["severity"] in ("high", "medium") and not f["id"].startswith("rules-") and f["id"] not in skip][:3]
        results.append(FoundPrompt(
            os.path.relpath(path, root).replace("\\", "/"), line, kind, name, a["tokens"],
            a["tokens"] - a["safe_optimized_tokens"], a["tokens"] - a["aggressive_optimized_tokens"], top,
            re.sub(r"\s+", " ", text.strip())[:80],
        ))

    for dirpath, dirnames, filenames in os.walk(root):
        parts = set(os.path.relpath(dirpath, root).replace("\\", "/").split("/"))
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS and not d.endswith(".egg-info"))
        if parts & skill_parts:  # installed skills (ours and others) are tool docs, not app prompts
            dirnames[:] = []
            continue
        for fn in sorted(filenames):
            seen_files += 1
            if seen_files > max_files:
                return sorted(results, key=lambda r: -r.tokens)
            path = os.path.join(dirpath, fn)
            low = fn.lower()
            ext = os.path.splitext(low)[1]
            if low in _OWN_FILES:
                continue
            try:
                if os.path.getsize(path) > 1_000_000:
                    continue
                if ext not in _CODE_EXT and ext not in _PROMPT_EXT and low not in _ALWAYS_LOADED:
                    continue
                with open(path, encoding="utf-8") as fh:
                    text = fh.read()
            except (OSError, UnicodeDecodeError):
                continue
            rel_parts = set(p.lower() for p in os.path.relpath(path, root).replace("\\", "/").split("/")[:-1])
            if low in _ALWAYS_LOADED or (low.endswith(".md") and rel_parts & {"agents", "rules"} and rel_parts & {".claude", ".github", ".cursor", ".windsurf"}):
                record(path, 1, "always-loaded", fn, text)
            elif ext in _CODE_EXT:
                for line, name, body in (_py_strings(text) if ext == ".py" else _js_strings(text)):
                    record(path, line, "code-string", name, body)
            elif ext in (".prompt", ".prompty", ".j2", ".jinja", ".jinja2", ".hbs", ".mustache", ".tmpl") or (
                (rel_parts & _PROMPT_DIRS or _PROMPT_NAME.search(fn)) and _looks_like_prompt(text, True)
            ):
                if low in ("readme.md", "changelog.md", "license.md", "contributing.md"):
                    continue
                record(path, 1, "prompt-file", fn, text)
    return sorted(results, key=lambda r: -r.tokens)


def render_scan(found: List[FoundPrompt], top: int = 30) -> str:
    if not found:
        return "No prompts found. Point the scan at the folder that holds your prompts or the code that calls the model.\n"
    lines = [f"Found {len(found)} prompt(s), ~{sum(f.tokens for f in found)} tokens in total (estimate). Largest first:", "",
             "| # | Where | Kind | Tokens | Safe cut | Main levers |", "|---|---|---|---|---|---|"]
    for i, f in enumerate(found[:top], 1):
        where = f"{f.path}:{f.line}" + (f" ({f.name})" if f.name and f.kind == "code-string" else "")
        lines.append(f"| {i} | {where} | {f.kind} | {f.tokens} | -{f.safe_saving} | {', '.join(f.top_findings) or '-'} |")
    if len(found) > top:
        lines.append(f"\n...and {len(found) - top} more (use --json for all).")
    lines.append("\n'always-loaded' files are added to every session of the tool that reads them, so each token there costs on every chat.")
    return "\n".join(lines) + "\n"


def unified_diff(a: str, b: str) -> str:
    return "".join(difflib.unified_diff(a.splitlines(True), b.splitlines(True), "original", "optimized"))


# ---------------------------------------------------------------------------
# Standalone CLI (offline commands only)
# ---------------------------------------------------------------------------

def _read(path: str) -> str:
    if path == "-":
        return sys.stdin.read()
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(prog="promptslim", description="Offline prompt optimizer (no model needed).")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("count", help="estimate tokens")
    c.add_argument("file")
    o = sub.add_parser("optimize", help="deterministic rewrite + preservation check")
    o.add_argument("file")
    o.add_argument("--level", choices=sorted(LEVELS), default="safe")
    o.add_argument("--out")
    o.add_argument("--diff", action="store_true")
    o.add_argument("--json", action="store_true")
    k = sub.add_parser("check", help="preservation check between two prompts")
    k.add_argument("original")
    k.add_argument("optimized")
    sc = sub.add_parser("scan", help="find the prompts in a project and rank them by size")
    sc.add_argument("folder", nargs="?", default=".")
    sc.add_argument("--json", action="store_true")
    sc.add_argument("--top", type=int, default=30)
    a = sub.add_parser("analyze", help="find token waste and cost levers")
    a.add_argument("file")
    a.add_argument("--provider", default="other", choices=sorted(CACHE_FACTS))
    a.add_argument("--report")
    a.add_argument("--calls-per-day", type=int, default=0)
    a.add_argument("--price-in", type=float, default=0.0, help="$ per 1M input tokens")
    a.add_argument("--price-out", type=float, default=0.0, help="$ per 1M output tokens")
    a.add_argument("--json", action="store_true")
    args = p.parse_args(argv)

    if args.cmd == "count":
        print(estimate_tokens(_read(args.file)))
        return 0
    if args.cmd == "optimize":
        res = optimize(_read(args.file), args.level)
        if args.out:
            with open(args.out, "w", encoding="utf-8") as fh:
                fh.write(res.optimized)
        if args.json:
            print(json.dumps(res.to_dict(), indent=2, ensure_ascii=False))
            return 0 if res.check["passed"] else 2
        if not args.out:
            print(res.optimized)
            print("-" * 40, file=sys.stderr)
        if args.diff:
            print(unified_diff(res.original, res.optimized), file=sys.stderr)
        print(f"tokens (est.): {res.tokens_before} -> {res.tokens_after} (-{res.saved}, {res.saved_pct:.1f}%)", file=sys.stderr)
        print(f"rules: {res.applied}", file=sys.stderr)
        chk = res.check
        print(f"preservation check: {'PASS' if chk['passed'] else 'FAIL'}", file=sys.stderr)
        for kind, items in chk["missing"].items():
            print(f"  missing {kind}: {items}", file=sys.stderr)
        for w in chk["warnings"]:
            print(f"  warning: {w}", file=sys.stderr)
        return 0 if chk["passed"] else 2
    if args.cmd == "check":
        r = check_preservation(_read(args.original), _read(args.optimized))
        print(json.dumps(r.to_dict(), indent=2, ensure_ascii=False))
        return 0 if r.passed else 2
    if args.cmd == "scan":
        found = scan_project(args.folder)
        if args.json:
            print(json.dumps([asdict(f) for f in found], indent=2, ensure_ascii=False))
        else:
            print(render_scan(found, args.top))
        return 0
    if args.cmd == "analyze":
        r = analyze(_read(args.file), provider=args.provider)
        if args.json:
            print(json.dumps(r, indent=2, ensure_ascii=False))
            return 0
        rep = render_report(r, args.calls_per_day, args.price_in, args.price_out)
        if args.report:
            with open(args.report, "w", encoding="utf-8") as fh:
                fh.write(rep)
            print(f"report written to {args.report}")
        else:
            print(rep)
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
