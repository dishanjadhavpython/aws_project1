from typing import Optional

from sqlalchemy.orm import Session

from . import models


class SqlStorage:
    def get_user_by_username(self, db: Session, username: str) -> Optional[models.User]:
        if db is None:
            return None
        return db.query(models.User).filter(models.User.username == username).first()

    def get_user_by_email(self, db: Session, email: str) -> Optional[models.User]:
        if db is None:
            return None
        return db.query(models.User).filter(models.User.email == email).first()

    def get_user_by_id(self, db: Session, user_id: int) -> Optional[models.User]:
        if db is None:
            return None
        return db.query(models.User).filter(models.User.id == user_id).first()

    def create_user(self, db: Session, username: str, email: str, password_hash: str) -> models.User:
        user = models.User(username=username, email=email, password_hash=password_hash)
        db.add(user)
        db.commit()
        db.refresh(user)
        return user

    def create_match(self, db: Session, player1_id: int, room_code: str) -> models.Match:
        match = models.Match(player1_id=player1_id, status=models.MatchStatus.WAITING, room_code=room_code)
        db.add(match)
        db.commit()
        db.refresh(match)
        return match

    def find_waiting_match(self, db: Session, exclude_player_id: int) -> Optional[models.Match]:
        if db is None:
            return None
        return (
            db.query(models.Match)
            .filter(models.Match.status == models.MatchStatus.WAITING)
            .filter(models.Match.player1_id != exclude_player_id)
            .first()
        )

    def claim_match(self, db: Session, match_id: int, player2_id: int) -> Optional[models.Match]:
        if db is None:
            return None
        match = db.query(models.Match).filter(models.Match.id == match_id).first()
        if not match or match.status != models.MatchStatus.WAITING or match.player1_id == player2_id:
            return None
        match.player2_id = player2_id
        match.status = models.MatchStatus.IN_PROGRESS
        db.commit()
        db.refresh(match)
        return match

    def get_match(self, db: Session, match_id: int) -> Optional[models.Match]:
        if db is None:
            return None
        return db.query(models.Match).filter(models.Match.id == match_id).first()
