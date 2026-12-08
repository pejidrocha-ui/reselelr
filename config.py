import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


class Config:
    SECRET_KEY = os.getenv("SECRET_KEY", "creeperfud-reseller-dev")
    SQLALCHEMY_DATABASE_URI = f"sqlite:///{BASE_DIR / 'creeperfud.db'}"
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    BOT_TOKEN = os.getenv("BOT_TOKEN", "")
    TELEGRAM_BOT_API_URL = (
        os.getenv("TELEGRAM_BOT_API_URL") or "https://api.telegram.org"
    ).strip().rstrip("/")
    PUBLIC_BASE_URL = (os.getenv("PUBLIC_BASE_URL") or "").strip().rstrip("/")
    ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin")
    ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "creeperfud")
    FLASK_HOST = os.getenv("FLASK_HOST", "127.0.0.1")
    FLASK_PORT = int(os.getenv("FLASK_PORT", "5050"))
    CREEPER_API_BASE = os.getenv("CREEPER_API_BASE", "http://127.0.0.1:5001").rstrip("/")
    CREEPER_API_KEY = os.getenv("CREEPER_API_KEY", "").strip()
    ENABLE_UI_SELECTOR = os.getenv("ENABLE_UI_SELECTOR", "0").strip() in ("1", "true", "yes", "on")
    # When off, Free-plan users cannot build in the bot (paid plans unchanged).
    FREE_USAGE_ENABLED = os.getenv("FREE_USAGE_ENABLED", "1").strip().lower() not in (
        "0",
        "false",
        "off",
        "no",
    )
    DEFAULT_UI = (os.getenv("DEFAULT_UI") or "play").strip().lower()
    DEFAULT_APK_LANG = (os.getenv("DEFAULT_APK_LANG") or "en").strip().lower()
    SUPPORT_ADMIN = (os.getenv("SUPPORT_ADMIN") or "").strip().lstrip("@")
    # Prepended to each bot user's id so two resellers can share a telegram id.
    RESELLER_TAG = (os.getenv("RESELLER_TAG") or os.getenv("ADMIN_USERNAME") or "rs").strip()
    WORKSPACE = BASE_DIR / "workspace"
    UPLOADS = WORKSPACE / "uploads"
    BUILDS = WORKSPACE / "builds"
    ASSETS = BASE_DIR / "assets"
    UI_PREVIEW_NAMES = ("ui_preview.jpg", "ui_preview.jpeg", "ui_preview.png", "ui_preview.webp")

    @classmethod
    def ui_preview_path(cls) -> Path | None:
        """Image shown with the bot UI selector message (admin upload)."""
        for name in cls.UI_PREVIEW_NAMES:
            path = cls.ASSETS / name
            if path.is_file():
                return path
        return None

    @classmethod
    def reload(cls) -> None:
        load_dotenv(BASE_DIR / ".env", override=True)
        cls.SECRET_KEY = os.getenv("SECRET_KEY", cls.SECRET_KEY)
        cls.BOT_TOKEN = (os.getenv("BOT_TOKEN") or "").strip()
        cls.TELEGRAM_BOT_API_URL = (
            os.getenv("TELEGRAM_BOT_API_URL") or "https://api.telegram.org"
        ).strip().rstrip("/")
        cls.PUBLIC_BASE_URL = (os.getenv("PUBLIC_BASE_URL") or "").strip().rstrip("/")
        cls.ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin")
        cls.ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "creeperfud")
        cls.FLASK_HOST = os.getenv("FLASK_HOST", "127.0.0.1")
        cls.FLASK_PORT = int(os.getenv("FLASK_PORT", "5050"))
        cls.CREEPER_API_BASE = (os.getenv("CREEPER_API_BASE") or "http://127.0.0.1:5001").rstrip("/")
        cls.CREEPER_API_KEY = (os.getenv("CREEPER_API_KEY") or "").strip()
        cls.ENABLE_UI_SELECTOR = os.getenv("ENABLE_UI_SELECTOR", "0").strip() in (
            "1",
            "true",
            "yes",
            "on",
        )
        cls.FREE_USAGE_ENABLED = os.getenv("FREE_USAGE_ENABLED", "1").strip().lower() not in (
            "0",
            "false",
            "off",
            "no",
        )
        cls.DEFAULT_UI = (os.getenv("DEFAULT_UI") or "play").strip().lower()
        cls.DEFAULT_APK_LANG = (os.getenv("DEFAULT_APK_LANG") or "en").strip().lower()
        cls.SUPPORT_ADMIN = (os.getenv("SUPPORT_ADMIN") or "").strip().lstrip("@")
        cls.RESELLER_TAG = (os.getenv("RESELLER_TAG") or os.getenv("ADMIN_USERNAME") or "rs").strip()


def update_env(updates: dict[str, str]) -> None:
    """Patch keys in .env (keep other lines). Then reload Config."""
    path = BASE_DIR / ".env"
    existing: list[str] = []
    if path.is_file():
        existing = path.read_text(encoding="utf-8").splitlines()
    seen: set[str] = set()
    out: list[str] = []
    for line in existing:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in line:
            out.append(line)
            continue
        key = line.split("=", 1)[0].strip()
        if key in updates:
            out.append(f"{key}={updates[key]}")
            seen.add(key)
        else:
            out.append(line)
    for key, val in updates.items():
        if key not in seen:
            out.append(f"{key}={val}")
    path.write_text("\n".join(out).rstrip() + "\n", encoding="utf-8")
    for key, val in updates.items():
        os.environ[key] = val
    Config.reload()
