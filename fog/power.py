"""Power line after an alarm: confirmations and reminders (rule-based, no LLM).

Power is restored ONLY with the B1 button on the device, and the ESP32 refuses B1 while the
ground is still shaking. The fog service never sends a command for it. What it does:
  * tells the family when the power comes back,
  * reminds them while it stays cut (fridge!), naming who reported being at home,
  * lets a family member ask the people at home to check and press B1.
"""
import time

import config
import notify
import state


def since(sec):
    """'31 dakikadır', '2 saat 5 dakikadır' (Turkish duration up to now)."""
    m = int(sec // 60)
    if m < 1:
        return "1 dakikadan kısa süredir"
    if m < 90:
        return f"{m} dakikadır"
    return f"{m // 60} saat {m % 60} dakikadır" if m % 60 else f"{m // 60} saattir"


def at_home():
    """Names of family members who answered the check-in with "iyi" (not "evde değil")."""
    import checkin
    c = checkin._active
    if not c:
        return []
    return [config.FAMILY[u] for u, st in c["answers"].items() if st in ("iyi", "yardim") and u in config.FAMILY]


def at_home_ids():
    import checkin
    c = checkin._active
    return [u for u, st in (c["answers"].items() if c else []) if st in ("iyi", "yardim")]


def how_to_restore():
    home = at_home()
    who = (f"Evde olduğunu bildiren: {', '.join(home)}. " if home else "")
    return (who + "Ortalık güvenliyse (gaz kokusu, su sızıntısı, kopuk kablo yoksa) evdeki biri cihazdaki "
            "yeşil B1 butonuna basarak elektriği açabilir. Sarsıntı sürerken cihaz elektriği açmaz.")


def on_status(device, before, status, retained):
    """Called for every status message; announces when the power comes back."""
    if retained or before != "KESIK" or status.get("relay") != "ACIK":
        return
    notify.send(f"✅ SismoEv — {config.HOME_NAME}: elektrik evde butonla geri açıldı.", "uyari")


def check_reminders():
    """Called every 30 s by fog.py."""
    for dev in state.devices():
        d = state.get(dev)
        if not d or d.get("relay") != "KESIK" or not d.get("cut_since"):
            continue
        cut = time.time() - d["cut_since"]
        for m in config.POWER_REMIND_MIN:
            if cut >= m * 60 and state.mark_reminded(dev, m):
                notify.send(f"⚡ SismoEv — elektrik {since(cut)} kesik.\n\n{how_to_restore()}\n\n"
                            "Kapağı açılmayan bir buzdolabı genellikle yaklaşık 4 saat soğuk kalır.", "uyari")
                break


def ask_home(user):
    """A family member asks the people at home to check and press B1. Returns the bot reply."""
    import bot
    ids = at_home_ids()
    if not ids:
        return "Evde olduğunu bildiren kimse yok. Yoklama için \"herkes iyi mi?\" yazabilirsin."
    for uid in ids:
        bot.reply(uid, f"🔌 {user} elektriğin açılmasını istiyor. Ortalık güvenliyse (gaz kokusu, su sızıntısı, "
                       "kopuk kablo yoksa) cihazdaki yeşil B1 butonuna bas. Emin değilsen basma.")
    return f"Evdekilere haber verildi: {', '.join(at_home())}."
