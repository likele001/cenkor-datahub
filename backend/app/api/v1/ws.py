"""WebSocket 入口：/api/ws（06 篇第 10 节）。登录态用 ?token=，心跳 30s，90s 无消息断开。"""
from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, timezone

import jwt
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.core.security import decode_access_token
from app.db import SessionLocal
from app.models.rbac import AppSetting, AppUser

router = APIRouter(tags=["ws"])

HEARTBEAT_INTERVAL = 30.0
IDLE_TIMEOUT = 90.0


def _authenticate(token: str | None) -> str | None:
    if not token:
        return None
    try:
        payload = decode_access_token(token)
    except jwt.PyJWTError:
        return None
    jti = str(payload.get("jti", ""))
    db = SessionLocal()
    try:
        if db.query(AppSetting).filter(AppSetting.key == f"jwt:blacklist:{jti}").first() is not None:
            return None
        try:
            user = db.get(AppUser, int(payload.get("sub")))
        except (TypeError, ValueError):
            return None
        if user is None or user.status != "active":
            return None
        return user.username
    finally:
        db.close()


@router.websocket("/ws")
async def ws_endpoint(websocket: WebSocket) -> None:
    username = await asyncio.to_thread(_authenticate, websocket.query_params.get("token"))
    if username is None:
        await websocket.close(code=4401)
        return

    await websocket.accept()
    await websocket.send_json({"type": "connected", "data": {"username": username}})
    last_seen = time.monotonic()
    subscriptions: set[str] = set()
    try:
        while True:
            remaining = IDLE_TIMEOUT - (time.monotonic() - last_seen)
            if remaining <= 0:
                await websocket.close(code=4408, reason="idle timeout")
                return
            try:
                raw = await asyncio.wait_for(
                    websocket.receive_text(), timeout=min(HEARTBEAT_INTERVAL, remaining)
                )
            except asyncio.TimeoutError:
                await websocket.send_json(
                    {"type": "heartbeat", "ts": datetime.now(timezone.utc).isoformat(timespec="seconds")}
                )
                continue
            last_seen = time.monotonic()
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                await websocket.send_json({"type": "error", "message": "invalid json"})
                continue
            if not isinstance(msg, dict):
                await websocket.send_json({"type": "error", "message": "invalid message"})
                continue
            mtype = msg.get("type")
            if mtype == "ping":
                await websocket.send_json(
                    {"type": "pong", "ts": datetime.now(timezone.utc).isoformat(timespec="seconds")}
                )
            elif mtype == "subscribe":
                channel = str(msg.get("channel") or "")
                if channel:
                    subscriptions.add(channel)
                    await websocket.send_json({"type": "subscribed", "channel": channel})
            elif mtype == "unsubscribe":
                channel = str(msg.get("channel") or "")
                subscriptions.discard(channel)
                await websocket.send_json({"type": "unsubscribed", "channel": channel})
            else:
                await websocket.send_json({"type": "ack", "received": mtype})
    except WebSocketDisconnect:
        return
