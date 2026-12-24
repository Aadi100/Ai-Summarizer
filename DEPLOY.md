# Deploy on a VPS (Ubuntu)

1. Make the folder and get the code:
   ```bash
   mkdir -p ~/ai-summarizer && cd ~/ai-summarizer
   git clone https://github.com/Aadi100/Ai-Summarizer.git .
   ```
2. First run. It installs what is needed and creates `.env`, then stops:
   ```bash
   bash deploy/deploy.sh
   nano .env        # fill in the keys (see deploy/env.example)
   ```
3. Run it again. It installs the service on port 8020 and checks health:
   ```bash
   bash deploy/deploy.sh
   ```
4. Website address (nginx) and https. Point the domain's A record at the server first:
   ```bash
   bash deploy/deploy.sh nginx notes.example.com
   sudo apt install -y certbot python3-certbot-nginx && sudo certbot --nginx -d notes.example.com
   ```

Update later: `bash deploy/deploy.sh` (pulls, installs, restarts, checks health).
Other commands: `logs`, `status`, `restart`, `rollback`. A different port: `PORT=8030 bash deploy/deploy.sh`.
Database: use a MongoDB Atlas string in `MONGODB_URI` and allow the server's IP in Atlas Network Access.
