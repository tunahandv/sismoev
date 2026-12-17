"""Aftershock summaries after an AFAD-confirmed earthquake (LLM function 5).

  * Code fetches the aftershocks (AFAD, EMSC if AFAD is unreachable) within
    AFTERSHOCK_RADIUS_KM of the epicentre and computes every number: count, largest,
    how many >= M3 / >= M4, how many in the last hour.
  * The LLM only turns these numbers into 1-3 calm sentences.
  * Important aftershocks are sent at once, rule-based (no LLM, no waiting): those that can be
    felt at home (afad.felt_radius_km) or are >= AFTERSHOCK_INSTANT_MAG. All the small ones only
    go into the summary every AFTERSHOCK_EVERY_S, sent silently, so the family is not flooded.
  * validate.check_aftershock() rejects any number that is not in the computed facts,
    any prediction ("büyük deprem gelecek", "artçılar bitti") and the usual forbidden
    promises; then the template text is used.

Try it with real data, no hardware and no big quake needed:
    python aftershock.py --demo        # main shock = the M2.5+ quake near home (last 24 h) with the most followers
    python aftershock.py --demo 72     # ... in the last 72 h
"""
import json
import sys
import threading
import time
from datetime import datetime, timedelta, timezone

import afad
import config
import emsc
import llm
import notify
import validate

_lock = threading.Lock()
_active = None    # {"main": event, "last_count": int, "stop": float}


# ---- facts (all numbers come from here) ----------------------------------------------------

def radius_km(mag):
    """Aftershock zone around the epicentre: roughly the size of the fault that broke.

    Small quakes break a short fault, so their aftershocks stay close; using one big fixed
    radius would mix separate swarms (e.g. Kırkağaç and Sındırgı, about 50 km apart).
    """
    if config.AFTERSHOCK_RADIUS_KM > 0:
        return config.AFTERSHOCK_RADIUS_KM
    for limit, km in ((4, 10), (5, 20), (6, 40), (7, 80)):
        if mag < limit:
            return km
    return 150


def fetch_aftershocks(main, now=None):
    now = now or datetime.now(timezone.utc)
    t0 = afad.event_time(main)
    center = (main["lat"], main["lon"])
    r = radius_km(main["magnitude"])
    try:
        events = afad.fetch_events(t0, now, radius_km=r, center=center)
    except Exception:
        events = emsc.fetch_events(t0, now, radius_km=r, center=center)
    # everything after the main shock except the main shock itself
    return [e for e in events if afad.event_time(e) > t0 + timedelta(seconds=5) and e["id"] != main["id"]]


