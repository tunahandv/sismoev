"""Telegram bot: family members ask questions or ask to mute the siren from away.

Safety chain for the remote siren mute:
  1. LLM  : only turns the message into an intent ("siren_sustur"); it sends no command.
  2. Rules: sender is a known family member, device online, in ALARM, siren already sounded
            MUTE_MIN_ALARM_S seconds, not already muted.
  3. Human: an inline [Evet, sustur] button must be pressed within MUTE_CONFIRM_S seconds.
  4. ESP32: accepts only {"cmd":"mute"}; power stays cut, red LED keeps blinking, a new strong
            shake sounds the siren again. There is no remote command that restores power.

Answers (status, last event) are built from real data by code, never written by the LLM.
"""
import json
import secrets
import threading
import time

import requests

import config
import db
import llm
import notify
import power
import state

API = "https://api.telegram.org/bot{token}/{method}"
_pending = {}          # nonce -> {"device", "user", "expires"}


def _api(method, **params):
    try:
        r = requests.post(API.format(token=config.TELEGRAM_BOT_TOKEN, method=method),
                          json=params, timeout=35)
        return r.json()
    except (requests.RequestException, ValueError) as e:
        return {"ok": False, "description": str(e)}


def reply(chat_id, text, buttons=None):
    params = {"chat_id": chat_id, "text": text}
    if buttons:
        params["reply_markup"] = {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in buttons]]}
    return _api("sendMessage", **params)


def _device():
    devs = state.devices()
    return devs[0] if devs else None


def _ago(ts):
    s = int(time.time() - ts)
    return f"{s} sn" if s < 90 else f"{s // 60} dk"


# ---- answers built from data -------------------------------------------------------------

STATE_TR = {"NORMAL": "Normal", "UYARI": "Uyarı (hafif sarsıntı)", "ALARM": "ALARM (güçlü sarsıntı)"}


def text_status():
    dev = _device()
    d = state.get(dev) if dev else None
    if not d or d.get("state") is None:
        return "Cihazdan henüz durum bilgisi gelmedi."
    lines = [f"📟 {config.HOME_NAME} ({dev})",
             f"Bağlantı: {'çevrim içi' if d.get('online', True) else 'KOPUK'}",
             f"Durum: {STATE_TR.get(d['state'], d['state'])}",
             "Elektrik hattı: " + ("KESİK" + (f" ({power.since(time.time() - d['cut_since'])})" if d.get("cut_since") else "")
                                   if d.get("relay") == "KESIK" else "açık")]
    if d["state"] == "ALARM":
        lines.append(f"Siren: {'susturuldu' if d.get('muted') else 'çalıyor'}"
                     + (f" (alarm {_ago(d['alarm_since'])} önce başladı)" if d.get("alarm_since") else ""))
    lines.append(f"Son güncelleme: {_ago(d['updated'])} önce")
    return "\n".join(lines)


def text_last_event():
    rows = [r for r in db.recent_events(5) if r.get("analysis")]
    if not rows:
        return "Kayıtlı bir olay yok."
    a = json.loads(rows[0]["analysis"])
    return f"Son olay ({rows[0]['received_at'][:16].replace('T', ' ')} UTC):\n\n{a['family_message']}"


HELP = ("Merhaba! Şunları sorabilirsin:\n"
        "• \"Evde durum ne?\" — cihazın ve elektriğin durumu\n"
        "• \"Son olay neydi?\" — son sarsıntı ve AFAD sonucu\n"
        "• \"Sireni sustur\" — alarm sırasında, evden uzaktayken (onay istenir)\n"
        "• \"Artçılar ne durumda?\" — doğrulanmış bir depremden sonra artçı özeti\n"
        "• \"Herkes iyi mi?\" — ailedeki herkese \"İyi misin?\" diye sorar\n\n"
        "Elektrik güvenlik nedeniyle yalnızca evdeki butonla geri açılabilir.")


# ---- siren mute --------------------------------------------------------------------------

def mute_check(device):
    """Rule checks. Returns an error text, or None if muting is allowed."""
    d = state.get(device) if device else None
    if not d or d.get("state") is None:
        return "Cihazdan durum bilgisi yok, komut gönderilemez."
    if not d.get("online", True):
        return "Cihaz şu an çevrim dışı, komut gönderilemez."
    if d["state"] != "ALARM":
        return "Şu an alarm yok, susturulacak bir siren çalmıyor."
    if d.get("muted"):
        return "Siren zaten susturulmuş."
    waited = time.time() - (d.get("alarm_since") or time.time())
    if waited < config.MUTE_MIN_ALARM_S:
        return (f"Siren evdekilerin duyması için en az {config.MUTE_MIN_ALARM_S} sn çalmalı. "
                f"{int(config.MUTE_MIN_ALARM_S - waited)} sn sonra tekrar dene.")
    return None


def ask_mute(chat_id, user):
    device = _device()
    err = mute_check(device)
    if err:
        reply(chat_id, "🔔 " + err)
        return
    nonce = secrets.token_hex(4)
    _pending[nonce] = {"device": device, "user": user, "expires": time.time() + config.MUTE_CONFIRM_S}
    reply(chat_id, "🔕 Siren susturulsun mu?\nElektrik hattı KESİK kalacak, kırmızı ışık yanıp sönmeye "
                   "devam edecek. Yeni güçlü sarsıntıda siren yeniden çalar.",
          buttons=[("Evet, sustur", f"mute:{nonce}"), ("Hayır", f"cancel:{nonce}")])


