"""Accounts, sign-in tokens, API keys, usage metering and billing webhooks.

This module is tool-independent: every Radixyn tool can point RADIXYN_ACCOUNTS_DB and
RADIXYN_SECRET at the same file and secret, so one login and one plan work everywhere.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from datetime import datetime, timezone

from .db import ACCOUNTS_SCHEMA, DB, dumps, now
from .plans import PLANS, limits

TOKEN_TTL = 30 * 24 * 3600
PAID_PERIOD = 35 * 24 * 3600  # a monthly payment keeps the plan for 35 days (grace for late renewals)


class AuthError(Exception):
    pass


class LimitError(Exception):
    def __init__(self, metric: str, used: float, limit: float, plan: str):
        self.metric, self.used, self.limit, self.plan = metric, used, limit, plan
        super().__init__(f"Monthly limit reached for {metric}: {used:g} of {limit:g} on the {plan} plan")


def period(ts: float | None = None) -> str:
    return datetime.fromtimestamp(ts or time.time(), tz=timezone.utc).strftime("%Y-%m")


def canonical_email(email: str) -> str:
    """Same inbox, same account: ali.k+1@gmail.com and alik@gmail.com count as one (stops free-plan farming)."""
    local, _, domain = email.lower().partition("@")
    local = local.split("+", 1)[0]
    if domain in ("gmail.com", "googlemail.com"):
        local, domain = local.replace(".", ""), "gmail.com"
    return f"{local}@{domain}"


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


class Accounts:
    def __init__(self, path: str, secret: str, admins: set[str] | None = None):
        self.db = DB(path, ACCOUNTS_SCHEMA)
        self.db.ensure_column("users", "email_canon", "TEXT")
        self.secret = secret.encode()
        self.admins = admins or set()
        self._fails: dict[str, list[float]] = {}

    # ---- passwords -------------------------------------------------------------------
    @staticmethod
    def hash_pw(pw: str) -> str:
        salt = secrets.token_bytes(16)
        h = hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
        return f"scrypt${_b64(salt)}${_b64(h)}"

    @staticmethod
    def check_pw(pw: str, stored: str) -> bool:
        try:
            _, salt, h = stored.split("$")
            got = hashlib.scrypt(pw.encode(), salt=_unb64(salt), n=2**14, r=8, p=1, dklen=32)
            return hmac.compare_digest(got, _unb64(h))
        except Exception:
            return False

    # ---- users -----------------------------------------------------------------------
    def signup(self, email: str, pw: str, name: str = "") -> dict:
        email = email.strip().lower()
        if "@" not in email or len(email) > 200:
            raise AuthError("Enter a valid email address")
        if len(pw) < 8:
            raise AuthError("Use a password of at least 8 characters")
        canon = canonical_email(email)
        if self.db.one("SELECT id FROM users WHERE email=? OR email_canon=?", (email, canon)):
            raise AuthError("An account with this email already exists")
        uid = self.db.run("INSERT INTO users(email,pw_hash,name,created,email_canon) VALUES(?,?,?,?,?)",
                          (email, self.hash_pw(pw), name.strip()[:100], now(), canon))
        self._apply_pending_billing(email)
        return self.user(uid)

    def login(self, email: str, pw: str) -> dict:
        email = email.strip().lower()
        recent = [t for t in self._fails.get(email, []) if t > time.time() - 900]
        if len(recent) >= 8:
            raise AuthError("Too many tries. Wait 15 minutes and try again")
        u = self.db.one("SELECT * FROM users WHERE email=?", (email,))
        if not u or not self.check_pw(pw, u["pw_hash"]):
            self._fails[email] = recent + [time.time()]
            raise AuthError("Wrong email or password")
        self._fails.pop(email, None)
        return self.user(u["id"])

    def user(self, uid: int) -> dict:
        u = self.db.one("SELECT * FROM users WHERE id=?", (uid,))
        if not u:
            raise AuthError("Account not found")
        u.pop("pw_hash", None)
        u["effective_plan"] = self.effective_plan(u)
        u["is_admin"] = u["email"] in self.admins
        return u

    @staticmethod
    def effective_plan(u: dict) -> str:
        if u["plan"] != "free" and u.get("plan_until") and u["plan_until"] < now():
            return "free"
        return u["plan"] if u["plan"] in PLANS else "free"

    def set_plan(self, uid: int, plan: str, until: float | None, source: str, ref: str = "") -> None:
        self.db.run("UPDATE users SET plan=?, plan_until=?, plan_source=?, billing_ref=? WHERE id=?",
                    (plan, until, source, ref, uid))

    def change_password(self, uid: int, old: str, new: str) -> None:
        u = self.db.one("SELECT pw_hash FROM users WHERE id=?", (uid,))
        if not u or not self.check_pw(old, u["pw_hash"]):
            raise AuthError("Current password is wrong")
        if len(new) < 8:
            raise AuthError("Use a password of at least 8 characters")
        # token_version bump signs out every other device
        self.db.run("UPDATE users SET pw_hash=?, token_version=token_version+1 WHERE id=?", (self.hash_pw(new), uid))

    # ---- tokens (stateless, signed; valid across Radixyn tools sharing the secret) -----
    def make_token(self, uid: int) -> str:
        u = self.db.one("SELECT token_version FROM users WHERE id=?", (uid,))
        body = _b64(json.dumps({"u": uid, "v": u["token_version"], "e": int(time.time()) + TOKEN_TTL}).encode())
        sig = _b64(hmac.new(self.secret, body.encode(), hashlib.sha256).digest())
        return f"{body}.{sig}"

    def read_token(self, token: str) -> dict:
        try:
            body, sig = token.split(".")
            want = _b64(hmac.new(self.secret, body.encode(), hashlib.sha256).digest())
            if not hmac.compare_digest(sig, want):
                raise ValueError
            data = json.loads(_unb64(body))
        except Exception:
            raise AuthError("Please sign in again")
        if data["e"] < time.time():
            raise AuthError("Your session ended. Please sign in again")
        u = self.db.one("SELECT token_version FROM users WHERE id=?", (data["u"],))
        if not u or u["token_version"] != data["v"]:
            raise AuthError("Please sign in again")
        return self.user(data["u"])

    # ---- API keys --------------------------------------------------------------------
    def create_key(self, uid: int, name: str = "") -> str:
        raw = "rdx_" + secrets.token_urlsafe(32)
        self.db.run("INSERT INTO api_keys(user_id,key_hash,prefix,name,created) VALUES(?,?,?,?,?)",
                    (uid, hashlib.sha256(raw.encode()).hexdigest(), raw[:10], name[:60], now()))
        return raw

    def list_keys(self, uid: int) -> list[dict]:
        return self.db.all("SELECT id,prefix,name,created,last_used FROM api_keys WHERE user_id=? AND revoked=0", (uid,))

    def revoke_key(self, uid: int, key_id: int) -> None:
        self.db.run("UPDATE api_keys SET revoked=1 WHERE id=? AND user_id=?", (key_id, uid))

    def user_for_key(self, raw: str) -> dict:
        k = self.db.one("SELECT * FROM api_keys WHERE key_hash=? AND revoked=0",
                        (hashlib.sha256(raw.encode()).hexdigest(),))
        if not k:
            raise AuthError("Invalid API key")
        self.db.run("UPDATE api_keys SET last_used=? WHERE id=?", (now(), k["id"]))
        return self.user(k["user_id"])

    # ---- usage -----------------------------------------------------------------------
    def usage(self, uid: int, tool: str) -> dict:
        rows = self.db.all("SELECT metric, amount FROM usage WHERE user_id=? AND tool=? AND period=?",
                           (uid, tool, period()))
        return {r["metric"]: r["amount"] for r in rows}

    def check(self, user: dict, tool: str, metric: str, amount: float) -> None:
        lim = limits(user["effective_plan"])[metric]
        used = self.usage(user["id"], tool).get(metric, 0)
        if used + amount > lim + 1e-9:
            raise LimitError(metric, used, lim, user["effective_plan"])

    def charge(self, uid: int, tool: str, metric: str, amount: float) -> None:
        self.db.run(
            "INSERT INTO usage(user_id,tool,period,metric,amount) VALUES(?,?,?,?,?) "
            "ON CONFLICT(user_id,tool,period,metric) DO UPDATE SET amount=amount+excluded.amount",
            (uid, tool, period(), metric, amount))

    # ---- billing ---------------------------------------------------------------------
    def _record_event(self, source: str, event_id: str, kind: str, email: str, payload) -> bool:
        try:
            self.db.run("INSERT INTO billing_events(source,event_id,kind,email,payload,created) VALUES(?,?,?,?,?,?)",
                        (source, event_id, kind, (email or "").lower(), dumps(payload), now()))
            return True
        except Exception:
            return False  # duplicate delivery

    def _apply_pending_billing(self, email: str) -> None:
        """A buyer who paid before signing up gets the plan when they create the account."""
        u = self.db.one("SELECT id FROM users WHERE email=?", (email,))
        ev = self.db.one("SELECT * FROM billing_events WHERE email=? AND kind LIKE 'grant:%' ORDER BY created DESC",
                         (email,))
        if u and ev and ev["created"] > now() - PAID_PERIOD:
            self.set_plan(u["id"], ev["kind"].split(":", 1)[1], ev["created"] + PAID_PERIOD, ev["source"])

    @staticmethod
    def verify_paddle(raw: bytes, header: str, secret: str, tolerance: int = 300) -> bool:
        """Paddle Billing: header 'ts=...;h1=...', HMAC-SHA256 of 'ts:body' with the endpoint secret."""
        try:
            parts = dict(p.split("=", 1) for p in header.split(";"))
            ts, h1 = parts["ts"], parts["h1"]
            if abs(time.time() - int(ts)) > tolerance:
                return False
            want = hmac.new(secret.encode(), f"{ts}:".encode() + raw, hashlib.sha256).hexdigest()
            return hmac.compare_digest(want, h1)
        except Exception:
            return False

    def paddle_event(self, ev: dict, price_to_plan: dict[str, str]) -> str:
        etype = ev.get("event_type", "")
        data = ev.get("data") or {}
        custom = data.get("custom_data") or {}
        uid = custom.get("user_id")
        email = (custom.get("email") or "").lower()
        prices = [(i.get("price") or {}).get("id") for i in data.get("items") or []]
        plan = next((price_to_plan[p] for p in prices if p in price_to_plan), None)
        kind = "ignored"
        if etype in ("subscription.activated", "subscription.created", "subscription.updated", "subscription.resumed",
                     "transaction.completed") and plan and data.get("status", "active") in (
                "active", "trialing", "completed", "paid"):
            kind = f"grant:{plan}"
        elif etype in ("subscription.canceled", "subscription.paused"):
            kind = "end"
        if not self._record_event("paddle", ev.get("event_id") or secrets.token_hex(8), kind, email, ev):
            return "duplicate"
        user = None
        if uid:
            user = self.db.one("SELECT id FROM users WHERE id=?", (int(uid),))
        if not user and email:
            user = self.db.one("SELECT id FROM users WHERE email=?", (email,))
        if not user:
            return "no-user"
        if kind.startswith("grant:"):
            until = None
            period_end = (data.get("current_billing_period") or {}).get("ends_at")
            if period_end:
                until = datetime.fromisoformat(period_end.replace("Z", "+00:00")).timestamp() + 3 * 86400
            self.set_plan(user["id"], plan, until or now() + PAID_PERIOD, "paddle", data.get("id", ""))
        elif kind == "end":
            self.db.run("UPDATE users SET plan='free', plan_until=NULL WHERE id=? AND plan_source='paddle'",
                        (user["id"],))
        return kind

    def gumroad_event(self, form: dict, product_to_plan: dict[str, str]) -> str:
        """Gumroad Ping / resource subscription (form-encoded). Matched to the account by email."""
        email = (form.get("email") or form.get("purchaser_email") or "").strip().lower()
        product = form.get("product_id") or form.get("product_permalink") or ""
        plan = product_to_plan.get(product) or product_to_plan.get(form.get("product_permalink", ""))
        resource = form.get("resource_name", "sale")
        event_id = f"{resource}:{form.get('sale_id') or form.get('subscription_id') or secrets.token_hex(6)}"
        if resource in ("cancellation", "subscription_ended") :
            kind = "end"
        elif form.get("refunded") in ("true", True) or resource == "refund":
            kind = "end"
        elif plan and form.get("test") not in ("true", True):
            kind = f"grant:{plan}"
        else:
            kind = "ignored"
        if not self._record_event("gumroad", event_id, kind, email, form):
            return "duplicate"
        user = self.db.one("SELECT id FROM users WHERE email=?", (email,)) if email else None
        if not user:
            return "no-user"
        if kind.startswith("grant:"):
            self.set_plan(user["id"], plan, now() + PAID_PERIOD, "gumroad", form.get("sale_id", ""))
        elif kind == "end" and resource == "subscription_ended":
            self.db.run("UPDATE users SET plan='free', plan_until=NULL WHERE id=? AND plan_source='gumroad'",
                        (user["id"],))
        # a "cancellation" keeps the plan until the paid month runs out (plan_until)
        return kind
