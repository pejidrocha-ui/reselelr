"""Short-lived public URLs so the builder can GET files from this VPS."""

from __future__ import annotations

import threading
import time
import uuid
from pathlib import Path

from flask import abort, send_file

from config import Config

_LOCK = threading.Lock()
_ITEMS: dict[str, dict] = {}
_TTL = 30 * 60


def public_base() -> str:
    raw = (getattr(Config, "PUBLIC_BASE_URL", None) or "").strip().rstrip("/")
    if raw:
        return raw
    return f"http://127.0.0.1:{Config.FLASK_PORT}"


def _purge_locked() -> None:
    now = time.time()
    dead = [tok for tok, item in _ITEMS.items() if now - item["created"] > _TTL]
    for tok in dead:
        item = _ITEMS.pop(tok)
        path = Path(item["path"])
        try:
            path.unlink(missing_ok=True)
            path.parent.rmdir()
        except Exception:
            pass


def publish(src: Path, name: str) -> str:
    src = Path(src)
    if not src.is_file():
        raise RuntimeError("file missing")
    token = uuid.uuid4().hex
    dest = Config.UPLOADS / "bridge" / token / name
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(src.read_bytes())
    with _LOCK:
        _purge_locked()
        _ITEMS[token] = {"path": dest, "name": name, "created": time.time()}
    return f"{public_base()}/bridge/{token}"


def send_published(token: str):
    with _LOCK:
        _purge_locked()
        item = _ITEMS.get(token)
    if not item:
        abort(404)
    path = Path(item["path"])
    if not path.is_file():
        abort(404)
    return send_file(path, as_attachment=True, download_name=item["name"])
