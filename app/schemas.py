from pydantic import BaseModel, EmailStr
from typing import Optional
from enum import Enum


class UserCreate(BaseModel):
    username: str
    email: EmailStr
    password: str


class UserOut(BaseModel):
    id: int
    username: str
    email: EmailStr
    rating: int

    class Config:
        orm_mode = True


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"


class TokenData(BaseModel):
    user_id: Optional[int] = None


class MatchStatus(str, Enum):
    WAITING = "WAITING"
    IN_PROGRESS = "IN_PROGRESS"
    FINISHED = "FINISHED"


class MatchOut(BaseModel):
    id: int
    room_code: str
    status: MatchStatus
    player1_id: int
    player2_id: Optional[int]
    winner_id: Optional[int]

    class Config:
        orm_mode = True


class MoveIn(BaseModel):
    match_id: int
    x: int
    y: int


class BotDifficulty(str, Enum):
    EASY = "easy"
    MEDIUM = "medium"
    HARD = "hard"


class BotMoveRequest(BaseModel):
    fen: str
    difficulty: BotDifficulty = BotDifficulty.MEDIUM
    movetime_ms: Optional[int] = None


class BotEngineInfo(BaseModel):
    depth: Optional[int] = None
    score_cp: Optional[int] = None
    mate: Optional[int] = None
    pv: Optional[str] = None


class BotMoveResponse(BaseModel):
    move: str
    source: str
    info_text: Optional[str] = None
    info: Optional[BotEngineInfo] = None


class BotHealthResponse(BaseModel):
    ready: bool
    mode: str
    detail: Optional[str] = None
