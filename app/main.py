from fastapi import FastAPI, Depends, HTTPException, status, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.orm import Session
import uvicorn
import uuid
from typing import Dict, List, Optional, Any

from .database import Base, engine, get_db
from . import models
from . import schemas
from .auth import hash_password, verify_password, create_access_token, get_current_user
from .record_utils import get_value
from .stockfish_backend import StockfishBackendService
from .settings import CORS_ORIGINS, HOST, PORT, UVICORN_RELOAD, USE_DYNAMODB
from .storage import get_storage

storage = get_storage()

if not USE_DYNAMODB and engine is not None:
    Base.metadata.create_all(bind=engine)

app = FastAPI(title="Multiplayer Game Platform")

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# In-memory game state per match_id (demo only)
# For chess we model:
# - 8x8 board of piece codes, uppercase = white, lowercase = black
# - player1 is white, player2 is black
# - simple win condition: king captured (no full check/checkmate logic)
game_states: Dict[int, Dict[str, Any]] = {}
connections: Dict[int, List[WebSocket]] = {}

# Friend-link chess rooms (frontend-authoritative with PGN snapshots).
friend_rooms: Dict[str, Dict[str, Any]] = {}
stockfish_service = StockfishBackendService()


@app.on_event("shutdown")
def shutdown_stockfish():
    stockfish_service.close()


# -------- AUTH --------

@app.post("/auth/register", response_model=schemas.UserOut, status_code=status.HTTP_201_CREATED)
def register(user_in: schemas.UserCreate, db: Session | None = Depends(get_db)):
    if storage.get_user_by_username(db, user_in.username):
        raise HTTPException(status_code=400, detail="Username already taken")
    if storage.get_user_by_email(db, user_in.email):
        raise HTTPException(status_code=400, detail="Email already registered")

    user = storage.create_user(
        db,
        username=user_in.username,
        email=user_in.email,
        password_hash=hash_password(user_in.password),
    )
    return user


@app.post("/auth/login", response_model=schemas.Token)
def login(form_data: OAuth2PasswordRequestForm = Depends(), db: Session | None = Depends(get_db)):
    user = storage.get_user_by_username(db, form_data.username)
    if not user or not verify_password(form_data.password, get_value(user, "password_hash")):
        raise HTTPException(status_code=400, detail="Incorrect username or password")

    access_token = create_access_token({"sub": get_value(user, "id")})
    return {"access_token": access_token, "token_type": "bearer"}


@app.get("/users/me", response_model=schemas.UserOut)
def read_me(current_user: models.User = Depends(get_current_user)):
    return current_user


@app.get("/health")
def health():
    return {"status": "ok"}


# -------- BOT (SERVER-SIDE STOCKFISH) --------

@app.get("/bot/stockfish/health", response_model=schemas.BotHealthResponse)
def bot_stockfish_health():
    return stockfish_service.health()


@app.post("/bot/stockfish/move", response_model=schemas.BotMoveResponse)
def bot_stockfish_move(payload: schemas.BotMoveRequest):
    try:
        result = stockfish_service.get_best_move(
            fen=payload.fen,
            difficulty=payload.difficulty.value,
            movetime_ms=payload.movetime_ms,
        )
        return result
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except Exception:
        raise HTTPException(status_code=500, detail="Backend Stockfish failed to produce a move")


# -------- MATCHMAKING --------

def create_initial_chess_board() -> list[list[str]]:
    # Standard chess setup, white at bottom (higher row index)
    # We'll use row 0 as "black back rank", row 7 as "white back rank"
    empty = [""] * 8
    return [
        list("rnbqkbnr"),           # row 0 - black major pieces
        list("pppppppp"),           # row 1 - black pawns
        empty.copy(),               # rows 2–5 empty
        empty.copy(),
        empty.copy(),
        empty.copy(),
        list("PPPPPPPP"),           # row 6 - white pawns
        list("RNBQKBNR"),           # row 7 - white major pieces
    ]


def create_initial_chess_state(match: Any) -> Dict[str, Any]:
    player1_id = get_value(match, "player1_id")
    player2_id = get_value(match, "player2_id")
    return {
        "board": create_initial_chess_board(),
        "turn_player_id": player1_id,
        "turn_color": "w",  # white to move
        "winner_color": None,  # "w", "b", or "draw"
        "player1_id": player1_id,
        "player2_id": player2_id,
    }


@app.post("/matchmaking/quick", response_model=schemas.MatchOut)
def quick_match(current_user: models.User = Depends(get_current_user), db: Session | None = Depends(get_db)):
    # Try to find existing waiting match where current_user is not a player
    current_user_id = get_value(current_user, "id")
    waiting_match = storage.find_waiting_match(db, current_user_id)
    if waiting_match:
        claimed = storage.claim_match(db, get_value(waiting_match, "id"), current_user_id)
        if claimed:
            game_states[get_value(claimed, "id")] = create_initial_chess_state(claimed)
            return claimed

    # Otherwise create new waiting match
    room_code = uuid.uuid4().hex[:8]
    match = storage.create_match(db, current_user_id, room_code)
    # Pre-create state (board + white to move, but no black yet)
    game_states[get_value(match, "id")] = create_initial_chess_state(match)
    return match


