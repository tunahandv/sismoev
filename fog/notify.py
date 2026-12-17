"""Telegram notifications with an offline outbox.

Every message is first written to the SQLite outbox, then sent. If Telegram can't be
reached (no internet), the message stays in the outbox and flush() retries it later.
Late messages are labelled with their age; after a long outage many queued messages are
sent as one summary so the family is not flooded with old alarms.

Urgency decides how it is delivered:
  bilgi -> silent message (no sound on the phone)
  uyari -> normal message
  acil  -> normal message, marked with a siren emoji

Run directly to send a test message:
    python notify.py
"""
from datetime import datetime, timezone

import requests

import config
import db

LATE_S = 120          # a message older than this gets a "⏱ X dk önce" label
SUMMARY_MIN = 4       # this many or more queued messages are sent as one summary

ICON = {"bilgi": "ℹ️", "uyari": "⚠️", "acil": "🚨"}


def format_message(analysis, source):
    lines = [f"{ICON[analysis['urgency']]} SismoEv — {config.HOME_NAME}", "", analysis["family_message"]]
    if (analysis.get("afad") or {}).get("source") == "AFAD (DEMO)":
        lines[:0] = ["🎓 DEMO SENARYOSU — AFAD kaydı canlandırmadır, gerçek bir deprem değildir.", ""]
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


def _age_s(created_at):
    return (datetime.now(timezone.utc) - datetime.fromisoformat(created_at)).total_seconds()


def _age_text(sec):
    m = int(sec // 60)
    return f"{m} dk" if m < 90 else f"{m // 60} sa {m % 60} dk"


def flush():
    pending = db.pending_messages("telegram")
    if not pending:
        return
    if len(pending) >= SUMMARY_MIN:
        lines = [f"⏱ SismoEv — {config.HOME_NAME}: bağlantı yokken {len(pending)} bildirim birikti.", ""]
        for _id, body, _t, created in pending:
            first = next((l for l in body["text"].splitlines()[2:] if l.strip()), body["text"].splitlines()[0])
            lines.append(f"• {_age_text(_age_s(created))} önce: {first[:120]}")
        lines += ["", "Güncel durum için \"evde durum ne?\" yaz."]
        if _post({"text": "\n".join(lines)[:4000], "silent": False}):
            for msg_id, *_ in pending:
                db.mark_sent(msg_id)
        return
    for msg_id, body, _tries, created in pending:
        age = _age_s(created)
        if age > LATE_S:
            body = {**body, "text": f"⏱ {_age_text(age)} önce (bağlantı yoktu, geç iletildi)\n\n" + body["text"]}
        if _post(body):
            db.mark_sent(msg_id)
        else:
            db.mark_failed(msg_id)
            break  # still offline; try the rest next time


if __name__ == "__main__":
    send("✅ SismoEv test mesajı — Telegram bağlantısı çalışıyor.", "uyari")
    print("Bekleyen mesaj sayısı:", len(db.pending_messages("telegram")))
