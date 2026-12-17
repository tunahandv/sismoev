"""Rule-based decisions. These never depend on the LLM.

The ESP32 has already done the safety part on its own (relay, siren, lights).
Here the fog service decides, from the device verdict and the AFAD result:
  * which event class is correct,
  * which urgency levels are allowed,
and provides template messages used when the LLM fails or its answer is rejected.
"""

EVENT_CLASSES = ("gercek_deprem", "yerel_titresim", "belirsiz")
URGENCIES = ("bilgi", "uyari", "acil")
VERDICTS = ("GUCLU", "HAFIF", "SAHTE")

VERDICT_TR = {"GUCLU": "güçlü sarsıntı", "HAFIF": "hafif sarsıntı", "SAHTE": "sahte (darbe/vurma)"}


# Same thresholds as the ESP32 detector (firmware/tests/alarm_demo).
MIN_QUAKE_S = 1.0
MIN_HZ, MAX_HZ = 0.8, 12.0
AGREE_RATIO = 3.0
STRONG_PEAK = 3.5


def _fmt(x):
    return f"{x:.1f}".replace(".", ",")


def sensor_reasons(event):
    """Why the device decided as it did, from its own measurements (computed by code).

    The LLM turns these into plain language; it may not add any other number.
    """
    dur = (event.get("dur_ms") or 0) / 1000
    hz = event.get("hz")
    p1, p2 = event.get("m1_peak") or 0, event.get("m2_peak") or 0
    reasons = []
    if dur:
        reasons.append(f"sarsıntı {_fmt(dur)} sn sürdü: " + (
            "deprem için yeterince uzun (en az 1 sn)" if dur >= MIN_QUAKE_S else "çok kısa, tek bir darbe gibi"))
    if hz:
        reasons.append(f"saniyede yaklaşık {_fmt(hz)} kez salındı ({_fmt(hz)} Hz): " + (
            "deprem dalgalarına benzer yavaş salınım" if MIN_HZ <= hz <= MAX_HZ else "deprem için fazla hızlı titreşim"))
    if p1 and p2:
        ratio = max(p1, p2) / min(p1, p2)
        reasons.append("iki ivmeölçer benzer şiddet ölçtü (bütün zemin sallandı)" if ratio < AGREE_RATIO else
                       "ivmeölçerlerden biri diğerinden çok daha güçlü ölçtü (yerel darbe belirtisi)")
        top = max(p1, p2)
        reasons.append(f"en yüksek ivme {_fmt(top)} m/s²: " + (
            "güçlü sarsıntı sınırının üstünde" if top >= STRONG_PEAK else "hafif sarsıntı düzeyinde"))
    return reasons


def afad_consistency(event, afad):
    """Does the AFAD record explain what the home sensors measured? (computed by code)"""
    import afad as _afad
    felt_km = _afad.felt_radius_km(afad["magnitude"])
    top = max(event.get("m1_peak") or 0, event.get("m2_peak") or 0)
    if afad["distance_km"] > felt_km:
        return "AFAD kaydı evde hissedilemeyecek kadar uzak; ev ölçümü başka bir sebepten olabilir"
    if afad["magnitude"] >= 5 and top >= STRONG_PEAK:
        return "bu büyüklük ve mesafedeki bir deprem evde güçlü hissedilir; evdeki güçlü ölçümle uyumlu"
    if afad["magnitude"] < 5 and top < STRONG_PEAK:
        return "bu büyüklük ve mesafedeki bir deprem evde hafif hissedilir; evdeki hafif ölçümle uyumlu"
    return "deprem evde hissedilebilecek mesafede; evdeki ölçüm de sarsıntıyı doğruluyor"


def natural_reason(event, cls):
    """One plain sentence explaining the device decision (used by the template messages)."""
    dur = (event.get("dur_ms") or 0) / 1000
    hz = event.get("hz")
    p1, p2 = event.get("m1_peak") or 0, event.get("m2_peak") or 0
    agree = p1 and p2 and max(p1, p2) / min(p1, p2) < AGREE_RATIO
    if cls == "yerel_titresim":
        why = "sensörlerden biri diğerinden çok daha güçlü ölçtü" if p1 and p2 and not agree else "çok hızlı titreşti"
        return f" Hareket yalnızca {_fmt(dur)} saniye sürdü ve {why}; bu, tek bir darbenin belirtisi."
    if cls == "belirsiz" and dur and hz:
        both = " ve iki sensör de benzer şiddet ölçtü" if agree else ""
        return (f" Sarsıntı {_fmt(dur)} saniye sürdü, saniyede yaklaşık {_fmt(hz)} kez ileri geri salındı{both};"
                " bu, deprem dalgasına benzer bir hareket.")
    return ""


