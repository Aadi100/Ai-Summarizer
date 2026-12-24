#!/usr/bin/env bash
# Simple deploy for an Ubuntu VPS. Run it from inside the project folder on the server.
#
#   bash deploy/deploy.sh            first install, and every update later
#   bash deploy/deploy.sh nginx notes.example.com     add the website address (nginx), run once
#   bash deploy/deploy.sh logs | status | restart | rollback
#
# Uses PORT (default 8020), runs as the user who runs this script, and never touches other apps.
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_USER="$(id -un)"
PORT="${PORT:-8020}"
SERVICE="ai-summarizer"
cd "$APP_DIR"

health() {
  for _ in $(seq 1 30); do
    if curl -fsS "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1; then
      echo "OK: app is answering on port $PORT"; curl -s "http://127.0.0.1:$PORT/api/health"; echo; return 0
    fi
    sleep 2
  done
  echo "NOT answering. Check: journalctl -u $SERVICE -n 50"; return 1
}

case "${1:-deploy}" in
  deploy)
    command -v ffmpeg >/dev/null && command -v git >/dev/null && command -v tesseract >/dev/null \
      && command -v pdftoppm >/dev/null && python3 -c "import venv" 2>/dev/null || {
      echo ">> installing python3-venv, ffmpeg, git and OCR tools for scanned PDFs (needs sudo)"
      sudo apt-get update -y && sudo apt-get install -y python3-venv ffmpeg git curl \
        tesseract-ocr tesseract-ocr-eng tesseract-ocr-urd poppler-utils
    }
    if [ -d .git ]; then echo ">> git pull"; git pull --ff-only; fi
    [ -d .venv ] || python3 -m venv .venv
    .venv/bin/pip install -q -r requirements.txt
    if [ ! -f .env ]; then
      cp deploy/env.example .env && chmod 600 .env
      echo "Created .env. Fill it in (nano .env), then run this script again."; exit 0
    fi
    chmod 600 .env
    echo ">> installing the service (needs sudo)"
    sed -e "s#__DIR__#$APP_DIR#g" -e "s#__USER__#$APP_USER#g" -e "s#__PORT__#$PORT#g" \
        deploy/ai-summarizer.service | sudo tee "/etc/systemd/system/$SERVICE.service" >/dev/null
    sudo systemctl daemon-reload
    sudo systemctl enable "$SERVICE" >/dev/null 2>&1
    sudo systemctl restart "$SERVICE"
    health
    ;;
  nginx)
    DOMAIN="${2:?usage: bash deploy/deploy.sh nginx notes.example.com}"
    sed -e "s#__DOMAIN__#$DOMAIN#g" -e "s#__PORT__#$PORT#g" deploy/nginx-site.conf \
      | sudo tee "/etc/nginx/sites-available/$SERVICE" >/dev/null
    sudo ln -sf "/etc/nginx/sites-available/$SERVICE" "/etc/nginx/sites-enabled/$SERVICE"
    if sudo nginx -t; then
      sudo systemctl reload nginx
      echo "nginx reloaded. For https run: sudo apt install -y certbot python3-certbot-nginx && sudo certbot --nginx -d $DOMAIN"
    else
      sudo rm -f "/etc/nginx/sites-enabled/$SERVICE"
      echo "nginx test failed, the new site was removed again. Nothing else was changed."; exit 1
    fi
    ;;
  logs)     journalctl -u "$SERVICE" -f ;;
  status)   systemctl status "$SERVICE" --no-pager; health ;;
  restart)  sudo systemctl restart "$SERVICE"; health ;;
  rollback)
    git log --oneline -5
    git checkout HEAD~1 && .venv/bin/pip install -q -r requirements.txt && sudo systemctl restart "$SERVICE" && health
    echo "Rolled back one commit. To go forward again: git checkout main && bash deploy/deploy.sh"
    ;;
  *) echo "unknown command: $1"; exit 1 ;;
esac
