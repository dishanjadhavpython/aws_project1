# Multiplayer Platform (FastAPI + React)

This repo contains a minimal full-stack example:

- `backend/`: FastAPI + JWT auth + WebSocket match channel
- `frontend/`: React + TypeScript + Vite (chess.com-inspired UI)

## Backend

```bash
cd backend
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Backend runs on `http://localhost:8000`.

Backend is now environment-configurable for deployment:
- `DATABASE_URL`
- `DATA_STORE` (`sqlite` or `dynamodb`)
- `JWT_SECRET_KEY`
- `CORS_ORIGINS` (comma-separated)
- `HOST` / `PORT`
- `STOCKFISH_PATH`, `STOCKFISH_THREADS`, `STOCKFISH_HASH_MB`
- DynamoDB tables when `DATA_STORE=dynamodb`:
  - `DDB_USERS_TABLE`, `DDB_MATCHES_TABLE`
  - `DDB_USERS_USERNAME_INDEX`, `DDB_USERS_EMAIL_INDEX`, `DDB_MATCHES_STATUS_INDEX`
  - `DDB_FRIEND_ROOMS_TABLE`, `DDB_WS_CONNECTIONS_TABLE`, `DDB_WS_CONNECTIONS_ROOM_INDEX`

See [`backend/.env.example`](backend/.env.example).

### Server-side Stockfish (computer mode)

The computer game now asks the backend for engine moves:

- `GET /bot/stockfish/health`
- `POST /bot/stockfish/move`

Setup requirements:

1. Install backend deps (includes `python-chess`):
```bash
cd backend
pip install -r requirements.txt
```
2. Install a Stockfish binary on your machine.
3. Optionally set `STOCKFISH_PATH` if Stockfish is not on `PATH`:
```bash
export STOCKFISH_PATH=/absolute/path/to/stockfish
```

Optional tuning:
- `STOCKFISH_THREADS` (default engine setting)
- `STOCKFISH_HASH_MB` (default engine setting)

If Stockfish is unavailable, backend returns a legal fallback move so the game loop can continue.

### Backend Docker (local or container hosting)

```bash
cd backend
docker build -t glchess-backend .
docker run --rm -p 8000:8000 \
  -e JWT_SECRET_KEY=change-me \
  -e CORS_ORIGINS=http://localhost:5173 \
  glchess-backend
```

### WebSocket endpoints used by the frontend

- `ws://localhost:8000/ws/chess/{gameId}`: friend-invite chess rooms (local FastAPI server)
- `ws://localhost:8000/ws/game/{match_id}`: legacy demo endpoint (kept for compatibility)
For AWS API Gateway WebSocket, use the stage URL in `VITE_WS_BASE_URL` and the client will pass `gameId` as a query param.

## Frontend

Prereq: install Node.js (LTS recommended), then:

```bash
cd frontend
npm install
npm run dev
```

Frontend runs on `http://localhost:5173`.

### Multiplayer WebSocket URL

The friend game flow connects to:

- `VITE_WS_BASE_URL` (preferred) or `VITE_WS_URL`
- Defaults to `ws://localhost:8000/ws`
- For API Gateway WebSocket with a custom domain, set `VITE_WS_MODE=apigw`

Computer mode backend URL:
- `VITE_API_BASE_URL` (defaults to `http://localhost:8000`)

Production env example: [`frontend/.env.production.example`](frontend/.env.production.example)

Example:

```bash
cd frontend
VITE_WS_BASE_URL=ws://localhost:8000/ws npm run dev
```

Type-check:

```bash
cd frontend
npm run typecheck
```

## AWS Deployment

Step-by-step AWS Console instructions are in:

- [`AWS_CONSOLE_DEPLOY_STEPS.txt`](AWS_CONSOLE_DEPLOY_STEPS.txt)

Serverless handlers used in Lambda:
- REST API: [`backend/app/lambda_handler.py`](backend/app/lambda_handler.py)
- WebSocket API: [`backend/app/ws_lambda.py`](backend/app/ws_lambda.py)
