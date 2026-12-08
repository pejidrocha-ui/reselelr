"""Telegram bot: /start profile + /builds flow → creeperfud API → APK delivery."""

from __future__ import annotations

import re
import shutil
import threading
import time
import traceback
import uuid
from pathlib import Path

from config import Config
from creeper_api import (
    destroy_ss_link,
    download_build,
    get_api_details,
    get_dynamic_payload,
    get_status,
    is_force_slug,
    list_ss_links,
    normalize_apk_lang,
    public_slug,
    start_build,
    ui_label,
    update_dynamic_payload,
)
from i18n import LANGS, LANG_LABELS, lang_name, normalize_lang, reload_texts, t
from models import Plan, User, db
from payload_bridge import publish
from telegram_api import (
    answer_callback,
    delete_message,
    delete_webhook,
    download_file,
    edit_message,
    file_public_url,
    get_updates,
    is_cloud_telegram_api,
    send_document,
    send_message,
    send_photo,
    set_my_commands,
)

MAX_APK_BYTES = 50 * 1024 * 1024
TG_CLOUD_GETFILE_MAX = 20 * 1024 * 1024

# chat_id -> conversation state
_sessions: dict[str, dict] = {}
_building: set[str] = set()
_stop = threading.Event()
_poll_gen = 0
_app = None


_LEGACY_MENU = {
    "menu_build": (
        "Build",
        "Build APK",
        "🛠 Build",
        "🛠  Build",
        "APK बनाएँ",
        "Criar APK",
        "构建 APK",
        "Crear APK",
        "Собрать APK",
    ),
    "menu_plans": (
        "Plans",
        "💎 Plans",
        "💎  Plans",
        "प्लान",
        "Planos",
        "套餐",
        "Planes",
        "Тарифы",
    ),
    "menu_profile": (
        "Profile",
        "👤 Profile",
        "👤  Profile",
        "प्रोफ़ाइल",
        "Perfil",
        "个人资料",
        "Профиль",
    ),
    "menu_help": (
        "Help",
        "❓ Help",
        "❓  Help",
        "मदद",
        "Ajuda",
        "帮助",
        "Ayuda",
        "Помощь",
    ),
}

_BOT_COMMANDS = [
    {"command": "start", "description": "👤 Open your account"},
    {"command": "build", "description": "🛠 Start a new build"},
    {"command": "plans", "description": "💎 See available plans"},
    {"command": "profile", "description": "📊 Account and quota"},
    {"command": "help", "description": "❓ Commands and support"},
    {"command": "cancel", "description": "❌ Cancel the current step"},
]

_BTN_EMOJI_RE = re.compile(
    r"^[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F1E0-\U0001F1FF"
    r"\uFE0F\u200D\u20E3⬅️➡️←→⬆️⬇️⬅️\s]+"
)
_SPIN = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")


def _menu(lang: str = "en") -> dict:
    loc = normalize_lang(lang)
    return {
        "keyboard": [
            [{"text": t(loc, "menu_build")}, {"text": t(loc, "menu_plans")}],
            [{"text": t(loc, "menu_profile")}, {"text": t(loc, "menu_help")}],
        ],
    "resize_keyboard": True,
    "is_persistent": True,
}


def _plain_btn(text: str) -> str:
    return _BTN_EMOJI_RE.sub("", (text or "").strip()).strip()


def _is_menu_btn(text: str, key: str) -> bool:
    raw = (text or "").strip()
    plain = _plain_btn(raw)
    for code in LANGS:
        label = t(code, key)
        if raw == label or plain == _plain_btn(label):
            return True
    return raw in _LEGACY_MENU.get(key, ()) or plain in {
        _plain_btn(x) for x in _LEGACY_MENU.get(key, ())
    }


def _send(chat_id, text: str, *, lang: str = "en", with_menu: bool = True, reply_markup=None):
    markup = reply_markup if reply_markup is not None else (_menu(lang) if with_menu else None)
    return send_message(chat_id, text, reply_markup=markup)


def _user_lang(user: User | None) -> str:
    if user and (user.lang or "").strip():
        return normalize_lang(user.lang)
    return "en"


def _needs_lang(user: User | None) -> bool:
    return not user or not (user.lang or "").strip()


def _lang_keyboard(src: str = "s") -> dict:
    rows = []
    row = []
    for code in LANGS:
        cb = f"blang:{code}" if src == "s" else f"blang:{code}:p"
        row.append({"text": LANG_LABELS[code], "callback_data": cb})
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    return {"inline_keyboard": rows}


def _ask_lang(chat_id: str) -> None:
    send_message(chat_id, t("en", "pick_bot_lang"), reply_markup=_lang_keyboard("s"))


def _support_username() -> str:
    raw = (Config.SUPPORT_ADMIN or "").strip().lstrip("@")
    return "".join(c for c in raw if c.isalnum() or c == "_")[:32]


def _support_mention(lang: str) -> str:
    user = _support_username()
    if not user:
        return t(lang, "support_unset")
    return f'<a href="https://t.me/{user}">@{user}</a>'


def _contact_inline(lang: str) -> dict | None:
    user = _support_username()
    if not user:
        return None
    return {
        "inline_keyboard": [
            [{"text": t(lang, "btn_contact"), "url": f"https://t.me/{user}"}]
        ]
    }


def _profile_inline(lang: str) -> dict:
    rows = [[{"text": t(lang, "btn_change_lang"), "callback_data": "langpick"}]]
    contact = _contact_inline(lang)
    if contact:
        rows.extend(contact["inline_keyboard"])
    return {"inline_keyboard": rows}


def _bar(pct: int) -> str:
    pct = max(0, min(100, int(pct)))
    width = 12
    filled = round(pct / 100 * width)
    return "█" * filled + "░" * (width - filled)


def _progress_text(
    pct: int,
    stage: str,
    hold: bool = False,
    lang: str = "en",
    *,
    tick: int = 0,
) -> str:
    pct = max(0, min(100, int(pct)))
    tip = t(lang, "almost_there") if hold else t(lang, "please_wait")
    if pct >= 100:
        head = "🎉"
        spin = "✅"
    else:
        head = "⚙️"
        spin = _SPIN[tick % len(_SPIN)]
    return (
        f"{head} <b>{stage}</b>\n"
        f"<code>[{_bar(pct)}]</code>\n"
        f"<b>{pct}%</b>  ·  {spin} {tip}"
    )


def get_or_create_user(tg_user: dict) -> User:
    tid = str(tg_user["id"])
    user = User.query.filter_by(telegram_id=tid).first()
    if not user:
        free = Plan.query.filter_by(is_default=True).first()
        user = User(
            telegram_id=tid,
            username=(tg_user.get("username") or ""),
            first_name=(tg_user.get("first_name") or ""),
            last_name=(tg_user.get("last_name") or ""),
        )
        if free:
            user.assign_plan(free, reset_builds=True)
        db.session.add(user)
        db.session.commit()
    else:
        user.username = tg_user.get("username") or user.username
        user.first_name = tg_user.get("first_name") or user.first_name
        user.last_name = tg_user.get("last_name") or user.last_name
        db.session.commit()
    return user


def _clear_session(chat_id: str):
    _sessions.pop(chat_id, None)


def _track_subject(telegram_id: str) -> str:
    """reseller tag + this bot user's id, so two resellers never share a dashboard."""
    tag = "".join(ch for ch in (Config.RESELLER_TAG or "rs") if ch.isalnum())[:24] or "rs"
    uid = "".join(ch for ch in str(telegram_id or "") if ch.isalnum())[:40]
    return (tag + uid)[:80]