def facts(main, shocks, now=None):
    now = now or datetime.now(timezone.utc)
    t0 = afad.event_time(main)
    bigger = [e for e in shocks if e["magnitude"] > main["magnitude"]]     # main shock was a foreshock
    after = [e for e in shocks if e["magnitude"] <= main["magnitude"]]
    biggest = max(after, key=lambda e: e["magnitude"]) if after else None
    last_hour = [e for e in after if afad.event_time(e) > now - timedelta(hours=1)]
    f = {
        "ana_deprem": {"yer": main["place"], "buyukluk": round(main["magnitude"], 1)},
        "kaynak": after[0].get("source", "AFAD") if after else main.get("source", "AFAD"),
        "gecen_sure_dk": int((now - t0).total_seconds() // 60),
        "yaricap_km": int(radius_km(main["magnitude"])),
        "artci_sayisi": len(after),
        "en_buyuk_artci": ({"buyukluk": round(biggest["magnitude"], 1), "yer": biggest["place"],
                            "kac_dk_once": int((now - afad.event_time(biggest)).total_seconds() // 60)}
                           if biggest else None),
        "m3_ve_ustu": sum(e["magnitude"] >= 3 for e in after),
        "m4_ve_ustu": sum(e["magnitude"] >= 4 for e in after),
        "son_1_saatte": len(last_hour),
    }
    if bigger:
        b = max(bigger, key=lambda e: e["magnitude"])
        f["ana_depremden_buyuk"] = {"buyukluk": round(b["magnitude"], 1), "yer": b["place"]}
    return f


def template_text(f):
    main = f"{f['ana_deprem']['yer']} merkezli M{f['ana_deprem']['buyukluk']:.1f} depremden bu yana"
    if f.get("ana_depremden_buyuk"):
        b = f["ana_depremden_buyuk"]
        return (f"Dikkat: {f['ana_deprem']['yer']} merkezli M{f['ana_deprem']['buyukluk']:.1f} depremden sonra "
                f"daha büyük bir deprem oldu: {b['yer']} merkezli M{b['buyukluk']:.1f}. Artık bu deprem izleniyor.")
    if not f["artci_sayisi"]:
        return f"{main} {f['yaricap_km']} km içinde artçı kaydedilmedi."
    b = f["en_buyuk_artci"]
    text = (f"{main} {f['artci_sayisi']} artçı kaydedildi; en büyüğü M{b['buyukluk']:.1f}. "
            f"Son 1 saatte {f['son_1_saatte']} artçı oldu.")
    if f["m4_ve_ustu"]:
        text += f" {f['m4_ve_ustu']} tanesi M4 ve üzeri."
    return text


# ---- LLM ----------------------------------------------------------------------------------

SYSTEM = """SismoEv ev deprem sisteminin artçı deprem özetleyicisisin.
Sana kodla hesaplanmış artçı istatistikleri verilecek. Bunları aileye gidecek 1-3 cümlelik, sakin,
net bir Türkçe özete dönüştür (en fazla 350 karakter).
Kurallar:
- YALNIZCA verilen sayıları kullan; yeni sayı, saat, tarih ya da yüzde üretme, hesaplama yapma.
- Ana depremin yerini ve büyüklüğünü, artçı sayısını ve en büyük artçının büyüklüğünü mutlaka yaz.
- Gelecek hakkında tahmin yapma: "büyük deprem gelecek", "artçılar bitti/azalacak" gibi ifadeler YASAK.
- Bina güvenliği ya da hasar hakkında yorum yapma.
- "ana_depremden_buyuk" varsa: ilk cümlede ana depremden sonra DAHA BÜYÜK bir deprem olduğunu,
  yerini ve büyüklüğünü yaz; artık o depremin izlendiğini söyle.
Yalnızca JSON döndür: {"summary": "..."}"""

SCHEMA = {"type": "OBJECT", "properties": {"summary": {"type": "STRING"}}, "required": ["summary"]}


def llm_text(f, retries=1):
    contents = [{"role": "user", "parts": [{"text": json.dumps(f, ensure_ascii=False)}]}]
    problems = []
    for _ in range(retries + 1):
        text = llm._generate(SYSTEM, contents, SCHEMA).get("summary")
        problems = validate.check_aftershock(text, f)
        if not problems:
            return text
        contents += [{"role": "model", "parts": [{"text": json.dumps({"summary": text}, ensure_ascii=False)}]},
                     {"role": "user", "parts": [{"text": "Bu özet kontrolden geçmedi: " + "; ".join(problems)
                                                 + ". Yalnızca verilen sayılarla düzelt."}]}]
    raise llm.LLMError("artçı özeti doğrulanamadı: " + "; ".join(problems))


def summary(main, now=None, verbose=False):
    """(text, source, facts) for the current aftershock situation."""
    shocks = fetch_aftershocks(main, now)
    f = facts(main, shocks, now)
    try:
        return llm_text(f), "llm", f
    except llm.LLMError as e:
        if verbose:
            print(f"[artçı] LLM özeti kullanılamadı: {e} -> şablon")
        return template_text(f), "template", f


def format_message(text, source):
    return f"📈 SismoEv — artçı özeti\n\n{text}" + ("\n\n(hazır şablon mesaj)" if source == "template" else "")


# ---- watcher ------------------------------------------------------------------------------

def peak(event):
    return max(event.get("m1_peak") or 0, event.get("m2_peak") or 0)


def in_zone(main, e):
    return (afad.event_time(e) > afad.event_time(main) and e["id"] != main["id"]
            and afad.distance_km(main["lat"], main["lon"], e["lat"], e["lon"]) <= radius_km(main["magnitude"]))


def context_for(match, home_event):
    """If an AFAD/EMSC match of a home detection is an aftershock of the watched quake,
    return the facts the LLM needs to explain it; otherwise None."""
    a = _active
    if not a or not match or not in_zone(a["main"], match) or match["magnitude"] > a["main"]["magnitude"]:
        return None
    ctx = {"ana_deprem": {"yer": a["main"]["place"], "buyukluk": round(a["main"]["magnitude"], 1)},
           "ana_depremden_kac_dk_sonra": int((afad.event_time(match) - afad.event_time(a["main"])).total_seconds() // 60)}
    if a.get("home_peak") and peak(home_event):
        ctx["evde_olculen_tepe_ivme_m_s2"] = {"ana_depremde": round(a["home_peak"], 1),
                                             "bu_artcida": round(peak(home_event), 1)}
        ratio = peak(home_event) / a["home_peak"]
        ctx["karsilastirma"] = ("ana depremden daha güçlü" if ratio > 1.1 else
                                "ana depreme yakın" if ratio > 0.7 else
                                "ana depremin yaklaşık yarısı" if ratio > 0.35 else "ana depremden çok daha hafif")
    a.setdefault("home_matched", set()).add(match["id"])
    return ctx


def start(main, home_event=None):
    """Begin watching aftershocks of an AFAD-confirmed quake (called by the pipeline).
    An aftershock of the quake already being watched does not restart the watch."""
    global _active
    with _lock:
        if _active and (_active["main"]["id"] == main["id"]
                        or (in_zone(_active["main"], main) and main["magnitude"] <= _active["main"]["magnitude"])):
            return
        _active = {"main": main, "last_count": 0, "stop": time.time() + config.AFTERSHOCK_FOR_S,
                   "home_peak": peak(home_event) if home_event else None}
    if main.get("source") == "AFAD (DEMO)":
        print(f"[artçı] DEMO ana şoku: M{main['magnitude']:.1f} (gerçek AFAD sorgulanmaz)")
        return
    threading.Thread(target=_watch, args=(_active,), daemon=True).start()
    print(f"[artçı] izleniyor: M{main['magnitude']:.1f} {main['place']}")


def is_important(e):
    """Aftershock worth an instant message: felt at home, or big."""
    return (e["distance_km"] <= afad.felt_radius_km(e["magnitude"])
            or e["magnitude"] >= config.AFTERSHOCK_INSTANT_MAG)


def home_detection(e):
    """The home device event detected within ±2 min of this aftershock, if any."""
    import db
    t = afad.event_time(e)
    for r in db.recent_events(30):
        got = datetime.fromisoformat(r["received_at"])
        ev = json.loads(r["payload"])
        when = datetime.fromtimestamp(ev["ts"], timezone.utc) if ev.get("ts") else got
        if abs((when - t).total_seconds()) <= 120 and ev.get("verdict") in ("HAFIF", "GUCLU"):
            return ev
    return None


def instant_text(e):
    text = (f"📍 SismoEv — artçı: M{e['magnitude']:.1f}, {e['place']}, evimize {e['distance_km']:.0f} km "
            f"({e['time'][11:16]}, {e.get('source', 'AFAD')}).")
    home = home_detection(e)
    if home:
        text += f" Evdeki sensörler de algıladı (tepe {peak(home):.1f} m/s²)."
    elif e["distance_km"] <= afad.felt_radius_km(e["magnitude"]):
        text += " Evde hissedilebilecek mesafede, ancak evdeki sensörler bir sarsıntı algılamadı."
    return text


def _watch(a):
    seen = {e["id"] for e in (_safe_fetch(a) or [])}            # already known when the watch started
    last_summary = time.time()
    while time.time() < a["stop"] and _active is a:
        time.sleep(config.AFTERSHOCK_POLL_S)
        shocks = _safe_fetch(a)
        if shocks is None:
            continue
        bigger = [e for e in shocks if e["magnitude"] > a["main"]["magnitude"]]
        if bigger:                                        # main shock was a foreshock
            f = facts(a["main"], shocks)
            text, source = _text(f)
            notify.send(format_message(text, source), "acil")
            a.update(main=max(bigger, key=lambda e: e["magnitude"]), last_count=0,
                     stop=time.time() + config.AFTERSHOCK_FOR_S)
            seen = {e["id"] for e in shocks}
            continue
        for e in shocks:                                  # instant, rule-based
            if e["id"] not in seen and is_important(e) and e["id"] not in a.get("home_matched", set()):
                notify.send(instant_text(e), "uyari")
        seen |= {e["id"] for e in shocks}
        if time.time() - last_summary >= config.AFTERSHOCK_EVERY_S and len(shocks) > a["last_count"]:
            last_summary = time.time()
            a["last_count"] = len(shocks)
            text, source = _text(facts(a["main"], shocks))
            notify.send(format_message(text, source), "bilgi")   # silent
    print("[artçı] izleme bitti")


def _safe_fetch(a):
    try:
        return fetch_aftershocks(a["main"])
    except Exception as e:
        print(f"[artçı] veri alınamadı: {e!r}")
        return None


def _text(f):
    try:
        return llm_text(f), "llm"
    except llm.LLMError:
        return template_text(f), "template"


def current():
    """Text for the bot's "artçılar ne durumda?" question."""
    if not _active:
        return "Şu an izlenen, AFAD'ın doğruladığı bir deprem yok."
    text, source, _ = summary(_active["main"])
    return format_message(text, source)


# ---- demo with real data ------------------------------------------------------------------

def demo(hours):
    now = datetime.now(timezone.utc)
    events = afad.fetch_events(now - timedelta(hours=hours), now)
    if not events:
        print("Bu aralıkta deprem yok.")
        return
    # Main shock = the quake (M2.5+) followed by the most quakes within the radius:
    # that is the active sequence of the day (e.g. Sındırgı), not a lone offshore event.
    def zone(m):
        t0, r = afad.event_time(m), radius_km(m["magnitude"])
        return [e for e in events if afad.event_time(e) > t0
                and afad.distance_km(m["lat"], m["lon"], e["lat"], e["lon"]) <= r]
    candidates = [e for e in events if e["magnitude"] >= 2.5
                  and not any(x["magnitude"] > e["magnitude"] for x in zone(e))] or events
    main = max(candidates, key=lambda e: (len(zone(e)), e["magnitude"]))
    print(f"Ana şok olarak seçildi: {main['time']} M{main['magnitude']:.1f} {main['place']} "
          f"({main['distance_km']:.0f} km)\n")
    text, source, f = summary(main, now, verbose=True)
    print("Kodun hesapladığı bilgiler:\n" + json.dumps(f, ensure_ascii=False, indent=2) + "\n")
    print(format_message(text, source))
    if "--send" in sys.argv:
        notify.send(format_message(text, source), "bilgi")
        print("\nTelegram'a gönderildi.")


if __name__ == "__main__":
    if "--demo" in sys.argv:
        rest = [a for a in sys.argv[sys.argv.index("--demo") + 1:] if not a.startswith("--")]
        demo(float(rest[0]) if rest else 24)
    else:
        print(__doc__)
