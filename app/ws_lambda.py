from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Dict, Optional

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from .settings import DDB_FRIEND_ROOMS_TABLE, DDB_WS_CONNECTIONS_ROOM_INDEX, DDB_WS_CONNECTIONS_TABLE

dynamo = boto3.resource("dynamodb")
rooms_table = dynamo.Table(DDB_FRIEND_ROOMS_TABLE)
connections_table = dynamo.Table(DDB_WS_CONNECTIONS_TABLE)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _management_client(event):
    domain = event["requestContext"]["domainName"]
    stage = event["requestContext"]["stage"]
    endpoint = f"https://{domain}/{stage}"
    return boto3.client("apigatewaymanagementapi", endpoint_url=endpoint)


def _post(client, connection_id: str, payload: Dict[str, Any]) -> bool:
    try:
        client.post_to_connection(ConnectionId=connection_id, Data=json.dumps(payload).encode("utf-8"))
        return True
    except client.exceptions.GoneException:
        _delete_connection(connection_id)
        return False


def _delete_connection(connection_id: str) -> None:
    try:
        connections_table.delete_item(Key={"connection_id": connection_id})
    except ClientError:
        pass


def _get_connection(connection_id: str) -> Optional[Dict[str, Any]]:
    resp = connections_table.get_item(Key={"connection_id": connection_id})
    return resp.get("Item")


def _list_room_connections(room_id: str) -> list[Dict[str, Any]]:
    resp = connections_table.query(
        IndexName=DDB_WS_CONNECTIONS_ROOM_INDEX,
        KeyConditionExpression=Key("room_id").eq(room_id),
    )
    return resp.get("Items") or []


def _broadcast(event, room_id: str, payload: Dict[str, Any], exclude: Optional[str] = None) -> None:
    client = _management_client(event)
    for conn in _list_room_connections(room_id):
        connection_id = conn.get("connection_id")
        if not connection_id or connection_id == exclude:
            continue
        _post(client, connection_id, payload)


def _load_room(room_id: str) -> Dict[str, Any]:
    resp = rooms_table.get_item(Key={"room_id": room_id})
    return resp.get("Item") or {"room_id": room_id, "players": {}}


def _save_room(room: Dict[str, Any]) -> None:
    room["updated_at"] = _utc_now()
    rooms_table.put_item(Item=room)


def _room_players(room: Dict[str, Any]) -> Dict[str, Optional[str]]:
    players = room.get("players") or {}
    return {
        "white": players.get("white"),
        "black": players.get("black"),
    }


def _presence_payload(room: Dict[str, Any]) -> Dict[str, Any]:
    players = _room_players(room)
    status = "ready" if players.get("white") and players.get("black") else "waiting"
    return {"type": "presence", "players": players, "status": status}


def _handle_join(event, payload: Dict[str, Any]) -> Dict[str, Any]:
    connection_id = event["requestContext"]["connectionId"]
    game_id = payload.get("gameId") or (event.get("queryStringParameters") or {}).get("gameId")
    if not game_id:
        client = _management_client(event)
        _post(client, connection_id, {"type": "error", "message": "Missing gameId"})
        return {"statusCode": 400}

    name = str(payload.get("name") or "Guest")[:32]
    existing = _get_connection(connection_id)

    room = _load_room(game_id)
    players = room.get("players") or {}

    if existing and existing.get("room_id") == game_id and existing.get("color"):
        color = existing.get("color")
        if players.get(color) != existing.get("name"):
            players[color] = existing.get("name")
    else:
        if "white" not in players:
            color = "white"
            players["white"] = name
        elif "black" not in players:
            color = "black"
            players["black"] = name
        else:
            client = _management_client(event)
            _post(client, connection_id, {"type": "error", "message": "Room is full"})
            return {"statusCode": 200}

        connections_table.put_item(
            Item={
                "connection_id": connection_id,
                "room_id": game_id,
                "name": name,
                "color": color,
                "connected_at": _utc_now(),
            }
        )

    room["players"] = players
    _save_room(room)

    client = _management_client(event)
    you = {"name": players.get(color), "color": "w" if color == "white" else "b"}
    players_payload = _room_players(room)
    _post(
        client,
        connection_id,
        {
            "type": "welcome",
            "you": you,
            "players": players_payload,
            "pgn": room.get("pgn", ""),
        },
    )

    _broadcast(event, game_id, _presence_payload(room))
    return {"statusCode": 200}


