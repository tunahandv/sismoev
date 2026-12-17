"""Settings for the fog service, read from ../.env (see ../.env.example).

Secrets (API keys, passwords) live only in .env, never in the code.
"""
import os
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
except ImportError:  # python-dotenv not installed: plain environment variables still work
    pass


def _get(name, default=""):
    return os.getenv(name, default).strip()


# MQTT (EMQX Cloud, TLS)
MQTT_HOST = _get("MQTT_HOST")
MQTT_PORT = int(_get("MQTT_PORT", "8883"))
MQTT_USER = _get("MQTT_USER")
MQTT_PASS = _get("MQTT_PASS")
MQTT_TLS = _get("MQTT_TLS", "1") != "0"
TOPIC_ROOT = _get("MQTT_TOPIC_ROOT", "sismoev")

# LLM (Gemini)
GEMINI_API_KEY = _get("GEMINI_API_KEY")
GEMINI_MODEL = _get("GEMINI_MODEL", "gemini-flash-lite-latest")
LLM_TIMEOUT_S = float(_get("LLM_TIMEOUT_S", "45"))

# Telegram
TELEGRAM_BOT_TOKEN = _get("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = _get("TELEGRAM_CHAT_ID")

# Household (used in the family message)
HOME_NAME = _get("HOME_NAME", "Ev")

# AFAD checks after a local detection, in seconds. AFAD usually publishes a quake a few
# minutes after it happens, so the service asks again until it finds a match.
# For a classroom demo a short list such as "0,20" keeps the wait short.
AFAD_CHECK_DELAYS = [int(x) for x in _get("AFAD_CHECK_DELAYS", "0,120,300,600").split(",") if x.strip()]

DB_PATH = Path(_get("DB_PATH", str(Path(__file__).resolve().parent / "sismoev.db")))
