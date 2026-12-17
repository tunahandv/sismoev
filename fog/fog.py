"""SismoEv fog service: listens to the ESP32 over MQTT and runs the pipeline for each event.

Start:
    python fog.py

Topics (see ../docs/mqtt-topics.md):
    sismoev/<device>/event     ESP32 -> fog   one detected event
    sismoev/<device>/status    ESP32 -> fog   current state (retained)
    sismoev/<device>/online    ESP32 -> fog   "1" / "0" (last will, retained)
    sismoev/<device>/analysis  fog -> ESP32/app   validated LLM or template result
The fog service never publishes anything that switches the relay, siren or lights.
"""
import json
import ssl
import threading
import time

import certifi
import paho.mqtt.client as mqtt

import config
import notify
import pipeline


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
        c.subscribe([(f"{root}/+/event", 1), (f"{root}/+/status", 1), (f"{root}/+/online", 1)])
        notify.flush()  # internet is back: send anything left in the outbox

    def on_message(c, userdata, msg):
        parts = msg.topic.split("/")
        if len(parts) != 3:
            return
        _, device, kind = parts
        text = msg.payload.decode("utf-8", "replace")
        if kind == "online":
            print(f"[{device}] {'çevrim içi' if text == '1' else 'BAĞLANTI KOPTU'}")
            return
        try:
            data = json.loads(text)
        except ValueError:
            print(f"[{device}] geçersiz JSON: {text[:100]}")
            return
        if kind == "status":
            print(f"[{device}] durum: {data}")
        elif kind == "event":
            # AFAD waits can take minutes, so each event runs in its own thread.
            threading.Thread(target=_safe_process, args=(device, data, publish), daemon=True).start()

    client.on_connect = on_connect
    client.on_message = on_message
    client.reconnect_delay_set(min_delay=1, max_delay=30)
    client.connect(config.MQTT_HOST, config.MQTT_PORT, keepalive=30)
    client.loop_start()
    print("Fog servisi çalışıyor. Durdurmak için Ctrl+C.")
    try:
        while True:
            time.sleep(30)
            notify.flush()
    except KeyboardInterrupt:
        pass
    finally:
        client.loop_stop()
        client.disconnect()


def _safe_process(device, data, publish):
    try:
        pipeline.process(device, data, publish)
    except Exception as e:
        print(f"[{device}] olay işlenemedi: {e!r}")


if __name__ == "__main__":
    main()
