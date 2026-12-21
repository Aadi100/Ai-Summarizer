# Radixyn Notes (summarizer)

Upload a video, audio recording, PDF, Word, PowerPoint or text file and get notes in **11 languages** (English, Urdu, Roman Urdu, Hindi, Bengali, Arabic, Spanish,
French, Portuguese, Indonesian, Turkish): short summary, detailed notes, key points, chapters, flashcards, exam questions with answers,
a multiple-choice quiz and a mind map, plus a chat that answers from the file with clickable timestamps.
Notes can be shared with a read-only link (good for class groups, and every shared page invites the reader
to try Radixyn), and the site installs on a phone like an app.
Setup: [SETUP.md](SETUP.md) (on a Windows PC: double-click `start_windows.bat`). Results and timing: [RESULTS.md](RESULTS.md).

Only files the user uploads are processed. There is no downloading from YouTube or other sites, on purpose.

```
app/
  main.py         web API (FastAPI) and the web page; OpenAPI docs at /docs
  service.py      uploads, processing, summaries, chat, exports, admin stats
  accounts.py     sign-in, API keys, monthly usage, Paddle + Gumroad webhooks (shared by all Radixyn tools)
  plans.py        Free / Pro / Max limits
  jobs.py         job queue in SQLite: 1 transcription at a time, 4 AI jobs at a time, survives restarts
  ingest.py       ffmpeg audio, PDF/Word/PowerPoint/text/subtitle reading, optional OCR
  asr.py          speech to text: faster-whisper on the server CPU
  llm.py          AI text: DeepSeek only (deepseek-flash), plus a mock for tests
  summarize.py    the 8 formats, long-file handling, chat with keyword search
  export.py       PDF (Urdu/Arabic right-to-left, Hindi/Bengali shaping), Word, Markdown, text, SRT/VTT, Anki/Quizlet
  fonts/          Noto Naskh Arabic (OFL) and DejaVu Sans for PDFs
web/              the web app (plain HTML/CSS/JS, no build step, works on phones, light and dark)
  css/tokens.css  design tokens: colours, type scale, spacing, radius, shadows (light + dark)
  css/app.css     components (buttons, fields, cards, tabs, dialogs, toasts) and layouts
  fonts/          Inter and Noto Naskh Arabic (both OFL), served from your own server
  icons.svg       Lucide icons (ISC licence)
  i18n.js         language menu; loads web/locales/<code>.json (10 interface languages)
dev/ui-check/     screenshot every screen in a real browser with demo content
tests/            pytest suite with a mock AI and mock speech to text (no keys needed)
scripts/          smoke_test.py (whole server), bench.py (transcription speed on your CPU)
deploy/           systemd service and Caddy config
```

## API in one minute

```bash
KEY=rdx_...   # Account > API keys (Pro and Max)
curl -H "Authorization: Bearer $KEY" -F file=@lecture.mp3 -F out_lang=ur -F formats=short,notes \
     https://notes.radixyn.com/api/files                  # -> {"file": {"id": "f_..."}, "job_id": "j_..."}
curl -H "Authorization: Bearer $KEY" https://notes.radixyn.com/api/files/f_...          # status, transcript, outputs
curl -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
     -d '{"fmt":"quiz","lang":"en"}' https://notes.radixyn.com/api/files/f_.../outputs
curl -H "Authorization: Bearer $KEY" -o notes.pdf \
     "https://notes.radixyn.com/api/files/f_.../export?what=notes&format=pdf&lang=ur"
```
