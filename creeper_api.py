"""Remote Creeper build API client."""

from __future__ import annotations

import time
from typing import Any, Callable

import requests

from config import Config

FORCE_SLUGS = frozenset(
    {
        "forceplaystore",
        "forcedropper",
        "forceinstall",
        "forceplay",
        "forcebase",
    }
)
FORCE_SHORT_LABELS = {
    "forceplaystore": "Playstore",
    "forcedropper": "Playstore",
    "forceinstall": "Playstore",
    "forceplay": "Playstore",
    "forcebase": "Base UI",
    "force-base": "Base UI",
    "forcebaseui": "Base UI",
}

UI_LABELS = {
    "play": "Play Store",
    "playstore": "Play Store",
    "btmob": "BTMOB",
    "hybrid": "Hybrid",
    "hy-bred": "Hybrid",
    "basedropper": "Base",
    "ba-sed": "Base",
    "cybereye": "Cyber Eye",
    "cy-ber": "Cyber Eye",
    "simple": "Simple",
    "sim-ple": "Simple",
    "forcedropper": "Force Playstore",
    "forceplaystore": "Force Playstore",
    "forceplay": "Force Playstore",
    "forceinstall": "Force Playstore",
    "forcebase": "Force Base UI",
    "force-base": "Force Base UI",
    "forcebaseui": "Force Base UI",
}

UI_PATHS = {
    "play": "/api/play",
    "playstore": "/api/play",
    "btmob": "/api/btmob",
    "hybrid": "/api/hybrid",
    "hy-bred": "/api/hybrid",
    "basedropper": "/api/basedropper",
    "ba-sed": "/api/basedropper",
    "cybereye": "/api/cybereye",
    "cy-ber": "/api/cybereye",
    "simple": "/api/simple",
    "sim-ple": "/api/simple",
    "forcedropper": "/api/forcedropper",
    "forceplaystore": "/api/forceplaystore",
    "forceplay": "/api/forceplaystore",
    "forceinstall": "/api/forceplaystore",
    "forcebase": "/api/forcebase",
    "force-base": "/api/forcebase",
    "forcebaseui": "/api/forcebase",
}

SLUG_ALIASES = {
    "playstore": "play",
    "hy-bred": "hybrid",
    "ba-sed": "basedropper",
    "cy-ber": "cybereye",
    "sim-ple": "simple",
    "forcedropper": "forceplaystore",
    "forceplay": "forceplaystore",
    "forceinstall": "forceplaystore",
    "force-playstore": "forceplaystore",
    "force-base": "forcebase",
    "forcebaseui": "forcebase",
}

BUILD_ENDPOINTS = (
    ("play", "Play Store", "/api/play"),
    ("btmob", "BTMOB", "/api/btmob"),
    ("hybrid", "Hybrid", "/api/hybrid"),
    ("basedropper", "Base", "/api/basedropper"),
    ("cybereye", "Cyber Eye", "/api/cybereye"),
    ("simple", "Simple", "/api/simple"),
    ("forceplaystore", "Force Playstore", "/api/forceplaystore"),
    ("forcebase", "Force Base UI", "/api/forcebase"),
)

FALLBACK_LANGS = [
    {"code": "en", "label": "🇬🇧 English"},
    {"code": "hi", "label": "🇮🇳 हिन्दी"},
    {"code": "pt", "label": "🇧🇷 Português"},
    {"code": "zh", "label": "🇨🇳 中文"},
    {"code": "es", "label": "🇪🇸 Español"},
    {"code": "ru", "label": "🇷🇺 Русский"},
    {"code": "ar", "label": "🇸🇦 العربية"},
    {"code": "ja", "label": "🇯🇵 日本語"},
    {"code": "uk", "label": "🇺🇦 Українська"},
    {"code": "de", "label": "🇩🇪 Deutsch"},
    {"code": "it", "label": "🇮🇹 Italiano"},
    {"code": "fr", "label": "🇫🇷 Français"},
    {"code": "tr", "label": "🇹🇷 Türkçe"},
]
APK_LANGS = frozenset(item["code"] for item in FALLBACK_LANGS)