@app.get("/matches/{match_id}", response_model=schemas.MatchOut)
def get_match(match_id: int, current_user: models.User = Depends(get_current_user), db: Session | None = Depends(get_db)):
    match = storage.get_match(db, match_id)
    if not match:
        raise HTTPException(status_code=404, detail="Match not found")
    # Basic access check
    current_user_id = get_value(current_user, "id")
    player1_id = get_value(match, "player1_id")
    player2_id = get_value(match, "player2_id")
    if current_user_id not in {player1_id, player2_id}:
        raise HTTPException(status_code=403, detail="Not allowed")
    return match


# -------- GAME LOGIC (CHESS – simplified) --------

def apply_move(match_id: int, player_id: int, from_x: int, from_y: int, to_x: int, to_y: int):
    state = game_states.get(match_id)
    if not state:
        raise ValueError("Game state not initialized")

    board: list[list[str]] = state["board"]
    if state.get("winner_color"):
        raise ValueError("Game already finished")

    p1_id = state.get("player1_id")
    p2_id = state.get("player2_id")
    if not p1_id:
        raise ValueError("Match not ready")
    if not p2_id:
        raise ValueError("Waiting for opponent")
    if player_id not in {p1_id, p2_id}:
        raise ValueError("You are not a player in this match")

    # Turn and color
    if state.get("turn_player_id") != player_id:
        raise ValueError("Not your turn")
    my_color = "w" if player_id == p1_id else "b"

    # Bounds
    for coord in (from_x, from_y, to_x, to_y):
        if coord < 0 or coord > 7:
            raise ValueError("Out of bounds")

    piece = board[from_y][from_x]
    if not piece:
        raise ValueError("No piece at source square")

    is_white_piece = piece.isupper()
    if my_color == "w" and not is_white_piece:
        raise ValueError("You must move your own piece")
    if my_color == "b" and is_white_piece:
        raise ValueError("You must move your own piece")

    target = board[to_y][to_x]
    if target:
        # Cannot capture your own piece
        if target.isupper() == piece.isupper():
            raise ValueError("Cannot capture your own piece")

    # NOTE: For this demo we do NOT implement full chess move legality
    # (no checks for legal moves, check, castling, en passant, etc.).
    # Any move that doesn't capture own piece is accepted.

    # Capture & simple win condition: king captured
    if target in ("k", "K"):
        state["winner_color"] = "w" if piece.isupper() else "b"

    # Move piece
    board[to_y][to_x] = piece
    board[from_y][from_x] = ""

    # Very simple pawn promotion to queen
    if piece == "P" and to_y == 0:
        board[to_y][to_x] = "Q"
    elif piece == "p" and to_y == 7:
        board[to_y][to_x] = "q"

    # Next turn
    next_player = p2_id if player_id == p1_id else p1_id
    state["turn_player_id"] = next_player
    state["turn_color"] = "w" if next_player == p1_id else "b"

    return state


# -------- WEBSOCKET --------

async def _safe_send_json(ws: WebSocket, payload: Dict[str, Any]) -> bool:
    try:
        await ws.send_json(payload)
        return True
    except Exception:
        return False


async def broadcast_state(match_id: int):
    state = game_states.get(match_id)
    if not state:
        return
    conns = connections.get(match_id, [])
    if not conns:
        return
    alive: List[WebSocket] = []
    msg = {"type": "state", "payload": state}
    for ws in conns:
        ok = await _safe_send_json(ws, msg)
        if ok:
            alive.append(ws)
    connections[match_id] = alive
    if not alive:
        connections.pop(match_id, None)


def ensure_state_from_db(match_id: int, db: Session | None) -> Dict[str, Any]:
    state = game_states.get(match_id)
    match = storage.get_match(db, match_id)
    if not match:
        raise ValueError("Match not found")

    if not state:
        state = create_initial_chess_state(match)
        game_states[match_id] = state
    else:
        # Keep board/winner, but refresh player IDs from DB
        state["player1_id"] = get_value(match, "player1_id")
        state["player2_id"] = get_value(match, "player2_id")
        if state.get("turn_player_id") is None:
            state["turn_player_id"] = get_value(match, "player1_id")
            state["turn_color"] = "w"
    return state


