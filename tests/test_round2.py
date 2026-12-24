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


def test_whisper_gets_samples_not_a_file_path(settings, tmp_path, monkeypatch):
    """The converted WAV is read here and handed to Whisper as samples (no PyAV decode that can break on a server)."""
    import types
    import wave

    import numpy as np
    from app.asr import WhisperASR, load_wav
    wav = tmp_path / "a.wav"
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\x00\x10" * 16000 * 3)
    assert load_wav(wav).dtype == np.float32 and len(load_wav(wav)) == 48000
    seen = {}

    class FakeModel:
        def detect_language(self, audio, **kw):
            seen["detect"] = type(audio)
            return "en", 0.9, None

        def transcribe(self, audio, **kw):
            seen["transcribe"] = type(audio)
            return iter([types.SimpleNamespace(start=0, end=1, text=" hello ")]), types.SimpleNamespace(language="en")

    settings.asr_batch = 0
    asr = WhisperASR(settings)
    monkeypatch.setattr(asr, "_model", lambda size: FakeModel())
    r = asr.transcribe(wav, "auto", 3, lambda f, m="": None)
    assert seen == {"detect": np.ndarray, "transcribe": np.ndarray}
    assert r["segments"] == [{"start": 0, "end": 1, "text": "hello"}] and r["language"] == "en"


def test_ocr_reads_only_scanned_pages_in_parallel(pdf, monkeypatch):
    import subprocess
    from pathlib import Path
    from app import ingest
    monkeypatch.setattr(ingest.shutil, "which", lambda n: "/x/" + n)
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        if cmd[0] == "pdftoppm":
            Path(cmd[-1] + ".png").write_bytes(b"png")
            return subprocess.CompletedProcess(cmd, 0, "", "")
        page = int(Path(cmd[1]).stem[1:])
        return subprocess.CompletedProcess(cmd, 0, f"Scanned text on page {page} is long enough to keep.\n", "")

    monkeypatch.setattr(ingest.subprocess, "run", fake_run)
    seen = []
    segs = ingest.ocr_pdf(pdf, skip_pages={2}, progress=seen.append)
    assert [s["page"] for s in segs] == [1, 3] and seen[-1] == 1.0
    assert sum(c[0] == "pdftoppm" for c in calls) == 2          # page 2 already had text: not rendered
    assert all("--oem" in c for c in calls if c[0] == "tesseract")
    monkeypatch.setattr(ingest.shutil, "which", lambda n: None)
    assert ingest.ocr_pdf(pdf) is None                           # tools missing: the caller explains it


TABLE_MD = ("Here are the dates.\n\n| Date | Event | Ref |\n|---|---|---|\n| 5 March | Exam | [p.2] |\n"
            "| 12 March | Results, **final** | [p.3] |\n| ٥ مارچ | امتحان | [p.1] |\n\nDone.")


def test_markdown_tables_to_pdf_word_csv():
    import io
    import docx
    from app import export as ex
    kinds = [k for k, _, _ in ex.md_blocks(TABLE_MD)]
    assert kinds == ["p", "table", "p"]
    assert ex.md_tables(TABLE_MD)[0][0] == ["Date", "Event", "Ref"] and len(ex.md_tables(TABLE_MD)[0]) == 4
    assert ex.markdown_pdf(TABLE_MD, "footer").startswith(b"%PDF")
    d = docx.Document(io.BytesIO(ex.markdown_docx(TABLE_MD)))
    assert len(d.tables) == 1 and d.tables[0].cell(0, 0).text == "Date" and d.tables[0].cell(2, 1).text == "Results, final"
    csv_text = ex.tables_csv(TABLE_MD)
    assert csv_text.startswith("\ufeffDate,Event,Ref") and "12 March" in csv_text
    long = "| a | b |\n|---|---|\n" + "\n".join(f"| row {i} with some words in it | {i} |" for i in range(200))
    assert ex.markdown_pdf(long).startswith(b"%PDF")            # a table longer than a page


def test_chat_answer_downloads(svc, pdf):
    from app.main import create_app
    c = TestClient(create_app(svc))
    tok = c.post("/api/auth/signup", json={"email": "dl@x.com", "password": "password1"}).json()["token"]
    h = {"Authorization": f"Bearer {tok}"}
    fid = c.post("/api/files", headers=h, files={"file": ("c.pdf", pdf.open("rb"), "application/pdf")},
                 data={"formats": ""}).json()["file"]["id"]
    drain(svc)
    url = f"/api/files/{fid}/chat/export"
    for fmt, magic in (("pdf", b"%PDF"), ("docx", b"PK"), ("csv", b"\xef\xbb\xbfDate"), ("md", b"Here")):
        r = c.post(url, headers=h, json={"content": TABLE_MD, "format": fmt})
        assert r.status_code == 200 and r.content.startswith(magic), (fmt, r.status_code)
    assert c.post(url, headers=h, json={"content": "no table here", "format": "csv"}).status_code == 400
    assert c.post(url, headers=h, json={"content": "x", "format": "exe"}).status_code == 400
    other = c.post("/api/auth/signup", json={"email": "dl2@x.com", "password": "password1"}).json()["token"]
    assert c.post(url, headers={"Authorization": f"Bearer {other}"}, json={"content": "x", "format": "pdf"}).status_code == 404


