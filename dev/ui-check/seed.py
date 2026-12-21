import os
"""Seed a demo data dir with realistic content for UI screenshots."""
import io, json, os, subprocess, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
os.environ["RSUM_NO_APP"] = "1"
from app.config import Settings
from app.service import Service
from app.llm import LLM, Result
from demo_content import NOTES  # noqa

class DemoASR:
    name = "mock"
    def transcribe(self, wav, language, duration, progress):
        lines = ["Assalam o alaikum class, today we start Newton's laws of motion.",
                 "The first law says a body stays at rest or keeps moving in a straight line unless a net force acts on it.",
                 "This tendency to resist change is called inertia, and mass is the measure of inertia.",
                 "Think of a bus that stops suddenly: passengers lean forward because their bodies keep moving.",
                 "The second law connects force, mass and acceleration: F equals m times a.",
                 "So if you double the force on the same mass, the acceleration doubles.",
                 "The SI unit of force is the newton, which is one kilogram metre per second squared.",
                 "The third law: every action has an equal and opposite reaction.",
                 "When you push a wall, the wall pushes back on you with the same force.",
                 "For the exam, learn the three statements and one example of each. Numericals on F = ma are guaranteed."]
        segs = [{"start": i * 37.0, "end": i * 37 + 35.0, "text": t} for i, t in enumerate(lines * 3)]
        return {"language": "en", "segments": segs, "engine": "whisper-small"}

class DemoLLM(LLM):
    name = "gemini"
    def __init__(self): super().__init__("gemini-2.5-flash-lite")
    def complete(self, system, prompt, json_mode=False, max_tokens=4096, temperature=0.3):
        import re
        fmt = re.search(r"FORMAT: (\w+)", system).group(1)
        ur = "Urdu in Urdu script" in system
        txt = NOTES[(fmt, "ur" if ur else "en")] if (fmt, "ur" if ur else "en") in NOTES else NOTES[(fmt, "en")]
        return Result(txt if isinstance(txt, str) else json.dumps(txt, ensure_ascii=False), 9000, 900, self.model)

s = Settings()
svc = Service(s, llm=DemoLLM(), asr=DemoASR(), start_workers=False)
u = svc.acc.signup("aadi@radixyn.com", "password123", "Aadi")
u = svc.acc.user(u["id"])
def drain():
    for _ in range(200):
        if not svc.q.run_one("cpu") and not svc.q.run_one("io"): return
src = sys.argv[1]
fid = svc.upload(u, "Physics Lecture 4 - Newton's Laws.mp4", open(src + "/lec.mp4", "rb"), "en", "en",
                 ["notes", "short", "key_points", "chapters", "flashcards", "quiz", "qa", "mindmap"])["file"]["id"]
drain()
svc.request_output(u, fid, "notes", "ur"); drain()
svc.upload(u, "Biology Ch 3 Cell Structure.pdf", open(src + "/ch.pdf", "rb"), "auto", "en", ["short"]); drain()
svc.upload(u, "Chemistry class voice note.m4a", open(src + "/talk.m4a", "rb"), "ur", "ur", []); drain()
# one still processing, one failed
svc.upload(u, "MDCAT prep - Organic chemistry.mp3", open(src + "/talk.m4a", "rb"), "auto", "en", [])
bad = svc.upload(u, "Scanned notes.pdf", open(src + "/scan.pdf", "rb"), "auto", "en", [])
svc.q.run_one("cpu")  # processes the first queued (organic) -> leave? we want one queued: run once only
svc.db.run("UPDATE files SET status='failed', error=? WHERE name='Scanned notes.pdf'", ("This PDF is scanned images with no text. Scanned PDFs need OCR, which isn't set up on the server yet.",))
svc.db.run("UPDATE jobs SET status='failed' WHERE file_id=(SELECT id FROM files WHERE name='Scanned notes.pdf')")
svc.db.run("UPDATE files SET status='processing' WHERE name LIKE 'MDCAT%'")
svc.db.run("UPDATE jobs SET status='running', progress=0.42, message='Transcribing' WHERE file_id=(SELECT id FROM files WHERE name LIKE 'MDCAT%')")
svc.db.run("DELETE FROM transcripts WHERE file_id=(SELECT id FROM files WHERE name LIKE 'MDCAT%')")
svc.acc.charge(u["id"], "summarizer", "media_minutes", 31)
print(fid)