def allowed_numbers(event, afad):
    """Every number that may appear in a message about this event."""
    vals = set()
    def add(x):
        if x is None:
            return
        vals.update({f"{x:.1f}", str(int(round(x)))})
    add((event.get("dur_ms") or 0) / 1000)
    for k in ("hz", "m1_peak", "m2_peak"):
        add(event.get(k))
    add(STRONG_PEAK); add(MIN_QUAKE_S)
    if afad:
        for k in ("magnitude", "distance_km", "depth_km"):
            add(afad.get(k))
    a = event.get("_artci")
    if a:
        add(a["ana_deprem"]["buyukluk"])
        add(a.get("ana_depremden_kac_dk_sonra"))
        for v in (a.get("evde_olculen_tepe_ivme_m_s2") or {}).values():
            add(v)
    vals.add("112")
    return vals


def expected_class(event, afad):
    """The only correct event class for this event."""
    if afad:
        return "gercek_deprem"          # AFAD has a quake that can be felt at home
    if event["verdict"] == "SAHTE":
        return "yerel_titresim"         # knock, door slam, etc.
    return "belirsiz"                   # felt locally, but AFAD has no record (yet)


def allowed_urgency(event, afad):
    """Urgency levels the LLM may choose from."""
    verdict = event["verdict"]
    if verdict == "SAHTE" and not afad:
        return {"bilgi"}
    if afad and afad["magnitude"] >= 5.0:
        return {"acil"}
    if verdict == "GUCLU":
        return {"uyari", "acil"}
    return {"bilgi", "uyari"}


def template_analysis(event, afad):
    """Safe fallback answer with the same shape as the LLM output."""
    cls = expected_class(event, afad)
    urg = max(allowed_urgency(event, afad), key=URGENCIES.index)
    power_cut = event.get("relay") == "KESIK"
    if cls == "gercek_deprem":
        msg = (f"{afad.get('source', 'AFAD')} {afad['place']} merkezli M{afad['magnitude']:.1f} büyüklüğünde bir deprem kaydetti "
               f"(evimize yaklaşık {afad['distance_km']:.0f} km). Evdeki sensörler de sarsıntıyı algıladı; "
               f"{afad_consistency(event, afad)}.")
        if event.get("_artci"):
            a = event["_artci"]
            msg += (f" Bu, {a['ana_deprem']['yer']} merkezli M{a['ana_deprem']['buyukluk']:.1f} depremin artçısı"
                    + (f"; evde hissedilen sarsıntı {a['karsilastirma']}." if a.get("karsilastirma") else "."))
    elif cls == "yerel_titresim":
        msg = "Evdeki sensörler kısa bir darbe algıladı (vurma veya kapı çarpması gibi). Deprem değil, alarm verilmedi."
    else:
        msg = (f"Evdeki sensörler {VERDICT_TR[event['verdict']]} algıladı. "
               "AFAD'da şu an bu sarsıntıya ait bir kayıt yok; durum takip ediliyor.")
    msg += natural_reason(event, cls)
    if power_cut:
        msg += " Seçili elektrik hattı güvenlik için kesildi; yalnızca evdeki butonla geri açılabilir."
    advice = {
        "gercek_deprem": ["Sakin olun, sarsıntı sürüyorsa çök-kapan-tutun.",
                          "Gaz kokusu varsa ateş yakmayın, pencereleri açın.",
                          "Resmi bilgileri AFAD'dan takip edin."],
        "yerel_titresim": ["Herhangi bir işlem gerekmiyor."],
        "belirsiz": ["Evdekilerle iletişime geçip durumlarını sorun.",
                     "Resmi bilgileri AFAD'dan takip edin."],
    }[cls]
    return {"event_class": cls, "urgency": urg, "family_message": msg, "advice": advice}
