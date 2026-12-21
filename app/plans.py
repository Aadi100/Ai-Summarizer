"""Plans and limits. Plan names are shared by every Radixyn tool; limits are per tool.

Override with RSUM_PLANS_JSON='{"pro": {"media_minutes": 900}}' (merged into the defaults).
"""
from __future__ import annotations

import json
import os

TOOL = "summarizer"

PLANS: dict[str, dict] = {
    "free": {
        "title": "Free", "price_usd": 0,
        "media_minutes": 60,      # audio/video minutes per month
        "doc_pages": 150,         # PDF/Word pages per month
        "ai_actions": 40,         # summaries, flashcards, quizzes, chat answers per month
        "max_file_mb": 100, "max_media_minutes": 30, "max_doc_pages": 60,
        "priority": 0, "watermark": True, "api": False, "pro_model": False,
    },
    "pro": {
        "title": "Pro", "price_usd": 5,
        "media_minutes": 600, "doc_pages": 2000, "ai_actions": 1000,
        "max_file_mb": 500, "max_media_minutes": 180, "max_doc_pages": 500,
        "priority": 1, "watermark": False, "api": True, "pro_model": False,
    },
    "max": {
        "title": "Max", "price_usd": 12,
        "media_minutes": 2000, "doc_pages": 8000, "ai_actions": 4000,
        "max_file_mb": 1000, "max_media_minutes": 300, "max_doc_pages": 1500,
        "priority": 2, "watermark": False, "api": True, "pro_model": True,
    },
}

_override = os.environ.get("RSUM_PLANS_JSON", "")
if _override:
    for _name, _vals in json.loads(_override).items():
        PLANS.setdefault(_name, dict(PLANS["free"])).update(_vals)

METRICS = ("media_minutes", "doc_pages", "ai_actions")


def limits(plan: str) -> dict:
    return PLANS.get(plan, PLANS["free"])