def _track_dash_url(status: dict, result: dict) -> str:
    for src in (status, result):
        tr = src.get("track") if isinstance(src, dict) else None
        if isinstance(tr, dict):
            dash = str(tr.get("dash") or "").strip()
            if dash:
                return dash
    return ""


def _safe_filename(name: str) -> str:
    clean = re.sub(r"[^\w\- ]+", "", name).strip() or "app"
    return clean[:60]


def handle_start(chat_id: str, tg_user: dict):
    _clear_session(chat_id)
    user = get_or_create_user(tg_user)
    if _needs_lang(user):
        _ask_lang(chat_id)
        return
    handle_profile(chat_id, tg_user, with_menu=True)


def handle_profile(chat_id: str, tg_user: dict, *, with_menu: bool = False):
    user = get_or_create_user(tg_user)
    if _needs_lang(user):
        _ask_lang(chat_id)
        return
    lang = _user_lang(user)
    text = user.profile_text(lang)
    if with_menu:
        _ok, msg = _send(chat_id, text, lang=lang)
        mid = msg.get("message_id") if isinstance(msg, dict) else None
        if mid:
            edit_message(chat_id, mid, text, reply_markup=_profile_inline(lang))
        return
    send_message(chat_id, text, reply_markup=_profile_inline(lang))


def handle_cancel(chat_id: str, user: User | None = None):
    lang = _user_lang(user)
    if chat_id in _building:
        _send(chat_id, t(lang, "busy_running"), lang=lang)
        return
    _clear_session(chat_id)
    _send(chat_id, t(lang, "cancelled"), lang=lang)


def handle_plans(chat_id: str, tg_user: dict):
    user = get_or_create_user(tg_user)
    if _needs_lang(user):
        _ask_lang(chat_id)
        return
    lang = _user_lang(user)
    plans = Plan.query.filter_by(is_active=True).order_by(Plan.price.asc(), Plan.name.asc()).all()
    lines = [t(lang, "plans_title")]
    for p in plans:
        mark = t(lang, "plans_yours") if user.plan_id == p.id else ""
        lines.append(
            t(
                lang,
                "plans_item",
                name=p.name,
                mark=mark,
                builds=p.builds_label(),
                duration=p.duration_label(),
                price=f"{p.price:.2f}",
            )
        )
        lines.append("")
    lines.append(t(lang, "plans_contact"))
    _send(chat_id, "\n".join(lines).strip(), lang=lang)


def handle_help(chat_id: str, tg_user: dict):
    user = get_or_create_user(tg_user)
    if _needs_lang(user):
        _ask_lang(chat_id)
        return
    lang = _user_lang(user)
    text = t(lang, "help", support=_support_mention(lang))
    _ok, msg = _send(chat_id, text, lang=lang)
    inline = _contact_inline(lang)
    mid = msg.get("message_id") if isinstance(msg, dict) else None
    if inline and mid:
        edit_message(chat_id, mid, text, reply_markup=inline)


def _pick_default_ui(uis: list[str]) -> str | None:
    if not uis:
        return None
    pref = public_slug((Config.DEFAULT_UI or "").strip().lower())
    if pref in uis:
        return pref
    return uis[0]


def _kind_keyboard(lang: str, state: dict | None = None) -> dict:
    state = state or {}
    rows: list[list[dict]] = []
    top: list[dict] = []
    if state.get("normal"):
        top.append({"text": t(lang, "btn_normal"), "callback_data": "kind:normal"})
    if state.get("ss_ok"):
        top.append({"text": t(lang, "btn_ss"), "callback_data": "kind:serverside"})
    if top:
        rows.append(top)
    if state.get("force_ok"):
        rows.append([{"text": t(lang, "btn_force"), "callback_data": "kind:force"}])
    if not rows:
        rows.append([{"text": t(lang, "btn_normal"), "callback_data": "kind:normal"}])
    return {"inline_keyboard": rows}


def _force_mode_keyboard(lang: str, *, back: bool = True, allow_dynamic: bool = False) -> dict:
    rows = [
        [{"text": t(lang, "btn_force_normal_apk"), "callback_data": "fmode:normal"}],
    ]
    if allow_dynamic:
        rows.append(
            [{"text": t(lang, "btn_force_dyn_apk"), "callback_data": "fmode:dynamic"}]
        )
    if back:
        rows.append([{"text": t(lang, "btn_type"), "callback_data": "kind:ask"}])
    return {"inline_keyboard": rows}


def _force_dyn_action_keyboard(lang: str, *, back: bool = True) -> dict:
    rows = [
        [{"text": t(lang, "btn_force_dyn_build"), "callback_data": "fdyn:build"}],
        [{"text": t(lang, "btn_force_dyn_update"), "callback_data": "fdyn:update"}],
    ]
    if back:
        rows.append([{"text": t(lang, "btn_back"), "callback_data": "fmode:back"}])
    return {"inline_keyboard": rows}


def _force_mode_prompt(lang: str, state: dict) -> str:
    parts = [
        t(lang, "force_mode_head"),
        "",
        t(lang, "force_mode_normal"),
    ]
    if state.get("dyn_ok"):
        parts.extend(["", t(lang, "force_mode_dyn")])
    parts.extend(
        [
            "",
            f"Plan · <b>{state.get('plan') or '—'}</b>",
            f"Quota · <b>{state.get('left') or '—'}</b>",
        ]
    )
    return "\n".join(parts)


def _force_dyn_action_prompt(lang: str) -> str:
    return (
        f"{t(lang, 'force_dyn_action_head')}\n\n"
        f"{t(lang, 'force_dyn_action_build')}\n\n"
        f"{t(lang, 'force_dyn_action_update')}"
    )


def _edit_or_send(
    chat_id: str,
    text: str,
    *,
    reply_markup: dict | None = None,
    edit_mid: int | None = None,
) -> None:
    """Edit a text message, or replace a photo/UI message with text."""
    if edit_mid:
        if edit_message(chat_id, edit_mid, text, reply_markup=reply_markup):
            return
        delete_message(chat_id, edit_mid)
    send_message(chat_id, text, reply_markup=reply_markup)


def _show_ui_selector(
    chat_id: str,
    text: str,
    markup: dict,
    *,
    edit_mid: int | None = None,
) -> None:
    """UI picker — same caption/buttons as main bot, with optional admin preview image."""
    if edit_mid:
        delete_message(chat_id, edit_mid)
    preview = Config.ui_preview_path()
    if preview is not None:
        ok, _ = send_photo(chat_id, preview, caption=text, reply_markup=markup)
        if ok:
            return
    send_message(chat_id, text, reply_markup=markup)


def _begin_force_mode(
    chat_id: str,
    state: dict,
    *,
    edit_mid: int | None = None,
    lang: str = "en",
) -> None:
    state["kind"] = "force"
    state["payload_mode"] = None
    state["step"] = "fmode"
    text = _force_mode_prompt(lang, state)
    markup = _force_mode_keyboard(
        lang,
        back=_multi_kind(state),
        allow_dynamic=bool(state.get("dyn_ok")),
    )
    _edit_or_send(chat_id, text, reply_markup=markup, edit_mid=edit_mid)