def test_chat_reads_whole_file_for_wide_requests():
    from app.llm import Mock
    from app.summarize import Summarizer
    segs = [{"start": i * 20.0, "end": i * 20.0 + 19, "text": f"Sentence {i} about topic {i % 7} and more words here."}
            for i in range(2500)]                                    # about 40k tokens: too big for the 30k default
    narrow = Summarizer(Mock()).chat("what is topic 3?", "en", segs, [], title="t")
    wide = Summarizer(Mock()).chat("make a table of every topic", "en", segs, [], title="t")
    assert narrow["mode"] == "search" and wide["mode"] == "full"


def _photo(tmp_path, name, size=(800, 600), mode="RGB", fmt="JPEG"):
    from PIL import Image, ImageDraw
    im = Image.new(mode, size, "white" if mode == "RGB" else (255, 255, 255, 255))
    ImageDraw.Draw(im).text((40, 40), "Osmosis is the movement of water", fill="black")
    p = tmp_path / name
    im.save(p, fmt)
    return p


def test_photos_become_one_pdf(tmp_path):
    import io
    import pypdfium2 as pdfium
    from app import ingest
    a, b = _photo(tmp_path, "IMG_1.jpg"), _photo(tmp_path, "IMG_2.png", (3000, 2000), "RGBA", "PNG")
    name, pdf = ingest.photos_to_pdf([(a.name, a.open("rb")), (b.name, b.open("rb"))])
    assert name == "IMG_1 (+1 photos).pdf"
    doc = pdfium.PdfDocument(pdf.read())
    assert len(doc) == 2
    assert ingest.photos_to_pdf([(a.name, a.open("rb"))])[0] == "IMG_1.pdf"
    with pytest.raises(ingest.IngestError):
        ingest.photos_to_pdf([("x.jpg", io.BytesIO(b"not an image"))])
    with pytest.raises(ingest.IngestError):
        ingest.photos_to_pdf([(a.name, a.open("rb"))] * 41)


def test_upload_photos_through_the_api(svc, pdf, tmp_path, monkeypatch):
    from app import ingest
    from app.main import create_app
    monkeypatch.setattr(ingest, "ocr_available", lambda: True)
    monkeypatch.setattr(ingest, "ocr_pdf", lambda *a, **k: [{"page": 1, "start": None, "end": None,
                                                             "text": "Photographed note about osmosis in plants."}])
    c = TestClient(create_app(svc))
    tok = c.post("/api/auth/signup", json={"email": "ph@x.com", "password": "password1"}).json()["token"]
    h = {"Authorization": f"Bearer {tok}"}
    a, b = _photo(tmp_path, "n1.jpg"), _photo(tmp_path, "n2.jpg")
    r = c.post("/api/files", headers=h, data={"formats": ""},
               files=[("file", (a.name, a.open("rb"), "image/jpeg")), ("file", (b.name, b.open("rb"), "image/jpeg"))])
    assert r.status_code == 200, r.text
    fid = r.json()["file"]["id"]
    drain(svc)
    info = c.get(f"/api/files/{fid}", headers=h).json()
    assert info["status"] == "ready" and info["name"] == "n1 (+1 photos).pdf" and info["pages"] == 2
    assert "osmosis" in " ".join(s["text"] for s in info["transcript"]["segments"])
    mixed = c.post("/api/files", headers=h, files=[("file", (a.name, a.open("rb"), "image/jpeg")),
                                                    ("file", ("c.pdf", pdf.open("rb"), "application/pdf"))])
    assert mixed.status_code == 400
    monkeypatch.setattr(ingest, "ocr_available", lambda: False)
    nope = c.post("/api/files", headers=h, files=[("file", (a.name, a.open("rb"), "image/jpeg"))])
    assert nope.status_code == 503 and "OCR" in nope.json()["error"]


def test_ocr_language_follows_the_file(monkeypatch):
    from app import ingest
    monkeypatch.setattr(ingest, "_installed_ocr_langs", lambda: frozenset({"eng", "urd"}))
    assert ingest.ocr_lang("en") == "eng" and ingest.ocr_lang("auto") == "eng+urd" and ingest.ocr_lang("ar") == "eng"
    monkeypatch.setattr(ingest, "_installed_ocr_langs", lambda: frozenset())
    assert ingest.ocr_lang("ur") == "urd+eng"
