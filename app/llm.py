"""Pluggable AI text providers: Gemini (default), any OpenAI-compatible API, Anthropic, and a mock for tests.

All calls go through `LLM.complete(system, prompt, json_mode, max_tokens)` and return text + token counts.
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

# USD per 1M tokens (input, output). Used for the cost estimate shown to the admin.
PRICES = {
    "gemini-flash-lite-latest": (0.25, 1.50),   # alias; real model read from the answer's modelVersion
    "gemini-3.1-flash-lite": (0.25, 1.50),
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-flash-latest": (0.75, 3.75),
    "gemini-3-flash-preview": (0.50, 3.00),
    "gemini-2.5-flash-lite": (0.10, 0.40),
    "gemini-2.5-flash": (0.30, 2.50),
    "gpt-4.1-nano": (0.10, 0.40),
    "gpt-4.1-mini": (0.40, 1.60),
    "gpt-4o-mini": (0.15, 0.60),
    "deepseek-chat": (0.27, 1.10),
}
DEFAULT_MODEL = {"gemini": "gemini-flash-lite-latest", "openai": "gpt-4.1-nano", "anthropic": "claude-haiku-5-5",
                 "mock": "mock"}


class LLMError(Exception):
    pass


@dataclass
class Result:
    text: str
    tokens_in: int
    tokens_out: int
    model: str

    @property
    def cost(self) -> float:
        pin, pout = _price(self.model)
        return (self.tokens_in * pin + self.tokens_out * pout) / 1e6


def _price(model: str) -> tuple[float, float]:
    """Price per million tokens; versioned names like gemini-3.1-flash-lite-001 match their base name."""
    if model in PRICES:
        return PRICES[model]
    for name in sorted(PRICES, key=len, reverse=True):
        if model.startswith(name):
            return PRICES[name]
    return (0.0, 0.0)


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


class Gemini(LLM):
    """Google Gemini. Google retires old model names (gemini-2.5-flash-lite answers 404 for new accounts),
    so the default is the "latest" alias, and a 404 falls back to the next name in FALLBACK."""
    name = "gemini"
    FALLBACK = ["gemini-flash-lite-latest", "gemini-3.1-flash-lite", "gemini-flash-latest"]

    def __init__(self, model: str, key: str, timeout: float = 120):
        super().__init__(model)
        self.key, self.timeout = key, timeout

    def _body(self, model, system, prompt, json_mode, max_tokens, temperature):
        cfg = {"maxOutputTokens": max_tokens}
        if json_mode:
            cfg["responseMimeType"] = "application/json"
        if model.startswith("gemini-2"):
            cfg["temperature"] = temperature
            cfg["thinkingConfig"] = {"thinkingBudget": 0}  # summaries don't need thinking tokens; keeps cost low
        else:
            cfg["thinkingConfig"] = {"thinkingLevel": "minimal"}  # Gemini 3 and the -latest aliases
        return {"systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": prompt}]}], "generationConfig": cfg}

    def complete(self, system, prompt, json_mode=False, max_tokens=4096, temperature=0.3) -> Result:
        tried = []
        for model in [self.model] + [m for m in self.FALLBACK if m != self.model]:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            try:
                r = _post(url, self._body(model, system, prompt, json_mode, max_tokens, temperature),
                          {"x-goog-api-key": self.key}, self.timeout)
            except LLMError as e:
                if " 404:" in str(e) or (" 400:" in str(e) and "thinking" in str(e).lower()):
                    tried.append(model)
                    continue  # retired name, or a setting that model doesn't take: try the next model
                raise
            if model != self.model:
                self.model = model  # remember the one that works
            break
        else:
            raise LLMError(f"None of these Gemini models answered: {', '.join(tried)}. Set RSUM_LLM_MODEL to a "
                           "model your account can use (see ai.google.dev/gemini-api/docs/models).")
        try:
            cand = r["candidates"][0]
            text = "".join(p.get("text", "") for p in cand["content"]["parts"] if not p.get("thought"))
        except (KeyError, IndexError) as e:
            reason = (r.get("promptFeedback") or {}).get("blockReason") or \
                ((r.get("candidates") or [{}])[0].get("finishReason"))
            if reason in ("SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "OTHER"):
                raise LLMError("The AI refused to summarize this file's content.") from e
            raise LLMError(f"Empty answer from Gemini: {str(r)[:300]}") from e
        u = r.get("usageMetadata", {})
        out = u.get("candidatesTokenCount", 0) + u.get("thoughtsTokenCount", 0)  # thinking is billed as output
        return Result(text, u.get("promptTokenCount", 0), out, r.get("modelVersion") or model)


class OpenAICompat(LLM):
    """OpenAI, DeepSeek, Groq, OpenRouter, Together, a local Ollama... anything with /chat/completions."""
    name = "openai"

    def __init__(self, model: str, key: str, base_url: str, timeout: float = 120):
        super().__init__(model)
        self.key, self.base, self.timeout = key, base_url.rstrip("/"), timeout

    def complete(self, system, prompt, json_mode=False, max_tokens=4096, temperature=0.3) -> Result:
        body = {"model": self.model, "temperature": temperature,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]}
        body["max_completion_tokens" if "api.openai.com" in self.base else "max_tokens"] = max_tokens
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        r = _post(f"{self.base}/chat/completions", body, {"Authorization": f"Bearer {self.key}"}, self.timeout)
        try:
            text = r["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError) as e:
            raise LLMError(f"Empty answer: {str(r)[:300]}") from e
        u = r.get("usage", {})
        return Result(text, u.get("prompt_tokens", 0), u.get("completion_tokens", 0), self.model)


class Anthropic(LLM):
    name = "anthropic"

    def __init__(self, model: str, key: str, timeout: float = 120):
        super().__init__(model)
        self.key, self.timeout = key, timeout

    def complete(self, system, prompt, json_mode=False, max_tokens=4096, temperature=0.3) -> Result:
        if json_mode:
            prompt += "\n\nReply with the JSON only."
        body = {"model": self.model, "max_tokens": max_tokens, "temperature": temperature, "system": system,
                "messages": [{"role": "user", "content": prompt}]}
        r = _post("https://api.anthropic.com/v1/messages", body,
                  {"x-api-key": self.key, "anthropic-version": "2023-06-01"}, self.timeout)
        text = "".join(b.get("text", "") for b in r.get("content", []) if b.get("type") == "text")
        u = r.get("usage", {})
        return Result(text, u.get("input_tokens", 0), u.get("output_tokens", 0), self.model)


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
        urdu = "Urdu" in system and "Roman Urdu" not in system
        say = (lambda s: "خلاصہ: " + s) if urdu else (lambda s: s)
        fmt = re.search(r"FORMAT: (\w+)", system)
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
        provider = "gemini" if s.gemini_key else "openai" if s.openai_key else "anthropic" if s.anthropic_key else "none"
    model = (s.llm_model_pro if pro and s.llm_model_pro else s.llm_model) or DEFAULT_MODEL.get(provider, "")
    if provider == "gemini":
        return Gemini(model, s.gemini_key, s.llm_timeout)
    if provider == "openai":
        return OpenAICompat(model, s.openai_key, s.openai_base_url, s.llm_timeout)
    if provider == "anthropic":
        return Anthropic(model, s.anthropic_key, s.llm_timeout)
    if provider == "mock":
        return Mock()
    raise LLMError("No AI provider is set up. Add GEMINI_API_KEY (or another key) to the server settings.")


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
