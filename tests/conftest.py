import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["RSUM_NO_APP"] = "1"


@pytest.fixture
def mongo_names(monkeypatch):
    """Every test gets its own throw-away MongoDB databases on the local server (or MONGODB_URI)."""
    import uuid
    tag = uuid.uuid4().hex[:8]
    app_db, acc_db = f"rsum_test_{tag}", f"rsum_test_acc_{tag}"
    monkeypatch.setenv("RSUM_MONGO_DB", app_db)
    monkeypatch.setenv("RADIXYN_ACCOUNTS_DB", acc_db)
    yield app_db, acc_db
    from pymongo import MongoClient
    c = MongoClient(os.environ.get("MONGODB_URI", "mongodb://localhost:27017"))
    c.drop_database(app_db)
    c.drop_database(acc_db)


@pytest.fixture
def acc_db(mongo_names):
    from pymongo import MongoClient
    return MongoClient(os.environ.get("MONGODB_URI", "mongodb://localhost:27017"))[mongo_names[1]]


@pytest.fixture
def settings(tmp_path, monkeypatch, mongo_names):
    monkeypatch.setenv("RSUM_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("RSUM_LLM_PROVIDER", "mock")
    monkeypatch.setenv("RSUM_ASR_PROVIDER", "mock")
    monkeypatch.setenv("RSUM_ADMIN_EMAILS", "admin@example.com")
    for k in ("DEEPSEEK_API_KEY",):
        monkeypatch.delenv(k, raising=False)
    from app.config import Settings
    return Settings()


@pytest.fixture
def svc(settings):
    from app.service import Service
    s = Service(settings, start_workers=False)
    yield s


def drain(svc):
    """Run queued jobs until none are left (no threads in tests)."""
    for _ in range(100):
        a = svc.q.run_one("cpu")
        b = svc.q.run_one("io")
        if not a and not b:
            return


@pytest.fixture
def tone(tmp_path):
    p = tmp_path / "lecture.mp3"
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=300:duration=65",
                    "-ac", "1", str(p)], check=True)
    return p


@pytest.fixture
def pdf(tmp_path):
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    p = tmp_path / "chapter.pdf"
    c = canvas.Canvas(str(p), pagesize=A4)
    for page in range(3):
        y = 780
        for i in range(8):
            c.drawString(60, y, f"Page {page + 1} line {i}: Photosynthesis turns light into chemical energy.")
            y -= 16
        c.showPage()
    c.save()
    return p