@app.websocket("/ws/game/{match_id}")
async def websocket_endpoint(websocket: WebSocket, match_id: int, db: Session | None = Depends(get_db)):
    await websocket.accept()
    if match_id not in connections:
        connections[match_id] = []
    connections[match_id].append(websocket)

    # Send initial state
    try:
        ensure_state_from_db(match_id, db)
        await broadcast_state(match_id)
    except Exception as e:
        await websocket.send_json({"type": "error", "message": str(e)})
        await websocket.close()
        connections.get(match_id, []).remove(websocket)
        return

    try:
        while True:
            data = await websocket.receive_json()
            if data.get("type") == "move":
                try:
                    from_x = data["from_x"]
                    from_y = data["from_y"]
                    to_x = data["to_x"]
                    to_y = data["to_y"]
                    player_id = data["player_id"]
                    new_state = apply_move(match_id, player_id, from_x, from_y, to_x, to_y)
                except Exception as e:
                    await websocket.send_json({"type": "error", "message": str(e)})
                    continue

                # Broadcast to all connections in this match
                await broadcast_state(match_id)
    except WebSocketDisconnect:
        if match_id in connections and websocket in connections[match_id]:
            connections[match_id].remove(websocket)
            if not connections[match_id]:
                connections.pop(match_id, None)


# -------- FRIEND INVITE (CHESS.JS AUTHORITATIVE) --------

def _friend_room(game_id: str) -> Dict[str, Any]:
    if game_id not in friend_rooms:
        friend_rooms[game_id] = {
            "pgn": "",
            "players": {"white": None, "black": None},  # names
            "sockets": [],  # WebSocket[]
            "ws_meta": {},  # id(ws) -> {"color": "w"/"b", "name": str}
        }
    return friend_rooms[game_id]


async def _friend_broadcast(game_id: str, payload: Dict[str, Any], exclude_ws: Optional[WebSocket] = None):
    room = friend_rooms.get(game_id)
    if not room:
        return
    alive: List[WebSocket] = []
    for ws in room["sockets"]:
        if exclude_ws is not None and ws is exclude_ws:
            alive.append(ws)
            continue
        ok = await _safe_send_json(ws, payload)
        if ok:
            alive.append(ws)
    room["sockets"] = alive


async def _friend_presence(game_id: str):
    room = friend_rooms.get(game_id)
    if not room:
        return
    players = {
        "white": room["players"].get("white"),
        "black": room["players"].get("black"),
    }
    status = "ready" if players["white"] and players["black"] else "waiting"
    await _friend_broadcast(game_id, {"type": "presence", "players": players, "status": status})


@app.websocket("/ws/chess/{game_id}")
async def websocket_friend_chess(websocket: WebSocket, game_id: str):
    await websocket.accept()
    room = _friend_room(game_id)
    room["sockets"].append(websocket)

    try:
        while True:
            data = await websocket.receive_json()
            msg_type = data.get("type")

            if msg_type == "join":
                name = str(data.get("name") or "Guest")[:32]
                meta = room["ws_meta"].get(id(websocket))
                if not meta:
                    if room["players"]["white"] is None:
                        color = "w"
                        room["players"]["white"] = name
                    elif room["players"]["black"] is None:
                        color = "b"
                        room["players"]["black"] = name
                    else:
                        await websocket.send_json({"type": "error", "message": "Room is full"})
                        continue
                    room["ws_meta"][id(websocket)] = {"color": color, "name": name}
                else:
                    color = meta["color"]
                    name = meta["name"]

                players = {
                    "white": room["players"].get("white"),
                    "black": room["players"].get("black"),
                }
                await websocket.send_json(
                    {
                        "type": "welcome",
                        "you": {"name": name, "color": color},
                        "players": players,
                        "pgn": room.get("pgn", ""),
                    }
                )
                await _friend_presence(game_id)
                continue

            if msg_type == "move":
                meta = room["ws_meta"].get(id(websocket))
                if not meta:
                    await websocket.send_json({"type": "error", "message": "Join first"})
                    continue
                uci = str(data.get("uci") or "")
                pgn = str(data.get("pgn") or "")
                if pgn:
                    room["pgn"] = pgn
                await _friend_broadcast(
                    game_id,
                    {"type": "move", "uci": uci, "by": meta["color"], "pgn": room.get("pgn", "")},
                    exclude_ws=websocket,
                )
                continue

            if msg_type == "resign":
                meta = room["ws_meta"].get(id(websocket))
                if not meta:
                    continue
                winner = "b" if meta["color"] == "w" else "w"
                await _friend_broadcast(game_id, {"type": "result", "result": {"type": "resign", "winner": winner}})
                continue

            if msg_type == "restart":
                room["pgn"] = ""
                await _friend_broadcast(game_id, {"type": "restart", "pgn": ""})
                continue

            if msg_type == "ping":
                await websocket.send_json({"type": "pong"})
                continue
    except WebSocketDisconnect:
        pass
    finally:
        # Cleanup socket
        if game_id in friend_rooms:
            room = friend_rooms[game_id]
            if websocket in room["sockets"]:
                room["sockets"].remove(websocket)
            room["ws_meta"].pop(id(websocket), None)
            if not room["sockets"]:
                friend_rooms.pop(game_id, None)
            else:
                await _friend_presence(game_id)


if __name__ == "__main__":
    uvicorn.run("app.main:app", host=HOST, port=PORT, reload=UVICORN_RELOAD)
