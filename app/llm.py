"""AI text: DeepSeek only (plus a mock for tests and demos).

All calls go through `LLM.complete(system, prompt, json_mode, max_tokens)` and return text + token counts.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

# DeepSeek prices in USD per 1M tokens: (input cache hit, input cache miss, output), off-peak.
# Weekday peak hours (01:00-04:00 and 06:00-10:00 UTC) cost double. Source: api-docs.deepseek.com, Dec 2026.
PRICES = {
    "deepseek-flash": (0.003, 0.15, 0.60),
    "deepseek-v4-pro": (0.022, 0.66, 1.98),
}
PEAK_HOURS_UTC = set(range(1, 4)) | set(range(6, 10))
DEFAULT_MODEL = "deepseek-flash"


def is_peak(t: float | None = None) -> bool:
    tm = time.gmtime(t if t is not None else time.time())
    return tm.tm_wday < 5 and tm.tm_hour in PEAK_HOURS_UTC


class LLMError(Exception):
    pass


@dataclass
class Result:
    text: str
    tokens_in: int
    tokens_out: int
    model: str
    cached_in: int = 0                      # input tokens DeepSeek served from its cache (90%+ cheaper)
    peak: bool = field(default_factory=lambda: is_peak())

    @property
    def cost(self) -> float:
        hit, miss, out = _price(self.model)
        cached = min(self.cached_in, self.tokens_in)
        c = (cached * hit + (self.tokens_in - cached) * miss + self.tokens_out * out) / 1e6
        return c * 2 if self.peak else c


def _price(model: str) -> tuple[float, float, float]:
    if model in PRICES:
        return PRICES[model]
    for name in sorted(PRICES, key=len, reverse=True):
        if model.startswith(name):
            return PRICES[name]
    return (0.0, 0.0, 0.0)


def estimate_tokens(text: str) -> int:
    # Rough: ~4 characters per token for English, ~2.5 for Urdu script.
    arabic = len(re.findall(r"[\u0600-\u06ff]", text))
    return int((len(text) - arabic) / 4 + arabic / 2.5) + 1


def _post(url: str, body: dict, headers: dict, timeout: float, tries: int = 4) -> dict:
    data = json.dumps(body).encode()
    delay = 2.0
    for attempt in range(tries):
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", **headers})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            detail = e.read()[:500].decode(errors="replace")
            if e.code in (429, 500, 502, 503, 504) and attempt < tries - 1:
                time.sleep(delay)
                delay *= 2
                continue
            raise LLMError(f"AI provider error {e.code}: {detail}") from e
        except (urllib.error.URLError, TimeoutError) as e:
            if attempt < tries - 1:
                time.sleep(delay)
                delay *= 2
                continue
            raise LLMError(f"Couldn't reach the AI provider: {e}") from e
    raise LLMError("AI provider unavailable")


class LLM:
    name = "base"

    def __init__(self, model: str):
        self.model = model

    def complete(self, system: str, prompt: str, json_mode: bool = False, max_tokens: int = 4096,
                 temperature: float = 0.3) -> Result:
        raise NotImplementedError


class DeepSeek(LLM):
    """DeepSeek's OpenAI-format chat API. Thinking is off: notes need clear writing, not long reasoning, and
    thinking tokens are billed as output. Turn it on with RSUM_DEEPSEEK_THINKING=on (costs more, slower)."""
    name = "deepseek"

    def __init__(self, model: str, key: str, base_url: str = "https://api.deepseek.com", timeout: float = 120,
                 thinking: bool | None = None):
        super().__init__(model or DEFAULT_MODEL)
        if not key:
            raise LLMError("DEEPSEEK_API_KEY is not set on the server")
        self.key, self.base, self.timeout = key, base_url.rstrip("/"), timeout
        if thinking is None:
            thinking = os.environ.get("RSUM_DEEPSEEK_THINKING", "off").strip().lower() in ("on", "1", "true")
        self.thinking = thinking

    def complete(self, system, prompt, json_mode=False, max_tokens=4096, temperature=0.3) -> Result:
        if json_mode and "json" not in (system + prompt).lower():
            prompt += "\n\nReply with a JSON object only."   # DeepSeek's JSON mode needs the word "json" in the prompt
        body = {"model": self.model, "max_tokens": max_tokens + (8000 if self.thinking else 0),
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                "thinking": {"type": "enabled" if self.thinking else "disabled"}}
        if not self.thinking:
            body["temperature"] = temperature
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        try:
            r = _post(f"{self.base}/chat/completions", body, {"Authorization": f"Bearer {self.key}"}, self.timeout)
        except LLMError as e:
            msg = str(e)
            if " 401:" in msg:
                raise LLMError("DeepSeek refused the key (401). Check DEEPSEEK_API_KEY in .env.") from None
            if " 402:" in msg:
                raise LLMError("The DeepSeek account has no balance left (402). Top it up at platform.deepseek.com.") from None
            if (" 400:" in msg or " 404:" in msg) and "model" in msg.lower():
                raise LLMError(f"DeepSeek doesn't know the model '{self.model}'. Set RSUM_LLM_MODEL to deepseek-flash.") from None
            raise
        try:
            choice = r["choices"][0]
            text = choice["message"].get("content") or ""
        except (KeyError, IndexError) as e:
            raise LLMError(f"Empty answer from DeepSeek: {str(r)[:300]}") from e
        if choice.get("finish_reason") == "content_filter" and not text.strip():
            raise LLMError("The AI refused to summarize this file's content.")
        u = r.get("usage", {})
        return Result(text, u.get("prompt_tokens", 0), u.get("completion_tokens", 0), r.get("model") or self.model,
                      cached_in=u.get("prompt_cache_hit_tokens", 0))


class Mock(LLM):
    """Deterministic, offline. Builds plausible output from the input so the whole app can be tested."""
    name = "mock"

    def __init__(self, model: str = "mock"):
        super().__init__(model)
        self.calls: list[dict] = []

    @staticmethod
    def _sentences(prompt: str) -> list[tuple[str, str]]:
        body = prompt.split("<source>", 1)[-1].split("</source>", 1)[0]
        out = []
        for line in body.splitlines():
            m = re.match(r"\s*\[([^\]]+)\]\s*(.+)", line)
            if m:
                out.append((m.group(1), m.group(2).strip()))
        return out or [("1", body.strip()[:200] or "empty")]

    def complete(self, system, prompt, json_mode=False, max_tokens=4096, temperature=0.3) -> Result:
        self.calls.append({"system": system, "prompt": prompt, "json": json_mode})
        sents = self._sentences(prompt)
        # language and format are written after the source (so the start of the request can be cached)
        meta = (prompt.rsplit("</source>", 1)[1] if "</source>" in prompt else "") + "\n" + system
        urdu = "Urdu" in meta and "Roman Urdu" not in meta
        say = (lambda s: "خلاصہ: " + s) if urdu else (lambda s: s)
        fmt = re.search(r"FORMAT: (\w+)", meta)
        fmt = fmt.group(1) if fmt else "chat"
        if json_mode:
            if fmt == "chapters":
                data = {"chapters": [{"ref": r, "title": f"Part {i + 1}", "summary": say(s[:80])}
                                     for i, (r, s) in enumerate(sents[:6])]}
            elif fmt == "quiz":
                data = {"questions": [{"q": say(f"Which is true about: {s[:40]}?"), "options": [s[:30], "A", "B", "C"],
                                       "answer": 0, "explain": say(s[:60]), "ref": r} for r, s in sents[:5]]}
            elif fmt == "mindmap":
                data = {"root": "Topic", "children": [{"label": s[:30], "children": []} for _, s in sents[:4]]}
            elif fmt == "extract":
                data = {"items": [{"text": s[:120], "ref": r} for r, s in sents[:5]]}
            else:  # flashcards, qa
                data = {"items": [{"q": say(f"What does the source say at {r}?"), "a": say(s[:120]), "ref": r}
                                  for r, s in sents[:8]]}
            text = json.dumps(data, ensure_ascii=False)
        elif fmt == "chat":
            q = prompt.rsplit("QUESTION:", 1)[-1].strip()[:60]
            r, s = sents[0]
            text = say(f"About '{q}': {s[:160]} [{r}]")
        else:
            lines = [f"# {'نوٹس' if urdu else 'Notes'}"] if fmt in ("notes", "merge") else []
            for r, s in sents[:10]:
                lines.append(f"- {say(s[:150])} [{r}]")
            text = "\n".join(lines)
        tin = estimate_tokens(system + prompt)
        return Result(text, tin, estimate_tokens(text), self.model)


def make_llm(s, pro: bool = False) -> LLM:
    provider = s.llm_provider
    if provider == "auto":
        provider = "deepseek" if s.deepseek_key else "none"
    if provider == "mock":
        return Mock()
    if provider != "deepseek":
        raise LLMError("No AI is set up. Add DEEPSEEK_API_KEY to the server's .env file.")
    model = (s.llm_model_pro if pro and s.llm_model_pro else s.llm_model) or DEFAULT_MODEL
    return DeepSeek(model, s.deepseek_key, s.deepseek_base_url, s.llm_timeout)


def parse_json(text: str):
    """Lenient JSON reader: strips code fences and finds the outermost object or list."""
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        pass
    for open_, close in (("{", "}"), ("[", "]")):
        i, j = t.find(open_), t.rfind(close)
        if i != -1 and j > i:
            try:
                return json.loads(t[i:j + 1])
            except json.JSONDecodeError:
                continue
    raise LLMError("The AI answer wasn't valid JSON")
