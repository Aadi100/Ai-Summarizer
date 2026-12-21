import hashlib
import hmac
import io
import json
import time

import pytest

from app import export as ex
from app import ingest
from app.accounts import Accounts, AuthError, LimitError
from app.llm import Mock, parse_json
from app.summarize import BM25, Summarizer, clean_structured, chunk_lines, ref_of, ref_seconds, source_lines


def test_accounts_tokens_and_keys(tmp_path):
    a = Accounts(str(tmp_path / "a.db"), "s3cret", {"boss@x.com"})
    u = a.signup("User@X.com", "password1", "Ali")
    assert u["email"] == "user@x.com" and u["effective_plan"] == "free"
    with pytest.raises(AuthError):
        a.signup("user@x.com", "password1")
    with pytest.raises(AuthError):
        a.login("user@x.com", "wrong-pass")
    t = a.make_token(u["id"])
    assert a.read_token(t)["id"] == u["id"]
    with pytest.raises(AuthError):
        a.read_token(t[:-2] + "xx")
    # another tool with the same secret and accounts file accepts the token (shared login)
    assert Accounts(str(tmp_path / "a.db"), "s3cret").read_token(t)["id"] == u["id"]
    a.change_password(u["id"], "password1", "password2")
    with pytest.raises(AuthError):
        a.read_token(t)  # old sessions end after a password change
    k = a.create_key(u["id"], "test")
    assert a.user_for_key(k)["id"] == u["id"]
    a.revoke_key(u["id"], a.list_keys(u["id"])[0]["id"])
    with pytest.raises(AuthError):
        a.user_for_key(k)


def test_usage_limits(tmp_path):
    a = Accounts(str(tmp_path / "a.db"), "s")
    u = a.signup("a@b.co", "password1")
    a.check(u, "summarizer", "ai_actions", 40)
    a.charge(u["id"], "summarizer", "ai_actions", 40)
    with pytest.raises(LimitError):
        a.check(u, "summarizer", "ai_actions", 1)
    a.check(u, "slides", "ai_actions", 1)  # each tool meters on its own
    a.set_plan(u["id"], "pro", time.time() + 100, "test")
    a.check(a.user(u["id"]), "summarizer", "ai_actions", 1)
    a.set_plan(u["id"], "pro", time.time() - 1, "test")
    assert a.user(u["id"])["effective_plan"] == "free"  # expired


def _paddle_sig(body: bytes, secret: str, ts=None):
    ts = ts or int(time.time())
    h = hmac.new(secret.encode(), f"{ts}:".encode() + body, hashlib.sha256).hexdigest()
    return f"ts={ts};h1={h}"


def test_paddle_webhook(tmp_path):
    a = Accounts(str(tmp_path / "a.db"), "s")
    u = a.signup("buyer@x.com", "password1")
    ev = {"event_id": "evt_1", "event_type": "subscription.activated",
          "data": {"id": "sub_1", "status": "active", "custom_data": {"user_id": u["id"]},
                   "items": [{"price": {"id": "pri_pro"}}],
                   "current_billing_period": {"ends_at": "2099-01-01T00:00:00Z"}}}
    raw = json.dumps(ev).encode()
    assert a.verify_paddle(raw, _paddle_sig(raw, "whsec"), "whsec")
    assert not a.verify_paddle(raw, _paddle_sig(raw, "other"), "whsec")
    assert not a.verify_paddle(raw, _paddle_sig(raw, "whsec", ts=int(time.time()) - 3600), "whsec")
    assert a.paddle_event(ev, {"pri_pro": "pro"}) == "grant:pro"
    assert a.user(u["id"])["effective_plan"] == "pro"
    assert a.paddle_event(ev, {"pri_pro": "pro"}) == "duplicate"
    cancel = {"event_id": "evt_2", "event_type": "subscription.canceled", "data": {"custom_data": {"user_id": u["id"]}}}
    a.paddle_event(cancel, {})
    assert a.user(u["id"])["effective_plan"] == "free"


def test_gumroad_ping_and_pay_before_signup(tmp_path):
    a = Accounts(str(tmp_path / "a.db"), "s")
    form = {"email": "early@x.com", "product_id": "prod_max", "sale_id": "s1"}
    assert a.gumroad_event(form, {"prod_max": "max"}) == "no-user"
    u = a.signup("early@x.com", "password1")
    assert u["effective_plan"] == "max"  # paid first, signed up later
    assert a.gumroad_event({"email": "early@x.com", "product_id": "prod_max", "sale_id": "s2", "test": "true"},
                           {"prod_max": "max"}) == "ignored"
    a.gumroad_event({"resource_name": "subscription_ended", "email": "early@x.com", "subscription_id": "x"}, {})
    assert a.user(u["id"])["effective_plan"] == "free"