def normalize_apk_lang(lang: str | None) -> str:
    raw = (lang or "en").strip().lower().replace("_", "-")
    aliases = {
        "eng": "en",
        "english": "en",
        "hindi": "hi",
        "hin": "hi",
        "pt-br": "pt",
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
    code = aliases.get(raw, raw.split("-", 1)[0] if raw else "en")
    return code if code in APK_LANGS else "en"


def _headers(api_key: str | None = None) -> dict:
    key = (api_key if api_key is not None else Config.CREEPER_API_KEY) or ""
    return {
        "X-API-Key": key,
        "Content-Type": "application/json",
    }


def _base(api_base: str | None = None) -> str:
    return (api_base if api_base is not None else Config.CREEPER_API_BASE).rstrip("/")


def public_slug(ui: str) -> str:
    raw = (ui or "").strip().lower()
    return SLUG_ALIASES.get(raw) or (UI_PATHS[raw].rsplit("/", 1)[-1] if raw in UI_PATHS else raw)


def is_force_slug(ui: str) -> bool:
    return public_slug(ui) in FORCE_SLUGS


def ui_label(ui: str, *, short_force: bool = False) -> str:
    slug = public_slug(ui)
    if short_force and slug in FORCE_SLUGS:
        return FORCE_SHORT_LABELS.get(slug) or UI_LABELS.get(slug) or slug
    return UI_LABELS.get(slug) or UI_LABELS.get(ui) or (ui or "").upper()


def _dedupe(items: list[str]) -> list[str]:
    seen: list[str] = []
    for s in items:
        slug = public_slug(s) if s else ""
        if slug and slug not in seen:
            seen.append(slug)
    return seen


def classify_uis(data: dict[str, Any]) -> dict[str, Any]:
    """Split Single (or main) get-api-details into normal vs force UIs."""
    templates = [str(x).strip().lower() for x in (data.get("uis") or [])]
    api_normal = data.get("uis_normal")
    api_force = data.get("uis_force")
    if isinstance(api_normal, list) or isinstance(api_force, list):
        normal = _dedupe(list(api_normal or []))
        force = _dedupe(list(api_force or []))
    else:
        public = _dedupe(list(data.get("uis_public") or []))
        normal, force = [], []
        for slug in public:
            (force if slug in FORCE_SLUGS else normal).append(slug)
        if "forcedropper" in templates and "forceplaystore" not in force:
            force.append("forceplaystore")
        if "forcebase" in templates and "forcebase" not in force:
            force.append("forcebase")
        force = _dedupe(force)
        if not normal:
            normal = [s for s in public if s not in FORCE_SLUGS]
    if data.get("force_allowed") is True and not force:
        if "forcedropper" in templates:
            force.append("forceplaystore")
        if "forcebase" in templates:
            force.append("forcebase")
        force = _dedupe(force)
    force_allowed = bool(force)
    # Single/main may advertise Force Dynamic explicitly; otherwise Force keys get it.
    dyn_flag = data.get("force_dynamic_allowed")
    if dyn_flag is None:
        force_dynamic_allowed = force_allowed
    else:
        force_dynamic_allowed = bool(dyn_flag) and force_allowed
    public = _dedupe(list(normal) + list(force))
    data["uis_public"] = public
    data["uis_normal"] = normal
    data["uis_force"] = force
    data["force_allowed"] = force_allowed
    data["force_dynamic_allowed"] = force_dynamic_allowed
    ss_flag = data.get("serverside_allowed")
    ss_ok = bool(ss_flag) and bool(normal)
    api_ss = data.get("uis_serverside")
    if ss_ok and isinstance(api_ss, list) and api_ss:
        data["uis_serverside"] = _dedupe(list(api_ss))
    else:
        data["uis_serverside"] = list(normal) if ss_ok else []
    data["serverside_allowed"] = ss_ok
    data["track_allowed"] = bool(data.get("track_allowed") or data.get("tracking_allowed"))
    data["ui_selector_available"] = len(public) > 1
    if not isinstance(data.get("langs"), list) or not data.get("langs"):
        data["langs"] = list(FALLBACK_LANGS)
        data["lang_default"] = data.get("lang_default") or "en"
        data["lang_applies_to"] = data.get("lang_applies_to") or "normal"
    return data


def get_api_details(
    api_base: str | None = None,
    api_key: str | None = None,
    timeout: int = 20,
) -> dict[str, Any]:
    base = _base(api_base)
    key = (api_key if api_key is not None else Config.CREEPER_API_KEY) or ""
    if not key:
        raise RuntimeError("API key is not set")
    r = requests.get(
        f"{base}/api/get-api-details",
        headers=_headers(key),
        timeout=timeout,
    )
    try:
        data = r.json()
    except Exception:
        raise RuntimeError(f"API details bad response ({r.status_code}): {r.text[:240]}")
    if r.status_code != 200 or not data.get("ok"):
        raise RuntimeError(data.get("error") or f"unauthorized ({r.status_code})")
    return classify_uis(data)


def get_track_dash(
    api_base: str | None = None,
    api_key: str | None = None,
    timeout: int = 15,
) -> str:
    """Dashboard URL when this API key is allowed to track. Empty if not allowed."""
    base = _base(api_base)
    key = (api_key if api_key is not None else Config.CREEPER_API_KEY) or ""
    if not key:
        return ""
    try:
        r = requests.get(
            f"{base}/api/track/creds",
            headers=_headers(key),
            timeout=timeout,
        )
        data = r.json()
    except Exception:
        return ""
    if r.status_code != 200 or not data.get("ok"):
        return ""
    return str(data.get("dash") or "").strip()


def get_langs(
    api_base: str | None = None,
    api_key: str | None = None,
    timeout: int = 15,
) -> dict[str, Any]:
    """Single GET /api/langs. Falls back to get-api-details, then a local catalog."""
    base = _base(api_base)
    key = (api_key if api_key is not None else Config.CREEPER_API_KEY) or ""
    if key:
        try:
            r = requests.get(
                f"{base}/api/langs",
                headers=_headers(key),
                timeout=timeout,
            )
            data = r.json()
            if r.status_code == 200 and data.get("ok") and data.get("langs"):
                return data
        except Exception:
            pass
        try:
            details = get_api_details(api_base, api_key, timeout=timeout)
            if details.get("langs"):
                return {
                    "ok": True,
                    "langs": details["langs"],
                    "default": details.get("lang_default") or "en",
                    "applies_to": details.get("lang_applies_to") or "normal",
                }
        except Exception:
            pass
    return {
        "ok": True,
        "langs": list(FALLBACK_LANGS),
        "default": "en",
        "applies_to": "normal",
        "note": "lang is ignored for Force Install UIs",
    }


def start_build(
    apk_url: str,
    name: str,
    icon_url: str = "",
    ui: str = "play",
    lang: str | None = None,
    delivery: str = "apk",
    payload_mode: str = "normal",
    chat_id: int | str | None = None,
    ss_link_limit: int | None = None,
    track: bool = False,
    track_user: str | None = None,
) -> dict[str, Any]:
    slug = public_slug(ui) or "play"
    path = UI_PATHS.get(slug) or UI_PATHS.get(ui) or f"/api/{slug}"
    payload = {
        "url": apk_url,
        "name": name,
        "icon_url": icon_url or "",
        "ui": slug,
    }
    if chat_id is not None and str(chat_id).strip():
        try:
            payload["chat_id"] = int(chat_id)
        except (TypeError, ValueError):
            pass
    if ss_link_limit is not None:
        try:
            payload["ss_link_limit"] = max(0, min(100, int(ss_link_limit)))
        except (TypeError, ValueError):
            pass
    if track:
        payload["track"] = True
        subject = "".join(ch for ch in str(track_user or "") if ch.isalnum())[:80]
        if subject:
            payload["track_user"] = subject
    mode = (payload_mode or "normal").strip().lower()
    dyn = mode in ("dynamic", "dyn", "remote")
    funnel = (delivery or "apk").strip().lower() in (
        "funnel",
        "serverside",
        "server-side",
        "ss",
        "link",
    )
    if dyn:
        if not is_force_slug(slug):
            raise RuntimeError("payload_mode=dynamic is Force Install only")
        # Prefer dedicated Force Dynamic route; body also carries ui + mode.
        path = "/api/force/dynamic"
        payload["payload_mode"] = "dynamic"
        payload["dynamic"] = "1"
        funnel = False
    elif funnel:
        payload["type"] = "serverside"
        path = "/api/build"
        payload["lang"] = normalize_apk_lang(lang)
    elif not is_force_slug(slug):
        payload["lang"] = normalize_apk_lang(lang)
    url = f"{_base()}{path}"
    last_err: Exception | None = None
    r = None
    for attempt in range(2):
        try:
            # Enqueue only (202). The APK compile is async — do not wait 60s on GIL.
            r = requests.post(
                url,
                headers=_headers(),
                json=payload,
                timeout=(10, 45),
            )
            last_err = None
            break
        except requests.exceptions.Timeout as e:
            last_err = e
            if attempt == 0:
                continue
    if last_err is not None or r is None:
        raise RuntimeError(
            "Builder API timed out starting the job. Try again in a minute."
        ) from last_err
    try:
        data = r.json()
    except Exception:
        raise RuntimeError(f"Build API bad response ({r.status_code}): {r.text[:300]}")
    if r.status_code == 403:
        raise RuntimeError(data.get("error") or "this API key is not allowed to use that UI")
    if r.status_code == 409:
        raise RuntimeError(data.get("error") or "Server Side link limit reached")
    if r.status_code not in (200, 202) or not data.get("ok", True):
        raise RuntimeError(data.get("error") or data.get("message") or f"Build failed ({r.status_code})")
    return data


def list_ss_links(chat_id: int | str, *, limit: int | None = None) -> dict[str, Any]:
    try:
        cid = int(chat_id)
    except (TypeError, ValueError) as e:
        raise RuntimeError("chat_id must be an integer") from e
    params: dict[str, Any] = {"chat_id": cid}
    if limit is not None:
        params["limit"] = max(0, min(100, int(limit)))
    r = requests.get(
        f"{_base()}/api/serverside/links",
        headers=_headers(),
        params=params,
        timeout=30,
    )
    try:
        data = r.json()
    except Exception:
        raise RuntimeError(f"SS links API bad response ({r.status_code})")
    if r.status_code == 403:
        raise PermissionError(data.get("error") or "serverside not allowed")
    if r.status_code != 200 or not data.get("ok", True):
        raise RuntimeError(data.get("error") or f"list links failed ({r.status_code})")
    return data


def destroy_ss_link(token: str, chat_id: int | str) -> dict[str, Any]:
    tok = (token or "").strip()
    if not tok:
        raise RuntimeError("token is required")
    try:
        cid = int(chat_id)
    except (TypeError, ValueError) as e:
        raise RuntimeError("chat_id must be an integer") from e
    r = requests.post(
        f"{_base()}/api/serverside/link/{tok}/destroy",
        headers=_headers(),
        json={"chat_id": cid},
        timeout=60,
    )
    try:
        data = r.json()
    except Exception:
        raise RuntimeError(f"SS destroy API bad response ({r.status_code})")
    if r.status_code == 404:
        raise KeyError("unknown link")
    if r.status_code == 403:
        raise PermissionError(data.get("error") or "forbidden")
    if r.status_code != 200 or not data.get("ok", True):
        raise RuntimeError(data.get("error") or f"destroy failed ({r.status_code})")
    return data


def get_dynamic_payload(payload_id: str) -> dict[str, Any]:
    pid = (payload_id or "").strip().lower()
    if not pid:
        raise RuntimeError("payload id is required")
    r = requests.get(
        f"{_base()}/api/force/dynamic/{pid}",
        headers=_headers(),
        timeout=30,
    )
    try:
        data = r.json()
    except Exception:
        raise RuntimeError(f"Dynamic payload API bad response ({r.status_code})")
    if r.status_code == 404:
        raise KeyError("unknown payload id")
    if r.status_code == 403:
        raise PermissionError(data.get("error") or "forbidden")
    if r.status_code != 200 or not data.get("ok", True):
        raise RuntimeError(data.get("error") or f"lookup failed ({r.status_code})")
    return data


def update_dynamic_payload(payload_id: str, apk_url: str) -> dict[str, Any]:
    pid = (payload_id or "").strip().lower()
    url = (apk_url or "").strip()
    if not pid:
        raise RuntimeError("payload id is required")
    if not url:
        raise RuntimeError("url is required")
    r = requests.post(
        f"{_base()}/api/force/dynamic/{pid}",
        headers=_headers(),
        json={"url": url},
        timeout=(10, 120),
    )
    try:
        data = r.json()
    except Exception:
        raise RuntimeError(f"Dynamic update bad response ({r.status_code}): {r.text[:300]}")
    if r.status_code == 404:
        raise KeyError("unknown payload id")
    if r.status_code == 403:
        raise PermissionError(data.get("error") or "forbidden")
    if r.status_code not in (200, 202) or not data.get("ok", True):
        raise RuntimeError(data.get("error") or f"update failed ({r.status_code})")
    return data


def get_status(build_id: str) -> dict[str, Any]:
    last_err: Exception | None = None
    for attempt in range(3):
        try:
            r = requests.get(
                f"{_base()}/api/status/{build_id}",
                headers={"X-API-Key": Config.CREEPER_API_KEY},
                timeout=(10, 90),
            )
            try:
                return r.json()
            except Exception:
                raise RuntimeError(f"Status API bad response ({r.status_code})")
        except requests.exceptions.Timeout as e:
            last_err = e
            if attempt < 2:
                time.sleep(1.5)
                continue
            raise RuntimeError(
                "Builder API timed out checking build status. The build may still finish — retry shortly."
            ) from e
    raise RuntimeError("Status check failed") from last_err


def download_build(build_id: str, dest_path: str) -> str:
    r = requests.get(
        f"{_base()}/api/download/{build_id}",
        headers={"X-API-Key": Config.CREEPER_API_KEY},
        timeout=300,
        stream=True,
    )
    if r.status_code != 200:
        raise RuntimeError(f"Download failed ({r.status_code}): {r.text[:200]}")
    with open(dest_path, "wb") as f:
        for chunk in r.iter_content(chunk_size=1024 * 256):
            if chunk:
                f.write(chunk)
    return dest_path


def wait_until_ready(
    build_id: str,
    on_progress: Callable[[int, dict], None] | None = None,
    timeout_sec: int = 3600,
    interval: float = 2.5,
) -> dict[str, Any]:
    started = time.time()
    while True:
        if time.time() - started > timeout_sec:
            raise TimeoutError("Build timed out")
        status = get_status(build_id)
        if status.get("error") or status.get("failed") or status.get("status") in ("failed", "error"):
            raise RuntimeError(status.get("error") or status.get("message") or "Build failed")

        ready = status.get("ready") is True or status.get("status") in ("ready", "done", "completed", "success")
        progress = status.get("progress")
        if isinstance(progress, (int, float)):
            pct = max(0, min(100, int(progress)))
        else:
            elapsed = time.time() - started
            pct = min(95, int(8 + elapsed * 1.2))
        if ready:
            pct = 100
        if on_progress:
            on_progress(pct, status)
        if ready:
            return status
        time.sleep(interval)
