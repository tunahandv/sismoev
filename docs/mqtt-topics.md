# MQTT topics and payloads

Broker: EMQX Cloud Serverless, TLS on port 8883. Root topic `sismoev`, device id e.g. `ev01`.

| Topic | Direction | QoS / retain | Payload |
|---|---|---|---|
| `sismoev/<dev>/event` | ESP32 → fog | 1 | one detected event (below) |
| `sismoev/<dev>/status` | ESP32 → fog, app | 1, retained | `{"state":"NORMAL\|UYARI\|ALARM","relay":"ACIK\|KESIK","rssi":-61}` |
| `sismoev/<dev>/online` | ESP32 (last will) | 1, retained | `"1"` online, `"0"` connection lost |
| `sismoev/<dev>/analysis` | fog → ESP32, app | 1 | validated LLM or template result (below) |
| `sismoev/<dev>/cmd` | fog → ESP32 | 1 | only `{"cmd":"mute","id":"…","by":"Tunahan"}` |

The only command is **mute the siren**. It is sent only after: the LLM recognised the intent in a
Telegram message, the sender is a known family member, the device is online and in ALARM, the siren
has sounded at least `MUTE_MIN_ALARM_S` seconds, and the user pressed the confirmation button.
The ESP32 ignores every other command. Muting keeps the power cut and the red LED blinking; a new
strong shake sounds the siren again. **No remote command can restore power** — only the B1 button.

Status also carries `"muted": true|false` while in ALARM.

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
