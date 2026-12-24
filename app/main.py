"""HTTP API and web app. Run: uvicorn app.main:app --host 0.0.0.0 --port 8010"""
from __future__ import annotations

import hmac
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Body, Depends, FastAPI, File, Form, Header, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .accounts import AuthError, LimitError
from .ingest import IMG_EXT
from .plans import PLANS, TOOL, limits
from .service import Service, UserError
from .summarize import FORMATS, LANG_NAMES, SOURCE_NAMES

WEB = Path(__file__).resolve().parent.parent / "web"


def create_app(svc: Service | None = None) -> FastAPI:
    state = {"svc": svc}

    @asynccontextmanager
    async def lifespan(_app):
        if state["svc"] is None:
            state["svc"] = Service()  # starts the workers
        yield
        state["svc"].q.stop()

    # No public API docs: /docs, /redoc and /openapi.json would list every route to anyone.
    app = FastAPI(title="Summarizer", version=__version__, lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)

    def S() -> Service:
        if state["svc"] is None:
            state["svc"] = Service()
        return state["svc"]

    @app.exception_handler(UserError)
    async def _user_error(_, e: UserError):
        return JSONResponse({"error": e.user_message}, status_code=e.status)

    @app.exception_handler(AuthError)
    async def _auth_error(_, e: AuthError):
        return JSONResponse({"error": str(e)}, status_code=401)

    @app.exception_handler(LimitError)
    async def _limit_error(_, e: LimitError):
        return JSONResponse({"error": str(e) + ". Upgrade your plan for more."}, status_code=402)

    def user(request: Request, authorization: str = Header(default="")) -> dict:
        tok = authorization[7:].strip() if authorization.lower().startswith("bearer ") else ""
        tok = tok or request.cookies.get("rdx_token", "")
        if not tok:
            raise AuthError("Please sign in")
        if tok.startswith("rdx_"):
            u = S().acc.user_for_key(tok)
            if not limits(u["effective_plan"])["api"]:
                raise UserError("API access is part of the Pro and Max plans", 402)
            return u
        return S().acc.read_token(tok)

    def admin(u: dict = Depends(user)) -> dict:
        if not u["is_admin"]:
            raise UserError("Admins only", 403)
        return u

    PRIVATE = ("pw_hash", "email_canon", "token_version", "plan_source", "billing_ref")

    def public_user(u: dict) -> dict:
        """What the browser may see about an account (no hashes, billing references or internals)."""
        return {k: v for k, v in u.items() if k not in PRIVATE}

    def _set_cookie(resp: Response, token: str):
        s = S().s
        resp.set_cookie("rdx_token", token, max_age=30 * 86400, httponly=True, samesite="lax",
                        secure=s.public_url.startswith("https"), domain=s.cookie_domain or None)

    # ---- accounts -------------------------------------------------------------------------
    signups: dict[str, list[float]] = {}

    @app.post("/api/auth/signup")
    def signup(request: Request, response: Response, email: str = Body(...), password: str = Body(...),
               name: str = Body("")):
        if not S().s.allow_signup:
            raise UserError("New sign-ups are closed for now", 403)
        # Behind Caddy/nginx the real address is in X-Forwarded-For (first entry, set by the proxy).
        ip = (request.headers.get("x-forwarded-for", "").split(",")[0].strip()
              or (request.client.host if request.client else "?"))
        import time as _t
        recent = [t for t in signups.get(ip, []) if t > _t.time() - 86400]
        if len(recent) >= S().s.signups_per_ip_day:
            raise UserError("Too many new accounts from this network today. Try again tomorrow.", 429)
        u = S().acc.signup(email, password, name)
        signups[ip] = recent + [_t.time()]
        tok = S().acc.make_token(u["id"])
        _set_cookie(response, tok)
        return {"user": public_user(u), "token": tok}

    @app.post("/api/auth/login")
    def login(response: Response, email: str = Body(...), password: str = Body(...)):
        u = S().acc.login(email, password)
        tok = S().acc.make_token(u["id"])
        _set_cookie(response, tok)
        return {"user": public_user(u), "token": tok}

    @app.post("/api/auth/logout")
    def logout(response: Response):
        response.delete_cookie("rdx_token", domain=S().s.cookie_domain or None)
        return {"ok": True}

    @app.post("/api/auth/password")
    def password(old: str = Body(...), new: str = Body(...), u: dict = Depends(user)):
        S().acc.change_password(u["id"], old, new)
        return {"ok": True}

    @app.get("/api/me")
    def me(u: dict = Depends(user)):
        return {"user": public_user(u), "plan": limits(u["effective_plan"]), "usage": S().usage_summary(u)}

    @app.get("/api/keys")
    def keys(u: dict = Depends(user)):
        return S().acc.list_keys(u["id"])

    @app.post("/api/keys")
    def new_key(name: str = Body("", embed=True), u: dict = Depends(user)):
        return {"key": S().acc.create_key(u["id"], name), "note": "Copy it now; it won't be shown again."}

    @app.delete("/api/keys/{kid}")
    def del_key(kid: int, u: dict = Depends(user)):
        S().acc.revoke_key(u["id"], kid)
        return {"ok": True}

    # ---- files ----------------------------------------------------------------------------
    @app.get("/api/options")
    def options():
        return {"formats": {k: v["title"] for k, v in FORMATS.items()},
                "languages": LANG_NAMES,
                "source_languages": SOURCE_NAMES,
                "plans": PLANS}

    @app.post("/api/files")
    def upload(file: list[UploadFile] = File(...), source_lang: str = Form("auto"), out_lang: str = Form("en"),
               formats: str = Form("short,notes"), u: dict = Depends(user)):
        fl = [x.strip() for x in formats.split(",") if x.strip()]
        photos = [f for f in file if Path(f.filename or "").suffix.lower() in IMG_EXT]
        if photos and len(photos) == len(file):
            return S().upload_photos(u, [(f.filename or "photo", f.file) for f in photos], source_lang, out_lang, fl)
        if len(file) != 1:
            raise UserError("Send photos together, or other files one at a time.")
        return S().upload(u, file[0].filename or "file", file[0].file, source_lang, out_lang, fl)

    @app.get("/api/files")
    def files(u: dict = Depends(user)):
        return S().list_files(u)

    @app.get("/api/files/{fid}")
    def file(fid: str, u: dict = Depends(user)):
        return S().file_info(u, fid, full=True)

    @app.patch("/api/files/{fid}")
    def rename(fid: str, name: str = Body(..., embed=True), u: dict = Depends(user)):
        S().rename_file(u, fid, name)
        return {"ok": True}

    @app.delete("/api/files/{fid}")
    def delete(fid: str, u: dict = Depends(user)):
        S().delete_file(u, fid)
        return {"ok": True}

    @app.get("/api/files/{fid}/media")
    def media(fid: str, u: dict = Depends(user)):
        return FileResponse(S().media_path(u, fid))

    @app.post("/api/files/{fid}/outputs")
    def make_output(fid: str, fmt: str = Body(...), lang: str = Body("en"), u: dict = Depends(user)):
        return S().request_output(u, fid, fmt, lang)

    @app.get("/api/files/{fid}/outputs/{fmt}")
    def get_output(fid: str, fmt: str, lang: str = "en", u: dict = Depends(user)):
        return S().get_output(u, fid, fmt, lang)

    @app.get("/api/files/{fid}/chat")
    def chat_history(fid: str, u: dict = Depends(user)):
        return S().chat_history(u, fid)

    @app.post("/api/files/{fid}/chat")
    def chat(fid: str, message: str = Body(...), lang: str = Body("en"), u: dict = Depends(user)):
        return S().chat(u, fid, message, lang)

    @app.post("/api/files/{fid}/chat/export")
    def chat_export(fid: str, content: str = Body(...), format: str = Body("pdf"), u: dict = Depends(user)):
        data, name, mime = S().export_text(u, fid, content, format)
        return Response(data, media_type=mime, headers={"Content-Disposition": f"attachment; filename=\"{name}\""})

    @app.delete("/api/files/{fid}/chat")
    def chat_clear(fid: str, u: dict = Depends(user)):
        S().clear_chat(u, fid)
        return {"ok": True}

    @app.get("/api/files/{fid}/export")
    def export(fid: str, what: str = "notes", format: str = "pdf", lang: str = "en", u: dict = Depends(user)):
        data, name, mime = S().export(u, fid, what, format, lang)
        return Response(data, media_type=mime,
                        headers={"Content-Disposition": f"attachment; filename=\"{name}\""})

    @app.get("/api/files/{fid}/share")
    def share_get(fid: str, u: dict = Depends(user)):
        return {"share": S().share_status(u, fid)}

    @app.post("/api/files/{fid}/share")
    def share(fid: str, with_transcript: bool = Body(False, embed=True), u: dict = Depends(user)):
        return S().share(u, fid, with_transcript)

    @app.delete("/api/files/{fid}/share")
    def unshare(fid: str, u: dict = Depends(user)):
        S().unshare(u, fid)
        return {"ok": True}

    @app.get("/api/shared/{token}")
    def shared(token: str):
        return S().shared(token)

    @app.get("/api/jobs/{jid}")
    def job(jid: str, u: dict = Depends(user)):
        j = S().q.get(jid)
        if not j or (j["user_id"] != u["id"] and not u["is_admin"]):
            raise UserError("Job not found", 404)
        return j

    @app.post("/api/jobs/{jid}/cancel")
    def cancel(jid: str, u: dict = Depends(user)):
        return {"cancelled": S().q.cancel(jid, u["id"])}

    # ---- billing --------------------------------------------------------------------------
    @app.get("/api/billing")
    def billing(u: dict = Depends(user)):
        s = S().s
        return {"plan": u["effective_plan"], "until": u["plan_until"], "source": u["plan_source"],
                "paddle": {"token": s.paddle_client_token, "env": s.paddle_env,
                           "prices": {"pro": s.paddle_price_pro, "max": s.paddle_price_max}}
                if s.paddle_client_token else None,
                "gumroad": {"pro": s.gumroad_url_pro, "max": s.gumroad_url_max}
                if (s.gumroad_url_pro or s.gumroad_url_max) else None}

    @app.post("/billing/paddle")
    async def paddle(request: Request, paddle_signature: str = Header(default="")):
        s = S().s
        raw = await request.body()
        if not s.paddle_webhook_secret or not S().acc.verify_paddle(raw, paddle_signature, s.paddle_webhook_secret):
            return JSONResponse({"error": "bad signature"}, status_code=401)
        prices = {p: n for n, p in (("pro", s.paddle_price_pro), ("max", s.paddle_price_max)) if p}
        return {"result": S().acc.paddle_event(json.loads(raw), prices)}

    @app.post("/billing/gumroad/{secret}")
    async def gumroad(secret: str, request: Request):
        s = S().s
        if not s.gumroad_secret or not hmac.compare_digest(secret, s.gumroad_secret):
            return JSONResponse({"error": "not found"}, status_code=404)
        form = dict(await request.form())
        products = {p: n for n, p in (("pro", s.gumroad_product_pro), ("max", s.gumroad_product_max)) if p}
        return {"result": S().acc.gumroad_event(form, products)}

    # ---- admin + health -------------------------------------------------------------------
    @app.get("/api/health")
    def health():
        return {"ok": True}  # public: nothing about models, queue or versions

    @app.get("/api/admin/status")
    def status(_: dict = Depends(admin)):
        return S().health()

    @app.get("/api/admin/stats")
    def stats(_: dict = Depends(admin)):
        return S().stats()

    @app.post("/api/admin/plan")
    def admin_plan(email: str = Body(...), plan: str = Body(...), days: int = Body(31), _: dict = Depends(admin)):
        row = S().acc.db["users"].find_one({"email": email.strip().lower()}, {"_id": 0, "id": 1})
        if not row or plan not in PLANS:
            raise UserError("No such user or plan", 404)
        import time as _t
        S().acc.set_plan(row["id"], plan, _t.time() + days * 86400 if plan != "free" else None, "admin")
        return {"ok": True}

    if WEB.exists():
        app.mount("/", StaticFiles(directory=str(WEB), html=True), name="web")
    return app


if os.environ.get("RSUM_NO_APP") != "1":
    from .config import load_dotenv

    load_dotenv()
    app = create_app()
else:
    app = None
