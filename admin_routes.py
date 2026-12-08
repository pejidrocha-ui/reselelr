from functools import wraps
from pathlib import Path

from flask import (
    Blueprint,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

from config import Config, update_env
from creeper_api import BUILD_ENDPOINTS, FALLBACK_LANGS, get_api_details, get_langs, normalize_apk_lang, ui_label
from models import Broadcast, Plan, User, db
from panel_i18n import PANEL_LABELS, PANEL_LANGS, normalize_panel_lang, pt
from telegram_api import get_me, send_message

admin_bp = Blueprint("admin", __name__)


def _panel_lang() -> str:
    return normalize_panel_lang(session.get("panel_lang") or "en")


@admin_bp.app_context_processor
def _inject_panel_i18n():
    lang = _panel_lang()

    def t(key: str, **kwargs):
        return pt(lang, key, **kwargs)

    return {
        "t": t,
        "panel_lang": lang,
        "panel_langs": PANEL_LANGS,
        "panel_labels": PANEL_LABELS,
    }


@admin_bp.route("/lang/<code>")
def set_lang(code: str):
    session["panel_lang"] = normalize_panel_lang(code)
    nxt = (request.args.get("next") or "").strip()
    if not nxt.startswith("/"):
        ref = request.referrer or ""
        # Same-host relative path only
        try:
            from urllib.parse import urlparse

            path = urlparse(ref).path or ""
            nxt = path if path.startswith("/") else url_for("admin.dashboard")
        except Exception:
            nxt = url_for("admin.dashboard")
    return redirect(nxt)

# Simple in-memory hash of env password (set at import)
_PASSWORD_HASH = generate_password_hash(Config.ADMIN_PASSWORD)

_UI_PREVIEW_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
_UI_PREVIEW_MAX = 5 * 1024 * 1024


def _clear_ui_preview_files() -> None:
    Config.ASSETS.mkdir(parents=True, exist_ok=True)
    for name in Config.UI_PREVIEW_NAMES:
        path = Config.ASSETS / name
        if path.is_file():
            path.unlink(missing_ok=True)


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("admin_logged_in"):
            return redirect(url_for("admin.login"))
        return view(*args, **kwargs)

    return wrapped


@admin_bp.route("/login", methods=["GET", "POST"])
def login():
    if session.get("admin_logged_in"):
        return redirect(url_for("admin.dashboard"))
    if request.method == "POST":
        username = (request.form.get("username") or "").strip()
        password = request.form.get("password") or ""
        if username == Config.ADMIN_USERNAME and check_password_hash(_PASSWORD_HASH, password):
            session["admin_logged_in"] = True
            flash(pt(_panel_lang(), "login_btn") + " · OK", "success")
            return redirect(url_for("admin.dashboard"))
        flash("Invalid credentials.", "error")
    return render_template("login.html")


@admin_bp.route("/logout")
def logout():
    lang = _panel_lang()
    session.clear()
    session["panel_lang"] = lang
    flash("OK", "success")
    return redirect(url_for("admin.login"))


@admin_bp.route("/")
@login_required
def dashboard():
    stats = {
        "users": User.query.count(),
        "active_users": User.query.filter_by(is_banned=False).count(),
        "banned": User.query.filter_by(is_banned=True).count(),
        "plans": Plan.query.filter_by(is_active=True).count(),
        "broadcasts": Broadcast.query.count(),
    }
    bot = get_me()
    recent = User.query.order_by(User.created_at.desc()).limit(8).all()
    details, details_error = (None, None)
    if Config.CREEPER_API_KEY:
        details, details_error = _load_api_details()
    return render_template(
        "dashboard.html",
        stats=stats,
        bot=bot,
        recent=recent,
        api_base=Config.CREEPER_API_BASE,
        details=details,
        details_error=details_error,
        enable_ui_selector=Config.ENABLE_UI_SELECTOR,
        free_usage_enabled=Config.FREE_USAGE_ENABLED,
        ui_label=ui_label,
    )


@admin_bp.route("/free-usage", methods=["POST"])
@login_required
def free_usage_toggle():
    on = (request.form.get("enabled") or "").strip() == "1"
    update_env({"FREE_USAGE_ENABLED": "1" if on else "0"})
    flash(
        "Free usage is on — Free-plan users can build in the bot."
        if on
        else "Free usage is off — Free-plan users must upgrade to build.",
        "success",
    )
    return redirect(url_for("admin.dashboard"))


def _api_flags() -> dict:
    """Feature flags from Single for this reseller key. Failures hide toggles."""
    out = {"track_allowed": False, "force_dynamic_allowed": False}
    try:
        details = get_api_details()
    except Exception:
        return out
    if not isinstance(details, dict):
        return out
    out["track_allowed"] = bool(details.get("track_allowed"))
    out["force_dynamic_allowed"] = bool(details.get("force_dynamic_allowed"))
    return out


def _track_panel() -> bool:
    return _api_flags()["track_allowed"]


@admin_bp.route("/users")
@login_required
def users():
    q = (request.args.get("q") or "").strip()
    query = User.query
    if q:
        like = f"%{q}%"
        query = query.filter(
            db.or_(
                User.telegram_id.ilike(like),
                User.username.ilike(like),
                User.first_name.ilike(like),
                User.last_name.ilike(like),
            )
        )
    users_list = query.order_by(User.created_at.desc()).all()
    plans = Plan.query.order_by(Plan.name).all()
    flags = _api_flags()
    return render_template(
        "users.html",
        users=users_list,
        plans=plans,
        q=q,
        track_allowed=flags["track_allowed"],
        force_dynamic_allowed=flags["force_dynamic_allowed"],
    )


@admin_bp.route("/users/add", methods=["POST"])
@login_required
def users_add():
    telegram_id = (request.form.get("telegram_id") or "").strip()
    if not telegram_id:
        flash("Telegram ID is required.", "error")
        return redirect(url_for("admin.users"))
    if User.query.filter_by(telegram_id=telegram_id).first():
        flash("User already exists.", "error")
        return redirect(url_for("admin.users"))

    free = Plan.query.filter_by(is_default=True).first()
    user = User(
        telegram_id=telegram_id,
        username=(request.form.get("username") or "").strip().lstrip("@"),
        notes=(request.form.get("notes") or "").strip(),
    )
    if free:
        user.assign_plan(free, reset_builds=True)
    db.session.add(user)
    db.session.commit()
    flash(f"User {user.display_name()} added on Free plan (1 build).", "success")
    return redirect(url_for("admin.users"))


@admin_bp.route("/users/<int:user_id>/update", methods=["POST"])
@login_required
def users_update(user_id):
    user = User.query.get_or_404(user_id)
    flags = _api_flags()
    user.username = (request.form.get("username") or "").strip().lstrip("@")
    user.notes = (request.form.get("notes") or "").strip()
    user.is_banned = request.form.get("is_banned") == "on"

    builds_used = request.form.get("builds_used")
    if builds_used is not None and builds_used != "":
        try:
            user.builds_used = max(0, int(builds_used))
        except ValueError:
            pass

    ss_raw = request.form.get("ss_link_limit")
    if ss_raw is not None and str(ss_raw).strip() != "":
        try:
            user.ss_link_limit = max(0, min(100, int(ss_raw)))
        except ValueError:
            pass

    # Only when this API key allows Force Dynamic — otherwise leave off.
    if flags["force_dynamic_allowed"]:
        user.dynamic_force = request.form.get("dynamic_force") == "on"
    else:
        user.dynamic_force = False
    if flags["track_allowed"]:
        user.apk_track = request.form.get("apk_track") == "on"

    plan_id = request.form.get("plan_id")
    if plan_id is not None and plan_id != "":
        plan = Plan.query.get(int(plan_id))
        if plan and user.plan_id != plan.id:
            user.assign_plan(plan, reset_builds=request.form.get("reset_builds") == "on")
        elif plan and user.plan_id == plan.id and request.form.get("reset_builds") == "on":
            user.assign_plan(plan, reset_builds=True)

    db.session.commit()
    flash("OK", "success")
    nxt = (request.form.get("next") or "").strip()
    if nxt == "detail":
        return redirect(url_for("admin.users_detail", user_id=user.id))
    return redirect(url_for("admin.users"))


@admin_bp.route("/users/<int:user_id>")
@login_required
def users_detail(user_id):
    user = User.query.get_or_404(user_id)
    plans = Plan.query.order_by(Plan.name).all()
    flags = _api_flags()
    return render_template(
        "user_detail.html",
        user=user,
        plans=plans,
        track_allowed=flags["track_allowed"],
        force_dynamic_allowed=flags["force_dynamic_allowed"],
    )


@admin_bp.route("/users/<int:user_id>/delete", methods=["POST"])
@login_required
def users_delete(user_id):
    user = User.query.get_or_404(user_id)
    db.session.delete(user)
    db.session.commit()
    flash("OK", "success")
    return redirect(url_for("admin.users"))


@admin_bp.route("/plans")
@login_required
def plans():
    plans_list = Plan.query.order_by(Plan.is_default.desc(), Plan.name).all()
    return render_template("plans.html", plans=plans_list)


@admin_bp.route("/plans/add", methods=["POST"])
@login_required
def plans_add():
    name = (request.form.get("name") or "").strip()
    if not name:
        flash("Plan name is required.", "error")
        return redirect(url_for("admin.plans"))
    if Plan.query.filter_by(name=name).first():
        flash("Plan name already exists.", "error")
        return redirect(url_for("admin.plans"))

    unlimited_builds = request.form.get("unlimited_builds") == "on"
    never_expires = request.form.get("never_expires") == "on"
    builds_limit = None
    duration_days = None
    if not unlimited_builds:
        try:
            builds_limit = int(request.form.get("builds_limit") or 0)
        except ValueError:
            builds_limit = 0
    if not never_expires:
        try:
            duration_days = int(request.form.get("duration_days") or 30)
        except ValueError:
            duration_days = 30

    try:
        price = float(request.form.get("price") or 0)
    except ValueError:
        price = 0.0

    plan = Plan(
        name=name,
        description=(request.form.get("description") or "").strip(),
        duration_days=duration_days,
        builds_limit=builds_limit,
        price=price,
        is_default=False,
        is_active=True,
    )
    db.session.add(plan)
    db.session.commit()
    flash(f"Plan “{name}” created.", "success")
    return redirect(url_for("admin.plans"))


@admin_bp.route("/plans/<int:plan_id>/update", methods=["POST"])
@login_required
def plans_update(plan_id):
    plan = Plan.query.get_or_404(plan_id)
    name = (request.form.get("name") or "").strip()
    if not name:
        flash("Plan name is required.", "error")
        return redirect(url_for("admin.plans"))
    clash = Plan.query.filter(Plan.name == name, Plan.id != plan.id).first()
    if clash:
        flash("Another plan already uses that name.", "error")
        return redirect(url_for("admin.plans"))

    unlimited_builds = request.form.get("unlimited_builds") == "on"
    never_expires = request.form.get("never_expires") == "on"
    plan.name = name
    plan.description = (request.form.get("description") or "").strip()
    plan.builds_limit = None if unlimited_builds else int(request.form.get("builds_limit") or 0)
    plan.duration_days = None if never_expires else int(request.form.get("duration_days") or 30)
    try:
        plan.price = float(request.form.get("price") or 0)
    except ValueError:
        plan.price = 0.0
    plan.is_active = request.form.get("is_active") == "on"

    if request.form.get("make_default") == "on":
        Plan.query.update({Plan.is_default: False})
        plan.is_default = True

    db.session.commit()
    flash("Plan updated.", "success")
    return redirect(url_for("admin.plans"))


@admin_bp.route("/plans/<int:plan_id>/delete", methods=["POST"])
@login_required
def plans_delete(plan_id):
    plan = Plan.query.get_or_404(plan_id)
    if plan.is_default:
        flash("Cannot delete the default Free plan.", "error")
        return redirect(url_for("admin.plans"))
    if plan.users:
        flash("Plan has users assigned — reassign them first.", "error")
        return redirect(url_for("admin.plans"))
    db.session.delete(plan)
    db.session.commit()
    flash("Plan deleted.", "success")
    return redirect(url_for("admin.plans"))


@admin_bp.route("/broadcast", methods=["GET", "POST"])
@login_required
def broadcast():
    if request.method == "POST":
        message = (request.form.get("message") or "").strip()
        if not message:
            flash("Message is required.", "error")
            return redirect(url_for("admin.broadcast"))

        targets = User.query.filter_by(is_banned=False).all()
        sent = 0
        failed = 0
        for user in targets:
            ok, _ = send_message(user.telegram_id, message)
            if ok:
                sent += 1
            else:
                failed += 1

        record = Broadcast(message=message, sent_count=sent, fail_count=failed)
        db.session.add(record)
        db.session.commit()
        flash(f"Broadcast done — sent {sent}, failed {failed}.", "success" if sent else "error")
        return redirect(url_for("admin.broadcast"))

    history = Broadcast.query.order_by(Broadcast.created_at.desc()).limit(20).all()
    active_count = User.query.filter_by(is_banned=False).count()
    return render_template("broadcast.html", history=history, active_count=active_count)


def _load_api_details(base=None, key=None):
    try:
        return get_api_details(api_base=base, api_key=key), None
    except Exception as exc:
        return None, str(exc)


@admin_bp.route("/settings", methods=["GET", "POST"])
@login_required
def settings():
    if request.method == "POST":
        api_base = (request.form.get("api_base") or "").strip().rstrip("/")
        api_key = (request.form.get("api_key") or "").strip()
        bot_token = (request.form.get("bot_token") or "").strip()
        default_ui = (request.form.get("default_ui") or "play").strip().lower()
        default_apk_lang = normalize_apk_lang(request.form.get("default_apk_lang") or "en")
        support_admin = (request.form.get("support_admin") or "").strip().lstrip("@")
        support_admin = "".join(c for c in support_admin if c.isalnum() or c == "_")[:32]
        want_selector = request.form.get("enable_ui_selector") == "on"
        if not api_base:
            flash("API base URL is required.", "error")
            return redirect(url_for("admin.settings"))
        if not api_key:
            flash("API key is required.", "error")
            return redirect(url_for("admin.settings"))

        details, err = _load_api_details(api_base, api_key)
        uis = list((details or {}).get("uis_public") or [])
        if want_selector:
            if err:
                flash(f"Cannot enable UI selector — API check failed: {err}", "error")
                want_selector = False
            elif len(uis) < 2:
                flash("UI selector needs 2+ UIs on this API key. Ask Creeper admin to allow more UIs.", "error")
                want_selector = False

        if default_ui not in uis and uis:
            default_ui = uis[0]

        old_token = Config.BOT_TOKEN
        update_env(
            {
                "CREEPER_API_BASE": api_base,
                "CREEPER_API_KEY": api_key,
                "BOT_TOKEN": bot_token,
                "ENABLE_UI_SELECTOR": "1" if want_selector else "0",
                "DEFAULT_UI": default_ui,
                "DEFAULT_APK_LANG": default_apk_lang,
                "SUPPORT_ADMIN": support_admin,
            }
        )
        if bot_token != old_token:
            from bot import restart_bot

            restart_bot(current_app._get_current_object())
        if want_selector:
            flash("Settings saved. UI selector is on in the bot.", "success")
        else:
            flash("Settings saved.", "success")
        return redirect(url_for("admin.settings"))

    details, err = (None, None)
    if Config.CREEPER_API_KEY:
        details, err = _load_api_details()
    uis = list((details or {}).get("uis_public") or [])
    langs = list((details or {}).get("langs") or [])
    if not langs:
        try:
            langs = list((get_langs() or {}).get("langs") or [])
        except Exception:
            langs = list(FALLBACK_LANGS)
    return render_template(
        "settings.html",
        api_base=Config.CREEPER_API_BASE,
        api_key=Config.CREEPER_API_KEY,
        bot_token=Config.BOT_TOKEN,
        enable_ui_selector=Config.ENABLE_UI_SELECTOR,
        default_ui=Config.DEFAULT_UI,
        default_apk_lang=normalize_apk_lang(Config.DEFAULT_APK_LANG),
        support_admin=Config.SUPPORT_ADMIN,
        langs=langs,
        details=details,
        details_error=err,
        uis=uis,
        selector_ok=len(uis) > 1,
        ui_label=ui_label,
        ui_preview=Config.ui_preview_path(),
    )


@admin_bp.route("/settings/ui-preview", methods=["POST"])
@login_required
def settings_ui_preview():
    action = (request.form.get("action") or "upload").strip().lower()
    if action == "clear":
        _clear_ui_preview_files()
        flash("UI selector image removed. Bot will show text only.", "success")
        return redirect(url_for("admin.settings"))

    f = request.files.get("ui_preview")
    if not f or not (f.filename or "").strip():
        flash("Choose a JPG, PNG, or WEBP image first.", "error")
        return redirect(url_for("admin.settings"))
    name = secure_filename(f.filename) or "ui_preview.jpg"
    ext = Path(name).suffix.lower()
    if ext not in _UI_PREVIEW_EXTS:
        flash("Use JPG, PNG, or WEBP only.", "error")
        return redirect(url_for("admin.settings"))
    raw = f.read()
    if not raw:
        flash("Empty file.", "error")
        return redirect(url_for("admin.settings"))
    if len(raw) > _UI_PREVIEW_MAX:
        flash("Image too large (max 5 MB).", "error")
        return redirect(url_for("admin.settings"))
    _clear_ui_preview_files()
    Config.ASSETS.mkdir(parents=True, exist_ok=True)
    save_ext = ".jpg" if ext in (".jpg", ".jpeg") else ext
    dest = Config.ASSETS / f"ui_preview{save_ext}"
    dest.write_bytes(raw)
    flash("UI selector image saved. Bot will show it with the UI picker.", "success")
    return redirect(url_for("admin.settings"))


@admin_bp.route("/settings/ui-preview/file")
@login_required
def settings_ui_preview_file():
    path = Config.ui_preview_path()
    if not path:
        return ("", 404)
    return send_file(path, max_age=0)


@admin_bp.route("/docs")
@login_required
def docs():
    details, err = (None, None)
    if Config.CREEPER_API_KEY:
        details, err = _load_api_details()
    allowed = list((details or {}).get("uis_public") or [])
    langs = list((details or {}).get("langs") or [])
    if not langs:
        try:
            langs = list((get_langs() or {}).get("langs") or [])
        except Exception:
            langs = list(FALLBACK_LANGS)
    return render_template(
        "docs.html",
        api_base=Config.CREEPER_API_BASE,
        endpoints=BUILD_ENDPOINTS,
        allowed=allowed,
        langs=langs,
        details=details,
        details_error=err,
        ui_label=ui_label,
    )
