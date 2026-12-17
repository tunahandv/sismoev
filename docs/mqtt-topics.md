# MQTT topics and payloads

Broker: EMQX Cloud Serverless, TLS on port 8883. Root topic `sismoev`, device id e.g. `ev01`.

| Topic | Direction | QoS / retain | Payload |
|---|---|---|---|
| `sismoev/<dev>/event` | ESP32 → fog | 1 | one detected event (below) |
| `sismoev/<dev>/status` | ESP32 → fog, app | 1, retained | `{"state":"NORMAL\|UYARI\|ALARM","relay":"ACIK\|KESIK","rssi":-61}` |
| `sismoev/<dev>/online` | ESP32 (last will) | 1, retained | `"1"` online, `"0"` connection lost |
| `sismoev/<dev>/analysis` | fog → ESP32, app | 1 | validated LLM or template result (below) |

There is **no command topic**. Nothing sent over MQTT can switch the relay, siren or lights;
the ESP32 decides those locally and power is restored only with the physical B1 button.

## Event (ESP32 → fog)

```json
{"id": 12, "verdict": "GUCLU", "reason": "deprem benzeri",
 "m1_peak": 5.4, "m2_peak": 4.7, "dur_ms": 3400, "hz": 3.1,
 "piezo": 960, "spring": true, "relay": "KESIK", "ts": 1766000000}
```

`verdict` is `GUCLU`, `HAFIF` or `SAHTE`. `ts` (Unix time from NTP) is optional; without it the fog
service uses the time the message arrived.

## Analysis (fog → ESP32 / app)

```json
{"event_id": 12, "event_class": "belirsiz", "urgency": "uyari",
 "family_message": "Evdeki sensörler güçlü sarsıntı algıladı. AFAD'da şu an kayıt yok; ...",
 "advice": ["Evdekilerle iletişime geçin."], "source": "llm", "afad": null, "afad_error": null}
```

| Field | Decided by | Values |
|---|---|---|
| `event_class` | rules (LLM must agree) | `gercek_deprem` (AFAD match), `yerel_titresim` (SAHTE), `belirsiz` (felt, no AFAD record) |
| `urgency` | LLM, within the levels rules allow | `bilgi` (silent Telegram), `uyari`, `acil` |
| `family_message`, `advice` | LLM, checked by `fog/validate.py` | Turkish text |
| `source` | fog | `llm` or `template` (fallback) |
