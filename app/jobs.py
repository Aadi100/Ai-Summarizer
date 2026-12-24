"""A small job queue stored in MongoDB, with two worker pools:
"cpu" for transcription (one at a time by default, it uses every core) and "io" for AI calls (several at once).
Jobs survive restarts: anything left 'running' is put back in the queue on start.
"""
from __future__ import annotations

import json
import secrets
import threading
import time
import traceback
from typing import Callable

from pymongo.database import Database

from .db import DESCENDING, ReturnDocument, many, now, one

POOL_OF = {"process": "cpu", "summary": "io"}
MAX_ATTEMPTS = 3


class Cancelled(Exception):
    pass


class JobQueue:
    def __init__(self, db: Database, handlers: dict[str, Callable], cpu_workers: int = 1, io_workers: int = 4):
        self.db = db
        self.handlers = handlers
        self.sizes = {"cpu": cpu_workers, "io": io_workers}
        self._stop = threading.Event()
        self._wake = {"cpu": threading.Event(), "io": threading.Event()}
        self.threads: list[threading.Thread] = []

    # ---- public ---------------------------------------------------------------------------
    def submit(self, user_id: int, jtype: str, file_id: str | None, params: dict, priority: int = 0) -> str:
        jid = "j_" + secrets.token_hex(8)
        self.db["jobs"].insert_one({"id": jid, "user_id": user_id, "file_id": file_id, "type": jtype, "params": params,
                                    "status": "queued", "progress": 0, "message": "", "result": None,
                                    "priority": priority, "attempts": 0, "created": now(), "started": None,
                                    "finished": None})
        self._wake[POOL_OF.get(jtype, "io")].set()
        return jid

    def get(self, jid: str) -> dict | None:
        j = one(self.db["jobs"], {"id": jid})
        if j:
            j["params"] = j.get("params") or {}
            if j["status"] == "queued":
                j["position"] = self.position(j)
        return j

    def position(self, j: dict) -> int:
        pool_types = [t for t, p in POOL_OF.items() if p == POOL_OF.get(j["type"], "io")]
        n = self.db["jobs"].count_documents({"status": "queued", "type": {"$in": pool_types}, "$or": [
            {"priority": {"$gt": j["priority"]}}, {"priority": j["priority"], "created": {"$lt": j["created"]}}]})
        return n + 1

    def cancel(self, jid: str, user_id: int) -> bool:
        r = self.db["jobs"].update_one({"id": jid, "user_id": user_id, "status": {"$in": ["queued", "running"]}},
                                       {"$set": {"status": "cancelled", "finished": now()}})
        return r.modified_count > 0

    def progress(self, jid: str, frac: float, msg: str = "") -> None:
        st = one(self.db["jobs"], {"id": jid})
        if st and st["status"] == "cancelled":
            raise Cancelled()
        self.db["jobs"].update_one({"id": jid}, {"$set": {"progress": round(frac, 3), "message": msg[:200]}})

    def pending(self) -> dict:
        rows = self.db["jobs"].aggregate([
            {"$match": {"status": {"$in": ["queued", "running"]}}},
            {"$group": {"_id": {"type": "$type", "status": "$status"}, "n": {"$sum": 1}}}])
        return {f"{r['_id']['type']}:{r['_id']['status']}": r["n"] for r in rows}

    # ---- workers --------------------------------------------------------------------------
    def start(self) -> None:
        self.db["jobs"].update_many({"status": "running"}, {"$set": {"status": "queued"}, "$inc": {"attempts": 1}})
        self.db["jobs"].update_many({"status": "queued", "attempts": {"$gte": MAX_ATTEMPTS}},
                                    {"$set": {"status": "failed", "message": "Stopped too many times"}})
        for pool, n in self.sizes.items():
            for i in range(n):
                t = threading.Thread(target=self._loop, args=(pool,), name=f"rsum-{pool}-{i}", daemon=True)
                t.start()
                self.threads.append(t)

    def stop(self) -> None:
        self._stop.set()
        for e in self._wake.values():
            e.set()

    def _claim(self, pool: str) -> dict | None:
        types = [t for t, p in POOL_OF.items() if p == pool]
        # one atomic step: two workers can never claim the same job
        return self.db["jobs"].find_one_and_update(
            {"status": "queued", "type": {"$in": types}},
            {"$set": {"status": "running", "started": now(), "message": "Starting"}},
            projection={"_id": 0}, sort=[("priority", DESCENDING), ("created", 1)],
            return_document=ReturnDocument.AFTER)

    def run_one(self, pool: str) -> bool:
        """Claim and run a single job. Returns False when the queue is empty (used by tests)."""
        j = self._claim(pool)
        if not j:
            return False
        params = j.get("params") or {}
        try:
            result = self.handlers[j["type"]](j, params, lambda f, m="": self.progress(j["id"], f, m))
            self.db["jobs"].update_one({"id": j["id"], "status": "running"}, {"$set": {
                "status": "done", "progress": 1, "message": "Done", "result": result or {}, "finished": now()}})
        except Cancelled:
            pass
        except Exception as e:  # noqa: BLE001
            msg = getattr(e, "user_message", None) or str(e) or e.__class__.__name__
            self.db["jobs"].update_one({"id": j["id"]}, {"$set": {"status": "failed", "message": msg[:500],
                                                                  "finished": now()}})
            if not getattr(e, "user_message", None) and e.__class__.__module__ not in ("app.ingest", "app.llm"):
                traceback.print_exc()
            hook = self.handlers.get("on_fail")
            if hook:
                hook(j, params, msg)
        return True

    def _loop(self, pool: str) -> None:
        while not self._stop.is_set():
            try:
                worked = self.run_one(pool)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
                worked = False
            if not worked:
                self._wake[pool].wait(2.0)
                self._wake[pool].clear()
        time.sleep(0)
