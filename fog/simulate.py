"""Pretend to be the ESP32: send sample events so the fog service can be tested without hardware.

Over MQTT (fog.py must be running in another window):
    python simulate.py sahte
    python simulate.py hafif
    python simulate.py guclu
    python simulate.py demo            # sahte, hafif, guclu one after another (the 3-trial demo)
    python simulate.py senaryo         # guclu, hafif, sahte (order of the classroom demo; use DEMO_SCENARIO=1)
    python simulate.py cihaz           # fake ESP32 that stays in ALARM and obeys the mute command

Without MQTT (runs the whole pipeline right here, no broker needed):
    python simulate.py guclu --offline
    python simulate.py hafif --offline --afad "4.1,Turgutlu (Manisa),12"   # pretend AFAD found a quake

Sample values come from the real labelled tests on the board.
"""
import argparse
import json
import time

import config

SAMPLES = {
    "sahte": {"verdict": "SAHTE", "reason": "kisa darbe", "m1_peak": 7.8, "m2_peak": 2.1,
              "dur_ms": 180, "hz": 15.0, "piezo": 1450, "spring": True, "relay": "ACIK"},
    "hafif": {"verdict": "HAFIF", "reason": "deprem benzeri", "m1_peak": 1.7, "m2_peak": 1.5,
              "dur_ms": 2100, "hz": 2.6, "piezo": 310, "spring": False, "relay": "ACIK"},
    "guclu": {"verdict": "GUCLU", "reason": "deprem benzeri", "m1_peak": 5.4, "m2_peak": 4.7,
              "dur_ms": 3400, "hz": 3.1, "piezo": 960, "spring": True, "relay": "KESIK"},
}


def parse_afad(text):
    mag, place, dist = [x.strip() for x in text.split(",")]
    return {"id": "SIM", "time": time.strftime("%Y-%m-%dT%H:%M:%S"), "magnitude": float(mag),
            "type": "ML", "depth_km": 7.0, "place": place, "lat": 0, "lon": 0,
            "distance_km": float(dist)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("kind", choices=[*SAMPLES, "demo", "senaryo", "cihaz"])
    ap.add_argument("--offline", action="store_true", help="run the pipeline here, no MQTT")
    ap.add_argument("--afad", help='offline only: fake AFAD match "büyüklük,yer,uzaklık_km"')
    ap.add_argument("--device", default="sim01")
    args = ap.parse_args()

    if args.kind == "cihaz":
        return fake_device(args.device)
    kinds = {"demo": ["sahte", "hafif", "guclu"], "senaryo": ["guclu", "hafif", "sahte"]}.get(args.kind, [args.kind])
    events = [{**SAMPLES[k], "id": i + 1} for i, k in enumerate(kinds)]

    if args.offline:
        import pipeline
        override = parse_afad(args.afad) if args.afad else False
        for e in events:
            analysis, problems = pipeline.process(args.device, e, afad_override=override)
            print(json.dumps(analysis, ensure_ascii=False, indent=2))
        return

    from fog import make_client
    client = make_client(f"sismoev-sim-{int(time.time())}")
    client.connect(config.MQTT_HOST, config.MQTT_PORT, keepalive=30)
    client.loop_start()
    root = f"{config.TOPIC_ROOT}/{args.device}"
    client.publish(f"{root}/online", "1", qos=1, retain=True)
    for e in events:
        state = {"GUCLU": "ALARM", "HAFIF": "UYARI", "SAHTE": "NORMAL"}[e["verdict"]]
        client.publish(f"{root}/status", json.dumps({"state": state, "relay": e["relay"]}), qos=1, retain=True)
        info = client.publish(f"{root}/event", json.dumps(e), qos=1)
        info.wait_for_publish(5)
        print(f"gönderildi: {root}/event  {e['verdict']}")
        time.sleep(3)
    client.loop_stop()
    client.disconnect()


def fake_device(device):
    """Behaves like the ESP32 during an alarm: siren on, power cut, waits for commands."""
    from fog import make_client
    root = f"{config.TOPIC_ROOT}/{device}"
    st = {"state": "ALARM", "relay": "KESIK", "muted": False}
    client = make_client(f"sismoev-simdev-{int(time.time())}")
    client.will_set(f"{root}/online", "0", qos=1, retain=True)

    def pub_status():
        client.publish(f"{root}/status", json.dumps(st), qos=1, retain=True)

    def on_message(c, u, msg):
        try:
            cmd = json.loads(msg.payload)
        except ValueError:
            return
        if cmd.get("cmd") == "mute" and st["state"] == "ALARM":
            st["muted"] = True
            pub_status()
            print(f"🔕 SİREN SUSTU (komut: {cmd.get('by')}). Elektrik hâlâ KESİK.")
        else:
            print(f"komut reddedildi: {cmd}")   # the real ESP32 ignores everything except mute

    client.on_message = on_message
    client.connect(config.MQTT_HOST, config.MQTT_PORT, keepalive=30)
    client.subscribe(f"{root}/cmd", qos=1)
    client.loop_start()
    client.publish(f"{root}/online", "1", qos=1, retain=True)
    pub_status()
    client.publish(f"{root}/event", json.dumps({**SAMPLES["guclu"], "id": 1}), qos=1)
    print("Sahte ESP32: ALARM, siren çalıyor, elektrik kesik.")
    print("Telegram'dan 'sireni sustur' yaz. B1 (elektriği geri aç) için Enter, çıkmak için q + Enter.")
    try:
        while True:
            if input().strip().lower() == "q":
                break
            st.update(state="NORMAL", relay="ACIK", muted=False)
            pub_status()
            print("B1 basıldı: durum NORMAL, elektrik açık.")
    except (KeyboardInterrupt, EOFError):
        pass
    client.publish(f"{root}/online", "0", qos=1, retain=True).wait_for_publish(5)
    client.loop_stop()
    client.disconnect()


if __name__ == "__main__":
    main()
