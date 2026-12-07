import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from dotenv import dotenv_values, load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def required(name):
    value = os.environ.get(name)
    if not value:
        raise ImproperlyConfigured(f"Thiếu {name} trong BE/.env")
    return value


SECRET_KEY = required("DJANGO_SECRET_KEY")
DEBUG = False
# The local Django reloader inherits the original launcher environment. For SePay,
# reread local configuration on each startup, including explicit blank values.
def sepay_settings():
    local = dotenv_values(BASE_DIR / ".env", interpolate=False)
    def value(name):
        return (local.get(name, os.getenv(name, "")) or "").strip()
    return tuple(value("SEPAY_" + field) for field in (
        "WEBHOOK_SECRET", "GATEWAY", "ACCOUNT_NUMBER", "SUB_ACCOUNT", "WEBHOOK_HOST", "ACCOUNT_NAME", "QR_ACCOUNT"))


(SEPAY_WEBHOOK_SECRET, SEPAY_GATEWAY, SEPAY_ACCOUNT_NUMBER,
 SEPAY_SUB_ACCOUNT, SEPAY_WEBHOOK_HOST, SEPAY_ACCOUNT_NAME, SEPAY_QR_ACCOUNT) = sepay_settings()
SEPAY_WEBHOOK_HOST = SEPAY_WEBHOOK_HOST.lower()
ALLOWED_HOSTS = ["localhost", "127.0.0.1", "[::1]"]
if SEPAY_WEBHOOK_HOST:
    ALLOWED_HOSTS.append(SEPAY_WEBHOOK_HOST)
INSTALLED_APPS = [
    "django.contrib.auth", "django.contrib.contenttypes", "django.contrib.sessions",
    "corsheaders", "rest_framework", "accounts", "staff", "catalog", "feedback", "planning", "bookings",
]
MIDDLEWARE = [
    "triploom.middleware.WebhookHostMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
]
ROOT_URLCONF = "triploom.urls"
TEMPLATES = [{"BACKEND": "django.template.backends.django.DjangoTemplates", "APP_DIRS": True}]
WSGI_APPLICATION = "triploom.wsgi.application"
APPEND_SLASH = False
from corsheaders.defaults import default_headers

CORS_ALLOW_HEADERS = (*default_headers, "idempotency-key")
CORS_ALLOWED_ORIGINS = [
    f"http://{host}:{port}" for host in ("localhost", "127.0.0.1") for port in (5173, 4173)
]
CORS_ALLOW_CREDENTIALS = True
CSRF_TRUSTED_ORIGINS = CORS_ALLOWED_ORIGINS
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = CSRF_COOKIE_SAMESITE = "Lax"
AUTH_USER_MODEL = "accounts.User"
DATABASES = {"default": {
    "ENGINE": "django.db.backends.postgresql",
    "NAME": required("POSTGRES_DB"),
    "HOST": required("POSTGRES_HOST"),
    "PORT": required("POSTGRES_PORT"),
    "USER": required("POSTGRES_USER"),
    "PASSWORD": required("POSTGRES_PASSWORD"),
}}
LANGUAGE_CODE = "vi"
TIME_ZONE = "Asia/Ho_Chi_Minh"
USE_TZ = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
REST_FRAMEWORK = {
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "DEFAULT_AUTHENTICATION_CLASSES": ["accounts.access.CookieAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "EXCEPTION_HANDLER": "accounts.errors.api_exception",
}
EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
EMAIL_HOST = "smtp.gmail.com"
EMAIL_PORT = 587
EMAIL_USE_TLS = True
EMAIL_TIMEOUT = 8
EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD", "")
DEFAULT_FROM_EMAIL = f"TripLoom <{EMAIL_HOST_USER or 'webmaster@localhost'}>"

AI_PROVIDER = os.environ.get("AI_PROVIDER", "").strip().lower()
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()
AI_TIMEOUT_SECONDS = min(60, max(3, int(os.environ.get("AI_TIMEOUT_SECONDS", "40"))))
AI_CALLS_PER_MINUTE = max(1, int(os.environ.get("AI_CALLS_PER_MINUTE", "10")))
