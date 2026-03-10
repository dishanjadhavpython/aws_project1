import os
from typing import List


def _to_bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _split_csv(value: str | None, default: List[str]) -> List[str]:
    if not value:
        return default
    items = [part.strip() for part in value.split(",")]
    cleaned = [item for item in items if item]
    return cleaned or default


DATA_STORE = os.getenv("DATA_STORE", "sqlite").strip().lower()
USE_DYNAMODB = DATA_STORE == "dynamodb"

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./app.db")
JWT_SECRET_KEY = os.getenv("JWT_SECRET_KEY", "CHANGE_THIS_SECRET_IN_PRODUCTION")
JWT_ALGORITHM = os.getenv("JWT_ALGORITHM", "HS256")
ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", str(60 * 24)))

CORS_ORIGINS = _split_csv(
    os.getenv("CORS_ORIGINS"),
    [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
)

HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", "8000"))
UVICORN_RELOAD = _to_bool(os.getenv("UVICORN_RELOAD"), default=False)

# DynamoDB (used when DATA_STORE=dynamodb)
DDB_USERS_TABLE = os.getenv("DDB_USERS_TABLE", "glchess-users")
DDB_MATCHES_TABLE = os.getenv("DDB_MATCHES_TABLE", "glchess-matches")
DDB_USERS_USERNAME_INDEX = os.getenv("DDB_USERS_USERNAME_INDEX", "username-index")
DDB_USERS_EMAIL_INDEX = os.getenv("DDB_USERS_EMAIL_INDEX", "email-index")
DDB_MATCHES_STATUS_INDEX = os.getenv("DDB_MATCHES_STATUS_INDEX", "status-index")

# WebSocket (API Gateway) storage
DDB_FRIEND_ROOMS_TABLE = os.getenv("DDB_FRIEND_ROOMS_TABLE", "glchess-friend-rooms")
DDB_WS_CONNECTIONS_TABLE = os.getenv("DDB_WS_CONNECTIONS_TABLE", "glchess-ws-connections")
DDB_WS_CONNECTIONS_ROOM_INDEX = os.getenv("DDB_WS_CONNECTIONS_ROOM_INDEX", "room-id-index")
