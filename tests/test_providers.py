import json

from app import llm as L
from app.summarize import Summarizer


def test_deepseek_request_shape_and_cost(monkeypatch):
    seen = {}

    def fake_post(url, body, headers, timeout, tries=4):
        seen.update(url=url, body=body, headers=headers)
        return {"model": "deepseek-flash", "choices": [{"message": {"content": "{\"items\": []}"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1000, "completion_tokens": 200, "prompt_cache_hit_tokens": 400}}
    monkeypatch.setattr(L, "_post", fake_post)
    monkeypatch.setattr(L, "is_peak", lambda t=None: False)
    r = L.DeepSeek("", "KEY", thinking=False).complete("sys", "hi", json_mode=True, max_tokens=50)
    assert seen["url"] == "https://api.deepseek.com/chat/completions"
    assert seen["headers"] == {"Authorization": "Bearer KEY"}
    b = seen["body"]
    assert b["model"] == "deepseek-flash" and b["max_tokens"] == 50 and b["thinking"] == {"type": "disabled"}
    assert b["response_format"] == {"type": "json_object"} and "json" in b["messages"][1]["content"].lower()
    assert r.tokens_in == 1000 and r.cached_in == 400
    assert abs(r.cost - (400 * 0.003 + 600 * 0.15 + 200 * 0.60) / 1e6) < 1e-12
    peak = L.Result("x", 1000, 200, "deepseek-flash", 400, peak=True)
    assert abs(peak.cost - 2 * r.cost) < 1e-12


def test_deepseek_errors_are_plain(monkeypatch):
    import pytest

    def fake_post(url, body, headers, timeout, tries=4):
        raise L.LLMError("AI provider error 402: Insufficient Balance")
    monkeypatch.setattr(L, "_post", fake_post)
    with pytest.raises(L.LLMError, match="no balance"):
        L.DeepSeek("deepseek-flash", "K", thinking=False).complete("s", "p")
    with pytest.raises(L.LLMError, match="DEEPSEEK_API_KEY"):
        L.DeepSeek("deepseek-flash", "")


def test_only_deepseek_is_offered(settings, monkeypatch):
    import pytest
    monkeypatch.setattr(settings, "llm_provider", "auto")
    monkeypatch.setattr(settings, "deepseek_key", "")
    with pytest.raises(L.LLMError, match="DEEPSEEK_API_KEY"):
        L.make_llm(settings)
    monkeypatch.setattr(settings, "deepseek_key", "K")
    assert isinstance(L.make_llm(settings), L.DeepSeek)
    monkeypatch.setattr(settings, "llm_provider", "gemini")
    with pytest.raises(L.LLMError):
        L.make_llm(settings)
    assert not hasattr(L, "Gemini") and not hasattr(L, "OpenAICompat") and not hasattr(L, "Anthropic")


def test_bad_json_is_retried_once():
    class Flaky(L.Mock):
        n = 0

        def complete(self, system, prompt, json_mode=False, max_tokens=4096, temperature=0.3):
            self.n += 1
            if self.n == 1:
                return L.Result("Sorry, here you go: {broken", 10, 5, "mock")
            return super().complete(system, prompt, json_mode, max_tokens, temperature)
    segs = [{"start": 0.0, "end": 5.0, "text": "Cells are small."}]
    r = Summarizer(Flaky()).run("flashcards", "en", segs, duration=5)
    assert r["data"]["items"] and r["tokens_in"] > 10


def test_chat_uses_search_for_long_files():
    segs = [{"start": i * 30.0, "end": i * 30 + 30.0, "text": ("filler words " * 60) + f"block {i}"} for i in range(400)]
    segs[250]["text"] += " The exam date is the fifth of March."
    llm = L.Mock()
    r = Summarizer(llm).chat("When is the exam date?", "en", segs, [])
    assert r["mode"] == "search" and "fifth of March" in llm.calls[-1]["prompt"]


def test_dotenv(tmp_path, monkeypatch):
    from app.config import load_dotenv
    p = tmp_path / ".env"
    p.write_text("# c\nRSUM_TEST_X=hello   # a note\nRSUM_TEST_Y=\nDEEPSEEK_API_KEY_TEST='q # kept'\n")
    monkeypatch.delenv("RSUM_TEST_X", raising=False)
    monkeypatch.setenv("RSUM_ENV_FILE", str(p))
    load_dotenv()
    import os
    assert os.environ["RSUM_TEST_X"] == "hello" and "RSUM_TEST_Y" not in os.environ
    assert os.environ["DEEPSEEK_API_KEY_TEST"] == "q # kept"
    monkeypatch.delenv("RSUM_TEST_X")
    monkeypatch.delenv("DEEPSEEK_API_KEY_TEST")
