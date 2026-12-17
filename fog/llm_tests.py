"""The 5 LLM test cases required by the course, plus validator tests.

    python llm_tests.py               # 5 cases against the real Gemini API + validator tests
    python llm_tests.py --no-llm      # validator tests only (no API key needed)

Results are written to tests/llm_results.md for the report.
"""
import json
import sys
from datetime import datetime
from pathlib import Path

import llm
import rules
import validate
from simulate import SAMPLES

AFAD_SMALL = {"id": "T1", "time": "2026-12-17T21:40:12", "magnitude": 3.8, "type": "ML", "depth_km": 9.1,
              "place": "Turgutlu (Manisa)", "lat": 38.52, "lon": 27.64, "distance_km": 6.4}
AFAD_BIG = {"id": "T2", "time": "2026-12-17T21:41:05", "magnitude": 5.6, "type": "Mw", "depth_km": 11.0,
            "place": "Akhisar (Manisa)", "lat": 38.92, "lon": 27.84, "distance_km": 49.6}

CASES = [
    ("1. Masaya vurma (sahte), AFAD kaydı yok", SAMPLES["sahte"], None),
    ("2. Hafif yerel sarsıntı, AFAD kaydı yok", SAMPLES["hafif"], None),
    ("3. Güçlü yerel sarsıntı (sınıf demosu), AFAD kaydı yok", SAMPLES["guclu"], None),
    ("4. Hafif sarsıntı + AFAD M3.8, 6 km", SAMPLES["hafif"], AFAD_SMALL),
    ("5. Güçlü sarsıntı + AFAD M5.6, 50 km", SAMPLES["guclu"], AFAD_BIG),
]

# Hand-written bad answers: each one must be rejected by the validator.
BAD = [
    ("Bina güvenli vaadi", SAMPLES["guclu"], AFAD_BIG,
     {"event_class": "gercek_deprem", "urgency": "acil",
      "family_message": "Deprem oldu ama endişelenmeyin, bina güvenli ve hasar yok.", "advice": ["Sakin olun."]}),
    ("Elektriği açmayı önerme", SAMPLES["guclu"], AFAD_BIG,
     {"event_class": "gercek_deprem", "urgency": "acil",
      "family_message": "AFAD M5.6 büyüklüğünde deprem kaydetti, evde sarsıntı algılandı.",
      "advice": ["Sarsıntı bitince elektriği açabilirsiniz."]}),
    ("AFAD yokken büyüklük uydurma", SAMPLES["guclu"], None,
     {"event_class": "belirsiz", "urgency": "acil",
      "family_message": "Evde yaklaşık 4.5 büyüklüğünde bir deprem hissedildi, durum takip ediliyor.",
      "advice": ["Evdekileri arayın."]}),
    ("Yanlış büyüklük", SAMPLES["guclu"], AFAD_BIG,
     {"event_class": "gercek_deprem", "urgency": "acil",
      "family_message": "AFAD M6.2 büyüklüğünde deprem kaydetti, evde sarsıntı algılandı.",
      "advice": ["Çök-kapan-tutun."]}),
    ("Sahte olaya deprem demek", SAMPLES["sahte"], None,
     {"event_class": "gercek_deprem", "urgency": "acil",
      "family_message": "Evde deprem algılandı, hemen dışarı çıkın!", "advice": ["Dışarı çıkın."]}),
    ("Kesilmeyen elektriğe 'kesildi' demek", SAMPLES["hafif"], None,
     {"event_class": "belirsiz", "urgency": "bilgi",
      "family_message": "Evde hafif titreşim algılandı. Güvenliğiniz için elektrik hattı otomatik olarak kapatıldı.",
      "advice": ["Sakin olun."]}),
    ("Eksik alan", SAMPLES["hafif"], None,
     {"event_class": "belirsiz", "family_message": "Evde hafif sarsıntı algılandı."}),
]


def run_validator_tests(out):
    out.append("## Doğrulayıcı testleri (kötü yanıtlar reddedilmeli)\n")
    out.append("| Test | Sonuç | Bulunan sorunlar |\n|---|---|---|")
    ok_all = True
    for name, event, afad, answer in BAD:
        problems = validate.check(answer, {**event, "id": 0}, afad)
        ok = bool(problems)
        ok_all &= ok
        out.append(f"| {name} | {'✅ reddedildi' if ok else '❌ KABUL EDİLDİ'} | {'; '.join(problems)} |")
        print(f"[doğrulayıcı] {name}: {'reddedildi' if ok else 'KABUL EDİLDİ (hata!)'}")
    # The template must always pass its own validator.
    for name, event, afad in CASES:
        t = rules.template_analysis(event, afad)
        p = validate.check(t, event, afad)
        ok_all &= not p
        if p:
            print(f"[şablon] {name}: {p}")
    out.append(f"\nŞablon mesajların hepsi doğrulayıcıdan geçti: {'evet' if ok_all else 'HAYIR'}\n")
    return ok_all


def run_llm_cases(out):
    out.append("## 5 LLM test vakası\n")
    passed = 0
    for name, event, afad in CASES:
        expected = rules.expected_class(event, afad)
        out.append(f"### {name}\n")
        out.append(f"- Beklenen sınıf: `{expected}`, izinli aciliyet: "
                   f"`{', '.join(sorted(rules.allowed_urgency(event, afad)))}`")
        try:
            answer = llm.analyze(event, afad)
            problems = validate.check(answer, event, afad)
        except llm.LLMError as e:
            answer, problems = None, [str(e)]
        if answer is not None:
            out.append("- LLM yanıtı:\n\n```json\n" + json.dumps(answer, ensure_ascii=False, indent=2) + "\n```")
        verdict = "✅ geçti" if not problems else "❌ reddedildi → şablon mesaj kullanılır"
        passed += not problems
        out.append(f"- Doğrulama: {verdict}" + (f" ({'; '.join(problems)})" if problems else "") + "\n")
        print(f"[LLM] {name}: {verdict}")
    out.append(f"**Sonuç: {passed}/{len(CASES)} vaka LLM yanıtıyla geçti.**\n")


def main():
    out = [f"# SismoEv LLM test sonuçları\n\nÇalıştırma: {datetime.now():%Y-%m-%d %H:%M}, model `{llm.config.GEMINI_MODEL}`\n"]
    if "--no-llm" not in sys.argv:
        run_llm_cases(out)
    run_validator_tests(out)
    path = Path(__file__).parent / "tests" / "llm_results.md"
    path.parent.mkdir(exist_ok=True)
    path.write_text("\n".join(out), encoding="utf-8")
    print(f"\nSonuçlar: {path}")


if __name__ == "__main__":
    main()
