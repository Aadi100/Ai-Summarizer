# Radixyn Notes: setup on your server

Your server (12 GB RAM, no GPU) is enough. Transcription runs on the CPU for free; the notes, quizzes and chat
answers are written by **DeepSeek**, the only AI the app uses (model `deepseek-flash`: about $0.004 to $0.008
for an hour-long lecture's notes). DeepSeek charges double on weekdays 06:00-09:00 and 11:00-15:00 Pakistan
time (01:00-04:00 and 06:00-10:00 UTC), so the cost shown in the admin page is higher in those hours.

PDFs in Hindi and Bengali need the `uharfbuzz` package (in requirements.txt) so letters join correctly.

## Run it on a Windows PC (to try it out)

1. Install **Python 3.11 or newer** from python.org (tick "Add python.exe to PATH" on the first screen).
2. Install **ffmpeg** for audio and video: open PowerShell and run `winget install Gyan.FFmpeg`.
3. Get the code: on github.com/Aadi100/Ai-Summarizer press **Code > Download ZIP** and unzip it, or run
   `git clone https://github.com/Aadi100/Ai-Summarizer`.
4. Double-click **start_windows.bat** in that folder. The first run installs everything (10 to 20 minutes) and
   opens Notepad: put your DeepSeek key after `DEEPSEEK_API_KEY=`, save and close Notepad.
5. Your browser opens http://localhost:8010. Make an account and upload a file. Close the black window to stop it.

The first audio file downloads the Whisper speech model (about 460 MB, 1.5 GB for Urdu), so it takes a few
extra minutes. Next time, just double-click start_windows.bat again. Your files stay in the `data` folder.

## 1. Install on the server (about 15 minutes)

Ubuntu/Debian. Needs Python 3.10+ and ffmpeg.

```bash
sudo apt update && sudo apt install -y python3-venv ffmpeg
sudo useradd -r -m -d /opt/radixyn-summarizer radixyn || true
sudo mkdir -p /srv/radixyn && sudo chown radixyn /srv/radixyn
sudo -u radixyn -H bash
cd /opt/radixyn-summarizer
unzip /path/to/radixyn-summarizer.zip -d .          # or copy the folder here
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env && nano .env                   # fill in the values (step 2)
python -m pytest -q tests 2>/dev/null || (pip install -r requirements-dev.txt && python -m pytest -q tests)
```

## 2. Settings in `.env`

- `DEEPSEEK_API_KEY`: make one at platform.deepseek.com (API keys), and top up a small balance there
  ($2 lasts hundreds of lectures). Put it only in `.env` on the server, never in chat or in git.
  `RSUM_LLM_MODEL_PRO=deepseek-v4-pro` gives Max-plan users better writing at about 3 times the price.
- `RADIXYN_SECRET`: a long random string. Make one with
  `python3 -c "import secrets;print(secrets.token_hex(32))"`.
- `MONGODB_URI`: your MongoDB server (`mongodb://localhost:27017`) or an Atlas string (`mongodb+srv://...`).
  `RSUM_MONGO_DB` is the app's database name.
- `RADIXYN_ACCOUNTS_DB=radixyn_accounts` (a MongoDB database name): put the **same** value and the same secret in the slide
  maker and WhatsApp assistant so one Radixyn account and one plan work in all three
  (details in SHARED_ACCOUNTS.md).
- `RSUM_DAILY_AI_BUDGET=0.50`: once the day's AI spend reaches 50 cents, new summaries and chat answers
  wait until tomorrow (users see a polite message). This protects your $3 while you have no paying users.
  Raise it when people pay.
- `RSUM_PUBLIC_URL`: the site's real address (for example `https://notes.radixyn.com`); share links use it.
- `RSUM_ADMIN_EMAILS`: your email. After you sign up with it, `/api/admin/stats` shows users, AI cost and
  transcription speed, and `/api/admin/plan` can give someone a plan by hand.

## 3. Run it

Try it first: `uvicorn app.main:app --host 0.0.0.0 --port 8010`, open `http://SERVER_IP:8010`, sign up,
upload a short MP3.
On the first audio file the server downloads the Whisper model from Hugging Face (small: about 460 MB;
medium for Urdu: about 1.5 GB), so the first file takes a few extra minutes.

Then run it for good with systemd and https (Caddy gets the certificate by itself):

```bash
sudo cp deploy/radixyn-notes.service /etc/systemd/system/
sudo systemctl enable --now radixyn-notes
sudo apt install -y caddy
sudo cp deploy/Caddyfile /etc/caddy/Caddyfile      # change notes.radixyn.com if you use another name
sudo systemctl reload caddy
```

Point a DNS A record for `notes.radixyn.com` to the server first. Check: `curl https://notes.radixyn.com/api/health`.

## 4. Measure your CPU (5 minutes)

```bash
. .venv/bin/activate
python scripts/bench.py some-lecture.mp3                         # English, small model
python scripts/bench.py some-urdu-lecture.mp3 --model medium --lang ur
python scripts/smoke_test.py http://127.0.0.1:8010 some-lecture.mp3 --lang ur   # whole app
```

`x10 real time` means an hour of audio takes 6 minutes. Rough guide from the faster-whisper benchmark
(small model, int8, 8 threads on an i7-12700K: 13 minutes of audio in 51 s with batching):

| Server CPU | small (English) | medium (Urdu) |
|---|---|---|
| 8 fast cores | about x15 (1 hour in 4 min) | about x5 (1 hour in 12 min) |
| 4 VPS cores | about x4-6 (1 hour in 10-15 min) | about x1.5-2 (1 hour in 30-40 min) |

These are estimates; `bench.py` gives your real number. RAM: small with batching about 3.6 GB, medium
about 5 GB. If RAM is tight next to the other tools, set `RSUM_ASR_BATCH=0` (about half the RAM, about
half the speed).

**Urdu quality.** Whisper small gets about half the words of Urdu speech wrong; medium is better and
large-v3 much better but slow on CPU (from the Urdu benchmark paper arXiv 2409.11252). For better Urdu,
keep medium (default for files marked Urdu), or set `RSUM_ASR_MODEL_URDU=large-v3-turbo` if your CPU is fast
enough (check with bench.py). DeepSeek has no audio input, so there's no cloud option for transcription.

## 5. Payments

The web app shows an **Upgrade** button. Pick one:

**Paddle** (handles tax, cards, PayPal):
1. In Paddle (start in the sandbox), make a product "Radixyn Pro" with a monthly price, and "Radixyn Max".
2. Developer tools > Authentication: make a client-side token → `RADIXYN_PADDLE_CLIENT_TOKEN`.
3. Developer tools > Notifications: new destination `https://notes.radixyn.com/billing/paddle`, events
   `transaction.completed`, `subscription.activated`, `subscription.updated`, `subscription.canceled`,
   `subscription.paused`. Copy its secret key → `RADIXYN_PADDLE_WEBHOOK_SECRET`.
4. Price ids (`pri_...`) → `RADIXYN_PADDLE_PRICE_PRO` / `_MAX`. Add your domain in Checkout settings.
5. Test with Paddle's sandbox test card, then switch `RADIXYN_PADDLE_ENV=production` and the production values.

**Gumroad** (simplest to set up):
1. Make two membership products (monthly) and note their product ids or permalinks.
2. Settings > Advanced > Ping: `https://notes.radixyn.com/billing/gumroad/<RADIXYN_GUMROAD_SECRET>`.
3. Fill `RADIXYN_GUMROAD_PRODUCT_*` and `RADIXYN_GUMROAD_URL_*`. Buyers must use the same email as their
   Radixyn account; if they pay before signing up, the plan switches on when they sign up.
   Gumroad's "test purchase" pings are ignored on purpose.

Plans and limits are in `app/plans.py` (Free $0, Pro $5, Max $12 a month by default). Change them there or
with `RSUM_PLANS_JSON`.

## 6. Day to day

- Logs: `journalctl -u radixyn-notes -f`.
- Data: `/srv/radixyn/summarizer` (database, uploads). Uploads are deleted after 30 days (`RSUM_KEEP_DAYS`).
  Back up the MongoDB databases (`mongodump`).
- Scanned PDFs: `sudo apt install -y tesseract-ocr tesseract-ocr-urd poppler-utils` turns on OCR.
- Disk: an hour of uploaded video is often 0.5-1.5 GB; 200 GB holds a lot, but watch it with `df -h`.
