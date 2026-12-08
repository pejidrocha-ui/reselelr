from __future__ import annotations

from datetime import datetime, timedelta

from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import inspect, text

db = SQLAlchemy()


class Plan(db.Model):
    __tablename__ = "plans"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), unique=True, nullable=False)
    description = db.Column(db.String(255), default="")
    duration_days = db.Column(db.Integer, nullable=True)  # None = never expires
    builds_limit = db.Column(db.Integer, nullable=True)  # None = unlimited
    price = db.Column(db.Float, default=0.0)
    is_default = db.Column(db.Boolean, default=False)
    is_active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    users = db.relationship("User", back_populates="plan")

    def builds_label(self):
        if self.builds_limit is None:
            return "Unlimited"
        return str(self.builds_limit)

    def duration_label(self):
        if self.duration_days is None:
            return "Never expires"
        if self.duration_days == 30:
            return "Monthly (30 days)"
        if self.duration_days == 365:
            return "Yearly (365 days)"
        return f"{self.duration_days} days"


class User(db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    telegram_id = db.Column(db.String(64), unique=True, nullable=False)
    username = db.Column(db.String(120), default="")
    first_name = db.Column(db.String(120), default="")
    last_name = db.Column(db.String(120), default="")
    plan_id = db.Column(db.Integer, db.ForeignKey("plans.id"), nullable=True)
    builds_used = db.Column(db.Integer, default=0)
    plan_expires_at = db.Column(db.DateTime, nullable=True)
    is_banned = db.Column(db.Boolean, default=False)
    notes = db.Column(db.Text, default="")
    lang = db.Column(db.String(8), nullable=True)
    ss_link_limit = db.Column(db.Integer, nullable=False, default=5)
    # Force Dynamic APK — per-user flag (not plan). New users default off.
    dynamic_force = db.Column(db.Boolean, nullable=False, default=False)
    # APK tracking — per-user. Shown only when the Single API key allows it.
    apk_track = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    plan = db.relationship("Plan", back_populates="users")

    def ss_limit(self) -> int:
        try:
            n = int(self.ss_link_limit if self.ss_link_limit is not None else 5)
        except (TypeError, ValueError):
            n = 5
        return max(0, min(100, n))

    def display_name(self):
        if self.username:
            return f"@{self.username}"
        name = " ".join(p for p in [self.first_name, self.last_name] if p).strip()
        return name or self.telegram_id

    def builds_remaining(self):
        if not self.plan or self.plan.builds_limit is None:
            return None  # unlimited
        return max(0, self.plan.builds_limit - (self.builds_used or 0))

    def is_plan_expired(self):
        if self.plan_expires_at is None:
            return False
        return datetime.utcnow() > self.plan_expires_at

    def can_build(self) -> tuple[bool, str]:
        if self.is_banned:
            return False, "err_banned"
        if self.is_plan_expired():
            return False, "err_expired"
        if not self.plan:
            return False, "err_no_plan"
        from config import Config

        # Free plan = is_default. Dashboard can disable free bot usage.
        if self.plan.is_default and not Config.FREE_USAGE_ENABLED:
            return False, "err_free_disabled"
        remaining = self.builds_remaining()
        if remaining is not None and remaining <= 0:
            return False, "err_no_builds"
        return True, "ok"

    def dynamic_force_enabled(self) -> bool:
        return bool(self.dynamic_force)

    def apk_track_enabled(self) -> bool:
        return bool(self.apk_track)

    def profile_text(self, lang: str | None = None) -> str:
        from i18n import lang_name, normalize_lang, t

        loc = normalize_lang(lang or self.lang)
        plan = self.plan
        plan_name = plan.name if plan else t(loc, "none")
        if plan and plan.builds_limit is None:
            builds_line = t(loc, "builds_unlimited", used=self.builds_used or 0)
        elif plan:
            left = self.builds_remaining()
            builds_line = t(
                loc,
                "builds_counted",
                used=self.builds_used or 0,
                limit=plan.builds_limit,
                left=left,
            )
        else:
            builds_line = "—"
        expires = (
            self.plan_expires_at.strftime("%Y-%m-%d")
            if self.plan_expires_at
            else t(loc, "never")
        )
        if self.is_banned:
            status = t(loc, "status_banned")
        elif self.is_plan_expired():
            status = t(loc, "status_expired")
        else:
            status = t(loc, "status_active")
        return t(
            loc,
            "profile",
            name=self.display_name(),
            telegram_id=self.telegram_id,
            status=status,
            plan=plan_name,
            builds=builds_line,
            expires=expires,
            lang_name=lang_name(loc),
        )

    def assign_plan(self, plan: Plan, reset_builds: bool = True):
        self.plan = plan
        self.plan_id = plan.id if plan else None
        if reset_builds:
            self.builds_used = 0
        if plan and plan.duration_days:
            self.plan_expires_at = datetime.utcnow() + timedelta(days=plan.duration_days)
        else:
            self.plan_expires_at = None


class Broadcast(db.Model):
    __tablename__ = "broadcasts"

    id = db.Column(db.Integer, primary_key=True)
    message = db.Column(db.Text, nullable=False)
    sent_count = db.Column(db.Integer, default=0)
    fail_count = db.Column(db.Integer, default=0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


def ensure_schema():
    """Add columns to existing SQLite DBs without wiping data."""
    try:
        inspector = inspect(db.engine)
        if "users" not in inspector.get_table_names():
            return
        cols = {c["name"] for c in inspector.get_columns("users")}
    except Exception:
        return
    if "lang" not in cols:
        db.session.execute(text("ALTER TABLE users ADD COLUMN lang VARCHAR(8)"))
        db.session.commit()
        cols.add("lang")
    if "ss_link_limit" not in cols:
        db.session.execute(
            text("ALTER TABLE users ADD COLUMN ss_link_limit INTEGER NOT NULL DEFAULT 5")
        )
        db.session.execute(
            text("UPDATE users SET ss_link_limit=5 WHERE ss_link_limit IS NULL")
        )
        db.session.commit()
        cols.add("ss_link_limit")
    if "dynamic_force" not in cols:
        db.session.execute(
            text(
                "ALTER TABLE users ADD COLUMN dynamic_force BOOLEAN NOT NULL DEFAULT 0"
            )
        )
        db.session.execute(
            text("UPDATE users SET dynamic_force=0 WHERE dynamic_force IS NULL")
        )
        db.session.commit()
        cols.add("dynamic_force")
    if "apk_track" not in cols:
        db.session.execute(
            text("ALTER TABLE users ADD COLUMN apk_track BOOLEAN NOT NULL DEFAULT 0")
        )
        db.session.execute(
            text("UPDATE users SET apk_track=0 WHERE apk_track IS NULL")
        )
        db.session.commit()
        cols.add("apk_track")


def seed_defaults():
    ensure_schema()
    free = Plan.query.filter_by(is_default=True).first()
    if not free:
        free = Plan(
            name="Free",
            description="Default plan for new users — 1 build",
            duration_days=None,
            builds_limit=1,
            price=0.0,
            is_default=True,
            is_active=True,
        )
        db.session.add(free)

    for name, days, builds, price in [
        ("Monthly", 30, 30, 19.99),
        ("Yearly", 365, None, 149.99),
        ("Unlimited", None, None, 299.99),
    ]:
        if not Plan.query.filter_by(name=name).first():
            db.session.add(
                Plan(
                    name=name,
                    description=f"{name} reseller plan",
                    duration_days=days,
                    builds_limit=builds,
                    price=price,
                    is_default=False,
                    is_active=True,
                )
            )
    db.session.commit()
