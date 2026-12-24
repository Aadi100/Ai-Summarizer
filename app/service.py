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
from .asr import ASRError, make_asr
from .config import Settings
from .db import connect, many, now, one, setup_app, total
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
        self.acc = Accounts(connect(self.s.mongo_uri, self.s.accounts_db), self.s.secret_key, self.s.admins)
        self.db = connect(self.s.mongo_uri, self.s.mongo_db)
        setup_app(self.db)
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
        f = one(self.db["files"], {"id": fid, "deleted": 0})
        if not f or (f["user_id"] != user["id"] and not user.get("is_admin")):
            raise UserError("File not found", 404)
        return f

    def _segments(self, fid: str) -> list[dict]:
        t = one(self.db["transcripts"], {"file_id": fid})
        if not t:
            raise UserError("This file isn't ready yet", 409)
        return t["segments"]

    def spend_today(self) -> float:
        """AI money spent since midnight UTC (summaries + chat + cloud transcription), in USD."""
        t = time.time()
        start = t - t % 86400
        return sum(total(self.db[tbl], {"created": {"$gte": start}}, "cost") for tbl in ("outputs", "chats", "transcripts"))

    def _check_budget(self) -> None:
        if self.s.daily_ai_budget and self.spend_today() >= self.s.daily_ai_budget:
            raise UserError("Radixyn has reached today's AI limit. Please try again tomorrow.", 503)

    def usage_summary(self, user: dict) -> dict:
        lim = limits(user["effective_plan"])
        used = self.acc.usage(user["id"], TOOL)
        return {m: {"used": round(used.get(m, 0), 1), "limit": lim[m]} for m in ("media_minutes", "doc_pages",
                                                                                  "ai_actions")}

    # ---- upload ---------------------------------------------------------------------------
    def upload_photos(self, user: dict, items: list, source_lang: str = "auto", out_lang: str = "en",
                      formats: list[str] | None = None) -> dict:
        """One or several photos become one scanned PDF (one page per photo), read with OCR like any scan."""
        try:
            name, pdf = ingest.photos_to_pdf(items)
        except ingest.IngestError as e:
            raise UserError(str(e))
        if not ingest.ocr_available():
            raise UserError("Photos need text recognition (OCR), which isn't set up on the server yet.", 503)
        return self.upload(user, name, pdf, source_lang, out_lang, formats)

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
        active = self.db["jobs"].count_documents({"user_id": user["id"], "type": "process",
                                                  "status": {"$in": ["queued", "running"]}})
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
        self.db["files"].insert_one({
            "id": fid, "user_id": user["id"], "name": name, "kind": kind, "ext": ext, "size": size, "path": str(dest),
            "media_path": None, "duration": duration, "pages": None, "source_lang": source_lang, "status": "queued",
            "error": None, "text_chars": 0, "sha256": h.hexdigest(), "created": now(), "deleted": 0})
        jid = self.q.submit(user["id"], "process", fid, {"source_lang": source_lang, "out_lang": out_lang,
                                                         "formats": formats}, priority=lim["priority"])
        return {"file": self.file_info(user, fid), "job_id": jid}

    # ---- processing job -------------------------------------------------------------------
    def _job_process(self, job: dict, p: dict, progress) -> dict:
        f = one(self.db["files"], {"id": job["file_id"]})
        user = self.acc.user(f["user_id"])
        lim = limits(user["effective_plan"])
        self.db["files"].update_one({"id": f["id"]}, {"$set": {"status": "processing"}})
        t0 = time.time()
        path = Path(f["path"])
        pages = None
        asr_cost = 0.0
        # Same file uploaded again by the same person: reuse the transcript, no new charge.
        same = [x["id"] for x in self.db["files"].find(
            {"sha256": f["sha256"], "user_id": f["user_id"], "id": {"$ne": f["id"]}, "source_lang": f["source_lang"]},
            {"_id": 0, "id": 1})]
        twin = one(self.db["transcripts"], {"file_id": {"$in": same}}) if same else None
        if twin:
            self.db["transcripts"].replace_one({"file_id": f["id"]}, {
                "file_id": f["id"], "engine": twin["engine"] + " (reused)", "language": twin["language"],
                "segments": twin["segments"], "text": twin["text"], "seconds": 0, "created": now(), "cost": 0},
                upsert=True)
            segs = twin["segments"]
            lang, engine = twin["language"], twin["engine"] + " (reused)"
            pages = (one(self.db["files"], {"sha256": f["sha256"], "pages": {"$ne": None}}) or {}).get("pages")
        elif f["kind"] in ("audio", "video"):
            if self.asr is None:
                raise ASRError("Speech to text isn't set up on the server")
            progress(0.01, "Preparing audio")
            asr = self.asr
            audio = ingest.to_wav16k(path, self.s.data_dir / "media" / f"{f['id']}.wav", self.s.ffmpeg_timeout)
            try:
                res = asr.transcribe(audio, f["source_lang"], f["duration"] or 0, progress)
            finally:
                audio.unlink(missing_ok=True)
            segs, lang, engine = res["segments"], res["language"], res["engine"]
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
                    # pages that already have real text keep it; only the scanned pages are read with OCR
                    ocr = ingest.ocr_pdf(path, lang=ingest.ocr_lang(f["source_lang"]),
                                         skip_pages={s["page"] for s in segs},
                                         progress=lambda fr: progress(0.2 + 0.6 * fr, "Reading scanned pages"))
                    if ocr:
                        segs = sorted(segs + ocr, key=lambda s: s["page"])
                    elif not segs:
                        raise ingest.IngestError(
                            "This PDF is scanned images with no text. Scanned PDFs need OCR, which isn't set up on "
                            "the server yet." if ocr is None else
                            "No readable text was found in this scanned PDF. Try a clearer scan.")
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
            self.db["transcripts"].replace_one({"file_id": f["id"]}, {
                "file_id": f["id"], "engine": engine, "language": lang, "segments": segs, "text": text,
                "seconds": secs, "created": now(), "cost": asr_cost}, upsert=True)
        self.db["files"].update_one({"id": f["id"]}, {"$set": {
            "status": "ready", "pages": pages, "text_chars": len(text), "source_lang": lang or f["source_lang"]}})
        for fmt in p.get("formats", []):
            try:
                self.request_output(user, f["id"], fmt, p.get("out_lang", "en"))
            except UserError:
                break  # out of AI actions: the file is still ready; the user sees the limit when they ask
        return {"seconds": round(secs, 2), "segments": len(segs), "engine": engine, "language": lang}

    def _job_failed(self, job: dict, p: dict, msg: str) -> None:
        if job["type"] == "process":
            self.db["files"].update_one({"id": job["file_id"]}, {"$set": {"status": "failed", "error": msg[:500]}})

    # ---- summaries ------------------------------------------------------------------------
    def request_output(self, user: dict, fid: str, fmt: str, lang: str) -> dict:
        if fmt not in FORMATS:
            raise UserError("Unknown format")
        if lang not in OUT_LANGS:
            raise UserError("Unknown language")
        f = self._file(user, fid)
        if f["status"] != "ready":
            raise UserError("This file isn't ready yet", 409)
        out = one(self.db["outputs"], {"file_id": fid, "fmt": fmt, "lang": lang})
        if out:
            return {"status": "done", "output": self._out(out)}
        running = one(self.db["jobs"], {"file_id": fid, "type": "summary", "status": {"$in": ["queued", "running"]},
                                        "params.fmt": fmt, "params.lang": lang})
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
        f = one(self.db["files"], {"id": job["file_id"]})
        user = self.acc.user(job["user_id"])
        if one(self.db["outputs"], {"file_id": f["id"], "fmt": p["fmt"], "lang": p["lang"]}):
            return {"cached": True}
        self._check_budget()
        progress(0.1, f"Writing {FORMATS[p['fmt']]['title'].lower()}")
        t0 = time.time()
        pro = limits(user["effective_plan"])["pro_model"]
        res = Summarizer(self.llm(pro)).run(p["fmt"], p["lang"], self._segments(f["id"]),
                                            title=Path(f["name"]).stem, duration=f["duration"])
        secs = time.time() - t0
        self.db["outputs"].replace_one({"file_id": f["id"], "fmt": p["fmt"], "lang": p["lang"]}, {
            "file_id": f["id"], "fmt": p["fmt"], "lang": p["lang"], "content": res["data"], "model": res["model"],
            "tokens_in": res["tokens_in"], "tokens_out": res["tokens_out"], "cost": res["cost"], "seconds": secs,
            "created": now()}, upsert=True)
        self.acc.charge(user["id"], TOOL, "ai_actions", 1)
        return {"seconds": round(secs, 2), "tokens_in": res["tokens_in"], "tokens_out": res["tokens_out"],
                "cost": round(res["cost"], 6)}

    @staticmethod
    def _out(o: dict) -> dict:
        return {"fmt": o["fmt"], "lang": o["lang"], "title": FORMATS[o["fmt"]]["title"],
                "data": o["content"], "model": o["model"], "created": o["created"]}

    def get_output(self, user: dict, fid: str, fmt: str, lang: str) -> dict:
        self._file(user, fid)
        o = one(self.db["outputs"], {"file_id": fid, "fmt": fmt, "lang": lang})
        if not o:
            raise UserError("Not made yet", 404)
        return self._out(o)

    # ---- files ----------------------------------------------------------------------------
    def file_info(self, user: dict, fid: str, full: bool = False) -> dict:
        f = self._file(user, fid)
        info = {k: f[k] for k in ("id", "name", "kind", "size", "duration", "pages", "source_lang", "status",
                                  "error", "created", "text_chars")}
        job = self.db["jobs"].find_one({"file_id": fid, "type": "process"},
                                       {"_id": 0, "id": 1, "status": 1, "progress": 1, "message": 1},
                                       sort=[("created", -1)])
        info["job"] = job
        if full:
            t = one(self.db["transcripts"], {"file_id": fid})
            info["transcript"] = {"engine": t["engine"], "language": t["language"], "seconds": t["seconds"],
                                  "segments": t["segments"]} if t else None
            info["outputs"] = [self._out(o) for o in many(self.db["outputs"], {"file_id": fid}, [("created", 1)])]
            info["jobs"] = [self.q.get(j["id"]) for j in many(
                self.db["jobs"], {"file_id": fid, "type": "summary", "status": {"$in": ["queued", "running", "failed"]}},
                [("created", 1)])]
        return info

    def list_files(self, user: dict, limit: int = 100) -> list[dict]:
        rows = many(self.db["files"], {"user_id": user["id"], "deleted": 0}, [("created", -1)], limit)
        return [self.file_info(user, r["id"]) for r in rows]

    def media_path(self, user: dict, fid: str) -> Path:
        f = self._file(user, fid)
        if f["kind"] not in ("audio", "video") or not f["path"] or not Path(f["path"]).exists():
            raise UserError("No media for this file", 404)
        return Path(f["path"])

    def delete_file(self, user: dict, fid: str) -> None:
        f = self._file(user, fid)
        for j in many(self.db["jobs"], {"file_id": fid, "status": {"$in": ["queued", "running"]}}):
            self.q.cancel(j["id"], f["user_id"])
        if f["path"]:
            Path(f["path"]).unlink(missing_ok=True)
        for col in ("transcripts", "outputs", "chats"):
            self.db[col].delete_many({"file_id": fid})
        self.db["shares"].update_many({"file_id": fid}, {"$set": {"revoked": 1}})
        self.db["files"].update_one({"id": fid}, {"$set": {"deleted": 1, "path": None}})

    def rename_file(self, user: dict, fid: str, name: str) -> None:
        self._file(user, fid)
        self.db["files"].update_one({"id": fid}, {"$set": {"name": name.strip()[:120] or "file"}})

    # ---- share links (read-only notes page anyone with the link can open) ----------------
    def share(self, user: dict, fid: str, with_transcript: bool = False) -> dict:
        f = self._file(user, fid)
        if f["status"] != "ready":
            raise UserError("This file isn't ready yet", 409)
        row = one(self.db["shares"], {"file_id": fid, "revoked": 0})
        if row:
            self.db["shares"].update_one({"token": row["token"]}, {"$set": {"with_transcript": int(with_transcript)}})
            token = row["token"]
        else:
            token = secrets.token_urlsafe(12)
            self.db["shares"].insert_one({"token": token, "file_id": fid, "user_id": f["user_id"],
                                          "with_transcript": int(with_transcript), "views": 0, "created": now(),
                                          "revoked": 0})
        return {"token": token, "url": f"{self.s.public_url.rstrip('/')}/#/s/{token}",
                "with_transcript": with_transcript}

    def unshare(self, user: dict, fid: str) -> None:
        self._file(user, fid)
        self.db["shares"].update_many({"file_id": fid}, {"$set": {"revoked": 1}})

    def share_status(self, user: dict, fid: str) -> dict | None:
        self._file(user, fid)
        row = self.db["shares"].find_one({"file_id": fid, "revoked": 0},
                                         {"_id": 0, "token": 1, "with_transcript": 1, "views": 1})
        if row:
            row["url"] = f"{self.s.public_url.rstrip('/')}/#/s/{row['token']}"
        return row

    def shared(self, token: str) -> dict:
        row = one(self.db["shares"], {"token": token, "revoked": 0})
        f = one(self.db["files"], {"id": row["file_id"], "deleted": 0}) if row else None
        if not f:
            raise UserError("This link doesn't work any more", 404)
        self.db["shares"].update_one({"token": token}, {"$inc": {"views": 1}})
        out = {"name": f["name"], "kind": f["kind"], "duration": f["duration"], "pages": f["pages"],
               "outputs": [self._out(o) for o in many(self.db["outputs"], {"file_id": f["id"]}, [("created", 1)])],
               "transcript": None}
        if row["with_transcript"]:
            t = one(self.db["transcripts"], {"file_id": f["id"]})
            out["transcript"] = {"segments": t["segments"], "language": t["language"]} if t else None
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
        hist = list(self.db["chats"].find({"file_id": fid, "user_id": user["id"]}, {"_id": 0, "role": 1, "content": 1})
                    .sort([("created", -1), ("_id", -1)]).limit(6))[::-1]
        pro = limits(user["effective_plan"])["pro_model"]
        try:
            r = Summarizer(self.llm(pro)).chat(message, lang if lang in LANGS else "en", self._segments(fid), hist,
                                               title=Path(f["name"]).stem)
        except LLMError as e:
            raise UserError(str(e), 502)
        self.db["chats"].insert_one({"file_id": fid, "user_id": user["id"], "role": "user", "content": message,
                                     "refs": None, "created": now(), "cost": 0})
        self.db["chats"].insert_one({"file_id": fid, "user_id": user["id"], "role": "assistant", "content": r["answer"],
                                     "refs": r["refs"], "created": now(), "cost": r["cost"]})
        self.acc.charge(user["id"], TOOL, "ai_actions", 1)
        return {"answer": r["answer"], "refs": r["refs"], "mode": r["mode"]}

    def chat_history(self, user: dict, fid: str) -> list[dict]:
        self._file(user, fid)
        rows = list(self.db["chats"].find({"file_id": fid, "user_id": user["id"]},
                                          {"_id": 0, "role": 1, "content": 1, "refs": 1, "created": 1})
                    .sort([("created", 1), ("_id", 1)]))
        for r in rows:
            r["refs"] = r["refs"] or []
        return rows

    def export_text(self, user: dict, fid: str, content: str, fmt: str, title: str = "") -> tuple[bytes, str, str]:
        """Download one chat answer (Markdown, may contain tables) as PDF, Word, Markdown, text or CSV."""
        f = self._file(user, fid)
        md = (content or "").strip()[:100_000]
        if not md:
            raise UserError("Nothing to download")
        stem = re.sub(r"[^\w\-]+", "_", Path(f["name"]).stem)[:60] or "answer"
        footer = "Made with Radixyn · radixyn.com" if limits(user["effective_plan"])["watermark"] else ""
        name = f"{stem}-answer"
        if fmt == "md":
            return md.encode(), f"{name}.md", "text/markdown"
        if fmt == "txt":
            return ex.inline_plain(md).encode(), f"{name}.txt", "text/plain"
        if fmt == "csv":
            if not ex.md_tables(md):
                raise UserError("This answer has no table to save as CSV")
            return ex.tables_csv(md).encode("utf-8"), f"{name}.csv", "text/csv"
        if fmt == "pdf":
            return ex.markdown_pdf(md, footer), f"{name}.pdf", "application/pdf"
        if fmt == "docx":
            return (ex.markdown_docx(md, footer), f"{name}.docx",
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
        raise UserError("Unknown file type")

    def clear_chat(self, user: dict, fid: str) -> None:
        self._file(user, fid)
        self.db["chats"].delete_many({"file_id": fid, "user_id": user["id"]})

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
            outs = many(self.db["outputs"], {"file_id": fid, "lang": lang}, [("created", 1)])
            if not outs:
                raise UserError("Make at least one summary in this language first", 404)
            order = list(FORMATS)
            outs.sort(key=lambda o: order.index(o["fmt"]))
            parts = []
            for o in outs:
                body = ex.to_markdown(o["fmt"], o["content"], lang)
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
        since = now() - 30 * 86400
        users = list(self.acc.db["users"].aggregate([{"$group": {"_id": "$plan", "n": {"$sum": 1}}}]))
        c = list(self.db["outputs"].aggregate([
            {"$match": {"created": {"$gt": since}}},
            {"$group": {"_id": None, "n": {"$sum": 1}, "c": {"$sum": "$cost"}, "ti": {"$sum": "$tokens_in"},
                        "tout": {"$sum": "$tokens_out"}}}]))
        cost = c[0] if c else {"n": 0, "c": 0, "ti": 0, "tout": 0}
        a = list(self.db["transcripts"].aggregate([
            {"$match": {"created": {"$gt": since}}},
            {"$lookup": {"from": "files", "localField": "file_id", "foreignField": "id", "as": "f"}},
            {"$unwind": "$f"}, {"$match": {"f.kind": {"$ne": "doc"}}},
            {"$group": {"_id": None, "n": {"$sum": 1}, "d": {"$sum": "$f.duration"}, "s": {"$sum": "$seconds"}}}]))
        asr = a[0] if a else {"n": 0, "d": 0, "s": 0}
        return {"users": {u["_id"]: u["n"] for u in users}, "last_30_days": {
            "summaries": cost["n"], "ai_cost_usd": round(cost["c"], 4), "tokens_in": cost["ti"],
            "tokens_out": cost["tout"], "media_files": asr["n"], "media_minutes": round(asr["d"] / 60, 1),
            "transcribe_minutes": round(asr["s"] / 60, 1),
            "speed": round(asr["d"] / asr["s"], 2) if asr["s"] else None},
            "ai_spend_today_usd": round(self.spend_today(), 4), "daily_budget_usd": self.s.daily_ai_budget,
            "queue": self.q.pending()}

    # ---- housekeeping ---------------------------------------------------------------------
    def cleanup(self) -> int:
        old = many(self.db["files"], {"deleted": 0, "created": {"$lt": now() - self.s.keep_days * 86400}})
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
