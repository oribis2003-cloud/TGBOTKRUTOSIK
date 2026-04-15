# TGBOTKRUTOSIK

Telegram-first AI bot with three core modes:

- `Чат` — everyday assistant with web search, image generation and voice replies
- `История` — realistic life-story mode with sessions and continuity
- `Музыка` — instrumental and song generation with Qwen-assisted prompt/lyrics planning

## Stack

- Python 3.11+
- aiogram 3
- aiohttp
- SQLAlchemy + SQLite
- Fireworks (`Qwen 3.6 Plus`)
- xAI (`Grok`)
- KIE / WaveSpeed (images, music, fallback TTS)
- Cartesia (primary TTS)

## Local Run

1. Create and fill `.env`
2. Install deps:

```powershell
pip install -r requirements.txt
```

3. Start:

```powershell
python main.py
```

## Railway Deploy

Railway uses:

- `railway.toml`
- `.python-version` (`3.11`)
- web healthcheck: `/health`
- start command: `python main.py`

### Before first deploy

1. Copy `.env.example` to `.env`
2. Fill at least:
   - `TG_BOT_TOKEN`
   - `OWNER_ID`
   - `WEBAPP_BASE_URL`
   - `WEBAPP_SECRET`
3. Make sure `WEBAPP_SECRET` is not left as the default dev value
4. Commit and push the project to GitHub

### Git Push

```powershell
git add .
git commit -m "Prepare project for Railway deploy"
git push origin main
```

### Railway from GitHub

1. Create a new Railway project
2. Choose `Deploy from GitHub repo`
3. Select this repository
4. Add the environment variables from `.env.example` into Railway Variables
5. After the first deploy, copy your Railway domain and set:

```text
WEBAPP_BASE_URL=https://your-app.up.railway.app
KIE_CALLBACK_URL=https://your-app.up.railway.app/kie-callback
```

6. Redeploy after updating the public domain

### Required env vars

- `TG_BOT_TOKEN`
- `OWNER_ID`
- `XAI_API_KEY`
- `FIREWORKS_API_KEY`
- `KIE_API_KEY`
- `CARTESIA_API_KEY`
- `CARTESIA_VOICE_ID`
- `WEBAPP_BASE_URL`
- `WEBAPP_SECRET`

### Optional env vars

- `DATABASE_URL`
- `APP_HOST`
- `APP_PORT`
- `GROK_MODEL`
- `GROK_WEB_MODEL`
- `QWEN_MODEL`
- `IMAGE_BACKEND_MODEL`
- `IMAGE_BACKEND_MODEL_NANO`
- `MUSIC_BACKEND_MODEL`
- `TTS_BACKEND_MODEL`
- `TTS_BACKEND_VOICE_MODEL`
- `VOICE_DEFAULT_ID`
- `KIE_CALLBACK_URL`

## Notes

- Telegram Web App buttons require `https`, so local `http://127.0.0.1` links are hidden automatically.
- SQLite works for first deploys, but for long-term persistence Railway Postgres is a better next step.
- Railway filesystem is ephemeral, so local SQLite is acceptable only for early testing and small demos.
