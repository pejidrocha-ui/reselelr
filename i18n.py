"""Telegram bot UI languages. Missing keys fall back to English."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

LANGS = ("en", "hi", "pt", "zh", "es", "ru", "ar", "ja", "uk", "de", "it", "fr", "tr")
LANG_LABELS = {
    "en": "🇬🇧 English",
    "hi": "🇮🇳 हिन्दी",
    "pt": "🇧🇷 Português",
    "zh": "🇨🇳 中文",
    "es": "🇪🇸 Español",
    "ru": "🇷🇺 Русский",
    "ar": "🇸🇦 العربية",
    "ja": "🇯🇵 日本語",
    "uk": "🇺🇦 Українська",
    "de": "🇩🇪 Deutsch",
    "it": "🇮🇹 Italiano",
    "fr": "🇫🇷 Français",
    "tr": "🇹🇷 Türkçe",
}

_DIR = Path(__file__).resolve().parent / "langs"


def normalize_lang(lang: Optional[str]) -> str:
    raw = (lang or "").strip().lower().replace("_", "-")
    aliases = {
        "eng": "en",
        "english": "en",
        "hindi": "hi",
        "hin": "hi",
        "pt-br": "pt",
        "pt-pt": "pt",
        "portuguese": "pt",
        "cn": "zh",
        "zh-cn": "zh",
        "chinese": "zh",
        "spanish": "es",
        "spa": "es",
        "russian": "ru",
        "rus": "ru",
        "arabic": "ar",
        "ara": "ar",
        "ar-sa": "ar",
        "japanese": "ja",
        "jpn": "ja",
        "jp": "ja",
        "ja-jp": "ja",
        "ukrainian": "uk",
        "ukr": "uk",
        "uk-ua": "uk",
        "german": "de",
        "deu": "de",
        "ger": "de",
        "de-de": "de",
        "italian": "it",
        "ita": "it",
        "it-it": "it",
        "french": "fr",
        "francais": "fr",
        "français": "fr",
        "fra": "fr",
        "fre": "fr",
        "fr-fr": "fr",
        "turkish": "tr",
        "tur": "tr",
        "tr-tr": "tr",
    }
    code = aliases.get(raw, raw.split("-", 1)[0] if raw else "")
    return code if code in LANGS else "en"


def _load() -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for code in LANGS:
        path = _DIR / f"{code}.json"
        if path.is_file():
            out[code] = json.loads(path.read_text(encoding="utf-8"))
        else:
            out[code] = {}
    return out


TEXTS = _load()


def reload_texts() -> None:
    global TEXTS
    TEXTS = _load()


def t(code: Optional[str], key: str, **kwargs: Any) -> str:
    loc = normalize_lang(code) if code else "en"
    table = TEXTS.get(loc) or TEXTS.get("en") or {}
    s = table.get(key) or (TEXTS.get("en") or {}).get(key) or key
    if kwargs:
        try:
            return s.format(**kwargs)
        except (KeyError, IndexError, ValueError):
            return s
    return s


def lang_name(lang: Optional[str]) -> str:
    code = normalize_lang(lang) if lang else "en"
    return LANG_LABELS.get(code, LANG_LABELS["en"])