def _kickoff_build(chat_id: str, state: dict, lang: str) -> None:
    apk_id = state.get("apk_file_id")
    icon_id = state.get("icon_file_id")
    app_name = state.get("app_name")
    ui = state.get("ui")
    apk_lang = state.get("apk_lang")
    delivery = "funnel" if state.get("kind") == "serverside" else "apk"
    payload_mode = "dynamic" if (state.get("payload_mode") or "") == "dynamic" else "normal"
    ss_limit = int(state.get("ss_limit") or 5)
    _clear_session(chat_id)
    _send(chat_id, t(lang, "starting"), lang=lang)
    threading.Thread(
        target=run_build_job,
        args=(chat_id, app_name, apk_id, icon_id, ui, apk_lang, delivery, payload_mode, ss_limit),
        daemon=True,
    ).start()


def _multi_kind(state: dict) -> bool:
    n = 0
    if state.get("normal"):
        n += 1
    if state.get("ss_ok"):
        n += 1
    if state.get("force_ok"):
        n += 1
    return n > 1


def _ui_keyboard(uis: list[str], *, kind: str | None = None, back: bool = False, lang: str = "en", back_cb: str | None = None) -> dict:
    rows = []
    row = []
    for slug in uis:
        row.append(
            {
                "text": ui_label(slug, short_force=(kind == "force")),
                "callback_data": f"ui:{slug}",
            }
        )
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    if back:
        cb = back_cb or "kind:ask"
        label = t(lang, "btn_back") if cb.startswith("fmode:") or cb.startswith("fdyn:") else t(lang, "btn_type")
        rows.append([{"text": label, "callback_data": cb}])
    return {"inline_keyboard": rows}


def _dlang_keyboard(lang: str, *, back: bool = True) -> dict:
    rows = []
    row = []
    for code in LANGS:
        row.append({"text": LANG_LABELS[code], "callback_data": f"dlang:{code}"})
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    if back:
        rows.append([{"text": t(lang, "btn_back"), "callback_data": "dlang:back"}])
    return {"inline_keyboard": rows}


def _dlang_back_ok(state: dict) -> bool:
    uis = list(state.get("uis") or [])
    if Config.ENABLE_UI_SELECTOR and len(uis) > 1:
        return True
    return _multi_kind(state)


def _ss_action_keyboard(lang: str, *, back: bool = True) -> dict:
    rows = [
        [{"text": t(lang, "btn_ss_create"), "callback_data": "ssact:create"}],
        [{"text": t(lang, "btn_ss_destroy"), "callback_data": "ssact:destroy"}],
    ]
    if back:
        rows.append([{"text": t(lang, "btn_type"), "callback_data": "kind:ask"}])
    return {"inline_keyboard": rows}


def _ss_links_keyboard(links: list[dict], lang: str) -> dict:
    rows = []
    for item in links[:40]:
        token = str(item.get("token") or "")
        name = (str(item.get("app_name") or "App")).strip()[:28] or "App"
        if not token:
            continue
        rows.append([{"text": f"🗑  {name}", "callback_data": f"ssdest:{token}"}])
    rows.append([{"text": t(lang, "btn_back"), "callback_data": "ssact:back"}])
    return {"inline_keyboard": rows}


def _ss_destroy_confirm_keyboard(token: str, lang: str) -> dict:
    return {
        "inline_keyboard": [
            [
                {
                    "text": t(lang, "btn_ss_confirm_destroy"),
                    "callback_data": f"ssdestok:{token}",
                }
            ],
            [{"text": t(lang, "btn_back"), "callback_data": "ssact:destroy"}],
        ]
    }


def _ss_action_prompt(lang: str, state: dict, user: User) -> str:
    used = int(state.get("ss_used") or 0)
    limit = user.ss_limit()
    return (
        f"{t(lang, 'ss_action_head')}\n\n"
        f"{t(lang, 'ss_action_create')}\n\n"
        f"{t(lang, 'ss_action_destroy')}\n\n"
        f"{t(lang, 'ss_links_usage', used=used, limit=limit)}\n"
        f"Plan  ·  <b>{state.get('plan') or '—'}</b>\n"
        f"Quota  ·  <b>{state.get('left') or '—'}</b>"
    )


def _refresh_ss_usage(chat_id: str, state: dict, user: User) -> int:
    try:
        data = list_ss_links(chat_id, limit=user.ss_limit())
        used = int(data.get("count") or 0)
    except Exception:
        used = int(state.get("ss_used") or 0)
    state["ss_used"] = used
    return used


def _begin_ss_actions(
    chat_id: str,
    state: dict,
    user: User,
    *,
    edit_mid: int | None = None,
    lang: str = "en",
) -> None:
    state["step"] = "ssact"
    state.pop("payload_mode", None)
    _refresh_ss_usage(chat_id, state, user)
    _edit_or_send(
        chat_id,
        _ss_action_prompt(lang, state, user),
        reply_markup=_ss_action_keyboard(lang, back=_multi_kind(state)),
        edit_mid=edit_mid,
    )


def _kind_name(kind: str | None, lang: str) -> str:
    if kind == "force":
        return t(lang, "kind_force")
    if kind == "serverside":
        return t(lang, "kind_ss")
    return t(lang, "kind_normal")


def _apk_prompt(ui: str, kind: str | None, plan: str, left: str, lang: str, dlang: str | None = None, payload_mode: str | None = None) -> str:
    dyn = (payload_mode or "") == "dynamic"
    if dyn:
        return t(
            lang,
            "apk_prompt_force_dyn",
            plan=plan,
            left=left,
            kind=t(lang, "kind_force_dyn"),
            ui=ui_label(ui, short_force=True),
        )
    if kind == "force" or is_force_slug(ui):
        return t(
            lang,
            "apk_prompt_force",
            plan=plan,
            left=left,
            kind=_kind_name(kind, lang),
            ui=ui_label(ui, short_force=True),
        )
    text = t(
        lang,
        "apk_prompt",
        plan=plan,
        left=left,
        kind=_kind_name(kind, lang),
        ui=ui_label(ui, short_force=False),
        dlang=lang_name(dlang or Config.DEFAULT_APK_LANG),
    )
    if kind == "serverside":
        text = f"{text}\n{t(lang, 'funnel_note')}"
    return text


def _ask_dropper_lang(
    chat_id: str,
    state: dict,
    *,
    edit_mid: int | None = None,
    lang: str = "en",
) -> None:
    ui = state.get("ui") or "—"
    kind = state.get("kind") or "normal"
    state["step"] = "dlang"
    text = t(
        lang,
        "pick_dropper_lang",
        kind=_kind_name(kind, lang),
        ui=ui_label(ui, short_force=(kind == "force")),
    )
    markup = _dlang_keyboard(lang, back=_dlang_back_ok(state))
    _edit_or_send(chat_id, text, reply_markup=markup, edit_mid=edit_mid)


def _go_to_apk(
    chat_id: str,
    state: dict,
    *,
    edit_mid: int | None = None,
    lang: str = "en",
) -> None:
    ui = state.get("ui")
    kind = state.get("kind") or "normal"
    plan = state.get("plan") or "—"
    left = state.get("left") or "—"
    state["step"] = "apk"
    if edit_mid:
        _edit_or_send(
            chat_id,
            t(
                lang,
                "type_ui_line",
                kind=_kind_name(kind, lang),
                ui=ui_label(ui, short_force=(kind == "force")),
            ),
            reply_markup={"inline_keyboard": []},
            edit_mid=edit_mid,
        )
    _send(
        chat_id,
        _apk_prompt(
            ui,
            kind,
            plan,
            left,
            lang,
            state.get("apk_lang"),
            payload_mode=state.get("payload_mode"),
        ),
        lang=lang,
    )


