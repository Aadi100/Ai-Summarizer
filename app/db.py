"""MongoDB helpers (pymongo). One MongoClient is shared; it is thread-safe, so the web server and
the job workers use the same handle.

Point MONGODB_URI at a local server (mongodb://localhost:27017) or at Atlas (mongodb+srv://...).
"""
from __future__ import annotations

import time
from typing import Any

from pymongo import ASCENDING, DESCENDING, MongoClient, ReturnDocument
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError, PyMongoError

__all__ = ["ASCENDING", "DESCENDING", "ReturnDocument", "DuplicateKeyError", "connect", "next_id", "now",
           "setup_accounts", "setup_app"]

NO_ID = {"_id": 0}


def connect(uri: str, name: str) -> Database:
    """Open the database and check the server answers, so a wrong URI fails at start with a clear message."""
    client = MongoClient(uri, serverSelectionTimeoutMS=5000, tz_aware=False)
    try:
        client.admin.command("ping")
    except PyMongoError as e:
        raise RuntimeError(f"Cannot reach MongoDB at {uri.split('@')[-1]}: {e}") from e
    return client[name]


def now() -> float:
    return time.time()


def next_id(db: Database, name: str) -> int:
    """Auto-increment integer id (users and API keys keep small integer ids, as tokens carry them)."""
    return db["counters"].find_one_and_update({"_id": name}, {"$inc": {"n": 1}}, upsert=True,
                                              return_document=ReturnDocument.AFTER)["n"]


def one(col, flt: dict, sort: list | None = None) -> dict | None:
    return col.find_one(flt, NO_ID, sort=sort)


def many(col, flt: dict, sort: list | None = None, limit: int = 0) -> list[dict]:
    cur = col.find(flt, NO_ID)
    if sort:
        cur = cur.sort(sort)
    if limit:
        cur = cur.limit(limit)
    return list(cur)


def total(col, match: dict, field: str) -> float:
    """Sum of one numeric field over the documents matching `match`."""
    r = list(col.aggregate([{"$match": match}, {"$group": {"_id": None, "s": {"$sum": f"${field}"}}}]))
    return r[0]["s"] if r else 0


def setup_accounts(db: Database) -> None:
    db["users"].create_index("id", unique=True)
    db["users"].create_index("email", unique=True)
    db["users"].create_index("email_canon")
    db["api_keys"].create_index("id", unique=True)
    db["api_keys"].create_index("key_hash", unique=True)
    db["api_keys"].create_index("user_id")
    db["usage"].create_index([("user_id", 1), ("tool", 1), ("period", 1), ("metric", 1)], unique=True)
    db["billing_events"].create_index([("source", 1), ("event_id", 1)], unique=True)
    db["billing_events"].create_index("email")


def setup_app(db: Database) -> None:
    db["files"].create_index("id", unique=True)
    db["files"].create_index([("user_id", 1), ("created", -1)])
    db["files"].create_index("sha256")
    db["transcripts"].create_index("file_id", unique=True)
    db["jobs"].create_index("id", unique=True)
    db["jobs"].create_index([("status", 1), ("priority", -1), ("created", 1)])
    db["jobs"].create_index("file_id")
    db["outputs"].create_index([("file_id", 1), ("fmt", 1), ("lang", 1)], unique=True)
    db["shares"].create_index("token", unique=True)
    db["shares"].create_index("file_id")
    db["chats"].create_index([("file_id", 1), ("user_id", 1), ("created", 1)])
    db["extracts"].create_index("id", unique=True)
    db["extracts"].create_index([("file_id", 1), ("user_id", 1), ("created", -1)])
