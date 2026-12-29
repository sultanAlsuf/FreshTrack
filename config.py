"""Local settings. Only FreshTrack's own opt-in environment variables are read."""

import os
import secrets
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent
INSTANCE = Path(os.environ.get("FRESHTRACK_INSTANCE_DIR") or ROOT / "instance").resolve()
_settings = dotenv_values(ROOT / ".env", interpolate=False)


def setting(name, default=""):
    key = "FRESHTRACK_" + name
    return os.environ.get(key, _settings.get(key)) or default


def enabled(name, default="false"):
    return setting(name, default).strip().lower() in {"1", "true", "yes", "on"}


class Config:
    SECRET_KEY = setting("SECRET_KEY") or secrets.token_urlsafe(48)
    SQLALCHEMY_DATABASE_URI = setting("DATABASE_URL", "sqlite:///freshtrack.db")
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    UPLOAD_FOLDER = INSTANCE / "uploads"
    MAX_CONTENT_LENGTH = 5 * 1024 * 1024
    SESSION_COOKIE_SAMESITE = "Lax"
    REMEMBER_COOKIE_SAMESITE = "Lax"
    MAIL_SERVER = setting("MAIL_SERVER")
    MAIL_PORT = int(setting("MAIL_PORT", "587"))
    MAIL_USE_TLS = enabled("MAIL_USE_TLS", "true")
    MAIL_USERNAME = setting("MAIL_USERNAME") or None
    MAIL_PASSWORD = setting("MAIL_PASSWORD") or None
    MAIL_DEFAULT_SENDER = setting("MAIL_DEFAULT_SENDER") or None
    MAIL_ENABLED = enabled("MAIL_ENABLED")
    MAIL_SUPPRESS_SEND = not MAIL_ENABLED