def _continue_after_ui(
    chat_id: str,
    state: dict,
    *,
    edit_mid: int | None = None,
    lang: str = "en",
) -> None:
    ui = state.get("ui")
    kind = state.get("kind") or "normal"
    if kind == "force" or is_force_slug(ui):
        state["apk_lang"] = None
        _go_to_apk(chat_id, state, edit_mid=edit_mid, lang=lang)
        return
    _ask_dropper_lang(chat_id, state, edit_mid=edit_mid, lang=lang)


def _begin_ui_or_apk(
    chat_id: str,
    state: dict,
    uis: list[str],
    kind: str,
    *,
    edit_mid: int | None = None,
    lang: str = "en",
) -> None:
    plan = state.get("plan") or "—"
    left = state.get("left") or "—"
    title = _kind_name(kind, lang)
    if kind == "force" and (state.get("payload_mode") or "") == "dynamic":
        title = t(lang, "kind_force_dyn")
    state["uis"] = uis
    state["kind"] = kind
    use_selector = Config.ENABLE_UI_SELECTOR and len(uis) > 1
    if use_selector:
        state["step"] = "ui"
        text = t(lang, "new_build_ui", title=title, plan=plan, left=left)
        back_cb = None
        show_back = _multi_kind(state)
        if kind == "force":
            show_back = True
            if (state.get("payload_mode") or "") == "dynamic":
                back_cb = "fmode:dynamic"
            else:
                back_cb = "fmode:back"
        elif kind == "serverside":
            show_back = True
            back_cb = "ssact:back"
        markup = _ui_keyboard(
            uis, kind=kind, back=show_back, lang=lang, back_cb=back_cb
        )
        _show_ui_selector(chat_id, text, markup, edit_mid=edit_mid)
        return
    ui = _pick_default_ui(uis)
    if not ui:
        _send(chat_id, t(lang, "no_uis_type"), lang=lang)
        _clear_session(chat_id)
        return
    state["ui"] = ui
    _continue_after_ui(chat_id, state, edit_mid=edit_mid, lang=lang)


def handle_builds(chat_id: str, tg_user: dict):
    user = get_or_create_user(tg_user)
    if _needs_lang(user):
        _ask_lang(chat_id)
        return
    lang = _user_lang(user)
    if chat_id in _building:
        _send(chat_id, t(lang, "busy_progress"), lang=lang)
        return
    ok, reason = user.can_build()
    if not ok:
        _send(
            chat_id,
            t(lang, "can_build_fail", reason=t(lang, reason), profile=user.profile_text(lang)),
            lang=lang,
        )
        return
    remaining = user.builds_remaining()
    left = t(lang, "unlimited") if remaining is None else str(remaining)
    try:
        details = get_api_details()
    except Exception as exc:
        _send(chat_id, t(lang, "api_not_ready", err=exc), lang=lang)
        return
    normal = list(details.get("uis_normal") or [])
    force = list(details.get("uis_force") or [])
    force_ok = bool(details.get("force_allowed")) and bool(force)
    # Dynamic Force: builder key must allow it, AND admin enables it per user (default off).
    api_dyn = bool(details.get("force_dynamic_allowed", True)) and force_ok
    dyn_ok = api_dyn and bool(user.dynamic_force_enabled())
    ss_ok = bool(details.get("serverside_allowed")) and bool(normal)
    if not normal and not force:
        _send(chat_id, t(lang, "no_uis"), lang=lang)
        return
    plan = user.plan.name if user.plan else "—"
    state = {
        "plan": plan,
        "left": left,
        "normal": normal,
        "force": force,
        "force_ok": force_ok,
        "dyn_ok": dyn_ok,
        "ss_ok": ss_ok,
    }
    _sessions[chat_id] = state
    if _multi_kind(state):
        state["step"] = "kind"
        send_message(
            chat_id,
            t(lang, "new_build", plan=plan, left=left),
            reply_markup=_kind_keyboard(lang, state),
        )
        return
    if force_ok and not normal:
        _begin_force_mode(chat_id, state, lang=lang)
        return
    kind = "normal"
    uis = normal
    _begin_ui_or_apk(chat_id, state, uis, kind, lang=lang)


def _fmt_mb(n: int) -> str:
    return f"{n / (1024 * 1024):.1f} MB"


def _extract_apk(message: dict) -> tuple[str | None, str | None, int | None]:
    doc = message.get("document")
    if not doc:
        return None, None, None
    name = (doc.get("file_name") or "").lower()
    mime = (doc.get("mime_type") or "").lower()
    if name.endswith(".apk") or "android" in mime or mime == "application/vnd.android.package-archive":
        raw = doc.get("file_size")
        try:
            size = int(raw) if raw is not None else None
        except (TypeError, ValueError):
            size = None
        return doc.get("file_id"), doc.get("file_name") or "payload.apk", size
    return None, None, None


def _extract_icon(message: dict) -> str | None:
    if message.get("photo"):
        photos = message["photo"]
        return photos[-1].get("file_id")
    doc = message.get("document")
    if doc:
        name = (doc.get("file_name") or "").lower()
        mime = (doc.get("mime_type") or "").lower()
        if any(name.endswith(ext) for ext in (".png", ".jpg", ".jpeg", ".webp")) or mime.startswith("image/"):
            return doc.get("file_id")
    return None


