"""Latest known state of each device, kept from the MQTT status / online topics."""
import threading
import time

_lock = threading.Lock()
_devices = {}   # device -> {"state", "relay", "muted", "online", "alarm_since", "updated"}


def update_status(device, status):
    with _lock:
        d = _devices.setdefault(device, {"online": True, "alarm_since": None})
        if status.get("state") == "ALARM" and d.get("state") != "ALARM":
            d["alarm_since"] = time.time()
        if status.get("state") != "ALARM":
            d["alarm_since"] = None
        d.update({"state": status.get("state"), "relay": status.get("relay"),
                  "muted": bool(status.get("muted")), "updated": time.time()})


def update_online(device, online):
    with _lock:
        _devices.setdefault(device, {"alarm_since": None})["online"] = online


def get(device):
    with _lock:
        return dict(_devices[device]) if device in _devices else None


def devices():
    with _lock:
        return list(_devices)
