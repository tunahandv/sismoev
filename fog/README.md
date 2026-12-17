# Fog service (Python)

Runs on a home PC. Listens to the ESP32 over MQTT, checks AFAD, asks Gemini for the family
message, validates it and sends it to Telegram. Works without the ESP32 using `simulate.py`.

| File | Does |
|---|---|
| `fog.py` | main program: MQTT client, one thread per event |
| `pipeline.py` | steps for one event: log → quick alert → AFAD → LLM → validate → Telegram/MQTT |
| `afad.py` | AFAD `apiv2/event/filter` query and "felt at home" match |
| `emsc.py` | EMSC as second quake source (used while AFAD has not published) |
| `latency.py` | measures how fast AFAD and EMSC publish quakes → `tests/latency.csv` |
| `rules.py` | rule-based event class, allowed urgency, template messages |
| `llm.py` | Gemini call with a JSON schema |
| `validate.py` | rejects LLM answers that break the rules |
| `bot.py` | Telegram bot: questions and remote siren mute (LLM intent → rules → confirm button) |
| `checkin.py` | family check-in after an alarm: İyiyim / Yardım lazım / Evde değilim + LLM summary |
| `aftershock.py` | aftershock summaries (code computes numbers, LLM writes, validator checks every number) |
| `power.py` | power line after an alarm: 'power restored' message, reminders while cut, ask people at home to press B1 |
| `state.py` | latest device state from MQTT |
| `notify.py` | Telegram with an offline outbox |
| `db.py` | SQLite event log and outbox |
| `simulate.py` | sends sample events instead of the ESP32 |
| `llm_tests.py` | the 5 LLM test cases + validator tests → `tests/llm_results.md` |

## Setup (Windows)

```
cd fog
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy ..\.env.example ..\.env      (then fill in ..\.env)
```

## Try it

```
python simulate.py demo --offline         no broker needed
python notify.py                          Telegram test message
python llm.py --models                    models your Gemini key can use
python llm_tests.py                       5 LLM cases
python afad.py 72                         AFAD events near home in the last 72 h
python emsc.py 24                         EMSC events near home
python latency.py                         publish-delay measurement (leave running)
python aftershock.py --demo               aftershock summary with today's real data
python fog.py                             real service (window 1)
python simulate.py demo                   fake ESP32 over MQTT (window 2)
python simulate.py cihaz                  fake ESP32 in ALARM, obeys the mute command
```