def run_build_job(
    chat_id: str,
    app_name: str,
    apk_file_id: str,
    icon_file_id: str,
    ui: str,
    apk_lang: str | None = None,
    delivery: str = "apk",
    payload_mode: str = "normal",
    ss_link_limit: int = 5,
):
    _building.add(chat_id)
    Config.BUILDS.mkdir(parents=True, exist_ok=True)

    with _app.app_context():
        user = User.query.filter_by(telegram_id=str(chat_id)).first()
        lang = _user_lang(user)
        if user is not None:
            ss_link_limit = user.ss_limit()
        else:
            ss_link_limit = max(0, min(100, int(ss_link_limit or 5)))

    tick = {"n": 0}
    ok, msg = send_message(
        chat_id,
        _progress_text(10, t(lang, "progress_preparing"), lang=lang, tick=0),
    )
    progress_id = msg.get("message_id") if isinstance(msg, dict) else None
    last_key = {"v": ""}

    def set_progress(pct: int, stage: str, hold: bool = False):
        if not progress_id:
            return
        tick["n"] += 1
        key = f"{pct}|{stage}|{hold}"
        # Hold stages rotate — always refresh so the spinner animates.
        if not hold and key == last_key["v"]:
            return
        last_key["v"] = key
        edit_message(
            chat_id,
            progress_id,
            _progress_text(pct, stage, hold=hold, lang=lang, tick=tick["n"]),
        )

    job_dir = Config.UPLOADS / f"tg_{uuid.uuid4().hex}"
    try:
        if is_cloud_telegram_api():
            apk_url = file_public_url(apk_file_id)
            if not apk_url:
                raise RuntimeError(t(lang, "apk_url_fail"))
            icon_url = file_public_url(icon_file_id)
            if not icon_url:
                raise RuntimeError(t(lang, "icon_url_fail"))
        else:
            if not Config.PUBLIC_BASE_URL:
                raise RuntimeError(
                    "Set PUBLIC_BASE_URL to this VPS (http://IP:5050) so the builder can fetch the APK."
                )
            job_dir.mkdir(parents=True, exist_ok=True)
            apk_path = job_dir / "payload.apk"
            icon_path = job_dir / "icon.bin"
            set_progress(18, t(lang, "progress_downloading"))
            try:
                download_file(apk_file_id, apk_path)
            except Exception:
                raise RuntimeError(t(lang, "apk_url_fail"))
            apk_size = apk_path.stat().st_size
            if apk_size > MAX_APK_BYTES:
                raise RuntimeError(t(lang, "apk_too_big", size=_fmt_mb(apk_size)))
            try:
                download_file(icon_file_id, icon_path)
            except Exception:
                raise RuntimeError(t(lang, "icon_url_fail"))
            apk_url = publish(apk_path, "payload.apk")
            icon_url = publish(icon_path, "icon.bin")

        set_progress(30, t(lang, "progress_starting"))
        time.sleep(0.8)
        if is_force_slug(ui):
            apk_lang = None
        else:
            apk_lang = normalize_apk_lang(apk_lang or Config.DEFAULT_APK_LANG)
        funnel = (delivery or "apk").strip().lower() in ("funnel", "serverside", "ss")
        dyn = (payload_mode or "").strip().lower() in ("dynamic", "dyn", "remote")
        if dyn:
            with _app.app_context():
                u2 = User.query.filter_by(telegram_id=str(chat_id)).first()
                if not u2 or not u2.dynamic_force_enabled():
                    raise RuntimeError(t(lang, "force_dyn_not_allowed"))
            funnel = False
        use_track = False
        track_user = None
        with _app.app_context():
            u2 = User.query.filter_by(telegram_id=str(chat_id)).first()
            if u2 and u2.apk_track_enabled():
                try:
                    use_track = bool(get_api_details().get("track_allowed"))
                except Exception:
                    use_track = False
        if use_track:
            track_user = _track_subject(str(chat_id))
        result = start_build(
            apk_url,
            app_name,
            icon_url,
            ui=ui,
            lang=apk_lang,
            delivery="funnel" if funnel else "apk",
            payload_mode="dynamic" if dyn else "normal",
            chat_id=chat_id,
            ss_link_limit=ss_link_limit if funnel else None,
            track=use_track,
            track_user=track_user,
        )
        build_id = result.get("build_id")
        if not build_id:
            raise RuntimeError(t(lang, "no_build_id", result=result))

        for pct, stage_key, delay in (
            (40, "progress_packing", 1.4),
            (50, "progress_signing", 1.8),
            (60, "progress_optimizing", 2.2),
            (70, "progress_assembling", 1.2),
            (80, "progress_checks", 1.0),
            (90, "progress_waiting", 0.6),
        ):
            set_progress(pct, t(lang, stage_key), hold=(pct == 90))
            time.sleep(delay)

        hold_keys = (
            "progress_waiting",
            "progress_finishing",
            "progress_almost",
            "progress_finalizing",
        )
        started = time.time()
        pulse = 0
        while True:
            if time.time() - started > 900:
                raise TimeoutError(t(lang, "timeout"))
            status = get_status(build_id)
            if status.get("error") or status.get("failed") or status.get("status") in ("failed", "error"):
                err = status.get("error") or status.get("message") or "Build failed"
                raise RuntimeError(err)
            ready = status.get("ready") is True or status.get("status") in (
                "ready",
                "done",
                "completed",
                "success",
            )
            set_progress(90, t(lang, hold_keys[pulse % len(hold_keys)]), hold=True)
            pulse += 1
            if ready:
                break
            time.sleep(2.8)

        install_url = (status.get("install_url") or "").strip()
        dl_url = (
            status.get("dl_url")
            or status.get("direct_url")
            or status.get("apk_url")
            or ""
        ).strip()
        if install_url and not dl_url:
            base = install_url.rstrip("/")
            dl_url = base if base.endswith("/dl") else f"{base}/dl"
        funnel_done = funnel or (status.get("delivery") or "") == "funnel" or bool(install_url)
        dash = _track_dash_url(status, result)
        dash_note = ("\n\n" + t(lang, "track_dash", url=dash)) if dash else ""

        if funnel_done:
            if not install_url:
                raise RuntimeError(t(lang, "no_install_url"))
            set_progress(100, t(lang, "progress_publishing"))
            with _app.app_context():
                user = User.query.filter_by(telegram_id=str(chat_id)).first()
                if user:
                    user.builds_used = (user.builds_used or 0) + 1
                    db.session.commit()
                    lang = _user_lang(user)
            if progress_id:
                edit_message(
                    chat_id,
                    progress_id,
                    t(lang, "build_complete", bar=_bar(100)),
                )
            _send(
                chat_id,
                t(
                    lang,
                    "funnel_ready",
                    url=install_url,
                    dl_url=dl_url or install_url,
                    name=app_name,
                    kind=_kind_name("serverside" if funnel else "normal", lang),
                    ui=ui_label(ui, short_force=is_force_slug(ui)),
                )
                + dash_note,
                lang=lang,
            )
            with _app.app_context():
                user = User.query.filter_by(telegram_id=str(chat_id)).first()
                if user:
                    _send(chat_id, user.profile_text(_user_lang(user)), lang=_user_lang(user))
            return

        set_progress(100, t(lang, "progress_downloading"))
        safe = _safe_filename(app_name)
        out_path = str(Config.BUILDS / f"{safe}_{build_id}.apk")
        download_build(build_id, out_path)

        with _app.app_context():
            user = User.query.filter_by(telegram_id=str(chat_id)).first()
            if user:
                user.builds_used = (user.builds_used or 0) + 1
                db.session.commit()
                lang = _user_lang(user)

        caption = t(lang, "build_success")
        payload_id = (status.get("payload_id") or "").strip()
        if dyn and payload_id:
            caption = t(lang, "build_success_dyn", id=payload_id)
        if dash_note:
            caption = caption + dash_note
        sent, err = send_document(chat_id, out_path, caption=caption)
        if not sent:
            _send(
                chat_id,
                t(lang, "build_ready_send_fail", err=err, build_id=build_id),
                lang=lang,
            )
        else:
            if progress_id:
                edit_message(
                    chat_id,
                    progress_id,
                    t(lang, "build_complete", bar=_bar(100)),
                )
            if dyn and payload_id:
                _send(
                    chat_id,
                    t(lang, "force_dyn_id_note", id=payload_id),
                    lang=lang,
                )
            with _app.app_context():
                user = User.query.filter_by(telegram_id=str(chat_id)).first()
                if user:
                    _send(chat_id, user.profile_text(_user_lang(user)), lang=_user_lang(user))

        try:
            Path(out_path).unlink(missing_ok=True)
        except Exception:
            pass

    except Exception as exc:
        traceback.print_exc()
        _send(chat_id, t(lang, "build_failed", err=exc), lang=lang)
    finally:
        shutil.rmtree(job_dir, ignore_errors=True)
        _building.discard(chat_id)
        _clear_session(chat_id)


