"""Check a running server end to end: sign up, upload a file, wait, read notes, chat, download a PDF.

    python scripts/smoke_test.py http://localhost:8010 path/to/lecture.mp3 [--lang ur]

Uses a new throwaway account (smoke-<random>@example.com) each run.
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import secrets
import sys
import time
import urllib.request
import uuid
from pathlib import Path


def call(base, path, token=None, body=None, method=None, raw=False, form=None):
    headers = {}
    data = None
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if form:
        boundary = uuid.uuid4().hex
        parts = []
        for k, v in form.items():
            if isinstance(v, Path):
                ctype = mimetypes.guess_type(v.name)[0] or "application/octet-stream"
                parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"; filename="{v.name}"\r\n'
                             f"Content-Type: {ctype}\r\n\r\n".encode() + v.read_bytes() + b"\r\n")
            else:
                parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
        data = b"".join(parts) + f"--{boundary}--\r\n".encode()
        headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
    elif body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=600) as r:
        content = r.read()
    return content if raw else json.loads(content)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("base")
    ap.add_argument("file", type=Path)
    ap.add_argument("--lang", default="en", help="notes language: en, ur, roman")
    ap.add_argument("--formats", default="short,notes,flashcards")
    a = ap.parse_args()
    base = a.base.rstrip("/")
    print("health:", call(base, "/api/health"))
    email = f"smoke-{secrets.token_hex(4)}@example.com"
    tok = call(base, "/api/auth/signup", body={"email": email, "password": secrets.token_urlsafe(12)})["token"]
    t0 = time.time()
    up = call(base, "/api/files", tok, form={"file": a.file, "out_lang": a.lang, "formats": a.formats})
    fid = up["file"]["id"]
    print(f"uploaded in {time.time() - t0:.1f}s as {fid}")
    t1 = time.time()
    want = len(a.formats.split(","))
    while True:
        f = call(base, f"/api/files/{fid}", tok)
        if f["status"] == "failed":
            sys.exit("FAILED: " + str(f["error"]))
        if f["status"] == "ready" and len(f["outputs"]) >= want:
            break
        if f["status"] == "ready" and any(j["status"] == "failed" for j in f["jobs"]):
            sys.exit("A summary failed: " + "; ".join(j["message"] for j in f["jobs"] if j["status"] == "failed"))
        time.sleep(2)
    tr = f["transcript"]
    print(f"processed in {time.time() - t1:.1f}s total; transcription {tr['seconds']:.1f}s with {tr['engine']}"
          + (f" for {f['duration'] / 60:.1f} min of audio (speed x{f['duration'] / max(tr['seconds'], 0.01):.1f})"
             if f.get("duration") else ""))
    for o in f["outputs"]:
        print(f"--- {o['title']} ({o['lang']}, {o['model']})")
        print(json.dumps(o["data"], ensure_ascii=False)[:600])
    ans = call(base, f"/api/files/{fid}/chat", tok, body={"message": "What is the main point?", "lang": a.lang})
    print("chat:", ans["answer"][:300])
    pdf = call(base, f"/api/files/{fid}/export?what=pack&format=pdf&lang={a.lang}", tok, raw=True)
    out = Path(f"smoke-{fid}.pdf")
    out.write_bytes(pdf)
    print(f"study pack PDF: {out} ({len(pdf) // 1024} KB)")
    print("OK")


if __name__ == "__main__":
    main()
