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

# Who may control the bot (comma-separated Telegram user/chat ids). Empty = TELEGRAM_CHAT_ID only.
TELEGRAM_ALLOWED_IDS = {x.strip() for x in _get("TELEGRAM_ALLOWED_IDS").split(",") if x.strip()} or (
    {TELEGRAM_CHAT_ID} if TELEGRAM_CHAT_ID else set())
# Family members for the check-in after an alarm: "telegram_id:Name,telegram_id:Name".
# Each person must have pressed Start in the bot once. Empty = only TELEGRAM_CHAT_ID.
FAMILY = {}
for _item in _get("FAMILY").split(","):
    if ":" in _item:
        _id, _name = _item.split(":", 1)
        FAMILY[_id.strip()] = _name.strip()
if not FAMILY and TELEGRAM_CHAT_ID:
    FAMILY = {TELEGRAM_CHAT_ID: "Ben"}
TELEGRAM_ALLOWED_IDS |= set(FAMILY)
CHECKIN_REMIND_S = int(_get("CHECKIN_REMIND_S", "300"))   # remind people who did not answer
CHECKIN_CLOSE_S = int(_get("CHECKIN_CLOSE_S", "900"))     # final summary, check-in closed

# Reminders while the power line stays cut (minutes)
POWER_REMIND_MIN = [int(x) for x in _get("POWER_REMIND_MIN", "30,60,120,240").split(",") if x.strip()]

# Remote siren mute is allowed only after the siren has sounded this long (people at home heard it).
MUTE_MIN_ALARM_S = int(_get("MUTE_MIN_ALARM_S", "60"))
MUTE_CONFIRM_S = 60   # the confirmation button expires after this

# Household (used in the family message)
HOME_NAME = _get("HOME_NAME", "Ev")

# AFAD checks after a local detection, in seconds. AFAD usually publishes a quake a few
# minutes after it happens, so the service asks again until it finds a match.
# For a classroom demo a short list such as "0,20" keeps the wait short.
# Default: every 20 s for the first 5 minutes, then every minute up to 15 minutes
# (measured 2026-12-17: a small quake appeared in AFAD 6.7 min after it happened).
AFAD_CHECK_DELAYS = [int(x) for x in _get(
    "AFAD_CHECK_DELAYS", "0,20,40,60,80,100,120,140,160,180,200,220,240,260,280,300,360,420,480,540,600,660,720,780,840,900").split(",") if x.strip()]

# Aftershock summaries after an AFAD-confirmed quake
AFTERSHOCK_RADIUS_KM = float(_get("AFTERSHOCK_RADIUS_KM", "0"))   # 0 = by magnitude (aftershock.radius_km)
AFTERSHOCK_EVERY_S = int(_get("AFTERSHOCK_EVERY_S", "900"))     # one summary every 15 min if there is news
AFTERSHOCK_POLL_S = int(_get("AFTERSHOCK_POLL_S", "60"))        # how often new aftershocks are checked
AFTERSHOCK_INSTANT_MAG = float(_get("AFTERSHOCK_INSTANT_MAG", "4.0"))  # this big -> instant alert
AFTERSHOCK_FOR_S = int(_get("AFTERSHOCK_FOR_S", "21600"))       # keep watching for 6 hours

# Classroom demo: no real quake happens during the presentation, so a strong shake gets a clearly
# labelled fake AFAD record (DEMO) and the next light shakes become its aftershocks.
# Safety decisions (relay, siren, fake detection) do not change. Never enable this in real use.
DEMO_SCENARIO = _get("DEMO_SCENARIO", "0") == "1"
DEMO_AFAD_DELAY_S = int(_get("DEMO_AFAD_DELAY_S", "10"))   # "AFAD is being checked..." pause, for a natural order
DEMO_AFTERSHOCKS = _get("DEMO_AFTERSHOCKS", "0") == "1"   # later shakes become aftershocks of the demo quake

DB_PATH = Path(_get("DB_PATH", str(Path(__file__).resolve().parent / "sismoev.db")))
