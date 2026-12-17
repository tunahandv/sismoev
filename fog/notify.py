"""Telegram notifications with an offline outbox.

Every message is first written to the SQLite outbox, then sent. If Telegram can't be
reached (no internet), the message stays in the outbox and flush() retries it later.

Urgency decides how it is delivered:
  bilgi -> silent message (no sound on the phone)
  uyari -> normal message
  acil  -> normal message, marked with a siren emoji

Run directly to send a test message:
    python notify.py
"""
import requests

import config
import db

ICON = {"bilgi": "ℹ️", "uyari": "⚠️", "acil": "🚨"}


def format_message(analysis, source):
    lines = [f"{ICON[analysis['urgency']]} SismoEv — {config.HOME_NAME}", "", analysis["family_message"]]
    if analysis.get("advice"):
        lines.append("")
        lines += [f"• {a}" for a in analysis["advice"]]
    if source == "template":
        lines += ["", "(hazır şablon mesaj)"]
    return "\n".join(lines)


def send(text, urgency="uyari"):
    """Queue a message and try to deliver everything in the outbox."""
    db.queue_message("telegram", {"text": text, "silent": urgency == "bilgi"})
    if not (config.TELEGRAM_BOT_TOKEN and config.TELEGRAM_CHAT_ID):
        print("[telegram] token/chat id yok, mesaj kuyrukta bekliyor:\n" + text)
        return
    flush()


def _post(body):
    if not (config.TELEGRAM_BOT_TOKEN and config.TELEGRAM_CHAT_ID):
        return False
    try:
        r = requests.post(f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage",
                          json={"chat_id": config.TELEGRAM_CHAT_ID, "text": body["text"],
                                "disable_notification": body["silent"]},
                          timeout=10)
        return r.status_code == 200
    except requests.RequestException as e:
        print(f"[telegram] gönderilemedi ({e.__class__.__name__}), kuyrukta bekliyor")
        return False


def flush():
    for msg_id, body, _tries in db.pending_messages("telegram"):
        if _post(body):
            db.mark_sent(msg_id)
        else:
            db.mark_failed(msg_id)
            break  # still offline; try the rest next time


if __name__ == "__main__":
    send("✅ SismoEv test mesajı — Telegram bağlantısı çalışıyor.", "uyari")
    print("Bekleyen mesaj sayısı:", len(db.pending_messages("telegram")))
