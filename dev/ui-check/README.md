# UI check (for developers)

Takes screenshots of every screen (desktop, phone, dark mode) with demo content, to check the design
after changes. Needs Node 20+ and ffmpeg.

```bash
cd dev/ui-check && npm install
# make demo media once
ffmpeg -f lavfi -i sine=f=220:duration=330 -f lavfi -i color=c=0x1f2a24:size=1280x720:rate=5:duration=330 -shortest -c:v libx264 -c:a aac /tmp/lec.mp4
# ... put lec.mp4, ch.pdf, talk.m4a and scan.pdf in /tmp, then:
RSUM_DATA_DIR=/tmp/demo RSUM_ADMIN_EMAILS=aadi@radixyn.com python3 seed.py /tmp      # prints the demo file id
(cd ../.. && RSUM_DATA_DIR=/tmp/demo RSUM_LLM_PROVIDER=mock RSUM_ASR_PROVIDER=mock RSUM_WORKERS=0 \
   RSUM_ADMIN_EMAILS=aadi@radixyn.com uvicorn app.main:app --port 8012 &)
node shots.mjs <file id>        # screenshots in /tmp/rs/shots
```