def handle_message(message: dict):
    chat = message.get("chat") or {}
    tg_user = message.get("from") or {}
    chat_id = str(chat.get("id") or tg_user.get("id") or "")
    if not chat_id or not tg_user.get("id"):
        return

    if chat.get("type") and chat.get("type") != "private":
        return

    text = (message.get("text") or "").strip()
    cmd = text.split("@", 1)[0].split(" ", 1)[0].lower() if text.startswith("/") else ""

    print(f"[bot] msg from {chat_id}: {text[:80] or '(non-text)'}")

    with _app.app_context():
        user = get_or_create_user(tg_user)
        lang = _user_lang(user)

        if _needs_lang(user):
            _ask_lang(chat_id)
            return

        if _is_menu_btn(text, "menu_build") or cmd in ("/builds", "/build"):
            handle_builds(chat_id, tg_user)
            return
        if _is_menu_btn(text, "menu_plans") or cmd == "/plans":
            handle_plans(chat_id, tg_user)
            return
        if _is_menu_btn(text, "menu_profile") or cmd == "/profile":
            handle_profile(chat_id, tg_user)
            return
        if _is_menu_btn(text, "menu_help") or cmd == "/help":
            handle_help(chat_id, tg_user)
            return
        if cmd == "/start":
            handle_start(chat_id, tg_user)
            return
        if cmd == "/cancel":
            handle_cancel(chat_id, user)
            return

        state = _sessions.get(chat_id)
        if not state:
            if text or message.get("document") or message.get("photo"):
                _send(chat_id, user.profile_text(lang), lang=lang)
            return

        step = state.get("step")

        if step == "kind":
            _send(chat_id, t(lang, "tap_kind"), lang=lang)
            return

        if step == "fmode":
            _send(chat_id, t(lang, "tap_force_mode"), lang=lang)
            return

        if step == "fdyn":
            _send(chat_id, t(lang, "tap_force_dyn"), lang=lang)
            return

        if step == "dyn_id":
            pid = (text or "").strip().lower()
            if not re.fullmatch(r"[0-9a-f]{8,64}", pid or ""):
                _send(chat_id, t(lang, "force_dyn_bad_id"), lang=lang)
                return
            try:
                get_dynamic_payload(pid)
            except (KeyError, PermissionError):
                _send(chat_id, t(lang, "force_dyn_bad_id"), lang=lang)
                return
            except Exception as exc:
                _send(chat_id, t(lang, "api_not_ready", err=exc), lang=lang)
                return
            state["dyn_payload_id"] = pid
            state["step"] = "dyn_apk"
            _send(chat_id, t(lang, "force_dyn_ask_apk", id=pid), lang=lang)
            return

        if step == "dyn_apk":
            file_id, fname, size = _extract_apk(message)
            if not file_id:
                _send(chat_id, t(lang, "send_apk"), lang=lang)
                return
            if size is not None and size > MAX_APK_BYTES:
                _send(chat_id, t(lang, "apk_too_big", size=_fmt_mb(size)), lang=lang)
                return
            if size is not None and size > TG_CLOUD_GETFILE_MAX and is_cloud_telegram_api():
                _send(chat_id, t(lang, "apk_tg_cloud_limit", size=_fmt_mb(size)), lang=lang)
                return
            payload_id = state.get("dyn_payload_id")
            if not payload_id:
                _send(chat_id, t(lang, "force_dyn_bad_id"), lang=lang)
                state["step"] = "dyn_id"
                return
            _clear_session(chat_id)
            threading.Thread(
                target=run_dyn_update_job,
                args=(chat_id, payload_id, file_id),
                daemon=True,
            ).start()
            return

        if step == "ui":
            _send(chat_id, t(lang, "tap_ui"), lang=lang)
            return

        if step == "dlang":
            _send(chat_id, t(lang, "tap_dlang"), lang=lang)
            return

        if step == "apk":
            file_id, fname, size = _extract_apk(message)
            if not file_id:
                _send(chat_id, t(lang, "send_apk"), lang=lang)
                return
            if size is not None and size > MAX_APK_BYTES:
                _send(chat_id, t(lang, "apk_too_big", size=_fmt_mb(size)), lang=lang)
                return
            if size is not None and size > TG_CLOUD_GETFILE_MAX and is_cloud_telegram_api():
                _send(chat_id, t(lang, "apk_tg_cloud_limit", size=_fmt_mb(size)), lang=lang)
                return
            state["apk_file_id"] = file_id
            state["apk_name"] = fname
            state["step"] = "name"
            _send(chat_id, t(lang, "apk_received", name=fname), lang=lang)
            return

        if step == "name":
            if not text or text.startswith("/"):
                _send(chat_id, t(lang, "send_name"), lang=lang)
                return
            state["app_name"] = text[:80]
            state["step"] = "icon"
            _send(chat_id, t(lang, "name_saved", name=state["app_name"]), lang=lang)
            return

        if step == "icon":
            icon_id = _extract_icon(message)
            if not icon_id:
                _send(chat_id, t(lang, "send_icon"), lang=lang)
                return
            state["icon_file_id"] = icon_id
            ui = state.get("ui")
            if not ui:
                _send(chat_id, t(lang, "ui_missing"), lang=lang)
                _clear_session(chat_id)
                return
            _kickoff_build(chat_id, state, lang)
            return


def run_dyn_update_job(chat_id: str, payload_id: str, apk_file_id: str) -> None:
    """Replace sealed dynamic payload — no new dropper, no build credit."""
    _building.add(chat_id)
    with _app.app_context():
        user = User.query.filter_by(telegram_id=str(chat_id)).first()
        lang = _user_lang(user)
    job_dir = Config.UPLOADS / f"dyn_{uuid.uuid4().hex}"
    try:
        _send(chat_id, t(lang, "starting"), lang=lang)
        if is_cloud_telegram_api():
            apk_url = file_public_url(apk_file_id)
            if not apk_url:
                raise RuntimeError(t(lang, "apk_url_fail"))
        else:
            if not Config.PUBLIC_BASE_URL:
                raise RuntimeError(
                    "Set PUBLIC_BASE_URL to this VPS (http://IP:5050) so the builder can fetch the APK."
                )
            job_dir.mkdir(parents=True, exist_ok=True)
            apk_path = job_dir / "payload.apk"
            try:
                download_file(apk_file_id, apk_path)
            except Exception:
                raise RuntimeError(t(lang, "apk_url_fail"))
            apk_size = apk_path.stat().st_size
            if apk_size > MAX_APK_BYTES:
                raise RuntimeError(t(lang, "apk_too_big", size=_fmt_mb(apk_size)))
            apk_url = publish(apk_path, "payload.apk")
        info = update_dynamic_payload(payload_id, apk_url)
        _send(
            chat_id,
            t(lang, "force_dyn_updated", id=info.get("payload_id") or payload_id),
            lang=lang,
        )
    except Exception as exc:
        traceback.print_exc()
        _send(chat_id, t(lang, "build_failed", err=exc), lang=lang)
    finally:
        shutil.rmtree(job_dir, ignore_errors=True)
        _building.discard(chat_id)
        _clear_session(chat_id)


def _save_bot_lang(chat_id: str, tg_user: dict, code: str, src: str, cb_id: str, mid) -> None:
    user = get_or_create_user(tg_user)
    user.lang = normalize_lang(code)
    db.session.commit()
    loc = user.lang
    if chat_id not in _building:
        _clear_session(chat_id)
    answer_callback(cb_id, lang_name(loc))
    if mid:
        edit_message(
            chat_id,
            mid,
            t(loc, "lang_saved", name=lang_name(loc)),
            reply_markup={"inline_keyboard": []},
        )
    _send(chat_id, t(loc, "lang_saved", name=lang_name(loc)), lang=loc)
    handle_profile(chat_id, tg_user)


