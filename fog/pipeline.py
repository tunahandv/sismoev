"""What the fog service does with one event from the ESP32.

  1. Log the event (SQLite).
  2. Strong shake: send a quick rule-based alert at once (no waiting for AFAD or the LLM).
  3. Ask AFAD at the configured delays until a quake that can be felt at home shows up.
  4. Ask the LLM for the classification and family message, then validate it.
     Rejected or failed -> use the template message.
  5. Send to Telegram (urgency decides how) and publish the analysis back over MQTT.
"""
import time
from datetime import datetime, timezone

import aftershock
import afad
import checkin
import config
import db
import llm
import notify
import rules


def _log(msg):
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)


def normalize(event):
    """Accept the ESP32 payload; fill defaults so the rest of the code can rely on the fields."""
    event = dict(event)
    v = str(event.get("verdict", "")).upper().replace("Ü", "U").replace("İ", "I")
    if v not in rules.VERDICTS:
        raise ValueError(f"bilinmeyen verdict: {event.get('verdict')!r}")
    event["verdict"] = v
    event.setdefault("relay", "KESIK" if v == "GUCLU" else "ACIK")
    return event


def find_afad(detected_at, delays, start):
    """Return (match or None, error text or None)."""
    error = None
    for delay in delays:
        wait = start + delay - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        try:
            match = afad.verify(detected_at)
            error = None
        except Exception as e:  # network down, AFAD down, bad JSON...
            error = f"AFAD'a ulaşılamadı ({e.__class__.__name__})"
            _log(error)
            continue
        if match:
            _log(f"{match.get('source', 'AFAD')} eşleşmesi ({delay} s): M{match['magnitude']:.1f} {match['place']} ({match['distance_km']:.0f} km)")
            return match, None
        _log(f"AFAD/EMSC ({delay} s): evde hissedilebilecek kayıt yok")
    return None, error


def analyze(event, afad_match):
    """LLM answer if it passes validation (one correction allowed), otherwise the template.
    Returns (analysis, source, problems)."""
    answer, attempts, problems = llm.analyze_checked(event, afad_match)
    if answer is None:
        _log(f"LLM yanıtı kullanılamadı ({attempts}. deneme): " + "; ".join(problems) + " -> şablon")
        return rules.template_analysis(event, afad_match), "template", problems
    if attempts > 1:
        _log(f"LLM yanıtı {attempts}. denemede düzeldi")
    return answer, "llm", []


DEMO_MAIN = {"magnitude": 5.6, "type": "Mw", "depth_km": 11.0, "place": "Akhisar (Manisa)",
             "lat": 38.92, "lon": 27.84, "source": "AFAD (DEMO)"}


def demo_match(event):
    """Classroom demo only. A strong shake = labelled fake M5.6 main shock. A light shake asks the
    real AFAD (normally "no record"), unless DEMO_AFTERSHOCKS makes it an aftershock.
    A knock (SAHTE) never gets a record."""
    if event["verdict"] == "SAHTE":
        return None
    import afad as _afad
    now = datetime.now(timezone.utc).astimezone(_afad.TR).strftime("%Y-%m-%dT%H:%M:%S")
    a = aftershock._active
    if config.DEMO_AFTERSHOCKS and a and a["main"].get("source") == "AFAD (DEMO)":
        mag = 4.2 if event["verdict"] == "HAFIF" else 4.6   # M4+ is felt at ~50 km (afad.felt_radius_km)
        from datetime import timedelta
        t = max(datetime.now(timezone.utc), _afad.event_time(a["main"]) + timedelta(seconds=10))
        now = t.astimezone(_afad.TR).strftime("%Y-%m-%dT%H:%M:%S")
        e = {**DEMO_MAIN, "id": f"DEMO-A{int(time.time())}", "time": now, "magnitude": mag,
             "lat": DEMO_MAIN["lat"] + 0.03, "lon": DEMO_MAIN["lon"] + 0.04}
    elif event["verdict"] == "GUCLU":
        e = {**DEMO_MAIN, "id": f"DEMO-M{int(time.time())}", "time": now}
    else:
        return None
    e["distance_km"] = round(_afad.distance_km(_afad.HOME_LAT, _afad.HOME_LON, e["lat"], e["lon"]), 1)
    return e


def process(device, raw_event, publish=None, delays=None, afad_override=None):
    """Handle one event end to end. `publish(subtopic, dict)` sends back over MQTT if given."""
    start = time.monotonic()
    event = normalize(raw_event)
    row = db.add_event(device, {k: v for k, v in event.items() if not k.startswith("_")})
    detected_at = (datetime.fromtimestamp(event["ts"], timezone.utc) if event.get("ts")
                   else datetime.now(timezone.utc))
    _log(f"{device} olay #{event.get('id')}: {event['verdict']} "
         f"(tepe {event.get('m1_peak')}/{event.get('m2_peak')} m/s², {event.get('dur_ms')} ms)")

    late_s = (datetime.now(timezone.utc) - detected_at).total_seconds()
    late = f"⏱ Bu olay {int(late_s // 60)} dk önce algılandı; cihazın bağlantısı yoktu.\n\n" if late_s > 120 else ""
    if late:
        _log(f"geç gelen olay: {late_s:.0f} s önce algılanmış")

    if event["verdict"] == "GUCLU":
        notify.send(f"🚨 SismoEv — {config.HOME_NAME}\n\n{late}Evde güçlü sarsıntı algılandı. "
                    "Seçili elektrik hattı kesildi" + ("" if late else ", siren çalıyor")
                    + ". AFAD kontrol ediliyor…", "acil")
        if not late:
            checkin.start(event.get("id"))

    demo = demo_match(event) if config.DEMO_SCENARIO else None
    if demo:
        afad_override = demo
        _log(f"DEMO: AFAD kontrol ediliyor ({config.DEMO_AFAD_DELAY_S} s)")
        time.sleep(config.DEMO_AFAD_DELAY_S)
        _log(f"DEMO senaryosu: M{demo['magnitude']:.1f} {demo['place']}")
    if afad_override is not None:          # tests, simulator, demo: skip the real AFAD call
        afad_match, afad_error = afad_override or None, None
    else:
        delays = config.AFAD_CHECK_DELAYS if delays is None else delays
        if event["verdict"] == "SAHTE":
            delays = delays[:1]            # a knock: one check is enough
        afad_match, afad_error = find_afad(detected_at, delays, start)

    ctx = aftershock.context_for(afad_match, event) if afad_match else None
    if ctx:
        event["_artci"] = ctx
        _log(f"artçı: M{ctx['ana_deprem']['buyukluk']} {ctx['ana_deprem']['yer']} depreminin artçısı")
    analysis, source, problems = analyze(event, afad_match)
    analysis = {**analysis, "event_id": event.get("id"), "source": source,
                "afad": afad_match, "afad_error": afad_error}

    notify.send(late + notify.format_message(analysis, source), analysis["urgency"])
    if publish:
        publish(f"{device}/analysis", analysis)
    db.finish_event(row, afad_match, analysis, source)
    if afad_match and not ctx and (afad_override is None or demo):   # new confirmed quake: watch aftershocks
        aftershock.start(afad_match, event)
    _log(f"bitti: {analysis['event_class']} / {analysis['urgency']} ({source})")
    return analysis, problems
