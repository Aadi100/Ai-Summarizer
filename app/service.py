"""The app's core: uploads, processing, summaries, chat and exports. The web layer only calls this."""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import shutil
import threading
import time
from pathlib import Path
from typing import BinaryIO

from . import export as ex
from . import ingest
from .accounts import Accounts, LimitError
from .asr import ASRError, GeminiASR, make_asr
from .config import Settings
from .db import APP_SCHEMA, DB, dumps, now
from .jobs import JobQueue
from .llm import LLMError, make_llm
from .plans import TOOL, limits
from .summarize import FORMATS, LANGS, SOURCE_NAMES, Summarizer

OUT_LANGS = tuple(LANGS)
SOURCE_LANGS = tuple(SOURCE_NAMES)


class UserError(Exception):
    """A problem the user can fix; the message is shown to them."""

    def __init__(self, msg: str, status: int = 400):
        super().__init__(msg)
        self.user_message = msg
        self.status = status


class Service:
    def __init__(self, s: Settings | None = None, llm=None, asr=None, start_workers: bool = True):
        self.s = s or Settings()
        self.acc = Accounts(self.s.accounts_db, self.s.secret_key, self.s.admins)
        self.db = DB(str(self.s.data_dir / "summarizer.db"), APP_SCHEMA)
        self.db.ensure_column("chats", "cost", "REAL DEFAULT 0")
        self.db.ensure_column("transcripts", "cost", "REAL DEFAULT 0")
        self._llm, self._llm_pro = llm, llm
        self.asr = asr if asr is not None else make_asr(self.s)
        self.q = JobQueue(self.db, {"process": self._job_process, "summary": self._job_summary,
                                    "on_fail": self._job_failed},
                          cpu_workers=self.s.worker_threads, io_workers=4)
        if start_workers:
            self.q.start()
            threading.Thread(target=self._cleanup_loop, daemon=True).start()

    # ---- providers ------------------------------------------------------------------------
    def llm(self, pro: bool = False):
        if self._llm is None:
            self._llm = make_llm(self.s)
            self._llm_pro = make_llm(self.s, pro=True) if self.s.llm_model_pro else self._llm
        return self._llm_pro if pro else self._llm

    def health(self) -> dict:
        try:
            llm = self.llm()
            llm_name = f"{llm.name}:{llm.model}"
        except LLMError:
            llm_name = "none"
        asr = self.asr
        asr_name = "none" if asr is None else (
            f"whisper ({self.s.asr_model}, Urdu: {self.s.asr_model_urdu})" if asr.name == "whisper" else asr.name)
        return {"ok": True, "llm": llm_name, "asr": asr_name, "ffmpeg": ingest.have_ffmpeg(),
                "queue": self.q.pending(), "version": __import__("app").__version__}

    # ---- helpers --------------------------------------------------------------------------
    def _file(self, user: dict, fid: str) -> dict:
        f = self.db.one("SELECT * FROM files WHERE id=? AND deleted=0", (fid,))
        if not f or (f["user_id"] != user["id"] and not user.get("is_admin")):
            raise UserError("File not found", 404)
        return f

    def _segments(self, fid: str) -> list[dict]:
        t = self.db.one("SELECT segments FROM transcripts WHERE file_id=?", (fid,))
        if not t:
            raise UserError("This file isn't ready yet", 409)
        return json.loads(t["segments"])

    def spend_today(self) -> float:
        """AI money spent since midnight UTC (summaries + chat + cloud transcription), in USD."""
        t = time.time()
        start = t - t % 86400
        q = "SELECT COALESCE(SUM(cost),0) c FROM {} WHERE created>=?"
        return sum(self.db.one(q.format(tbl), (start,))["c"] for tbl in ("outputs", "chats", "transcripts"))

    def _check_budget(self) -> None:
        if self.s.daily_ai_budget and self.spend_today() >= self.s.daily_ai_budget:
            raise UserError("Radixyn has reached today's AI limit. Please try again tomorrow.", 503)

    def usage_summary(self, user: dict) -> dict:
        lim = limits(user["effective_plan"])
        used = self.acc.usage(user["id"], TOOL)
        return {m: {"used": round(used.get(m, 0), 1), "limit": lim[m]} for m in ("media_minutes", "doc_pages",
                                                                                  "ai_actions")}

    # ---- upload ---------------------------------------------------------------------------
    def upload(self, user: dict, filename: str, stream: BinaryIO, source_lang: str = "auto", out_lang: str = "en",
               formats: list[str] | None = None) -> dict:
        lim = limits(user["effective_plan"])
        # Keep the name readable (apostrophes, commas, Urdu); it's only shown, never used as a path.
        name = re.sub(r"[\x00-\x1f\x7f<>:\"/\\|?*]", "_", Path(filename or "file").name).strip()[:120] or "file"
        try:
            kind, ext = ingest.kind_of(name)
        except ingest.IngestError as e:
            raise UserError(str(e))
        source_lang = source_lang if source_lang in SOURCE_LANGS else "auto"
        out_lang = out_lang if out_lang in OUT_LANGS else "en"
        formats = [f for f in (["short", "notes"] if formats is None else formats) if f in FORMATS][:8]
        active = self.db.one("SELECT COUNT(*) n FROM jobs WHERE user_id=? AND type='process' AND status IN "
                             "('queued','running')", (user["id"],))["n"]
        if active >= (2 if lim["priority"] == 0 else 6):
            raise UserError("You have files waiting to be processed. Try again when they're done.", 429)
        fid = "f_" + secrets.token_hex(8)
        dest = self.s.data_dir / "uploads" / f"{fid}{ext}"
        max_bytes = min(lim["max_file_mb"], self.s.max_upload_mb) * 1024 * 1024
        h = hashlib.sha256()
        size = 0
        with dest.open("wb") as out:
            while chunk := stream.read(1024 * 1024):
                size += len(chunk)
                if size > max_bytes:
                    out.close()
                    dest.unlink(missing_ok=True)
                    raise UserError(f"This file is bigger than your plan's {max_bytes // 1048576} MB limit.", 413)
                h.update(chunk)
                out.write(chunk)
        if size == 0:
            dest.unlink(missing_ok=True)
            raise UserError("The file is empty")
        try:
            ingest.check_magic(dest, ext)
            duration = None
            if kind in ("audio", "video"):
                if not ingest.have_ffmpeg():
                    raise ingest.IngestError("The server needs ffmpeg to read audio and video")
                duration = ingest.probe_duration(dest)
                mins = duration / 60
                if mins > lim["max_media_minutes"]:
                    raise ingest.IngestError(f"This recording is {mins:.0f} minutes long; your plan allows "
                                             f"{lim['max_media_minutes']} minutes per file.")
                self.acc.check(user, TOOL, "media_minutes", round(mins, 1))
        except ingest.IngestError as e:
            dest.unlink(missing_ok=True)
            raise UserError(str(e))
        except LimitError as e:
            dest.unlink(missing_ok=True)
            raise UserError(str(e) + ". Upgrade your plan for more.", 402)
        self.db.run("INSERT INTO files(id,user_id,name,kind,ext,size,path,duration,source_lang,sha256,created) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (fid, user["id"], name, kind, ext, size, str(dest), duration, source_lang, h.hexdigest(), now()))
        jid = self.q.submit(user["id"], "process", fid, {"source_lang": source_lang, "out_lang": out_lang,
                                                         "formats": formats}, priority=lim["priority"])
        return {"file": self.file_info(user, fid), "job_id": jid}

    # ---- processing job -------------------------------------------------------------------
    def _job_process(self, job: dict, p: dict, progress) -> dict:
        f = self.db.one("SELECT * FROM files WHERE id=?", (job["file_id"],))
        user = self.acc.user(f["user_id"])
        lim = limits(user["effective_plan"])
        self.db.run("UPDATE files SET status='processing' WHERE id=?", (f["id"],))
        t0 = time.time()
        path = Path(f["path"])
        pages = None
        asr_cost = 0.0
        # Same file uploaded again by the same person: reuse the transcript, no new charge.
        twin = self.db.one("SELECT t.* FROM transcripts t JOIN files f2 ON f2.id=t.file_id WHERE f2.sha256=? AND "
                           "f2.user_id=? AND f2.id<>? AND f2.source_lang=?",
                           (f["sha256"], f["user_id"], f["id"], f["source_lang"]))
        if twin:
            self.db.run("INSERT INTO transcripts(file_id,engine,language,segments,text,seconds,created) "
                        "VALUES(?,?,?,?,?,?,?)", (f["id"], twin["engine"] + " (reused)", twin["language"], twin["segments"],
                                                  twin["text"], 0, now()))
            segs = json.loads(twin["segments"])
            lang, engine = twin["language"], twin["engine"] + " (reused)"
            pages = (self.db.one("SELECT pages FROM files WHERE sha256=? AND pages IS NOT NULL", (f["sha256"],))
                     or {}).get("pages")
        elif f["kind"] in ("audio", "video"):
            if self.asr is None:
                raise ASRError("Speech to text isn't set up on the server")
            progress(0.01, "Preparing audio")
            asr = self.asr
            if f["source_lang"] == "ur" and self.s.asr_urdu_cloud and self.s.gemini_key and asr.name != "mock":
                asr = GeminiASR(self.s)
            if asr.name == "gemini":
                self._check_budget()
                audio = ingest.to_opus(path, self.s.data_dir / "media" / f"{f['id']}.ogg", self.s.ffmpeg_timeout)
            else:
                audio = ingest.to_wav16k(path, self.s.data_dir / "media" / f"{f['id']}.wav", self.s.ffmpeg_timeout)
            try:
                res = asr.transcribe(audio, f["source_lang"], f["duration"] or 0, progress)
            finally:
                audio.unlink(missing_ok=True)
            segs, lang, engine = res["segments"], res["language"], res["engine"]
            if asr.name == "gemini":
                # audio input about 32 tokens a second at $0.30 per million, plus the text it writes back
                asr_cost = (f["duration"] or 0) * 32 * 0.30 / 1e6 + (res.get("tokens") or 0) * 0.40 / 1e6
            if not segs:
                raise ingest.IngestError("No speech was found in this recording.")
            self.acc.charge(user["id"], TOOL, "media_minutes", round((f["duration"] or 0) / 60, 1))
        else:
            progress(0.05, "Reading the document")
            empty = 0
            if f["ext"] == ".pdf":
                segs, pages, empty = ingest.read_pdf(path, lim["max_doc_pages"])
                if pages and empty / pages > 0.5:
                    progress(0.2, "Reading scanned pages")
                    ocr = ingest.ocr_pdf(path)
                    if ocr:
                        segs = ocr
                    elif not segs:
                        raise ingest.IngestError("This PDF is scanned images with no text. Scanned PDFs need OCR, "
                                                 "which isn't set up on the server yet.")
            elif f["ext"] == ".docx":
                segs, pages = ingest.read_docx(path)
            elif f["ext"] == ".pptx":
                segs, pages = ingest.read_pptx(path)
            else:
                segs, pages = ingest.read_text_file(path, f["ext"])
            if not segs:
                raise ingest.IngestError("No text was found in this file.")
            if pages and pages > lim["max_doc_pages"]:
                raise ingest.IngestError(f"This file has about {pages} pages; your plan allows "
                                         f"{lim['max_doc_pages']} pages per file.")
            try:
                self.acc.check(user, TOOL, "doc_pages", pages or 1)
            except LimitError as e:
                raise UserError(str(e) + ". Upgrade your plan for more.", 402)
            self.acc.charge(user["id"], TOOL, "doc_pages", pages or 1)
            lang = ex.detect_script_lang(" ".join(s["text"] for s in segs[:50])) or f["source_lang"]
            engine = "text"
        text = "\n".join(s["text"] for s in segs)
        secs = time.time() - t0
        if not twin:
            self.db.run("INSERT OR REPLACE INTO transcripts(file_id,engine,language,segments,text,seconds,created,cost) "
                        "VALUES(?,?,?,?,?,?,?,?)", (f["id"], engine, lang, dumps(segs), text, secs, now(), asr_cost))
        self.db.run("UPDATE files SET status='ready', pages=?, text_chars=?, source_lang=? WHERE id=?",
                    (pages, len(text), lang or f["source_lang"], f["id"]))
        for fmt in p.get("formats", []):
            try:
                self.request_output(user, f["id"], fmt, p.get("out_lang", "en"))
            except UserError:
                break  # out of AI actions: the file is still ready; the user sees the limit when they ask
        return {"seconds": round(secs, 2), "segments": len(segs), "engine": engine, "language": lang}

    def _job_failed(self, job: dict, p: dict, msg: str) -> None:
        if job["type"] == "process":
            self.db.run("UPDATE files SET status='failed', error=? WHERE id=?", (msg[:500], job["file_id"]))

    # ---- summaries ------------------------------------------------------------------------
    def request_output(self, user: dict, fid: str, fmt: str, lang: str) -> dict:
        if fmt not in FORMATS:
            raise UserError("Unknown format")
        if lang not in OUT_LANGS:
            raise UserError("Unknown language")
        f = self._file(user, fid)
        if f["status"] != "ready":
            raise UserError("This file isn't ready yet", 409)
        out = self.db.one("SELECT * FROM outputs WHERE file_id=? AND fmt=? AND lang=?", (fid, fmt, lang))
        if out:
            return {"status": "done", "output": self._out(out)}
        running = self.db.one("SELECT id FROM jobs WHERE file_id=? AND type='summary' AND status IN ('queued',"
                              "'running') AND params=?", (fid, dumps({"fmt": fmt, "lang": lang})))
        if running:
            return {"status": "queued", "job_id": running["id"]}
        try:
            self.acc.check(user, TOOL, "ai_actions", 1)
        except LimitError as e:
            raise UserError(str(e) + ". Upgrade your plan for more.", 402)
        self._check_budget()
        jid = self.q.submit(user["id"], "summary", fid, {"fmt": fmt, "lang": lang},
                            priority=limits(user["effective_plan"])["priority"])
        return {"status": "queued", "job_id": jid}

    def _job_summary(self, job: dict, p: dict, progress) -> dict:
        f = self.db.one("SELECT * FROM files WHERE id=?", (job["file_id"],))
        user = self.acc.user(job["user_id"])
        if self.db.one("SELECT id FROM outputs WHERE file_id=? AND fmt=? AND lang=?", (f["id"], p["fmt"], p["lang"])):
            return {"cached": True}
        self._check_budget()
        progress(0.1, f"Writing {FORMATS[p['fmt']]['title'].lower()}")
        t0 = time.time()
        pro = limits(user["effective_plan"])["pro_model"]
        res = Summarizer(self.llm(pro)).run(p["fmt"], p["lang"], self._segments(f["id"]),
                                            title=Path(f["name"]).stem, duration=f["duration"])
        secs = time.time() - t0
        self.db.run("INSERT OR REPLACE INTO outputs(file_id,fmt,lang,content,model,tokens_in,tokens_out,cost,seconds,"
                    "created) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (f["id"], p["fmt"], p["lang"], dumps(res["data"]), res["model"], res["tokens_in"],
                     res["tokens_out"], res["cost"], secs, now()))
        self.acc.charge(user["id"], TOOL, "ai_actions", 1)
        return {"seconds": round(secs, 2), "tokens_in": res["tokens_in"], "tokens_out": res["tokens_out"],
                "cost": round(res["cost"], 6)}

    @staticmethod
    def _out(o: dict) -> dict:
        return {"fmt": o["fmt"], "lang": o["lang"], "title": FORMATS[o["fmt"]]["title"],
                "data": json.loads(o["content"]), "model": o["model"], "created": o["created"]}

    def get_output(self, user: dict, fid: str, fmt: str, lang: str) -> dict:
        self._file(user, fid)
        o = self.db.one("SELECT * FROM outputs WHERE file_id=? AND fmt=? AND lang=?", (fid, fmt, lang))
        if not o:
            raise UserError("Not made yet", 404)
        return self._out(o)

    # ---- files ----------------------------------------------------------------------------
    def file_info(self, user: dict, fid: str, full: bool = False) -> dict:
        f = self._file(user, fid)
        info = {k: f[k] for k in ("id", "name", "kind", "size", "duration", "pages", "source_lang", "status",
                                  "error", "created", "text_chars")}
        job = self.db.one("SELECT id,status,progress,message FROM jobs WHERE file_id=? AND type='process' "
                          "ORDER BY created DESC LIMIT 1", (fid,))
        info["job"] = job
        if full:
            t = self.db.one("SELECT * FROM transcripts WHERE file_id=?", (fid,))
            info["transcript"] = {"engine": t["engine"], "language": t["language"], "seconds": t["seconds"],
                                  "segments": json.loads(t["segments"])} if t else None
            info["outputs"] = [self._out(o) for o in self.db.all("SELECT * FROM outputs WHERE file_id=? ORDER BY "
                                                                 "created", (fid,))]
            info["jobs"] = [self.q.get(j["id"]) for j in self.db.all(
                "SELECT id FROM jobs WHERE file_id=? AND type='summary' AND status IN ('queued','running','failed') "
                "ORDER BY created", (fid,))]
        return info

    def list_files(self, user: dict, limit: int = 100) -> list[dict]:
        rows = self.db.all("SELECT id FROM files WHERE user_id=? AND deleted=0 ORDER BY created DESC LIMIT ?",
                           (user["id"], limit))
        return [self.file_info(user, r["id"]) for r in rows]

    def media_path(self, user: dict, fid: str) -> Path:
        f = self._file(user, fid)
        if f["kind"] not in ("audio", "video") or not f["path"] or not Path(f["path"]).exists():
            raise UserError("No media for this file", 404)
        return Path(f["path"])

    def delete_file(self, user: dict, fid: str) -> None:
        f = self._file(user, fid)
        for j in self.db.all("SELECT id FROM jobs WHERE file_id=? AND status IN ('queued','running')", (fid,)):
            self.q.cancel(j["id"], f["user_id"])
        if f["path"]:
            Path(f["path"]).unlink(missing_ok=True)
        self.db.run("DELETE FROM transcripts WHERE file_id=?", (fid,))
        self.db.run("DELETE FROM outputs WHERE file_id=?", (fid,))
        self.db.run("DELETE FROM chats WHERE file_id=?", (fid,))
        self.db.run("UPDATE shares SET revoked=1 WHERE file_id=?", (fid,))
        self.db.run("UPDATE files SET deleted=1, path=NULL WHERE id=?", (fid,))

    def rename_file(self, user: dict, fid: str, name: str) -> None:
        self._file(user, fid)
        self.db.run("UPDATE files SET name=? WHERE id=?", (name.strip()[:120] or "file", fid))

    # ---- share links (read-only notes page anyone with the link can open) ----------------
    def share(self, user: dict, fid: str, with_transcript: bool = False) -> dict:
        f = self._file(user, fid)
        if f["status"] != "ready":
            raise UserError("This file isn't ready yet", 409)
        row = self.db.one("SELECT token FROM shares WHERE file_id=? AND revoked=0", (fid,))
        if row:
            self.db.run("UPDATE shares SET with_transcript=? WHERE token=?", (int(with_transcript), row["token"]))
            token = row["token"]
        else:
            token = secrets.token_urlsafe(12)
            self.db.run("INSERT INTO shares(token,file_id,user_id,with_transcript,created) VALUES(?,?,?,?,?)",
                        (token, fid, f["user_id"], int(with_transcript), now()))
        return {"token": token, "url": f"{self.s.public_url.rstrip('/')}/#/s/{token}",
                "with_transcript": with_transcript}

    def unshare(self, user: dict, fid: str) -> None:
        self._file(user, fid)
        self.db.run("UPDATE shares SET revoked=1 WHERE file_id=?", (fid,))

    def share_status(self, user: dict, fid: str) -> dict | None:
        self._file(user, fid)
        row = self.db.one("SELECT token, with_transcript, views FROM shares WHERE file_id=? AND revoked=0", (fid,))
        if row:
            row["url"] = f"{self.s.public_url.rstrip('/')}/#/s/{row['token']}"
        return row

    def shared(self, token: str) -> dict:
        row = self.db.one("SELECT * FROM shares WHERE token=? AND revoked=0", (token,))
        f = self.db.one("SELECT * FROM files WHERE id=? AND deleted=0", (row["file_id"],)) if row else None
        if not f:
            raise UserError("This link doesn't work any more", 404)
        self.db.run("UPDATE shares SET views=views+1 WHERE token=?", (token,))
        out = {"name": f["name"], "kind": f["kind"], "duration": f["duration"], "pages": f["pages"],
               "outputs": [self._out(o) for o in self.db.all("SELECT * FROM outputs WHERE file_id=? ORDER BY created",
                                                             (f["id"],))], "transcript": None}
        if row["with_transcript"]:
            t = self.db.one("SELECT segments, language FROM transcripts WHERE file_id=?", (f["id"],))
            out["transcript"] = {"segments": json.loads(t["segments"]), "language": t["language"]} if t else None
        return out

    # ---- chat -----------------------------------------------------------------------------
    def chat(self, user: dict, fid: str, message: str, lang: str = "en") -> dict:
        f = self._file(user, fid)
        message = message.strip()[:2000]
        if not message:
            raise UserError("Type a question")
        if f["status"] != "ready":
            raise UserError("This file isn't ready yet", 409)
        try:
            self.acc.check(user, TOOL, "ai_actions", 1)
        except LimitError as e:
            raise UserError(str(e) + ". Upgrade your plan for more.", 402)
        self._check_budget()
        hist = self.db.all("SELECT role, content FROM chats WHERE file_id=? AND user_id=? ORDER BY id DESC LIMIT 6",
                           (fid, user["id"]))[::-1]
        pro = limits(user["effective_plan"])["pro_model"]
        try:
            r = Summarizer(self.llm(pro)).chat(message, lang if lang in LANGS else "en", self._segments(fid), hist,
                                               title=Path(f["name"]).stem)
        except LLMError as e:
            raise UserError(str(e), 502)
        self.db.run("INSERT INTO chats(file_id,user_id,role,content,created) VALUES(?,?,?,?,?)",
                    (fid, user["id"], "user", message, now()))
        self.db.run("INSERT INTO chats(file_id,user_id,role,content,refs,created,cost) VALUES(?,?,?,?,?,?,?)",
                    (fid, user["id"], "assistant", r["answer"], dumps(r["refs"]), now(), r["cost"]))
        self.acc.charge(user["id"], TOOL, "ai_actions", 1)
        return {"answer": r["answer"], "refs": r["refs"], "mode": r["mode"]}

    def chat_history(self, user: dict, fid: str) -> list[dict]:
        self._file(user, fid)
        rows = self.db.all("SELECT role, content, refs, created FROM chats WHERE file_id=? AND user_id=? ORDER BY id",
                           (fid, user["id"]))
        for r in rows:
            r["refs"] = json.loads(r["refs"]) if r["refs"] else []
        return rows

    def clear_chat(self, user: dict, fid: str) -> None:
        self._file(user, fid)
        self.db.run("DELETE FROM chats WHERE file_id=? AND user_id=?", (fid, user["id"]))

    # ---- exports --------------------------------------------------------------------------
    def export(self, user: dict, fid: str, what: str, fmt: str, lang: str = "en") -> tuple[bytes, str, str]:
        f = self._file(user, fid)
        stem = re.sub(r"[^\w\-]+", "_", Path(f["name"]).stem)[:60] or "notes"
        footer = "Made with Radixyn · radixyn.com" if limits(user["effective_plan"])["watermark"] else ""
        if what == "transcript":
            segs = self._segments(fid)
            if fmt == "srt":
                return ex.to_srt(segs).encode(), f"{stem}.srt", "application/x-subrip"
            if fmt == "vtt":
                return ex.to_vtt(segs).encode(), f"{stem}.vtt", "text/vtt"
            md = ex.transcript_markdown(segs, Path(f["name"]).stem, f["source_lang"] or "en")
        elif what == "pack":
            outs = self.db.all("SELECT * FROM outputs WHERE file_id=? AND lang=? ORDER BY created", (fid, lang))
            if not outs:
                raise UserError("Make at least one summary in this language first", 404)
            order = list(FORMATS)
            outs.sort(key=lambda o: order.index(o["fmt"]))
            parts = []
            for o in outs:
                body = ex.to_markdown(o["fmt"], json.loads(o["content"]), lang)
                parts.append(re.sub(r"(?m)^(#{1,5}) ", r"#\1 ", body))  # each part's headings one level down
            md = f"# {Path(f['name']).stem}\n\n" + "\n\n---\n\n".join(parts)
        elif what in FORMATS:
            o = self.get_output(user, fid, what, lang)
            if what == "flashcards" and fmt == "csv":
                return ex.flashcards_csv(o["data"]).encode("utf-8"), f"{stem}-flashcards.txt", "text/plain"
            md = ex.to_markdown(what, o["data"], lang)
        else:
            raise UserError("Unknown export")
        name = f"{stem}-{what}"
        if fmt == "md":
            return md.encode(), f"{name}.md", "text/markdown"
        if fmt == "txt":
            return ex.inline_plain(md).encode(), f"{name}.txt", "text/plain"
        if fmt == "pdf":
            return ex.markdown_pdf(md, footer), f"{name}.pdf", "application/pdf"
        if fmt == "docx":
            return (ex.markdown_docx(md, footer), f"{name}.docx",
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
        raise UserError("Unknown file type")

    # ---- admin ----------------------------------------------------------------------------
    def stats(self) -> dict:
        users = self.acc.db.all("SELECT plan, COUNT(*) n FROM users GROUP BY plan")
        cost = self.db.one("SELECT COUNT(*) n, COALESCE(SUM(cost),0) c, COALESCE(SUM(tokens_in),0) ti, "
                           "COALESCE(SUM(tokens_out),0) tout FROM outputs WHERE created>?", (now() - 30 * 86400,))
        asr = self.db.one("SELECT COUNT(*) n, COALESCE(SUM(f.duration),0) d, COALESCE(SUM(t.seconds),0) s FROM "
                          "transcripts t JOIN files f ON f.id=t.file_id WHERE t.created>? AND f.kind<>'doc'",
                          (now() - 30 * 86400,))
        return {"users": {u["plan"]: u["n"] for u in users}, "last_30_days": {
            "summaries": cost["n"], "ai_cost_usd": round(cost["c"], 4), "tokens_in": cost["ti"],
            "tokens_out": cost["tout"], "media_files": asr["n"], "media_minutes": round(asr["d"] / 60, 1),
            "transcribe_minutes": round(asr["s"] / 60, 1),
            "speed": round(asr["d"] / asr["s"], 2) if asr["s"] else None},
            "ai_spend_today_usd": round(self.spend_today(), 4), "daily_budget_usd": self.s.daily_ai_budget,
            "queue": self.q.pending()}

    # ---- housekeeping ---------------------------------------------------------------------
    def cleanup(self) -> int:
        old = self.db.all("SELECT id, user_id FROM files WHERE deleted=0 AND created<?",
                          (now() - self.s.keep_days * 86400,))
        for f in old:
            self.delete_file({"id": f["user_id"], "is_admin": True}, f["id"])
        for p in (self.s.data_dir / "media").glob("*"):
            if p.stat().st_mtime < time.time() - 86400:
                p.unlink(missing_ok=True)
        return len(old)

    def _cleanup_loop(self) -> None:
        while True:
            try:
                self.cleanup()
            except Exception:  # noqa: BLE001
                pass
            time.sleep(3600)
