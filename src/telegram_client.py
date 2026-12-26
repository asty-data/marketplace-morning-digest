"""Отправка готовой сводки в Telegram через Bot API (без внешних библиотек)."""

from __future__ import annotations

import json
import socket
import urllib.error
import urllib.request
from typing import Any


def _prefer_ipv4_for_telegram() -> None:
    """На некоторых VPS IPv6 до api.telegram.org зависает; аккуратно предпочитаем IPv4."""
    orig = socket.getaddrinfo

    def _patched(host: Any, *args: Any, **kwargs: Any) -> Any:
        res = orig(host, *args, **kwargs)
        if host == "api.telegram.org":
            v4 = [r for r in res if r[0] == socket.AF_INET]
            return v4 or res
        return res

    socket.getaddrinfo = _patched  # type: ignore[assignment]


def send_telegram_message(
    bot_token: str,
    chat_id: str,
    text: str,
    thread_id: str | None = None,
) -> dict[str, Any]:
    if not bot_token or "your_bot_token" in bot_token:
        raise RuntimeError("Не задан TELEGRAM_BOT_TOKEN в .env")
    if not chat_id:
        raise RuntimeError("Не задан TELEGRAM_CHAT_ID в .env")

    _prefer_ipv4_for_telegram()
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    payload: dict[str, Any] = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if thread_id:
        payload["message_thread_id"] = int(thread_id)

    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:400]
        raise RuntimeError(f"Telegram HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Ошибка сети при отправке в Telegram: {exc.reason}") from exc

    if not body.get("ok"):
        raise RuntimeError(f"Telegram API вернул ошибку: {body}")
    return body["result"]
