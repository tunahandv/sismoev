"""Family check-in after a strong shake.

  1. Every family member gets "İyi misin?" with [✅ İyiyim] [🆘 Yardım lazım] [🏠 Evde değilim].
     The buttons are handled by rules; the LLM never decides anyone's status.
  2. "Yardım lazım" -> immediate alert to the family (rule-based, no LLM, no waiting).
  3. After every answer the family summary message is updated. The LLM writes the summary
     (LLM function 4); validate.check_summary() checks that every name and every help request
     is in it, otherwise the template summary is used.
  4. After CHECKIN_REMIND_S people who have not answered get a reminder; after
     CHECKIN_CLOSE_S the check-in is closed with a final summary.
"""
import secrets
import threading
import time

import config
import llm
import notify
import validate

STATUS_TR = {"iyi": "iyi", "yardim": "YARDIM İSTİYOR", "evde_degil": "evde değil", "cevap_yok": "henüz cevap vermedi"}
BUTTONS = [("✅ İyiyim", "iyi"), ("🆘 Yardım lazım", "yardim"), ("🏠 Evde değilim", "evde_degil")]

_lock = threading.Lock()
_active = None   # {"id", "started", "answers": {uid: status}, "summary_msg": (chat, msg_id), "closed"}


def _bot():
    import bot   # bot imports this module too; import here to avoid a cycle
    return bot


def members(c):
    return [{"ad": name, "durum": c["answers"].get(uid, "cevap_yok")} for uid, name in config.FAMILY.items()]


def template_summary(ms):
    help_ = [m["ad"] for m in ms if m["durum"] == "yardim"]
    parts = []
    if help_:
        parts.append(f"🆘 {', '.join(help_)} yardım istiyor!")
    for key, label in (("iyi", "iyi"), ("evde_degil", "evde değil"), ("cevap_yok", "henüz cevap vermedi")):
        names = [m["ad"] for m in ms if m["durum"] == key]
        if names:
            parts.append(f"{', '.join(names)}: {label}.")
    return " ".join(parts)


def summary_text(c):
    ms = members(c)
    try:
        text = llm.family_summary(ms)
        problems = validate.check_summary(text, ms)
    except llm.LLMError as e:
        text, problems = None, [str(e)]
    if problems:
        print(f"[yoklama] LLM özeti reddedildi: {'; '.join(problems)} -> şablon")
        text = template_summary(ms)
    lines = [f"👪 Aile yoklaması — {config.HOME_NAME}", "", text, ""]
    lines += [f"{'🆘' if m['durum'] == 'yardim' else '✅' if m['durum'] == 'iyi' else '🏠' if m['durum'] == 'evde_degil' else '⏳'} "
              f"{m['ad']}: {STATUS_TR[m['durum']]}" for m in ms]
    if c.get("closed"):
        lines += ["", "Yoklama kapandı."]
    return "\n".join(lines)


def _publish_summary(c):
    bot = _bot()
    text = summary_text(c)
    if c.get("summary_msg"):
        chat, mid = c["summary_msg"]
        bot._api("editMessageText", chat_id=chat, message_id=mid, text=text)
    elif config.TELEGRAM_CHAT_ID:
        res = bot.reply(config.TELEGRAM_CHAT_ID, text)
        if res.get("ok"):
            c["summary_msg"] = (config.TELEGRAM_CHAT_ID, res["result"]["message_id"])


def _ask(uid, cid, text):
    _bot().reply(uid, text, buttons=[(label, f"ci:{status}:{cid}") for label, status in BUTTONS])


def is_open():
    return bool(_active and not _active.get("closed"))


def current_summary():
    return summary_text(_active) if _active else "Henüz bir yoklama yapılmadı."


def start(event_id=None):
    """Start a check-in (called by the pipeline on a strong shake). Ignored if one is running."""
    global _active
    with _lock:
        if _active and not _active.get("closed"):
            return _active["id"]
        cid = secrets.token_hex(3)
        _active = {"id": cid, "event": event_id, "started": time.time(), "answers": {}}
    for uid in config.FAMILY:
        _ask(uid, cid, "🚨 Evde güçlü sarsıntı algılandı. İyi misin?\nAşağıdan durumunu seç.")
    for delay, fn in ((config.CHECKIN_REMIND_S, remind), (config.CHECKIN_CLOSE_S, close)):
        t = threading.Timer(delay, fn, args=(cid,))
        t.daemon = True          # never keeps the program alive (Ctrl+C works)
        t.start()
    print(f"[yoklama] başladı ({len(config.FAMILY)} kişi)")
    return cid


def answer(cid, uid, status):
    """A button was pressed. Returns the text that replaces the question."""
    with _lock:
        c = _active
        if not c or c["id"] != cid or c.get("closed"):
            return "Bu yoklama kapandı."
        if uid not in config.FAMILY:
            return "Bu yoklamada kayıtlı değilsin."
        if status not in STATUS_TR or status == "cevap_yok":
            return "Geçersiz seçim."
        c["answers"][uid] = status
    name = config.FAMILY[uid]
    print(f"[yoklama] {name}: {status}")
    if status == "yardim":   # rule-based, immediate
        notify.send(f"🆘 SismoEv — {name} YARDIM İSTİYOR! Hemen ulaşmaya çalışın; gerekirse 112'yi arayın.", "acil")
    _publish_summary(c)
    return {"iyi": "✅ Kaydedildi: iyisin. Aileye bildirildi.",
            "yardim": "🆘 Kaydedildi: yardım istedin. Aileye hemen bildirildi. Gerekirse 112'yi ara.",
            "evde_degil": "🏠 Kaydedildi: evde değilsin. Aileye bildirildi."}[status]


def remind(cid):
    c = _active
    if not c or c["id"] != cid or c.get("closed"):
        return
    for uid in config.FAMILY:
        if uid not in c["answers"]:
            _ask(uid, cid, "⏳ Hâlâ cevabını bekliyoruz. İyi misin?")


def close(cid):
    c = _active
    if not c or c["id"] != cid or c.get("closed"):
        return
    c["closed"] = True
    _publish_summary(c)
    print("[yoklama] kapandı")