def _handle_move(event, payload: Dict[str, Any]) -> Dict[str, Any]:
    connection_id = event["requestContext"]["connectionId"]
    conn = _get_connection(connection_id)
    if not conn:
        return {"statusCode": 200}
    room_id = conn.get("room_id")
    if not room_id:
        return {"statusCode": 200}

    pgn = payload.get("pgn")
    if isinstance(pgn, str):
        rooms_table.update_item(
            Key={"room_id": room_id},
            UpdateExpression="SET pgn = :p, updated_at = :u",
            ExpressionAttributeValues={":p": pgn, ":u": _utc_now()},
        )

    msg = {"type": "move", "uci": payload.get("uci"), "by": "w" if conn.get("color") == "white" else "b"}
    if isinstance(pgn, str):
        msg["pgn"] = pgn
    _broadcast(event, room_id, msg, exclude=connection_id)
    return {"statusCode": 200}


def _handle_resign(event) -> Dict[str, Any]:
    connection_id = event["requestContext"]["connectionId"]
    conn = _get_connection(connection_id)
    if not conn:
        return {"statusCode": 200}
    room_id = conn.get("room_id")
    if not room_id:
        return {"statusCode": 200}
    winner = "b" if conn.get("color") == "white" else "w"
    _broadcast(event, room_id, {"type": "result", "result": {"type": "resign", "winner": winner}})
    return {"statusCode": 200}


def _handle_restart(event) -> Dict[str, Any]:
    connection_id = event["requestContext"]["connectionId"]
    conn = _get_connection(connection_id)
    if not conn:
        return {"statusCode": 200}
    room_id = conn.get("room_id")
    if not room_id:
        return {"statusCode": 200}
    rooms_table.update_item(
        Key={"room_id": room_id},
        UpdateExpression="SET pgn = :p, updated_at = :u",
        ExpressionAttributeValues={":p": "", ":u": _utc_now()},
    )
    _broadcast(event, room_id, {"type": "restart", "pgn": ""})
    return {"statusCode": 200}


def _handle_ping(event) -> Dict[str, Any]:
    connection_id = event["requestContext"]["connectionId"]
    client = _management_client(event)
    _post(client, connection_id, {"type": "pong"})
    return {"statusCode": 200}


def _handle_disconnect(event) -> Dict[str, Any]:
    connection_id = event["requestContext"]["connectionId"]
    conn = _get_connection(connection_id)
    if not conn:
        return {"statusCode": 200}

    room_id = conn.get("room_id")
    color = conn.get("color")
    name = conn.get("name")

    _delete_connection(connection_id)

    if not room_id:
        return {"statusCode": 200}

    room = _load_room(room_id)
    players = room.get("players") or {}
    if color in players and players.get(color) == name:
        players.pop(color, None)
        room["players"] = players
        if players:
            _save_room(room)
        else:
            rooms_table.delete_item(Key={"room_id": room_id})

    remaining = _list_room_connections(room_id)
    if remaining:
        _broadcast(event, room_id, _presence_payload(room))

    return {"statusCode": 200}


def handler(event, context):
    route = event.get("requestContext", {}).get("routeKey")
    if route == "$connect":
        return {"statusCode": 200}
    if route == "$disconnect":
        return _handle_disconnect(event)

    body = event.get("body") or ""
    try:
        payload = json.loads(body) if body else {}
    except json.JSONDecodeError:
        payload = {}

    msg_type = payload.get("type")
    if msg_type == "join":
        return _handle_join(event, payload)
    if msg_type == "move":
        return _handle_move(event, payload)
    if msg_type == "resign":
        return _handle_resign(event)
    if msg_type == "restart":
        return _handle_restart(event)
    if msg_type == "ping":
        return _handle_ping(event)

    return {"statusCode": 200}