def handle_callback(query: dict):
    tg_user = query.get("from") or {}
    chat = (query.get("message") or {}).get("chat") or {}
    chat_id = str(chat.get("id") or tg_user.get("id") or "")
    data = (query.get("data") or "").strip()
    cb_id = query.get("id") or ""
    mid = (query.get("message") or {}).get("message_id")
    if not chat_id:
        return
    with _app.app_context():
        user = get_or_create_user(tg_user) if tg_user.get("id") else None
        lang = _user_lang(user)

        if data.startswith("blang:"):
            parts = data.split(":")
            code = normalize_lang(parts[1] if len(parts) > 1 else "en")
            src = parts[2] if len(parts) > 2 else "s"
            _save_bot_lang(chat_id, tg_user, code, src, cb_id, mid)
            return

        if data == "langpick":
            if chat_id in _building:
                answer_callback(cb_id, t(lang, "already_running"))
                return
            answer_callback(cb_id)
            if mid:
                edit_message(chat_id, mid, t(lang, "pick_bot_lang"), reply_markup=_lang_keyboard("p"))
            else:
                send_message(chat_id, t(lang, "pick_bot_lang"), reply_markup=_lang_keyboard("p"))
            return

        if chat_id in _building:
            answer_callback(cb_id, t(lang, "already_running"))
            return
        state = _sessions.get(chat_id)
        if not state:
            answer_callback(cb_id, t(lang, "start_build_first"))
            return

        if data.startswith("kind:"):
            action = data.split(":", 1)[1].strip().lower()
            if action == "ask" or state.get("step") in (
                "kind",
                "ui",
                "dlang",
                "fmode",
                "fdyn",
                "ssact",
                "ssdest",
            ):
                if action == "ask":
                    if not _multi_kind(state):
                        answer_callback(cb_id, t(lang, "start_build_first"))
                        return
                    state["step"] = "kind"
                    state.pop("payload_mode", None)
                    answer_callback(cb_id, t(lang, "choose_type"))
                    _edit_or_send(
                        chat_id,
                        t(
                            lang,
                            "new_build",
                            plan=state.get("plan") or "—",
                            left=state.get("left") or "—",
                        ),
                        reply_markup=_kind_keyboard(lang, state),
                        edit_mid=mid,
                    )
                    return
            if state.get("step") not in ("kind", "ui", "fmode", "fdyn", "ssact", "ssdest"):
                answer_callback(cb_id, t(lang, "start_build_first"))
                return
            if action == "force":
                uis = list(state.get("force") or [])
                if not state.get("force_ok") or not uis:
                    answer_callback(cb_id, t(lang, "force_not_allowed"))
                    return
                answer_callback(cb_id, t(lang, "kind_force"))
                _begin_force_mode(chat_id, state, edit_mid=mid, lang=lang)
                return
            if action == "normal":
                uis = list(state.get("normal") or [])
                if not uis:
                    answer_callback(cb_id, t(lang, "no_normal_uis"))
                    return
                state.pop("payload_mode", None)
                answer_callback(cb_id, t(lang, "kind_normal"))
                _begin_ui_or_apk(chat_id, state, uis, "normal", edit_mid=mid, lang=lang)
                return
            if action == "serverside":
                uis = list(state.get("normal") or [])
                if not state.get("ss_ok") or not uis:
                    answer_callback(cb_id, t(lang, "ss_not_allowed"))
                    return
                state.pop("payload_mode", None)
                answer_callback(cb_id, t(lang, "kind_ss"))
                _begin_ss_actions(chat_id, state, user, edit_mid=mid, lang=lang)
                return
            answer_callback(cb_id)
            return

        if data.startswith("ssact:") or data.startswith("ssdest"):
            if not state.get("ss_ok"):
                answer_callback(cb_id, t(lang, "ss_not_allowed"))
                return
            if data.startswith("ssact:"):
                action = data.split(":", 1)[1].strip().lower()
                if action in ("back", "menu"):
                    answer_callback(cb_id)
                    _begin_ss_actions(chat_id, state, user, edit_mid=mid, lang=lang)
                    return
                if action == "create":
                    used = _refresh_ss_usage(chat_id, state, user)
                    limit = user.ss_limit()
                    if used >= limit:
                        answer_callback(cb_id, t(lang, "ss_limit_reached", used=used, limit=limit)[:180])
                        _edit_or_send(
                            chat_id,
                            t(lang, "ss_limit_reached", used=used, limit=limit),
                            reply_markup=_ss_action_keyboard(lang, back=_multi_kind(state)),
                            edit_mid=mid,
                        )
                        return
                    state["ss_limit"] = limit
                    answer_callback(cb_id, t(lang, "btn_ss_create"))
                    uis = list(state.get("normal") or [])
                    _begin_ui_or_apk(
                        chat_id, state, uis, "serverside", edit_mid=mid, lang=lang
                    )
                    return
                if action == "destroy":
                    answer_callback(cb_id, t(lang, "btn_ss_destroy"))
                    try:
                        data_links = list_ss_links(chat_id, limit=user.ss_limit())
                        links = list(data_links.get("links") or [])
                        state["ss_used"] = int(data_links.get("count") or len(links))
                    except Exception as exc:
                        _edit_or_send(
                            chat_id,
                            t(lang, "api_not_ready", err=exc),
                            reply_markup=_ss_action_keyboard(lang, back=_multi_kind(state)),
                            edit_mid=mid,
                        )
                        return
                    if not links:
                        _edit_or_send(
                            chat_id,
                            t(lang, "ss_no_links"),
                            reply_markup=_ss_action_keyboard(lang, back=_multi_kind(state)),
                            edit_mid=mid,
                        )
                        return
                    state["step"] = "ssdest"
                    _edit_or_send(
                        chat_id,
                        t(lang, "ss_destroy_pick", count=len(links)),
                        reply_markup=_ss_links_keyboard(links, lang),
                        edit_mid=mid,
                    )
                    return
                answer_callback(cb_id)
                return
            # ssdest: / ssdestok:
            if data.startswith("ssdestok:"):
                token = data.split(":", 1)[1].strip()
                answer_callback(cb_id)
                try:
                    info = destroy_ss_link(token, chat_id)
                except KeyError:
                    _edit_or_send(
                        chat_id,
                        t(lang, "ss_destroy_missing"),
                        reply_markup=_ss_action_keyboard(lang, back=_multi_kind(state)),
                        edit_mid=mid,
                    )
                    return
                except PermissionError:
                    _edit_or_send(
                        chat_id,
                        t(lang, "ss_destroy_forbidden"),
                        reply_markup=_ss_action_keyboard(lang, back=_multi_kind(state)),
                        edit_mid=mid,
                    )
                    return
                except Exception as exc:
                    _edit_or_send(
                        chat_id,
                        t(lang, "api_not_ready", err=exc),
                        reply_markup=_ss_action_keyboard(lang, back=_multi_kind(state)),
                        edit_mid=mid,
                    )
                    return
                _refresh_ss_usage(chat_id, state, user)
                _edit_or_send(
                    chat_id,
                    t(lang, "ss_destroyed", name=info.get("app_name") or "App"),
                    reply_markup=_ss_action_keyboard(lang, back=_multi_kind(state)),
                    edit_mid=mid,
                )
                state["step"] = "ssact"
                return
            if data.startswith("ssdest:"):
                token = data.split(":", 1)[1].strip()
                answer_callback(cb_id)
                try:
                    data_links = list_ss_links(chat_id, limit=user.ss_limit())
                    links = {x["token"]: x for x in (data_links.get("links") or [])}
                except Exception as exc:
                    _edit_or_send(
                        chat_id,
                        t(lang, "api_not_ready", err=exc),
                        reply_markup=_ss_action_keyboard(lang, back=_multi_kind(state)),
                        edit_mid=mid,
                    )
                    return
                item = links.get(token)
                if not item:
                    _edit_or_send(
                        chat_id,
                        t(lang, "ss_destroy_missing"),
                        reply_markup=_ss_action_keyboard(lang, back=_multi_kind(state)),
                        edit_mid=mid,
                    )
                    return
                state["step"] = "ssdest"
                url = item.get("url") or ""
                _edit_or_send(
                    chat_id,
                    t(
                        lang,
                        "ss_destroy_confirm",
                        name=item.get("app_name") or "App",
                        url=url,
                    ),
                    reply_markup=_ss_destroy_confirm_keyboard(token, lang),
                    edit_mid=mid,
                )
                return
            answer_callback(cb_id)
            return

        if data.startswith("fmode:"):
            if state.get("step") not in ("fmode", "fdyn", "ui", "apk", "dlang"):
                answer_callback(cb_id, t(lang, "start_build_first"))
                return
            action = data.split(":", 1)[1].strip().lower()
            if action == "back":
                answer_callback(cb_id, t(lang, "btn_force_normal_apk")[:20])
                _begin_force_mode(chat_id, state, edit_mid=mid, lang=lang)
                return
            if action == "normal":
                uis = list(state.get("force") or [])
                if not uis:
                    answer_callback(cb_id, t(lang, "force_not_allowed"))
                    return
                state["payload_mode"] = "normal"
                answer_callback(cb_id, t(lang, "btn_force_normal_apk"))
                _begin_ui_or_apk(chat_id, state, uis, "force", edit_mid=mid, lang=lang)
                return
            if action == "dynamic":
                if not state.get("dyn_ok"):
                    answer_callback(cb_id, t(lang, "force_dyn_not_allowed"))
                    return
                state["payload_mode"] = "dynamic"
                state["step"] = "fdyn"
                answer_callback(cb_id, t(lang, "btn_force_dyn_apk"))
                text = _force_dyn_action_prompt(lang)
                markup = _force_dyn_action_keyboard(lang, back=True)
                _edit_or_send(chat_id, text, reply_markup=markup, edit_mid=mid)
                return
            answer_callback(cb_id)
            return

        if data.startswith("fdyn:"):
            if state.get("step") not in ("fdyn", "fmode"):
                answer_callback(cb_id, t(lang, "start_build_first"))
                return
            action = data.split(":", 1)[1].strip().lower()
            if action == "build":
                uis = list(state.get("force") or [])
                if not state.get("dyn_ok"):
                    answer_callback(cb_id, t(lang, "force_dyn_not_allowed"))
                    return
                if not uis:
                    answer_callback(cb_id, t(lang, "force_not_allowed"))
                    return
                state["payload_mode"] = "dynamic"
                answer_callback(cb_id, t(lang, "btn_force_dyn_build"))
                _begin_ui_or_apk(chat_id, state, uis, "force", edit_mid=mid, lang=lang)
                return
            if action == "update":
                if not state.get("dyn_ok"):
                    answer_callback(cb_id, t(lang, "force_dyn_not_allowed"))
                    return
                state["payload_mode"] = "dynamic"
                state["step"] = "dyn_id"
                answer_callback(cb_id, t(lang, "btn_force_dyn_update"))
                text = t(lang, "force_dyn_ask_id")
                if mid:
                    _edit_or_send(
                        chat_id,
                        text,
                        reply_markup={"inline_keyboard": []},
                        edit_mid=mid,
                    )
                _send(chat_id, text, lang=lang)
                return
            answer_callback(cb_id)
            return

        if data.startswith("dlang:"):
            if state.get("step") != "dlang":
                answer_callback(cb_id, t(lang, "start_build_first"))
                return
            action = data.split(":", 1)[1].strip().lower()
            if action == "back":
                kind = state.get("kind") or "normal"
                uis = list(state.get("uis") or [])
                if Config.ENABLE_UI_SELECTOR and len(uis) > 1:
                    answer_callback(cb_id, t(lang, "btn_ui"))
                    _begin_ui_or_apk(chat_id, state, uis, kind, edit_mid=mid, lang=lang)
                    return
                if kind == "serverside" and state.get("ss_ok"):
                    answer_callback(cb_id, t(lang, "btn_ss"))
                    _begin_ss_actions(chat_id, state, user, edit_mid=mid, lang=lang)
                    return
                if state.get("force_ok") or state.get("ss_ok"):
                    answer_callback(cb_id, t(lang, "choose_type"))
                    state["step"] = "kind"
                    _edit_or_send(
                        chat_id,
                        t(
                            lang,
                            "new_build",
                            plan=state.get("plan") or "—",
                            left=state.get("left") or "—",
                        ),
                        reply_markup=_kind_keyboard(lang, state),
                        edit_mid=mid,
                    )
                    return
                answer_callback(cb_id)
                return
            code = normalize_apk_lang(action)
            state["apk_lang"] = code
            answer_callback(cb_id, lang_name(code))
            _go_to_apk(chat_id, state, edit_mid=mid, lang=lang)
            return

        if not data.startswith("ui:"):
            answer_callback(cb_id)
            return
        slug = public_slug(data.split(":", 1)[1].strip().lower())
        if state.get("step") != "ui":
            answer_callback(cb_id, t(lang, "start_build_first"))
            return
        allowed = [public_slug(s) for s in (state.get("uis") or [])]
        if slug not in allowed:
            answer_callback(cb_id, t(lang, "ui_not_allowed"))
            return
        kind = state.get("kind") or "normal"
        state["ui"] = slug
        label = ui_label(slug, short_force=(kind == "force"))
        answer_callback(cb_id, label)
        _continue_after_ui(chat_id, state, edit_mid=mid, lang=lang)


