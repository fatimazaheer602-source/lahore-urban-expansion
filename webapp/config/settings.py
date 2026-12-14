"""Settings for the Lahore land-cover change web app.

Every secret and deployment value comes from environment variables (see .env.example).
"""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    """Minimal .env reader so the project needs no extra package."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())


_load_dotenv(BASE_DIR / ".env")

DEBUG = os.environ.get("DJANGO_DEBUG", "0") == "1"
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")
if not SECRET_KEY:
    if DEBUG:
        SECRET_KEY = "dev-only-insecure-key-do-not-deploy"
    else:
        raise RuntimeError("DJANGO_SECRET_KEY must be set when DEBUG is off")

ALLOWED_HOSTS = [h for h in os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h]

if os.environ.get("GDAL_LIBRARY_PATH"):
    GDAL_LIBRARY_PATH = os.environ["GDAL_LIBRARY_PATH"]
if os.environ.get("GEOS_LIBRARY_PATH"):
    GEOS_LIBRARY_PATH = os.environ["GEOS_LIBRARY_PATH"]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.gis",
    "rest_framework",
    "rest_framework_gis",
    "django_filters",
    "accounts",
    "audit",
    "geodata",
    "portal",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    # Tells PostgreSQL who is asking, so row-level security can apply (see accounts/middleware.py).
    "accounts.middleware.DatabaseActorMiddleware",
    "accounts.middleware.MfaEnforcementMiddleware",
]

if not DEBUG:
    # Serves collected /static/ files when DEBUG is off (run collectstatic first).
    MIDDLEWARE.insert(1, "whitenoise.middleware.WhiteNoiseMiddleware")

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "portal.context_processors.site_state",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.contrib.gis.db.backends.postgis",
        "NAME": os.environ.get("DB_NAME", "lulc"),
        "USER": os.environ.get("DB_USER", "lulc_app"),
        "PASSWORD": os.environ.get("DB_PASSWORD", ""),
        "HOST": os.environ.get("DB_HOST", "localhost"),
        "PORT": os.environ.get("DB_PORT", "5432"),
        # Each request runs in one transaction, so an access-control failure rolls back everything.
        "ATOMIC_REQUESTS": True,
    }
}

AUTH_USER_MODEL = "accounts.User"

# Password policy follows NIST SP 800-63B as taught: length over composition rules,
# a check against common passwords, and no forced periodic changes.
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 12}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
# Django's default hasher is PBKDF2-SHA256 with a random per-user salt and a high iteration count.

LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "portal:map"
LOGOUT_REDIRECT_URL = "portal:home"

# Sessions: server-side state, so logging out (or an admin deleting the session) ends access at once.
SESSION_COOKIE_AGE = 8 * 60 * 60
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"

# Signed API tokens: state lives in the token, so they stay valid until expiry
# unless the user's token_version is bumped (see accounts/tokens.py).
API_TOKEN_MAX_AGE_SECONDS = 8 * 60 * 60

# Roles that must have a second factor before they can use the site.
MFA_REQUIRED_ROLES = {"reviewer", "admin"}
MFA_ISSUER = "Lahore LULC"

# OpenStreetMap's tile servers refuse requests without a Referer (tile usage policy). Django's default
# "same-origin" strips it from cross-site tile requests, so the basemap showed "Access blocked".
# This policy sends only the site's origin to other sites, never page paths or query strings.
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"

if not DEBUG:
    # Transport layer: HTTPS only. Set DJANGO_SECURE_SSL_REDIRECT=0 only behind a proxy that already redirects.
    SECURE_SSL_REDIRECT = os.environ.get("DJANGO_SECURE_SSL_REDIRECT", "1") == "1"
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_CONTENT_TYPE_NOSNIFF = True
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

LANGUAGE_CODE = "en-us"
TIME_ZONE = "Asia/Karachi"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"  # password reset links print to the console

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "accounts.tokens.SignedTokenAuthentication",
        "rest_framework.authentication.SessionAuthentication",
    ],
    # Deny by default: every endpoint needs a signed-in user unless it opts out explicitly.
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_RENDERER_CLASSES": [
        "rest_framework.renderers.JSONRenderer",
        "geodata.renderers.GeoJSONRenderer",
        "rest_framework.renderers.BrowsableAPIRenderer",
    ],
    "DEFAULT_THROTTLE_RATES": {"token": "10/min", "process": "30/min"},
    "URL_FORMAT_OVERRIDE": "format",
}

GEOSERVER_URL = os.environ.get("GEOSERVER_URL", "http://localhost:8080/geoserver").rstrip("/")
GEOSERVER_WORKSPACE = os.environ.get("GEOSERVER_WORKSPACE", "lahore")
# The gateway signs in to GeoServer as this user (role ROLE_GATEWAY in GeoServer's layer rules).
GEOSERVER_GATEWAY_USER = os.environ.get("GEOSERVER_GATEWAY_USER", "")
GEOSERVER_GATEWAY_PASSWORD = os.environ.get("GEOSERVER_GATEWAY_PASSWORD", "")

# Who may request each GeoServer layer through the Django OGC gateway.
# Anything not listed is refused (deny by default).
OGC_LAYER_ACCESS = {
    f"{GEOSERVER_WORKSPACE}:hotspot_cells": "public",
    f"{GEOSERVER_WORKSPACE}:change_patches": "viewer",
    f"{GEOSERVER_WORKSPACE}:class_2020": "viewer",
    f"{GEOSERVER_WORKSPACE}:class_2021": "viewer",
    f"{GEOSERVER_WORKSPACE}:class_2024": "viewer",
    f"{GEOSERVER_WORKSPACE}:entropy_2024": "viewer",
    f"{GEOSERVER_WORKSPACE}:worldcover_2021": "viewer",
    f"{GEOSERVER_WORKSPACE}:change_2020_2024": "viewer",
}

RESULTS_DIR = (BASE_DIR / os.environ.get("RESULTS_DIR", "../data/outputs")).resolve()

# Study area outline (district + 2 km) shown on the map page.
AOI_PATH = Path(os.environ.get("AOI_PATH", BASE_DIR.parent / "data/raw/aoi.geojson"))

# Labelling chips (<point pk>.png: 2020 left, 2024 right) shown on the review page.
LABEL_CHIPS_DIR = Path(os.environ.get("LABEL_CHIPS_DIR", BASE_DIR.parent / "data/work/labelling/chips"))

# Projection used for every area and distance calculation (UTM 43N covers Lahore).
METRIC_SRID = 32643

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": "INFO"},
    # 401/403/404 responses are expected outcomes of access control, not server errors.
    "loggers": {"django.request": {"handlers": ["console"], "level": "ERROR", "propagate": False}},
}
