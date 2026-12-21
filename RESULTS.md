# Results

## Round 7 (21 Dec 2026), v0.7.0: DeepSeek only
- **DeepSeek is now the only AI.** Gemini, OpenAI and Claude support was removed. Notes, quizzes, flashcards,
  mind maps and chat all go to `deepseek-flash` with thinking off; `deepseek-v4-pro` can be set for the Max plan.
  Put `DEEPSEEK_API_KEY` in `.env`.
- **Cost:** about $0.004 to $0.008 for an hour-long lecture's notes, double in DeepSeek's weekday busy hours.
  The admin cost figure counts DeepSeek's cache discount and its busy-hour price. The daily spending cap works as before.
- **Transcription stays on your server** (Whisper, free). DeepSeek can't take audio, so the optional Gemini
  transcription for Urdu was removed; Urdu uses the medium Whisper model.
- Clear messages when the key is wrong (401) or the DeepSeek balance is empty (402).
- 32 tests pass (Gemini tests replaced by DeepSeek ones). Not run against the real DeepSeek API: that needs your key.

## Round 6 (21 Dec 2026), v0.6.0: ten interface languages
- **Interface in 10 languages:** English, اردو, हिन्दी, বাংলা, العربية, Español, Français, Português,
  Bahasa Indonesia and Türkçe. A language menu sits on the landing page, the shared page and the sidebar;
  the choice is remembered, and a phone set to one of these starts in it. Urdu and Arabic turn the page
  right to left. Each language is one file in `web/locales/`, loaded only when picked, so adding another
  means adding one file (a test fails if any phrase is missing or a {placeholder} doesn't match).
- **Notes in 11 languages plus "same as the file":** the same ten plus Roman Urdu. The file's language list
  now has 20 spoken languages to pick from, or auto-detect.
- **PDFs in every script:** Hindi and Bengali letters now join properly in PDFs (HarfBuzz shaping, new Noto
  fonts), next to the Urdu and Arabic right-to-left support. Exported headings use the note's language.
- **Chat answers in the question's language,** told apart by script (Hindi, Bengali, Urdu vs Arabic, Roman Urdu).
- **AI model fix:** the old default `gemini-2.5-flash-lite` is no longer offered to new Gemini users. The default
  is now `gemini-flash-lite-latest`, and if a model is retired the app moves to the next one by itself.
  About $0.005 to $0.008 per summary of a one-hour lecture.
- Small fixes: usage numbers no longer flip in right-to-left pages; the phone header fits long language names;
  a comment after a value in `.env` is ignored.
- Checked in a real browser in Hindi, Arabic, Spanish, Bengali, Turkish and French (switching live), desktop
  and phone, with no page errors. 33 tests pass.
- Server error messages are still in English.

## Round 5 (21 Dec 2026), v0.5.0: Urdu interface
- **The whole interface in Urdu:** every button, label, message, dialog and the landing page (about 250
  phrases), with the page turning right to left: the menu moves to the right, arrows flip, the mind map
  draws from the right. A button on the landing page, the shared page and the account menu switches
  between English and اردو; the choice is remembered, and phones set to Urdu start in Urdu.
- **Notes keep their own direction:** English notes stay left to right inside the Urdu interface and Urdu
  notes stay right to left inside the English one, so a mixed class works either way.
- English words inside Urdu text use the English font, so formulas like F = ma look right.
- A test fails if any interface text is missing its Urdu translation. 30 tests pass.
- Error messages that come from the server are still in English.

## Round 4 (21 Dec 2026), v0.4.0: new design
- **Design system:** one tokens file for colours (deep green brand, warm greys), type scale, spacing,
  radius and shadows, with light and dark themes; components built only from those tokens (a test
  fails if a raw colour sneaks into the CSS). Inter for English and Noto Naskh for Urdu are served from
  your own server, so pages look the same on every phone and nothing loads from Google.
- **New screens:** a landing page with sign-in, features, how it works and pricing; an app layout with
  a sidebar (usage meters, plan, account menu) that turns into a slide-out menu on phones; a library with
  search, type filter and clear status badges; a file page with notes on the left and the video or
  audio player plus chat on the right (on phones: player, notes, then chat).
- **Better study tools:** flip cards that turn over, a quiz that marks answers and gives a score,
  a drawn mind map, chapters with play buttons, and a transcript that highlights the line being played.
  Every timestamp is a small play button.
- **Clearer states:** step-by-step progress while a file is processed, a friendly failure page,
  "make it" panels that explain each note type, toasts instead of pop-up alerts, proper dialogs for
  share, rename, delete and API keys, a WhatsApp button on the share dialog.
- **Checked in a real browser this time:** 21 screenshots of every screen on desktop (1440 px) and phone
  (390 px), light and dark, with no page errors. Fixed what they showed: phone page wider than the screen,
  notes opening in the wrong language, a cut-off search box, apostrophes in file names.
- 29 tests pass.

## Round 3 (19 Dec 2026), v0.3.0
- **Share links:** "Share notes" on a file makes a read-only link to its notes (the transcript only if the
  owner ticks it; never the uploaded file or the chat). The page ends with a "Try Radixyn Notes" button,
  so every shared link in a WhatsApp class group brings new users. Links can be stopped any time and stop
  by themselves when the file is deleted. Views are counted.
- **Install as an app:** manifest, icon and a small offline cache, so Android and iPhone can add it to the
  home screen.
- 28 tests pass; live server run with a 12-page PDF to Roman Urdu notes and quiz went through.

## Where the loop stops
The next real gains need things only you can give:
- **Your Gemini key and a few real lectures** (English and Urdu): to tune the prompts on real output and to
  pick between the medium Whisper model and Gemini for Urdu, by reading the results.
- **Your server:** `scripts/bench.py` gives the real transcription speed and RAM use, which decide the
  plan limits and how many uploads can run at once.
- **Real users:** whether the free limits (60 minutes, 150 pages, 40 AI outputs a month) and the $5 and
  $12 prices are right.
- **A Paddle or Gumroad account:** to test a real payment end to end in the sandbox.

## Round 2 (19 Dec 2026), v0.2.0
- **Long Urdu audio in the cloud:** Gemini transcription now cuts audio into 15-minute pieces and joins the
  timestamps, so there's no 2-hour limit. Tested with a 22-minute file and a fake Gemini: 3 pieces, times
  line up within 2 seconds. Handles "MM:SS" times as well as seconds.
- **Daily spending cap:** `RSUM_DAILY_AI_BUDGET` counts summaries, chat answers and cloud transcription;
  when reached, new AI work waits until the next day. Admin stats show today's spend.
- **Free-plan abuse:** the same Gmail inbox can't open a second free account with dots or "+" tricks,
  and one network can open 5 accounts a day (`RSUM_SIGNUPS_PER_IP_DAY`).
- **Urdu or Roman Urdu questions on English files (and the reverse):** chat first asks the AI for search
  words in the file's language (about $0.00005), then searches. Before, these questions found nothing in
  long files.
- **Long lectures:** notes, Q&A, quiz and flashcards get more room to write for long sources (Urdu gets
  more, since it needs about twice the tokens), so long notes aren't cut off.
- Clearer message when the AI refuses a file's content. Uploading with no formats picked now really makes
  none (before, it made the two defaults).
- Admin section on the Account page (users, AI spend, transcription speed, queue).
- 27 tests pass.

# Round 1 (19 Dec 2026)

## What works (tested here)
- 22 automated tests pass: accounts and shared sign-in tokens, API keys, monthly limits, Paddle signature
  check and events, Gumroad pings (including paying before signing up), audio/video conversion, PDF/Word/
  subtitle reading, all 8 note formats in English/Urdu/Roman Urdu with the mock AI, long-file handling,
  JSON repair, chat (whole file or keyword search), exports, access between users, the HTTP API.
- A live server run (uvicorn, worker threads, mock AI and mock speech to text) went through sign-up,
  upload of a 10-minute audio file, transcript, three Urdu outputs, chat and a study-pack PDF.
- Urdu PDF export checked by eye: letters join correctly, lines run right to left, English words and
  formulas inside Urdu lines stay in the right order.

## Timing on this build machine (4 CPU cores)
| Step | Time |
|---|---|
| 1-hour video → 16 kHz audio for Whisper | 10.1 s |
| 1-hour video → small Opus file for cloud transcription | 26.9 s |
| 300-page text PDF read | 0.5 s |
| Urdu notes to PDF (440 bullet points) | 0.8 s |
| Urdu notes to Word | 0.4 s |

## Not measured here
- **Whisper transcription speed:** this build machine can't download the Whisper model (Hugging Face is
  blocked here), so the numbers in SETUP.md are estimates from the faster-whisper benchmark.
  Run `scripts/bench.py` on your server for the real number.
- **Real AI quality and cost:** tests use a mock AI. Expected cost on Gemini 2.5 Flash-Lite ($0.10 per
  million input tokens, $0.40 per million output tokens): about $0.0015 to $0.003 per output for an
  hour-long lecture, so $3 covers roughly 1,000 to 2,000 outputs.
- The web page wasn't opened in a real browser here (no browser on this machine); its JavaScript passes a
  syntax check and the server serves it.

## Choices made
- Whisper small for English, medium for Urdu, int8, batching on; Hindi detection mapped to Urdu so Urdu
  speech comes out in Urdu script; optional Gemini cloud transcription for better Urdu.
- Files up to about 150,000 tokens (about 10 hours of speech) go to the AI in one piece; longer ones are
  split, noted part by part, then combined.
- Chat sends the whole file when it's under 30,000 tokens, else the 12 best-matching passages.
- Free plan: 60 audio/video minutes, 150 pages and 40 AI outputs/answers a month, PDF footer
  "Made with Radixyn". Pro $5: 600 min, 2,000 pages, 1,000 AI. Max $12: 2,000 min, 8,000 pages, 4,000 AI,
  better model if `RSUM_LLM_MODEL_PRO` is set, API on both paid plans.
