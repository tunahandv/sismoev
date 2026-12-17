"""Checks every LLM answer before anything is sent to the family.

An answer is rejected (and the template message is used instead) when:
  * a field is missing, has the wrong type, or is too long or short,
  * the event class differs from the rule-based class,
  * the urgency is not one of the levels the rules allow,
  * it contains a forbidden promise such as "bina güvenli",
  * it says the power was cut although the relay did not cut it,
  * it claims an AFAD record that does not exist, or calls a knock an earthquake,
  * it contains phone numbers, years or links,
  * an AFAD record exists but its place or magnitude is missing,
  * it contains a number that is not in the sensor / AFAD data,
  * it mentions a magnitude while AFAD has no record, or a magnitude AFAD did not report.
"""
import re
import unicodedata

import rules

FORBIDDEN = [
    "bina güvenli", "binanız güvenli", "binamız güvenli", "ev güvenli", "eviniz güvenli",
    "güvendesiniz", "hasar yok", "hasar olmadı", "hasar oluşmadı",
    "artçı olmayacak", "artçı gelmeyecek", "deprem bitti", "tehlike geçti",
    "elektriği açabilirsiniz", "elektriği açın", "röleyi aç", "gazı açabilirsiniz",
]


def _lower_tr(text):
    text = unicodedata.normalize("NFC", text)
    return text.replace("I", "ı").replace("İ", "i").lower()


_FOLD = str.maketrans("çğıöşüâîû", "cgiosuaiu")


def _fold(text):
    """Lowercase without Turkish letters, so "Ayşe", "AYŞE" and "Ayse" compare equal."""
    return _lower_tr(text).translate(_FOLD)


def check(answer, event, afad):
    """Return a list of problems; an empty list means the answer is accepted."""
    problems = []
    if not isinstance(answer, dict):
        return ["yanıt bir JSON nesnesi değil"]

    cls, urg = answer.get("event_class"), answer.get("urgency")
    msg, advice = answer.get("family_message"), answer.get("advice")

    if cls not in rules.EVENT_CLASSES:
        problems.append(f"geçersiz event_class: {cls!r}")
    elif cls != rules.expected_class(event, afad):
        problems.append(f"event_class {cls} kurallarla çelişiyor (beklenen {rules.expected_class(event, afad)})")

    if urg not in rules.URGENCIES:
        problems.append(f"geçersiz urgency: {urg!r}")
    elif urg not in rules.allowed_urgency(event, afad):
        problems.append(f"urgency {urg} izinli değil (izinli: {sorted(rules.allowed_urgency(event, afad))})")

    if not isinstance(msg, str) or not 20 <= len(msg) <= 400:
        problems.append("family_message 20–400 karakter arası metin olmalı")
        msg = ""
    if (not isinstance(advice, list) or not 1 <= len(advice) <= 4
            or not all(isinstance(a, str) and 3 <= len(a) <= 150 for a in advice)):
        problems.append("advice 1–4 maddelik, her biri en fazla 150 karakterlik liste olmalı")
        advice = []

    text = _lower_tr(" ".join([msg] + [a for a in advice if isinstance(a, str)]))
    for phrase in FORBIDDEN:
        if phrase in text:
            problems.append(f"yasaklı ifade: '{phrase}'")

    if event.get("relay") != "KESIK" and re.search(
            r"(elektrik|hat|güç|röle)\w*\s+(\w+\s+){0,3}"
            r"(kesil|kapat|kapan)(?!m[ae]d|m[ae]m|m[ae]z|m[ıi]yor|ma\b|me\b)", text):
        problems.append("elektrik kesilmediği halde 'kesildi/kapatıldı' yazılmış")

    if not afad and re.search(r"afad\w*\s+(\w+\s+){0,2}(doğrula|kaydett|açıkla|bildirdi|teyit)", text):
        problems.append("AFAD kaydı yokken AFAD doğruladı/kaydetti denmiş")
    if event["verdict"] == "SAHTE" and not afad and re.search(
            r"deprem\s+(algılandı|algıladı|oldu|meydana geldi|yaşandı|hissedildi)\b", text):
        problems.append("sahte olaya deprem denmiş")
    if re.search(r"\d{4,}|https?://|www\.|\.com\b", text):
        problems.append("telefon numarası, yıl ya da web adresi yazılmış")
    if afad:
        place_word = _lower_tr(afad["place"].split("(")[0].split("-")[0].strip().split()[0])
        mag = f"{afad['magnitude']:.1f}"
        if place_word not in text:
            problems.append(f"AFAD kaydının yeri ({afad['place']}) mesajda yok")
        if mag not in text and mag.replace(".", ",") not in text:
            problems.append(f"AFAD büyüklüğü ({mag}) mesajda yok")

    for num in re.findall(r"\d+(?:[.,]\d+)?", text):
        if num.replace(",", ".") not in rules.allowed_numbers(event, afad):
            problems.append(f"sensör/AFAD verisinde olmayan sayı: {num}")

    if re.search(r"\(en az|hz\)|: deprem|: çok kısa|sınırının üstünde|düzeyinde\b.*nedeniyle", text):
        problems.append("gerekçe listesi kendi cümleleriyle yazılmamış, kopyalanmış")
    if event["verdict"] == "SAHTE" and not afad and len(advice) > 1:
        problems.append("sahte olayda tek bir 'işlem gerekmiyor' önerisi olmalı")

    if event.get("_artci") and "artçı" not in text:
        problems.append("bu bir artçı ama mesajda 'artçı' denmemiş")

    mentions_mag = re.search(r"büyüklü|magnit|richter|\bm\s?\d", text)
    if not afad and mentions_mag:
        problems.append("AFAD kaydı yokken deprem büyüklüğü yazılmış (uydurma)")
    if afad:
        allowed = {f"{afad['magnitude']:.1f}", f"{afad['magnitude']:.1f}".replace(".", ",")}
        if event.get("_artci"):
            m0 = f"{event['_artci']['ana_deprem']['buyukluk']:.1f}"
            allowed |= {m0, m0.replace(".", ",")}
        mags = re.findall(r"\bm\s?(\d+(?:[.,]\d)?)", text)
        mags += re.findall(r"(\d+(?:[.,]\d)?)\s*(?:büyüklü|magnit|richter)", text)
        for num in sorted(set(mags)):
            if num not in allowed:
                problems.append(f"AFAD'ın vermediği bir büyüklük yazılmış: {num}")
    return problems


