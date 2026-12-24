"""Settings from environment variables (prefix RSUM_). Shared account settings use RADIXYN_."""
from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path


def load_dotenv(path: str = ".env") -> None:
    """Read KEY=value lines from .env (if present) without overriding real environment variables."""
    p = Path(os.environ.get("RSUM_ENV_FILE", path))
    if not p.is_file():
        return
    for line in p.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.strip()
        if v[:1] in "\"'" and v[:1] and v.endswith(v[:1]) and len(v) > 1:
            v = v[1:-1]
        else:
            v = v.split(" #", 1)[0].split("\t#", 1)[0].strip()  # inline comment: KEY=value  # note
        if v:
            os.environ.setdefault(k.strip(), v)


def _env(name: str, default: str = "") -> str:
    return os.environ.get(f"RSUM_{name}", default)


def _shared(name: str, default: str = "") -> str:
    # Settings shared by all Radixyn tools (one login and one plan across tools).
    return os.environ.get(f"RADIXYN_{name}", default)


@dataclass
class Settings:
    data_dir: Path = field(default_factory=lambda: Path(_env("DATA_DIR", "./data")).resolve())
    # MongoDB: a local server, or Atlas (mongodb+srv://...). Just change MONGODB_URI to switch.
    mongo_uri: str = field(default_factory=lambda: os.environ.get("MONGODB_URI", "mongodb://localhost:27017"))
    mongo_db: str = field(default_factory=lambda: _env("MONGO_DB", "radixyn_notes"))
    # One accounts database for every Radixyn tool: same MongoDB database name and same RADIXYN_SECRET everywhere.
    accounts_db: str = field(default_factory=lambda: _shared("ACCOUNTS_DB", "radixyn_accounts"))
    secret_key: str = field(default_factory=lambda: _shared("SECRET", ""))
    cookie_domain: str = field(default_factory=lambda: _shared("COOKIE_DOMAIN", ""))  # e.g. .radixyn.com
    public_url: str = field(default_factory=lambda: _env("PUBLIC_URL", "http://localhost:8010"))

    # AI providers. "auto" picks the first one that has a key; tests force "mock".
    llm_provider: str = field(default_factory=lambda: _env("LLM_PROVIDER", "auto"))  # deepseek|mock (auto = deepseek when a key is set)
    llm_model: str = field(default_factory=lambda: _env("LLM_MODEL", ""))
    llm_model_pro: str = field(default_factory=lambda: _env("LLM_MODEL_PRO", ""))   # e.g. deepseek-v4-pro for the Max plan
    deepseek_key: str = field(default_factory=lambda: os.environ.get("DEEPSEEK_API_KEY", ""))
    deepseek_base_url: str = field(default_factory=lambda: _env("DEEPSEEK_BASE_URL", "https://api.deepseek.com"))
    llm_timeout: float = field(default_factory=lambda: float(_env("LLM_TIMEOUT", "120")))

    asr_provider: str = field(default_factory=lambda: _env("ASR_PROVIDER", "auto"))  # whisper|mock|none (runs on your server)
    asr_model: str = field(default_factory=lambda: _env("ASR_MODEL", "small"))
    asr_model_urdu: str = field(default_factory=lambda: _env("ASR_MODEL_URDU", "medium"))
    asr_threads: int = field(default_factory=lambda: int(_env("ASR_THREADS", "0")))  # 0 = all cores
    asr_batch: int = field(default_factory=lambda: int(_env("ASR_BATCH", "8")))      # 0 = no batching (less RAM)
    asr_beam: int = field(default_factory=lambda: int(_env("ASR_BEAM", "1")))

    daily_ai_budget: float = field(default_factory=lambda: float(_env("DAILY_AI_BUDGET", "0")))  # USD, 0 = no cap
    signups_per_ip_day: int = field(default_factory=lambda: int(_env("SIGNUPS_PER_IP_DAY", "5")))
    worker_threads: int = field(default_factory=lambda: int(_env("WORKERS", "1")))
    max_upload_mb: int = field(default_factory=lambda: int(_env("MAX_UPLOAD_MB", "500")))
    keep_days: int = field(default_factory=lambda: int(_env("KEEP_DAYS", "30")))
    ffmpeg_timeout: int = field(default_factory=lambda: int(_env("FFMPEG_TIMEOUT", "900")))
    allow_signup: bool = field(default_factory=lambda: _env("ALLOW_SIGNUP", "1") == "1")
    admin_emails: str = field(default_factory=lambda: _env("ADMIN_EMAILS", ""))

    # Billing
    paddle_webhook_secret: str = field(default_factory=lambda: _shared("PADDLE_WEBHOOK_SECRET", ""))
    paddle_price_pro: str = field(default_factory=lambda: _shared("PADDLE_PRICE_PRO", ""))
    paddle_price_max: str = field(default_factory=lambda: _shared("PADDLE_PRICE_MAX", ""))
    paddle_client_token: str = field(default_factory=lambda: _shared("PADDLE_CLIENT_TOKEN", ""))
    paddle_env: str = field(default_factory=lambda: _shared("PADDLE_ENV", "sandbox"))
    gumroad_secret: str = field(default_factory=lambda: _shared("GUMROAD_SECRET", ""))
    gumroad_product_pro: str = field(default_factory=lambda: _shared("GUMROAD_PRODUCT_PRO", ""))
    gumroad_product_max: str = field(default_factory=lambda: _shared("GUMROAD_PRODUCT_MAX", ""))
    gumroad_url_pro: str = field(default_factory=lambda: _shared("GUMROAD_URL_PRO", ""))
    gumroad_url_max: str = field(default_factory=lambda: _shared("GUMROAD_URL_MAX", ""))

    def __post_init__(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        for sub in ("uploads", "media", "exports"):
            (self.data_dir / sub).mkdir(exist_ok=True)
        if not self.secret_key:
            p = self.data_dir / "radixyn-secret.key"
            if p.exists():
                self.secret_key = p.read_text().strip()
            else:
                self.secret_key = secrets.token_hex(32)
                p.write_text(self.secret_key)
                os.chmod(p, 0o600)

    @property
    def admins(self) -> set[str]:
        return {e.strip().lower() for e in self.admin_emails.split(",") if e.strip()}
