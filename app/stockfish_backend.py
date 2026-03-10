import os
import random
import shutil
import threading
from dataclasses import dataclass
from typing import Any, Dict, Optional

try:
    import chess
    import chess.engine
except Exception:
    chess = None  # type: ignore[assignment]


@dataclass(frozen=True)
class DifficultyConfig:
    movetime_ms: int
    skill: int


def difficulty_config(difficulty: str) -> DifficultyConfig:
    if difficulty == "easy":
        return DifficultyConfig(movetime_ms=450, skill=4)
    if difficulty == "medium":
        return DifficultyConfig(movetime_ms=800, skill=10)
    return DifficultyConfig(movetime_ms=1200, skill=18)


def clamp_move_time(value_ms: Optional[int], default_ms: int) -> int:
    if value_ms is None:
        return default_ms
    return max(100, min(10_000, int(value_ms)))


def to_info_text(info: Dict[str, Any]) -> Optional[str]:
    score = ""
    mate = info.get("mate")
    score_cp = info.get("score_cp")
    if isinstance(mate, int):
        score = f"mate {mate}"
    elif isinstance(score_cp, int):
        score = f"{score_cp / 100:.2f}"

    depth = info.get("depth")
    depth_text = f"d{depth}" if isinstance(depth, int) else ""
    pv = info.get("pv")
    pv_text = f"pv {pv}" if isinstance(pv, str) and pv else ""
    parts = [depth_text, score, pv_text]
    filtered = [part for part in parts if part]
    return " • ".join(filtered) if filtered else None


class StockfishBackendService:
    def __init__(self):
        self._lock = threading.Lock()
        self._engine = None
        self._binary_path: Optional[str] = None
        self._last_error: Optional[str] = None

    def _resolve_binary_path(self) -> Optional[str]:
        candidates = []
        env_path = os.getenv("STOCKFISH_PATH")
        if env_path:
            candidates.append(env_path)

        which_path = shutil.which("stockfish")
        if which_path:
            candidates.append(which_path)

        candidates.extend(
            [
                "/opt/homebrew/bin/stockfish",
                "/usr/local/bin/stockfish",
                "/usr/bin/stockfish",
            ]
        )

        for candidate in candidates:
            if not candidate:
                continue
            if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                return candidate
        return None

    def _close_engine_locked(self):
        if self._engine is None:
            return
        try:
            self._engine.quit()
        except Exception:
            pass
        self._engine = None

    def _restart_engine_locked(self):
        self._close_engine_locked()

    def _ensure_engine_locked(self):
        if chess is None:
            raise RuntimeError("python-chess is not installed. Run: pip install python-chess")
        if self._engine is not None:
            return

        path = self._resolve_binary_path()
        if not path:
            raise RuntimeError("Stockfish binary not found. Set STOCKFISH_PATH or install stockfish.")

        self._engine = chess.engine.SimpleEngine.popen_uci(path)
        self._binary_path = path

        options = {}
        threads = os.getenv("STOCKFISH_THREADS")
        hash_mb = os.getenv("STOCKFISH_HASH_MB")
        if threads and threads.isdigit():
            options["Threads"] = max(1, int(threads))
        if hash_mb and hash_mb.isdigit():
            options["Hash"] = max(1, int(hash_mb))
        if options:
            try:
                self._engine.configure(options)
            except Exception:
                # Option availability differs across builds.
                pass

    def _extract_info(self, raw_info: Dict[str, Any], turn: Any) -> Dict[str, Any]:
        info: Dict[str, Any] = {}
        if not raw_info:
            return info

        depth = raw_info.get("depth")
        if isinstance(depth, int):
            info["depth"] = depth

        score = raw_info.get("score")
        if score is not None:
            try:
                pov = score.pov(turn)
                mate = pov.mate()
                if mate is not None:
                    info["mate"] = int(mate)
                else:
                    cp = pov.score()
                    if cp is not None:
                        info["score_cp"] = int(cp)
            except Exception:
                pass

        pv = raw_info.get("pv")
        if pv:
            try:
                moves = [move.uci() for move in list(pv)[:4]]
                if moves:
                    info["pv"] = " ".join(moves)
            except Exception:
                pass

        return info

    def _search_with_stockfish_locked(self, board: Any, cfg: DifficultyConfig, movetime_ms: int) -> Dict[str, Any]:
        self._ensure_engine_locked()
        if self._engine is None:
            raise RuntimeError("Stockfish engine unavailable")

        try:
            self._engine.configure({"Skill Level": cfg.skill})
        except Exception:
            # Some builds ignore or reject this option.
            pass

        result = self._engine.play(
            board,
            chess.engine.Limit(time=max(0.05, movetime_ms / 1000.0)),
            info=chess.engine.INFO_SCORE | chess.engine.INFO_PV | chess.engine.INFO_DEPTH,
        )

        move = result.move
        if move is None:
            raise RuntimeError("Stockfish returned no move")

        info = self._extract_info(getattr(result, "info", {}) or {}, board.turn)
        return {
            "move": move.uci(),
            "source": "stockfish",
            "info_text": to_info_text(info),
            "info": info if info else None,
        }

    def _fallback_legal_move(self, board: Any) -> Dict[str, Any]:
        legal = list(board.legal_moves)
        if not legal:
            raise ValueError("No legal moves available")

        picked = random.choice(legal)
        info = {"depth": 1, "pv": picked.uci()}
        return {
            "move": picked.uci(),
            "source": "fallback",
            "info_text": "Fallback legal move",
            "info": info,
        }

    def get_best_move(self, fen: str, difficulty: str, movetime_ms: Optional[int] = None) -> Dict[str, Any]:
        if chess is None:
            raise RuntimeError("python-chess is not installed. Run: pip install -r requirements.txt")

        try:
            board = chess.Board(fen)
        except Exception:
            raise ValueError("Invalid FEN")

        if board.is_game_over():
            raise ValueError("Position is already game over")

        cfg = difficulty_config(difficulty)
        think_ms = clamp_move_time(movetime_ms, cfg.movetime_ms)

        with self._lock:
            try:
                return self._search_with_stockfish_locked(board, cfg, think_ms)
            except Exception as first_error:
                self._last_error = str(first_error)
                self._restart_engine_locked()

            try:
                return self._search_with_stockfish_locked(board, cfg, think_ms)
            except Exception as second_error:
                self._last_error = str(second_error)
                fallback = self._fallback_legal_move(board)
                fallback["info_text"] = (
                    "Fallback legal move: backend engine unavailable"
                    if self._binary_path is None
                    else "Fallback legal move: backend engine error"
                )
                return fallback

    def health(self) -> Dict[str, Any]:
        if chess is None:
            return {
                "ready": False,
                "mode": "offline",
                "detail": "python-chess is not installed",
            }

        with self._lock:
            if self._engine is not None:
                return {"ready": True, "mode": "stockfish", "detail": None}

            path = self._resolve_binary_path()
            if not path:
                return {
                    "ready": True,
                    "mode": "fallback",
                    "detail": "Stockfish binary not found; fallback legal move mode is enabled",
                }

            try:
                self._ensure_engine_locked()
                return {"ready": True, "mode": "stockfish", "detail": None}
            except Exception as exc:
                self._last_error = str(exc)
                self._restart_engine_locked()
                return {
                    "ready": True,
                    "mode": "fallback",
                    "detail": f"Stockfish unavailable: {exc}",
                }

    def close(self):
        with self._lock:
            self._close_engine_locked()
