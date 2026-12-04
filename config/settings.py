"""Django settings for the fuel route planner."""
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def env_bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).lower() in {"1", "true", "yes", "on"}


SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "dev-only-insecure-key-change-me")
DEBUG = env_bool("DJANGO_DEBUG", True)
ALLOWED_HOSTS = [h for h in os.getenv("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1,0.0.0.0").split(",") if h]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "fuel_route",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.gzip.GZipMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
    }
}

# File cache: shared by all worker processes, survives restarts.
CACHES = {
    "default": {
        "BACKEND": os.getenv("DJANGO_CACHE_BACKEND", "django.core.cache.backends.filebased.FileBasedCache"),
        "LOCATION": os.getenv("DJANGO_CACHE_LOCATION", str(BASE_DIR / ".cache")),
        "OPTIONS": {"MAX_ENTRIES": 5000},
    }
}

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.AllowAny"],
    "UNAUTHENTICATED_USER": None,
}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": os.getenv("LOG_LEVEL", "INFO")},
}

# --- Fuel route planner --------------------------------------------------------
GEODATA_DIR = BASE_DIR / "data"
FUEL_PRICES_CSV = GEODATA_DIR / "fuel-prices-for-be-assessment.csv"
GEOCODED_STATIONS_CSV = GEODATA_DIR / "fuel_stations_geocoded.csv"

VEHICLE_TANK_GALLONS = float(os.getenv("VEHICLE_TANK_GALLONS", 50))  # 500 mile range ...
VEHICLE_MPG = float(os.getenv("VEHICLE_MPG", 10))                    # ... at 10 MPG

DEFAULT_CORRIDOR_MILES = float(os.getenv("DEFAULT_CORRIDOR_MILES", 10))
MAX_CORRIDOR_MILES = 50.0
# A fuel stop must save at least this much to be kept (avoids 1-gallon top-ups to save cents).
DEFAULT_STOP_PENALTY_USD = float(os.getenv("DEFAULT_STOP_PENALTY_USD", 10))
ROUTE_SIMPLIFY_TOLERANCE_DEG = 0.0005  # ~50 m; keeps responses small
ROUTE_CACHE_SECONDS = 60 * 60 * 24

OSRM_URL = os.getenv("OSRM_URL", "https://router.project-osrm.org").rstrip("/")
NOMINATIM_URL = os.getenv("NOMINATIM_URL", "https://nominatim.openstreetmap.org/search")
HTTP_USER_AGENT = os.getenv("HTTP_USER_AGENT", "fuel-route-planner/1.0 (Django)")
HTTP_TIMEOUT_SECONDS = float(os.getenv("HTTP_TIMEOUT_SECONDS", 15))
