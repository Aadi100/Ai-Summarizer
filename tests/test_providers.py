import json

from app import llm as L
from app.summarize import Summarizer


def test_gemini_request_shape(monkeypatch):
    seen = {}

    def fake_post(url, body, headers, timeout, tries=4):
        seen.update(url=url, body=body, headers=headers)
        return {"candidates": [{"content": {"parts": [{"text": "{\"items\": []}"}]}}],
                "usageMetadata": {"promptTokenCount": 1000, "candidatesTokenCount": 200}}
    monkeypatch.setattr(L, "_post", fake_post)
    r = L.Gemini("gemini-2.5-flash-lite", "KEY").complete("sys", "hi", json_mode=True, max_tokens=50)
    assert seen["url"].endswith("/models/gemini-2.5-flash-lite:generateContent")
    assert seen["headers"] == {"x-goog-api-key": "KEY"} and "KEY" not in seen["url"]
    assert seen["body"]["generationConfig"]["responseMimeType"] == "application/json"
    assert seen["body"]["generationConfig"]["thinkingConfig"] == {"thinkingBudget": 0}
    assert r.tokens_in == 1000 and abs(r.cost - (1000 * 0.10 + 200 * 0.40) / 1e6) < 1e-12


def test_openai_compatible_request_shape(monkeypatch):
    seen = {}

    def fake_post(url, body, headers, timeout, tries=4):
        seen.update(url=url, body=body, headers=headers)
        return {"choices": [{"message": {"content": "ok"}}], "usage": {"prompt_tokens": 5, "completion_tokens": 1}}
    monkeypatch.setattr(L, "_post", fake_post)
    L.OpenAICompat("deepseek-chat", "K", "https://api.deepseek.com/v1").complete("s", "p", json_mode=True)
    assert seen["url"] == "https://api.deepseek.com/v1/chat/completions"
    assert seen["body"]["max_tokens"] and seen["body"]["response_format"] == {"type": "json_object"}
    L.OpenAICompat("gpt-4.1-nano", "K", "https://api.openai.com/v1").complete("s", "p")
    assert "max_completion_tokens" in seen["body"]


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
    p.write_text("# c\nRSUM_TEST_X=hello   # a note\nRSUM_TEST_Y=\nGEMINI_API_KEY_TEST='q # kept'\n")
    monkeypatch.delenv("RSUM_TEST_X", raising=False)
    monkeypatch.setenv("RSUM_ENV_FILE", str(p))
    load_dotenv()
    import os
    assert os.environ["RSUM_TEST_X"] == "hello" and "RSUM_TEST_Y" not in os.environ
    assert os.environ["GEMINI_API_KEY_TEST"] == "q # kept"
    monkeypatch.delenv("RSUM_TEST_X")
    monkeypatch.delenv("GEMINI_API_KEY_TEST")