def confirm_mute(nonce, user, publish):
    p = _pending.pop(nonce, None)
    if not p or p["expires"] < time.time():
        return "Onay süresi doldu. Tekrar \"sireni sustur\" yaz."
    err = mute_check(p["device"])          # check again: state may have changed meanwhile
    if err:
        return "Gönderilmedi: " + err
    publish(f"{p['device']}/cmd", {"cmd": "mute", "id": nonce, "by": user})
    notify.send(f"🔕 SismoEv — siren {user} tarafından uzaktan susturuldu. Elektrik hattı kesik kalıyor.",
                "uyari")
    return "Susturma komutu cihaza gönderildi."


# ---- message handling --------------------------------------------------------------------

def handle_text(chat_id, user, text):
    intent, how = llm.parse_intent(text)
    print(f"[bot] {user}: {text!r} -> {intent} ({how})")
    if intent == "siren_sustur":
        ask_mute(chat_id, user)
    elif intent == "durum":
        reply(chat_id, text_status())
    elif intent == "son_olay":
        reply(chat_id, text_last_event())
    elif intent == "artci":
        import aftershock
        reply(chat_id, aftershock.current())
    elif intent == "yoklama":
        import checkin
        if checkin.is_open():
            reply(chat_id, "👪 Yoklama zaten açık. Şu anki durum:\n\n" + checkin.current_summary())
        else:
            checkin.start()
            reply(chat_id, f"👪 Aile yoklaması başlatıldı: {len(config.FAMILY)} kişiye \"İyi misin?\" soruldu. "
                           "Cevaplar geldikçe özet güncellenecek.")
    elif intent == "elektrik_ac":
        import power
        d = state.get(_device()) if _device() else None
        if not d or d.get("relay") != "KESIK":
            reply(chat_id, "⚡ Elektrik şu an açık, bir şey yapmana gerek yok.")
        else:
            cut = f" Elektrik {power.since(time.time() - d['cut_since'])} kesik." if d.get("cut_since") else ""
            reply(chat_id, "⚡ Elektrik güvenlik nedeniyle uzaktan açılamaz." + cut + "\n\n" + power.how_to_restore(),
                  buttons=[("🏠 Evdekine haber ver", "home:x")] if power.at_home_ids() else None)
    elif intent == "yardim":
        reply(chat_id, HELP)
    else:
        reply(chat_id, "Anlayamadım. " + HELP)


def handle_update(u, publish):
    if "callback_query" in u:
        q = u["callback_query"]
        chat_id = q["message"]["chat"]["id"]
        user = q["from"].get("first_name", "biri")
        if str(q["from"]["id"]) not in config.TELEGRAM_ALLOWED_IDS and str(chat_id) not in config.TELEGRAM_ALLOWED_IDS:
            _api("answerCallbackQuery", callback_query_id=q["id"], text="Yetkin yok.")
            return
        data = q.get("data", "")
        action, _, nonce = data.partition(":")
        if action == "home":                        # ask the people at home to press B1
            import power
            result = power.ask_home(user)
        elif action == "ci":                          # family check-in button
            import checkin
            status, _, cid = nonce.partition(":")
            result = checkin.answer(cid, str(q["from"]["id"]), status)
        elif action == "mute":
            result = confirm_mute(nonce, user, publish)
        else:
            _pending.pop(nonce, None)
            result = "İptal edildi, siren çalmaya devam ediyor."
        _api("answerCallbackQuery", callback_query_id=q["id"])
        _api("editMessageText", chat_id=chat_id, message_id=q["message"]["message_id"], text=result)
        return
    m = u.get("message")
    if not m or "text" not in m:
        return
    chat_id, sender = m["chat"]["id"], m["from"]["id"]
    if str(sender) not in config.TELEGRAM_ALLOWED_IDS and str(chat_id) not in config.TELEGRAM_ALLOWED_IDS:
        reply(chat_id, "Bu bot yalnızca kayıtlı aile üyelerine cevap verir.")
        print(f"[bot] yetkisiz mesaj: {sender}")
        return
    handle_text(chat_id, m["from"].get("first_name", "biri"), m["text"])


def run(publish):
    """Long-poll Telegram forever (runs in its own thread)."""
    if not config.TELEGRAM_BOT_TOKEN:
        print("[bot] TELEGRAM_BOT_TOKEN yok, bot çalışmıyor")
        return
    offset = None
    print("[bot] Telegram botu dinliyor")
    while True:
        res = _api("getUpdates", timeout=25, offset=offset, allowed_updates=["message", "callback_query"])
        if not res.get("ok"):
            time.sleep(5)          # no internet: try again later
            continue
        for u in res["result"]:
            offset = u["update_id"] + 1
            try:
                handle_update(u, publish)
            except Exception as e:
                print(f"[bot] hata: {e!r}")


def start(publish):
    threading.Thread(target=run, args=(publish,), daemon=True).start()
