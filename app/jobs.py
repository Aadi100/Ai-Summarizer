"""A small job queue stored in SQLite, with two worker pools:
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

from .db import DB, dumps, now

POOL_OF = {"process": "cpu", "summary": "io"}
MAX_ATTEMPTS = 3


class Cancelled(Exception):
    pass


class JobQueue:
    def __init__(self, db: DB, handlers: dict[str, Callable], cpu_workers: int = 1, io_workers: int = 4):
        self.db = db
        self.handlers = handlers
        self.sizes = {"cpu": cpu_workers, "io": io_workers}
        self._stop = threading.Event()
        self._wake = {"cpu": threading.Event(), "io": threading.Event()}
        self.threads: list[threading.Thread] = []

    # ---- public ---------------------------------------------------------------------------
    def submit(self, user_id: int, jtype: str, file_id: str | None, params: dict, priority: int = 0) -> str:
        jid = "j_" + secrets.token_hex(8)
        self.db.run("INSERT INTO jobs(id,user_id,file_id,type,params,priority,created) VALUES(?,?,?,?,?,?,?)",
                    (jid, user_id, file_id, jtype, dumps(params), priority, now()))
        self._wake[POOL_OF.get(jtype, "io")].set()
        return jid

    def get(self, jid: str) -> dict | None:
        j = self.db.one("SELECT * FROM jobs WHERE id=?", (jid,))
        if j:
            j["params"] = json.loads(j["params"] or "{}")
            j["result"] = json.loads(j["result"]) if j["result"] else None
            if j["status"] == "queued":
                j["position"] = self.position(j)
        return j

    def position(self, j: dict) -> int:
        pool_types = [t for t, p in POOL_OF.items() if p == POOL_OF.get(j["type"], "io")]
        q = ",".join("?" * len(pool_types))
        r = self.db.one(f"SELECT COUNT(*) n FROM jobs WHERE status='queued' AND type IN ({q}) AND "
                        f"(priority>? OR (priority=? AND created<?))",
                        (*pool_types, j["priority"], j["priority"], j["created"]))
        return r["n"] + 1

    def cancel(self, jid: str, user_id: int) -> bool:
        return self.db.run("UPDATE jobs SET status='cancelled', finished=? WHERE id=? AND user_id=? AND "
                           "status IN ('queued','running')", (now(), jid, user_id)) > 0

    def progress(self, jid: str, frac: float, msg: str = "") -> None:
        st = self.db.one("SELECT status FROM jobs WHERE id=?", (jid,))
        if st and st["status"] == "cancelled":
            raise Cancelled()
        self.db.run("UPDATE jobs SET progress=?, message=? WHERE id=?", (round(frac, 3), msg[:200], jid))

    def pending(self) -> dict:
        rows = self.db.all("SELECT type, status, COUNT(*) n FROM jobs WHERE status IN ('queued','running') "
                           "GROUP BY type, status")
        return {f"{r['type']}:{r['status']}": r["n"] for r in rows}

    # ---- workers --------------------------------------------------------------------------
    def start(self) -> None:
        self.db.run("UPDATE jobs SET status='queued', attempts=attempts+1 WHERE status='running'")
        self.db.run("UPDATE jobs SET status='failed', message='Stopped too many times' WHERE status='queued' "
                    "AND attempts>=?", (MAX_ATTEMPTS,))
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
        q = ",".join("?" * len(types))

        def fn(c):
            row = c.execute(f"SELECT * FROM jobs WHERE status='queued' AND type IN ({q}) "
                            f"ORDER BY priority DESC, created LIMIT 1", types).fetchone()
            if not row:
                return None
            c.execute("UPDATE jobs SET status='running', started=?, message='Starting' WHERE id=?", (now(), row["id"]))
            return dict(row)
        return self.db.tx(fn)

    def run_one(self, pool: str) -> bool:
        """Claim and run a single job. Returns False when the queue is empty (used by tests)."""
        j = self._claim(pool)
        if not j:
            return False
        params = json.loads(j["params"] or "{}")
        try:
            result = self.handlers[j["type"]](j, params, lambda f, m="": self.progress(j["id"], f, m))
            self.db.run("UPDATE jobs SET status='done', progress=1, message='Done', result=?, finished=? "
                        "WHERE id=? AND status='running'", (dumps(result or {}), now(), j["id"]))
        except Cancelled:
            pass
        except Exception as e:  # noqa: BLE001
            msg = getattr(e, "user_message", None) or str(e) or e.__class__.__name__
            self.db.run("UPDATE jobs SET status='failed', message=?, finished=? WHERE id=?",
                        (msg[:500], now(), j["id"]))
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
