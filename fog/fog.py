"""SismoEv fog service: listens to the ESP32 over MQTT and runs the pipeline for each event.

Start:
    python fog.py

Topics (see ../docs/mqtt-topics.md):
    sismoev/<device>/event     ESP32 -> fog   one detected event
    sismoev/<device>/status    ESP32 -> fog   current state (retained)
    sismoev/<device>/online    ESP32 -> fog   "1" / "0" (last will, retained)
    sismoev/<device>/analysis  fog -> ESP32/app   validated LLM or template result
    sismoev/<device>/cmd       fog -> ESP32   only {"cmd":"mute"}, after rule checks + user confirmation
Nothing sent over MQTT can switch the relay or restore power.
"""
import json
import ssl
import threading
import time

import certifi
import paho.mqtt.client as mqtt

import config
import bot
import notify
import pipeline
import power
import state


def make_client(client_id):
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id)
    if config.MQTT_USER:
        client.username_pw_set(config.MQTT_USER, config.MQTT_PASS)
    if config.MQTT_TLS:
        client.tls_set(ca_certs=certifi.where(), tls_version=ssl.PROTOCOL_TLS_CLIENT)
    return client


def main():
    if not config.MQTT_HOST:
        raise SystemExit("MQTT_HOST tanımlı değil: ../.env dosyasını doldur (bkz. ../.env.example)")
    client = make_client(f"sismoev-fog-{int(time.time())}")
    root = config.TOPIC_ROOT

    def publish(subtopic, payload):
        client.publish(f"{root}/{subtopic}", json.dumps(payload, ensure_ascii=False), qos=1)

    def on_connect(c, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            print(f"MQTT bağlantısı reddedildi: {reason_code}")
            return
        print(f"MQTT bağlandı: {config.MQTT_HOST}:{config.MQTT_PORT}")
        c.publish(f"{root}/fog/online", "1", qos=1, retain=True)
        c.subscribe([(f"{root}/+/event", 1), (f"{root}/+/status", 1), (f"{root}/+/online", 1)])
        notify.flush()  # internet is back: send anything left in the outbox

    def on_message(c, userdata, msg):
        parts = msg.topic.split("/")
        if len(parts) != 3 or parts[1] == "fog":
            return
        _, device, kind = parts
        text = msg.payload.decode("utf-8", "replace")
        if kind == "online":
            online = text == "1"
            print(f"[{device}] {'çevrim içi' if online else 'BAĞLANTI KOPTU'}")
            was = (state.get(device) or {}).get("online", True)
            state.update_online(device, online)
            if was and not online and not msg.retain:   # retained = old news from before we started
                notify.send(f"📵 SismoEv — {config.HOME_NAME}: cihazla bağlantı koptu. "
                            "Evdeki koruma (röle, siren) internetsiz de çalışmaya devam eder.", "uyari")
            return
        try:
            data = json.loads(text)
        except ValueError:
            print(f"[{device}] geçersiz JSON: {text[:100]}")
            return
        if kind == "status":
            print(f"[{device}] durum: {data}")
            before = state.update_status(device, data)
            power.on_status(device, before, data, msg.retain)
        elif kind == "event":
            # AFAD waits can take minutes, so each event runs in its own thread.
            threading.Thread(target=_safe_process, args=(device, data, publish), daemon=True).start()

    # The ESP32 watches this: if the fog service is offline it sends a template Telegram itself.
    client.will_set(f"{root}/fog/online", "0", qos=1, retain=True)
    client.on_connect = on_connect
    client.on_message = on_message
    client.reconnect_delay_set(min_delay=1, max_delay=30)
    client.connect(config.MQTT_HOST, config.MQTT_PORT, keepalive=30)
    client.loop_start()
    bot.start(publish)
    print("Fog servisi çalışıyor. Durdurmak için Ctrl+C.")
    try:
        while True:
            time.sleep(30)
            notify.flush()
            power.check_reminders()
    except KeyboardInterrupt:
        pass
    finally:
        client.publish(f"{root}/fog/online", "0", qos=1, retain=True).wait_for_publish(3)
        client.loop_stop()
        client.disconnect()


def _safe_process(device, data, publish):
    try:
        pipeline.process(device, data, publish)
    except Exception as e:
        print(f"[{device}] olay işlenemedi: {e!r}")


if __name__ == "__main__":
    main()
