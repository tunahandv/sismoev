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
               f"(evimize yaklaşık {afad['distance_km']:.0f} km). Evdeki sensörler de sarsıntıyı algıladı.")
        if event.get("_artci"):
            a = event["_artci"]
            msg += (f" Bu, {a['ana_deprem']['yer']} merkezli M{a['ana_deprem']['buyukluk']:.1f} depremin artçısı"
                    + (f"; evde hissedilen sarsıntı {a['karsilastirma']}." if a.get("karsilastirma") else "."))
    elif cls == "yerel_titresim":
        msg = "Evdeki sensörler kısa bir darbe algıladı (vurma veya kapı çarpması gibi). Deprem değil, alarm verilmedi."
    else:
        msg = (f"Evdeki sensörler {VERDICT_TR[event['verdict']]} algıladı. "
               "AFAD'da şu an bu sarsıntıya ait bir kayıt yok; durum takip ediliyor.")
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
