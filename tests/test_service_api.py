import io
import json
import time

import pytest
from fastapi.testclient import TestClient

from conftest import drain


def test_end_to_end_audio(svc, tone):
    u = svc.acc.signup("s@x.com", "password1")
    u = svc.acc.user(u["id"])
    with tone.open("rb") as fh:
        r = svc.upload(u, "Physics Lecture.mp3", fh, "en", "en", ["short", "flashcards"])
    fid = r["file"]["id"]
    drain(svc)
    info = svc.file_info(u, fid, full=True)
    assert info["status"] == "ready", info
    assert len(info["transcript"]["segments"]) == 7  # mock: one per 10 s of 65 s
    assert {o["fmt"] for o in info["outputs"]} == {"short", "flashcards"}
    use = svc.usage_summary(svc.acc.user(u["id"]))
    assert use["media_minutes"]["used"] == pytest.approx(1.1, abs=0.1) and use["ai_actions"]["used"] == 2
    # cached output costs nothing
    assert svc.request_output(u, fid, "short", "en")["status"] == "done"
    assert svc.request_output(u, fid, "quiz", "ur")["status"] == "queued"
    drain(svc)
    assert svc.get_output(u, fid, "quiz", "ur")["data"]["questions"]
    ans = svc.chat(u, fid, "What is sentence 3 about?")
    assert ans["answer"] and ans["mode"] == "full"
    assert len(svc.chat_history(u, fid)) == 2
    for what, fmt in (("transcript", "srt"), ("transcript", "vtt"), ("transcript", "pdf"), ("short", "docx"),
                      ("flashcards", "csv"), ("quiz", "pdf"), ("pack", "pdf"), ("pack", "docx"), ("short", "md")):
        lang = "ur" if what == "quiz" else "en"
        data, name, mime = svc.export(u, fid, what, fmt, lang)
        assert data and name.endswith(fmt if fmt != "csv" else "txt"), (what, fmt)
    # same file again: transcript reused, no new media minutes
    with tone.open("rb") as fh:
        r2 = svc.upload(u, "copy.mp3", fh, "en", "en", [])
    drain(svc)
    assert "reused" in svc.file_info(u, r2["file"]["id"], full=True)["transcript"]["engine"]
    assert svc.usage_summary(svc.acc.user(u["id"]))["media_minutes"]["used"] == pytest.approx(1.1, abs=0.1)
    svc.delete_file(u, fid)
    with pytest.raises(Exception):
        svc.file_info(u, fid)


def test_pdf_and_limits(svc, pdf, settings):
    from app.service import UserError
    u = svc.acc.user(svc.acc.signup("p@x.com", "password1")["id"])
    with pdf.open("rb") as fh:
        fid = svc.upload(u, "chapter.pdf", fh, "auto", "roman", ["notes"])["file"]["id"]
    drain(svc)
    f = svc.file_info(u, fid, full=True)
    assert f["pages"] == 3 and f["outputs"][0]["lang"] == "roman"
    assert f["transcript"]["segments"][0]["page"] == 1
    # spend the month's AI actions
    svc.acc.charge(u["id"], "summarizer", "ai_actions", 100)
    with pytest.raises(UserError) as e:
        svc.request_output(u, fid, "quiz", "en")
    assert e.value.status == 402
    with pytest.raises(UserError):
        svc.upload(u, "bad.exe", io.BytesIO(b"MZ"), "auto", "en", [])
    with pytest.raises(UserError) as e:
        svc.upload(u, "big.txt", io.BytesIO(b"x" * (101 * 1024 * 1024)), "auto", "en", [])
    assert e.value.status == 413


def test_other_users_cannot_see_files(svc, pdf):
    from app.service import UserError
    a = svc.acc.user(svc.acc.signup("a@x.com", "password1")["id"])
    b = svc.acc.user(svc.acc.signup("b@x.com", "password1")["id"])
    with pdf.open("rb") as fh:
        fid = svc.upload(a, "c.pdf", fh, "auto", "en", [])["file"]["id"]
    with pytest.raises(UserError):
        svc.file_info(b, fid)
    with pytest.raises(UserError):
        svc.export(b, fid, "transcript", "txt")