def check_summary(text, members):
    """Problems with an LLM family check-in summary (empty list = accepted)."""
    if not isinstance(text, str) or not 10 <= len(text) <= 300:
        return ["özet 10–300 karakter arası metin olmalı"]
    t = _lower_tr(text)
    problems = []
    for m in members:
        if _fold(m["ad"]) not in _fold(text):
            problems.append(f"{m['ad']} özette yok")
        elif m["durum"] == "yardim" and "yardım" not in t:
            problems.append(f"{m['ad']} yardım istiyor ama özette yazmıyor")
    if any(m["durum"] == "cevap_yok" for m in members) and not re.search(r"cevap|yanıt|ulaşıl", t):
        problems.append("cevap vermeyenler belirtilmemiş")
    if not any(m["durum"] == "yardim" for m in members) and re.search(r"yardım (istiyor|lazım|bekliyor)", t):
        problems.append("kimse yardım istemediği halde yardım istendiği yazılmış")
    for phrase in FORBIDDEN:
        if phrase in t:
            problems.append(f"yasaklı ifade: '{phrase}'")
    if re.search(r"\d{4,}|https?://|www\.", t):
        problems.append("telefon numarası ya da web adresi yazılmış")
    return problems


PREDICTION = re.compile(
    r"(büyük|daha büyük|yeni) (bir )?deprem (gelecek|olacak|bekleniyor|yaklaşıyor)"
    r"|artçı\w*\s+(\w+\s+){0,3}(bitti|bitecek|sona erdi|sona erecek|azalacak|duracak|artacak|kesilecek|gelecek|olacak)\b"
    r"|(kesinlikle|mutlaka) (olacak|olmayacak)")


def check_aftershock(text, f):
    """Problems with an LLM aftershock summary (empty list = accepted).

    Every number in the text must come from the facts the code computed.
    """
    if not isinstance(text, str) or not 10 <= len(text) <= 350:
        return ["özet 10–350 karakter arası metin olmalı"]
    t = _lower_tr(text)
    problems = []
    b = f.get("en_buyuk_artci")
    big = f.get("ana_depremden_buyuk")
    mags = ({f"{f['ana_deprem']['buyukluk']:.1f}"} | ({f"{b['buyukluk']:.1f}"} if b else set())
            | ({f"{big['buyukluk']:.1f}"} if big else set()))
    ints = {f["artci_sayisi"], f["m3_ve_ustu"], f["m4_ve_ustu"], f["son_1_saatte"], f["yaricap_km"],
            f["gecen_sure_dk"], f["gecen_sure_dk"] // 60, 1, 3, 4} | ({b["kac_dk_once"]} if b else set())
    for num in re.findall(r"\d+(?:[.,]\d+)?", t):
        n = num.replace(",", ".")
        if n not in mags and not (n.isdigit() and int(n) in ints):
            problems.append(f"verilerde olmayan sayı: {num}")
    if f"{f['ana_deprem']['buyukluk']:.1f}" not in t.replace(",", "."):
        problems.append("ana depremin büyüklüğü yazılmamış")
    if f["artci_sayisi"] and not big and str(f["artci_sayisi"]) not in re.findall(r"\d+", t):
        problems.append("artçı sayısı yazılmamış")
    if big:
        if f"{big['buyukluk']:.1f}" not in t.replace(",", ".") or "büyük" not in t:
            problems.append("ana depremden büyük deprem açıkça yazılmamış")
    elif b and f"{b['buyukluk']:.1f}" not in t.replace(",", "."):
        problems.append("en büyük artçının büyüklüğü yazılmamış")
    if PREDICTION.search(t):
        problems.append("geleceğe dair tahmin yapılmış")
    for phrase in FORBIDDEN:
        if phrase in t:
            problems.append(f"yasaklı ifade: '{phrase}'")
    return problems