def test_ingest_media_and_docs(tmp_path, tone, pdf):
    assert ingest.kind_of("a.MP4") == ("video", ".mp4")
    with pytest.raises(ingest.IngestError):
        ingest.kind_of("virus.exe")
    assert 64 < ingest.probe_duration(tone) < 66
    wav = ingest.to_wav16k(tone, tmp_path / "x.wav")
    import wave
    with wave.open(str(wav)) as w:
        assert w.getframerate() == 16000 and w.getnchannels() == 1
    segs, pages, empty = ingest.read_pdf(pdf, 100)
    assert pages == 3 and empty == 0 and segs[0]["page"] == 1 and "Photosynthesis" in segs[0]["text"]
    with pytest.raises(ingest.IngestError):
        ingest.read_pdf(pdf, 2)
    fake = tmp_path / "fake.pdf"
    fake.write_bytes(b"hello")
    with pytest.raises(ingest.IngestError):
        ingest.check_magic(fake, ".pdf")
    srt = tmp_path / "a.srt"
    srt.write_text("1\n00:00:01,000 --> 00:00:03,500\nHello <i>class</i>\n\n2\n00:01:05,000 --> 00:01:07,000\nBye\n")
    s, _ = ingest.read_text_file(srt, ".srt")
    assert s[0]["text"] == "Hello class" and s[1]["start"] == 65.0


def test_docx_reading(tmp_path):
    import docx
    d = docx.Document()
    d.add_paragraph("نظام شمسی میں آٹھ سیارے ہیں۔")
    d.add_paragraph("The sun is a star.")
    p = tmp_path / "a.docx"
    d.save(p)
    segs, pages = ingest.read_docx(p)
    assert len(segs) == 2 and pages == 1


def test_refs_and_lines():
    assert ref_of({"start": 75.2}) == "1:15" and ref_of({"start": 3725}) == "1:02:05"
    assert ref_of({"start": None, "page": 4}) == "p.4"
    assert ref_seconds("1:02:05") == 3725 and ref_seconds("p.3") is None
    segs = [{"start": i * 5.0, "end": i * 5 + 5.0, "text": f"part {i}"} for i in range(20)]
    lines = source_lines(segs)
    assert lines[0].startswith("[0:00] part 0") and lines[1].startswith("[0:30]") and len(lines) == 4
    assert sum(len(c) for c in chunk_lines(lines, 5)) == len(lines)


def test_summarizer_formats_and_map_reduce():
    llm = Mock()
    segs = [{"start": i * 12.0, "end": i * 12 + 12.0, "text": f"Idea number {i} about cells."} for i in range(40)]
    sm = Summarizer(llm)
    for fmt in ("short", "notes", "key_points", "chapters", "flashcards", "qa", "quiz", "mindmap"):
        r = sm.run(fmt, "en", segs, duration=480)
        assert r["data"], fmt
    r = sm.run("flashcards", "ur", segs, duration=480)
    assert "خلاصہ" in r["data"]["items"][0]["a"]
    assert "Urdu" in llm.calls[-1]["system"]
    # long file path: map (notes per part) then reduce
    small = Summarizer(Mock(), single_pass_tokens=50, chunk_tokens=40)
    r = small.run("short", "en", segs)
    assert small.llm.calls and len(small.llm.calls) > 2 and r["data"]["markdown"]


def test_clean_structured_drops_bad_refs_and_items():
    data = {"questions": [{"q": "Q1", "options": ["a", "b", "c", "d"], "answer": 2, "ref": "99:00"},
                          {"q": "bad", "options": ["a"], "answer": 0},
                          {"q": "Q3", "options": ["x", "y"], "answer": "y", "ref": "0:30"}]}
    out = clean_structured("quiz", data, duration=600)
    assert len(out["questions"]) == 2 and out["questions"][0]["ref"] == "" and out["questions"][1]["answer"] == 1
    assert parse_json("```json\n{\"a\": 1}\n```") == {"a": 1}
    assert parse_json("Sure! [1, 2]") == [1, 2]


def test_bm25_finds_lines():
    lines = ["[0:00] intro to biology", "[0:30] mitochondria is the powerhouse of the cell",
             "[1:00] the exam is next week", "[1:30] چکن کی قیمت بڑھ گئی"]
    assert BM25(lines).top("what is the powerhouse of the cell", k=1)[0].startswith("[0:30]")
    assert BM25(lines).top("قیمت", k=1)[0].startswith("[1:30]")


def test_exports():
    md = "# عنوان\n\n## Section\n- **Bold** point [0:10]\n- اردو نکتہ [p.2]\n1. step\n\nPara text."
    pdf = ex.markdown_pdf(md, "footer")
    assert pdf.startswith(b"%PDF") and len(pdf) > 1000
    docx_bytes = ex.markdown_docx(md, "footer")
    import zipfile
    xml = zipfile.ZipFile(io.BytesIO(docx_bytes)).read("word/document.xml").decode()
    assert "w:bidi" in xml and "w:rtl" in xml and "اردو نکتہ" in xml
    segs = [{"start": 0.0, "end": 2.5, "text": "a"}, {"start": 3661.2, "end": 3662, "text": "b"}]
    assert "01:01:01,200 --> 01:01:02,000" in ex.to_srt(segs)
    assert ex.to_vtt(segs).startswith("WEBVTT")
    assert ex.flashcards_csv({"items": [{"q": "a\tb", "a": "c"}]}) == "a b\tc\n"
    md2 = ex.to_markdown("quiz", {"questions": [{"q": "Q", "options": ["x", "y"], "answer": 1, "explain": "e",
                                                 "ref": "0:01"}]})
    assert "B) y" in md2 and "1. B: e [0:01]" in md2
