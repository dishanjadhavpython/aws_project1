from __future__ import annotations

import secrets
from datetime import datetime, timezone
from typing import Any, Dict, Optional

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from .settings import (
    DDB_MATCHES_STATUS_INDEX,
    DDB_MATCHES_TABLE,
    DDB_USERS_EMAIL_INDEX,
    DDB_USERS_TABLE,
    DDB_USERS_USERNAME_INDEX,
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _random_id() -> int:
    # 9-digit integer to stay well within JS safe integer range.
    return secrets.randbelow(900_000_000) + 100_000_000


def _to_int(value: Any) -> Optional[int]:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _normalize_user(item: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not item:
        return None
    out = dict(item)
    if "user_id" in out and "id" not in out:
        out["id"] = _to_int(out.pop("user_id"))
    if "rating" in out:
        out["rating"] = _to_int(out.get("rating")) or out.get("rating")
    return out


def _normalize_match(item: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not item:
        return None
    out = dict(item)
    if "match_id" in out and "id" not in out:
        out["id"] = _to_int(out.pop("match_id"))
    if "player1_id" in out:
        out["player1_id"] = _to_int(out.get("player1_id"))
    out["player2_id"] = _to_int(out.get("player2_id"))
    out["winner_id"] = _to_int(out.get("winner_id"))
    return out


class DynamoStorage:
    def __init__(self) -> None:
        dynamo = boto3.resource("dynamodb")
        self._users = dynamo.Table(DDB_USERS_TABLE)
        self._matches = dynamo.Table(DDB_MATCHES_TABLE)
        self._username_index = DDB_USERS_USERNAME_INDEX
        self._email_index = DDB_USERS_EMAIL_INDEX
        self._matches_status_index = DDB_MATCHES_STATUS_INDEX

    def _safe_query_first(self, table, **kwargs) -> Optional[Dict[str, Any]]:
        resp = table.query(**kwargs)
        items = resp.get("Items") or []
        return items[0] if items else None

    def get_user_by_username(self, _db, username: str) -> Optional[Dict[str, Any]]:
        if not username:
            return None
        return _normalize_user(
            self._safe_query_first(
            self._users,
            IndexName=self._username_index,
            KeyConditionExpression=Key("username").eq(username),
            Limit=1,
            )
        )

    def get_user_by_email(self, _db, email: str) -> Optional[Dict[str, Any]]:
        if not email:
            return None
        return _normalize_user(
            self._safe_query_first(
            self._users,
            IndexName=self._email_index,
            KeyConditionExpression=Key("email").eq(email),
            Limit=1,
            )
        )

    def get_user_by_id(self, _db, user_id: int) -> Optional[Dict[str, Any]]:
        if user_id is None:
            return None
        resp = self._users.get_item(Key={"user_id": int(user_id)})
        return _normalize_user(resp.get("Item"))

    def create_user(self, _db, username: str, email: str, password_hash: str) -> Dict[str, Any]:
        for _ in range(5):
            user_id = _random_id()
            item = {
                "user_id": user_id,
                "username": username,
                "email": email,
                "password_hash": password_hash,
                "rating": 1000,
                "created_at": _utc_now(),
            }
            try:
                self._users.put_item(
                    Item=item,
                    ConditionExpression="attribute_not_exists(user_id)",
                )
                return _normalize_user(item)
            except ClientError as exc:
                if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
                    raise
        raise RuntimeError("Failed to allocate user id")

    def create_match(self, _db, player1_id: int, room_code: str) -> Dict[str, Any]:
        for _ in range(5):
            match_id = _random_id()
            item = {
                "match_id": match_id,
                "room_code": room_code,
                "status": "WAITING",
                "player1_id": int(player1_id),
                "created_at": _utc_now(),
            }
            try:
                self._matches.put_item(
                    Item=item,
                    ConditionExpression="attribute_not_exists(match_id)",
                )
                return _normalize_match(item)
            except ClientError as exc:
                if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
                    raise
        raise RuntimeError("Failed to allocate match id")

    def find_waiting_match(self, _db, exclude_player_id: int) -> Optional[Dict[str, Any]]:
        resp = self._matches.query(
            IndexName=self._matches_status_index,
            KeyConditionExpression=Key("status").eq("WAITING"),
            Limit=10,
        )
        items = resp.get("Items") or []
        for item in items:
            if _to_int(item.get("player1_id")) != int(exclude_player_id):
                return _normalize_match(item)
        return None

    def claim_match(self, _db, match_id: int, player2_id: int) -> Optional[Dict[str, Any]]:
        try:
            resp = self._matches.update_item(
                Key={"match_id": int(match_id)},
                UpdateExpression="SET player2_id = :p2, #status = :in_progress",
                ConditionExpression="attribute_not_exists(player2_id) AND #status = :waiting AND player1_id <> :p2",
                ExpressionAttributeNames={"#status": "status"},
                ExpressionAttributeValues={
                    ":p2": int(player2_id),
                    ":waiting": "WAITING",
                    ":in_progress": "IN_PROGRESS",
                },
                ReturnValues="ALL_NEW",
            )
            return _normalize_match(resp.get("Attributes"))
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                return None
            raise

    def get_match(self, _db, match_id: int) -> Optional[Dict[str, Any]]:
        if match_id is None:
            return None
        resp = self._matches.get_item(Key={"match_id": int(match_id)})
        return _normalize_match(resp.get("Item"))