def poll_loop(gen: int):
    offset = None
    print("[bot] polling started", flush=True)
    while not _stop.is_set() and gen == _poll_gen:
        try:
            updates = get_updates(offset=offset, timeout=25)
            if gen != _poll_gen:
                break
            for upd in updates:
                offset = upd["update_id"] + 1
                if upd.get("callback_query"):
                    try:
                        handle_callback(upd["callback_query"])
                    except Exception:
                        traceback.print_exc()
                    continue
                msg = upd.get("message")
                if msg:
                    try:
                        handle_message(msg)
                    except Exception:
                        traceback.print_exc()
        except Exception:
            traceback.print_exc()
            time.sleep(2)
    print("[bot] polling stopped", flush=True)


def start_bot(flask_app):
    global _app, _poll_gen
    _app = flask_app
    Config.WORKSPACE.mkdir(parents=True, exist_ok=True)
    Config.UPLOADS.mkdir(parents=True, exist_ok=True)
    Config.BUILDS.mkdir(parents=True, exist_ok=True)
    if not (Config.BOT_TOKEN or "").strip():
        print("[bot] BOT_TOKEN empty — polling off", flush=True)
        return None
    delete_webhook(drop_pending=True)
    reload_texts()
    set_my_commands(_BOT_COMMANDS)
    _stop.clear()
    _poll_gen += 1
    gen = _poll_gen
    thread = threading.Thread(target=poll_loop, args=(gen,), name="telegram-bot", daemon=True)
    thread.start()
    return thread


def stop_bot():
    global _poll_gen
    _poll_gen += 1
    _stop.set()


def restart_bot(flask_app):
    stop_bot()
    time.sleep(0.4)
    start_bot(flask_app)
