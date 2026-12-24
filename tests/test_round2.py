import subprocess
import time

import pytest
from fastapi.testclient import TestClient

from conftest import drain


def test_daily_budget_blocks_ai(svc, pdf):
    from app.service import UserError
    u = svc.acc.user(svc.acc.signup("b@x.com", "password1")["id"])
    fid = svc.upload(u, "c.pdf", pdf.open("rb"), "auto", "en", [])["file"]["id"]
    drain(svc)
    svc.s.daily_ai_budget = 0.5
    svc.db["outputs"].insert_one({"file_id": fid, "fmt": "short", "lang": "ur", "content": {}, "cost": 0.6,
                                  "created": time.time()})
    assert svc.spend_today() == pytest.approx(0.6)
    with pytest.raises(UserError) as e:
        svc.request_output(u, fid, "notes", "en")
    assert e.value.status == 503
    with pytest.raises(UserError):
        svc.chat(u, fid, "hi")
    assert svc.stats()["ai_spend_today_usd"] == pytest.approx(0.6)


def test_same_inbox_one_free_account(svc):
    from app.accounts import AuthError, canonical_email
    assert canonical_email("Ali.Khan+notes@googlemail.com") == "alikhan@gmail.com"
    assert canonical_email("ali.khan+x@outlook.com") == "ali.khan@outlook.com"
    svc.acc.signup("ali.khan@gmail.com", "password1")
    with pytest.raises(AuthError):
        svc.acc.signup("alikhan+2@gmail.com", "password1")


def test_signup_limit_per_network(svc):
    from app.main import create_app
    svc.s.signups_per_ip_day = 2
    c = TestClient(create_app(svc))
    h = {"X-Forwarded-For": "203.0.113.9"}
    for i in range(2):
        assert c.post("/api/auth/signup", json={"email": f"u{i}@x.com", "password": "password1"}, headers=h).status_code == 200
    r = c.post("/api/auth/signup", json={"email": "u9@x.com", "password": "password1"}, headers=h)
    assert r.status_code == 429
    assert c.post("/api/auth/signup", json={"email": "u9@x.com", "password": "password1"},
                  headers={"X-Forwarded-For": "198.51.100.1"}).status_code == 200


def test_urdu_question_on_english_file_gets_keywords():
    from app.llm import Mock
    from app.summarize import Summarizer
    segs = [{"start": i * 30.0, "end": i * 30 + 30.0, "text": ("lorem ipsum " * 80) + f"block {i}"} for i in range(300)]
    llm = Mock()
    r = Summarizer(llm).chat("امتحان کب ہے؟", "ur", segs, [])
    assert r["mode"] == "search" and len(llm.calls) == 2 and "keywords" in llm.calls[0]["prompt"]


def test_share_links(svc, pdf):
    from app.main import create_app
    c = TestClient(create_app(svc))
    tok = c.post("/api/auth/signup", json={"email": "sh@x.com", "password": "password1"}).json()["token"]
    h = {"Authorization": f"Bearer {tok}"}
    fid = c.post("/api/files", headers=h, files={"file": ("n.pdf", pdf.open("rb"), "application/pdf")},
                 data={"formats": "short"}).json()["file"]["id"]
    drain(svc)
    anon = TestClient(create_app(svc))
    assert c.get(f"/api/files/{fid}/share", headers=h).json()["share"] is None
    s = c.post(f"/api/files/{fid}/share", headers=h, json={"with_transcript": False}).json()
    assert "/#/s/" in s["url"]
    d = anon.get(f"/api/shared/{s['token']}").json()
    assert d["outputs"][0]["fmt"] == "short" and d["transcript"] is None and "path" not in d
    c.post(f"/api/files/{fid}/share", headers=h, json={"with_transcript": True})
    assert anon.get(f"/api/shared/{s['token']}").json()["transcript"]["segments"]
    assert anon.get(f"/api/files/{fid}").status_code == 401  # the file itself stays private
    c.delete(f"/api/files/{fid}/share", headers=h)
    assert anon.get(f"/api/shared/{s['token']}").status_code == 404
    for asset in ("/manifest.json", "/sw.js", "/icon.svg"):
        assert anon.get(asset).status_code == 200


def test_web_assets_and_design_system(svc):
    """Every file the page links to is served, and the CSS uses only design tokens for colour."""
    import re
    from pathlib import Path
    from app.main import create_app
    c = TestClient(create_app(svc))
    html = c.get("/").text
    for ref in re.findall(r'(?:href|src)="([^"#:]+)"', html):
        assert c.get("/" + ref.lstrip("/")).status_code == 200, ref
    js = c.get("/app.js").text
    icons = set(re.findall(r'icon\("([a-z0-9-]+)"', js)) | set(re.findall(r'icon: "([a-z0-9-]+)"', js))
    sprite = c.get("/icons.svg").text
    missing = [i for i in icons if f'id="i-{i}"' not in sprite]
    assert not missing, missing
    css = (Path(__file__).resolve().parent.parent / "web/css/app.css").read_text()
    raw = re.findall(r"#[0-9a-fA-F]{3,8}\b", re.sub(r"url\([^)]*\)", "", css))
    assert not raw, raw  # every colour comes from tokens.css


