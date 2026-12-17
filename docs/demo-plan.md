# Demo plan — three shaking trials

Instructor's requirement: three separate trials. The system must detect the earthquake-like ones
and recognise one of them as fake.

| Trial | How | Expected result |
|---|---|---|
| 1. Strong earthquake | Board on a tray; move the tray back and forth 2–3 times per second for 5–8 s | EARTHQUAKE: relay cuts, light on, siren |
| 2. Light earthquake | Slower, gentler back-and-forth motion for 5–8 s | EARTHQUAKE (light) |
| 3. Fake | One hard knock on the table, or a slammed door | FAKE: impulse / local vibration; no protection |

## How the system tells them apart

| Feature | Earthquake | Knock / door |
|---|---|---|
| Duration | seconds | a fraction of a second |
| Frequency | low, about 1–10 Hz | high, sharp spike |
| Sensor agreement | 2 or 3 of 3 sensors see sustained shaking | usually one sharp spike, no sustained motion |

Detection steps on the ESP32: band-pass filter (1–10 Hz) → STA/LTA trigger → minimum duration →
2-of-3 sensor vote. AFAD verification is an extra layer on top.

Each trial is logged (time, peak g per sensor, duration, dominant frequency, decision) so the
results can go straight into the final report's test table.

## AFAD during the demo (no waiting)

Real use: protection is instant; notification comes in two steps.
1. Right away: "shaking detected, power cut, AFAD check pending" (template message, no LLM wait).
2. When AFAD publishes (usually a few minutes later, checked at +2, +5, +10 min): update with the
   verified quake, written by the LLM. After +10 min with no match: "local vibration, no AFAD record".

Demo mode (`DEMO_MODE=1` in `.env`), so nobody waits:
- AFAD is queried once, immediately. For the 3 live shaking trials the result is
  "local detection, no AFAD record" within seconds.
- Replay: one extra trial re-uses a real past quake near home (picked from AFAD history). The fog
  service treats the detection as if it happened at that quake's time, AFAD returns the record
  instantly, and the LLM message reaches Telegram in about 5–10 s.


## Demo scenario mode (fog service, `DEMO_SCENARIO=1`)

No real earthquake happens during the presentation, so AFAD would always answer "no record".
With `DEMO_SCENARIO=1` in `.env` the fog service plays a clearly labelled scenario on top of the
three real shaking trials. **The device decisions (relay, siren, fake detection) are unchanged.**

| Trial | Device (sensors + rules) | Fog / LLM in demo mode |
|---|---|---|
| 1. Strong shake 3–4 s | GÜÇLÜ → relay cut, siren, red LED | "(DEMO) AFAD M5.6 Akhisar" match, family check-in, aftershock watch starts |
| 2. Gentle shake ≥ 2 s | HAFİF → yellow LED | "(DEMO) M3.9 — aftershock of the M5.6"; home shaking compared with the main shock |
| 3. Knock on the table | SAHTE → no alarm | "Not an earthquake": short impulse, high frequency, sensors disagree |

Every demo Telegram message starts with "🎓 DEMO SENARYOSU — AFAD kaydı canlandırmadır".
Rehearse without hardware: `DEMO_SCENARIO=1` then `python fog.py` + `python simulate.py senaryo`.