def test_cancel_and_failure(svc, tmp_path):
    u = svc.acc.user(svc.acc.signup("c@x.com", "password1")["id"])
    bad = tmp_path / "broken.mp3"
    bad.write_bytes(b"\x00" * 5000)
    from app.service import UserError
    with pytest.raises(UserError):
        svc.upload(u, "broken.mp3", bad.open("rb"), "auto", "en", [])
    empty_pdf = tmp_path / "scan.pdf"
    from reportlab.pdfgen import canvas
    c = canvas.Canvas(str(empty_pdf))
    c.rect(10, 10, 100, 100)
    c.showPage()
    c.save()
    r = svc.upload(u, "scan.pdf", empty_pdf.open("rb"), "auto", "en", [])
    drain(svc)
    f = svc.file_info(u, r["file"]["id"])
    assert f["status"] == "failed" and "OCR" in f["error"]


def test_api_flow(svc, pdf, settings):
    from app.main import create_app
    c = TestClient(create_app(svc))
    assert c.get("/api/health").json() == {"ok": True}
    assert c.get("/docs").status_code == 404 and c.get("/openapi.json").status_code == 404
    assert c.get("/api/me").status_code == 401
    r = c.post("/api/auth/signup", json={"email": "api@x.com", "password": "password1"})
    assert r.status_code == 200 and "rdx_token" in r.cookies
    tok = r.json()["token"]
    h = {"Authorization": f"Bearer {tok}"}
    with pdf.open("rb") as fh:
        r = c.post("/api/files", headers=h, files={"file": ("ch.pdf", fh, "application/pdf")},
                   data={"out_lang": "ur", "formats": "short,quiz"})
    assert r.status_code == 200, r.text
    fid = r.json()["file"]["id"]
    drain(svc)
    f = c.get(f"/api/files/{fid}", headers=h).json()
    assert f["status"] == "ready" and len(f["outputs"]) == 2
    assert c.post(f"/api/files/{fid}/chat", headers=h, json={"message": "summary?", "lang": "ur"}).status_code == 200
    r = c.get(f"/api/files/{fid}/export", headers=h, params={"what": "short", "format": "pdf", "lang": "ur"})
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    # API keys only work on paid plans
    key = c.post("/api/keys", headers=h, json={"name": "k"}).json()["key"]
    assert c.get("/api/files", headers={"Authorization": f"Bearer {key}"}).status_code == 402
    me = c.get("/api/me", headers=h).json()["user"]
    assert not {"pw_hash", "billing_ref", "plan_source", "email_canon", "token_version"} & set(me)
    uid = me["id"]
    svc.acc.set_plan(uid, "pro", time.time() + 999, "test")
    assert c.get("/api/files", headers={"Authorization": f"Bearer {key}"}).status_code == 200
    assert c.get("/api/admin/stats", headers=h).status_code == 403
    assert c.get("/").status_code == 200


def test_billing_endpoints(svc, monkeypatch):
    import hashlib, hmac
    from app.main import create_app
    svc.s.paddle_webhook_secret = "whsec"
    svc.s.paddle_price_pro = "pri_pro"
    svc.s.gumroad_secret = "g-secret"
    svc.s.gumroad_product_max = "prod_max"
    c = TestClient(create_app(svc))
    u = svc.acc.signup("pay@x.com", "password1")
    body = json.dumps({"event_id": "e1", "event_type": "transaction.completed",
                       "data": {"status": "completed", "custom_data": {"user_id": u["id"]},
                                "items": [{"price": {"id": "pri_pro"}}]}}).encode()
    ts = int(time.time())
    sig = hmac.new(b"whsec", f"{ts}:".encode() + body, hashlib.sha256).hexdigest()
    assert c.post("/billing/paddle", content=body, headers={"Paddle-Signature": "ts=1;h1=00"}).status_code == 401
    r = c.post("/billing/paddle", content=body, headers={"Paddle-Signature": f"ts={ts};h1={sig}"})
    assert r.json()["result"] == "grant:pro"
    assert c.post("/billing/gumroad/wrong", data={"email": "pay@x.com"}).status_code == 404
    r = c.post("/billing/gumroad/g-secret", data={"email": "pay@x.com", "product_id": "prod_max", "sale_id": "9"})
    assert r.json()["result"] == "grant:max"
    assert svc.acc.user(u["id"])["effective_plan"] == "max"
