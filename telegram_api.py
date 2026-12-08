"""Telegram Bot API helpers."""

from __future__ import annotations

import shutil
import time
from pathlib import Path

import requests

from config import Config

API = ""  # resolved per call from Config.BOT_TOKEN
FILE_API = ""


def telegram_api_base() -> str:
    return (Config.TELEGRAM_BOT_API_URL or "https://api.telegram.org").rstrip("/")


def is_cloud_telegram_api() -> bool:
    return "api.telegram.org" in telegram_api_base().lower()


def _bot_api() -> str:
    token = (Config.BOT_TOKEN or "").strip()
    return f"{telegram_api_base()}/bot{token}"


def _file_api() -> str:
    token = (Config.BOT_TOKEN or "").strip()
    return f"{telegram_api_base()}/file/bot{token}"


def _post(method: str, **kwargs):
    return requests.post(f"{_bot_api()}/{method}", timeout=kwargs.pop("timeout", 60), **kwargs)


def get_me() -> dict | None:
    if not Config.BOT_TOKEN:
        return None
    try:
        r = requests.get(f"{_bot_api()}/getMe", timeout=15)
        data = r.json()
        return data.get("result") if data.get("ok") else None
    except Exception:
        return None


def send_message(
    chat_id,
    text: str,
    reply_markup: dict | None = None,
    parse_mode: str = "HTML",
) -> tuple[bool, dict | str]:
    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": parse_mode,
        "disable_web_page_preview": True,
    }
    if reply_markup:
        payload["reply_markup"] = reply_markup
    try:
        r = _post("sendMessage", json=payload)
        data = r.json()
        if data.get("ok"):
            return True, data["result"]
        return False, data.get("description", "send failed")
    except Exception as exc:
        return False, str(exc)


def send_photo(
    chat_id,
    file_path: str | Path,
    caption: str = "",
    reply_markup: dict | None = None,
    parse_mode: str = "HTML",
) -> tuple[bool, dict | str]:
    path = Path(file_path)
    if not path.is_file():
        return False, "photo missing"
    data_fields: dict = {
        "chat_id": chat_id,
        "caption": caption or "",
        "parse_mode": parse_mode,
    }
    if reply_markup:
        import json

        data_fields["reply_markup"] = json.dumps(reply_markup)
    try:
        with path.open("rb") as fh:
            r = requests.post(
                f"{_bot_api()}/sendPhoto",
                data=data_fields,
                files={"photo": (path.name, fh)},
                timeout=120,
            )
        data = r.json()
        if data.get("ok"):
            return True, data["result"]
        return False, data.get("description", "sendPhoto failed")
    except Exception as exc:
        return False, str(exc)


def delete_message(chat_id, message_id: int) -> bool:
    try:
        r = _post(
            "deleteMessage",
            json={"chat_id": chat_id, "message_id": int(message_id)},
            timeout=30,
        )
        return bool(r.json().get("ok"))
    except Exception:
        return False


def edit_message(
    chat_id,
    message_id: int,
    text: str,
    parse_mode: str = "HTML",
    reply_markup: dict | None = None,
) -> bool:
    payload = {
        "chat_id": chat_id,
        "message_id": message_id,
        "text": text,
        "parse_mode": parse_mode,
    }
    if reply_markup is not None:
        payload["reply_markup"] = reply_markup
    try:
        r = _post("editMessageText", json=payload)
        data = r.json()
        if data.get("ok"):
            return True
        desc = (data.get("description") or "").lower()
        return "not modified" in desc
    except Exception:
        return False


def send_document(chat_id, file_path: str, caption: str = "") -> tuple[bool, str]:
    try:
        with open(file_path, "rb") as f:
            r = requests.post(
                f"{_bot_api()}/sendDocument",
                data={"chat_id": chat_id, "caption": caption, "parse_mode": "HTML"},
                files={"document": (file_path.split("\\")[-1].split("/")[-1], f)},
                timeout=300,
            )
        data = r.json()
        if data.get("ok"):
            return True, "ok"
        return False, data.get("description", "sendDocument failed")
    except Exception as exc:
        return False, str(exc)


def get_file(file_id: str) -> dict | None:
    try:
        r = _post("getFile", json={"file_id": file_id}, timeout=180)
        data = r.json()
        return data.get("result") if data.get("ok") else None
    except Exception:
        return None


def file_public_url(file_id: str) -> str | None:
    meta = get_file(file_id)
    if not meta or not meta.get("file_path"):
        return None
    path = str(meta["file_path"])
    if path.startswith("/"):
        return f"{_file_api()}{path}"
    return f"{_file_api()}/{path}"


def download_file(file_id: str, dest: Path, timeout: int = 300) -> Path:
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    meta = get_file(file_id)
    if not meta or not meta.get("file_path"):
        raise RuntimeError("getFile failed")
    path = str(meta["file_path"])
    local = Path(path)
    if local.is_file():
        shutil.copyfile(local, dest)
        return dest
    url = f"{_file_api()}{path}" if path.startswith("/") else f"{_file_api()}/{path}"
    with requests.get(url, stream=True, timeout=(15, timeout)) as r:
        r.raise_for_status()
        with open(dest, "wb") as f:
            for chunk in r.iter_content(256 * 1024):
                if chunk:
                    f.write(chunk)
    if not dest.is_file() or dest.stat().st_size == 0:
        raise RuntimeError("downloaded empty file")
    return dest


def get_updates(offset: int | None = None, timeout: int = 25) -> list:
    payload = {
        "timeout": timeout,
        "allowed_updates": ["message", "callback_query"],
    }
    if offset is not None:
        payload["offset"] = offset
    try:
        r = requests.post(f"{_bot_api()}/getUpdates", json=payload, timeout=timeout + 15)
        data = r.json()
        if data.get("ok"):
            return data.get("result", [])
        desc = data.get("description", "getUpdates failed")
        print(f"[bot] getUpdates error: {desc}")
        if data.get("error_code") == 409:
            time.sleep(3)
        return []
    except Exception as exc:
        print(f"[bot] getUpdates exception: {exc}")
        return []


def answer_callback(callback_id: str, text: str = "") -> bool:
    try:
        payload = {"callback_query_id": callback_id}
        if text:
            payload["text"] = text
        r = _post("answerCallbackQuery", json=payload)
        return bool(r.json().get("ok"))
    except Exception:
        return False


def set_my_commands(commands: list[dict]) -> bool:
    try:
        r = _post("setMyCommands", json={"commands": commands})
        return bool(r.json().get("ok"))
    except Exception:
        return False


def delete_webhook(drop_pending: bool = True) -> bool:
    try:
        r = _post("deleteWebhook", json={"drop_pending_updates": drop_pending})
        return bool(r.json().get("ok"))
    except Exception:
        return False