def test_every_interface_string_is_translated():
    """Each t("...") in the web app has a translation in every interface language, with the same placeholders."""
    import json
    import re
    from pathlib import Path
    web = Path(__file__).resolve().parent.parent / "web"
    js = (web / "app.js").read_text()
    keys = set(re.findall(r'\bt\("((?:[^"\\]|\\.)*)"', js)) | set(re.findall(r"\bt\('((?:[^'\\]|\\.)*)'", js))
    keys |= set(re.findall(r'desc: "([^"]+)"', js))
    keys = {k.replace('\\"', '"') for k in keys}
    langs = re.findall(r'code: "(\w+)"', (web / "i18n.js").read_text())
    assert len(langs) >= 10 and langs[0] == "en"
    for code in langs[1:]:
        d = json.loads((web / "locales" / f"{code}.json").read_text(encoding="utf-8"))
        missing = sorted(k for k in keys if k not in d)
        assert not missing, (code, missing[:5])
        for k, v in d.items():
            assert sorted(re.findall(r"\{(\w+)\}", k)) == sorted(re.findall(r"\{(\w+)\}", v)), (code, k, v)


def test_languages_offered_for_notes(svc):
    from app.main import create_app
    o = TestClient(create_app(svc)).get("/api/options").json()
    assert {"en", "ur", "roman", "hi", "bn", "ar", "es", "fr", "pt", "id", "tr", "same"} <= set(o["languages"])
    assert o["languages"]["hi"] == "हिन्दी" and "auto" in o["source_languages"]


def test_pdf_in_hindi_bengali_arabic_and_script_detection():
    import io
    from app import export as ex
    md = "# न्यूटन के नियम\n- बल = द्रव्यमान × त्वरण। [0:10]\n# নিউটনের সূত্র\n- প্রতিটি বস্তু। [p.2]\n# قوانين نيوتن\n- نص عربي [0:05]"
    pdf = ex.markdown_pdf(md, "f")
    assert pdf.startswith(b"%PDF") and b"Deva" not in pdf[:10]
    assert ex.detect_script_lang("یہ ایک لیکچر ہے") == "ur"
    assert ex.detect_script_lang("هذا درس في الفيزياء") == "ar"
    assert ex.detect_script_lang("यह भौतिकी का एक लंबा व्याख्यान है जो बहुत अच्छा है") == "hi"
    assert ex.detect_script_lang("Plain English text") is None
    assert ex.format_title("quiz", "es") == "Cuestionario tipo test"


def test_extract_only_what_was_asked(svc, pdf):
    from app.service import UserError
    u = svc.acc.user(svc.acc.signup("ex@x.com", "password1")["id"])
    fid = svc.upload(u, "c.pdf", pdf.open("rb"), "auto", "en", [])["file"]["id"]
    drain(svc)
    before = svc.usage_summary(u)["ai_actions"]["used"]
    r = svc.extract(u, fid, "  all   the dates ", "en")
    assert r["query"] == "all the dates" and r["items"] and {"text", "ref"} <= set(r["items"][0])
    assert svc.usage_summary(u)["ai_actions"]["used"] == before + 1
    assert [e["id"] for e in svc.list_extracts(u, fid)] == [r["id"]]
    assert svc.file_info(u, fid, full=True)["extracts"][0]["id"] == r["id"]
    with pytest.raises(UserError):
        svc.extract(u, fid, "x")                       # too short
    other = svc.acc.user(svc.acc.signup("ex2@x.com", "password1")["id"])
    with pytest.raises(UserError):
        svc.extract(other, fid, "all dates")           # someone else's file
    svc.delete_extract(u, fid, r["id"])
    assert svc.list_extracts(u, fid) == []
    svc.extract(u, fid, "definitions")
    svc.delete_file(u, fid)
    assert svc.db["extracts"].count_documents({"file_id": fid}) == 0


def test_extract_api(svc, pdf):
    from app.main import create_app
    c = TestClient(create_app(svc))
    tok = c.post("/api/auth/signup", json={"email": "exa@x.com", "password": "password1"}).json()["token"]
    h = {"Authorization": f"Bearer {tok}"}
    fid = c.post("/api/files", headers=h, files={"file": ("c.pdf", pdf.open("rb"), "application/pdf")},
                 data={"formats": ""}).json()["file"]["id"]
    drain(svc)
    r = c.post(f"/api/files/{fid}/extracts", headers=h, json={"query": "every definition", "lang": "en"})
    assert r.status_code == 200 and r.json()["items"]
    assert len(c.get(f"/api/files/{fid}/extracts", headers=h).json()) == 1
    assert c.delete(f"/api/files/{fid}/extracts/{r.json()['id']}", headers=h).status_code == 200
    assert c.get(f"/api/files/{fid}/extracts", headers=h).json() == []
