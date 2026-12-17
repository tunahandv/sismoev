"""AFAD verification for SismoEv.

When the ESP32 reports a local earthquake, the fog service calls `verify()`:
it asks AFAD for events within AFAD_RADIUS_KM of home in a time window around
the local detection and returns the best match (or None = "local vibration").

Run directly to see recent events near home:
    python afad.py            # last 24 hours
    python afad.py 72         # last 72 hours
"""
import math
import os
import sys
from datetime import datetime, timedelta, timezone

import requests

import config  # noqa: F401  (loads ../.env before the settings below are read)

API = "https://servisnet.afad.gov.tr/apigateway/deprem/apiv2/event/filter"
HOME_LAT = float(os.getenv("HOME_LAT", "38.49"))
HOME_LON = float(os.getenv("HOME_LON", "27.70"))
RADIUS_KM = float(os.getenv("AFAD_RADIUS_KM", "600"))  # search radius; felt_radius_km() filters
TR = timezone(timedelta(hours=3))  # Turkey local time, used only for display
# AFAD apiv2 works in UTC: query parameters and the "date" field are UTC
# (checked 2026-12-17: the same quakes appear in EMSC exactly 3 h "later" when read as TR time).


def _utc_to_tr(text):
    """AFAD 'date' (UTC, e.g. 2026-12-17T18:08:34) -> Turkey local time string."""
    t = datetime.strptime(text[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    return t.astimezone(TR).strftime("%Y-%m-%dT%H:%M:%S")


def event_time(e):
    """Aware datetime of an event dict (its "time" is Turkey local time)."""
    return datetime.strptime(e["time"][:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=TR)


def distance_km(lat1, lon1, lat2, lon2):
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def felt_radius_km(mag):
    """Rough distance up to which a quake of this magnitude is felt indoors.

    Small quakes are felt only nearby, big ones hundreds of km away. A quake
    outside this radius cannot explain the shaking measured at home.
    """
    if mag < 2.5:
        return 0      # practically never felt
    if mag < 3:
        return 10
    if mag < 4:
        return 40
    if mag < 5:
        return 120
    if mag < 6:
        return 300
    return 600


def fetch_events(start, end, radius_km=RADIUS_KM, min_mag=None, center=None):
    """Events between start and end (aware datetimes) within radius_km of home
    (or of center=(lat, lon), e.g. an epicentre for aftershocks)."""
    lat0, lon0 = center or (HOME_LAT, HOME_LON)
    params = {
        "start": start.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"),
        "end": end.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"),
        "lat": lat0,
        "lon": lon0,
        "maxrad": int(radius_km * 1000),  # metres
        "orderby": "timedesc",
        "format": "json",
    }
    if min_mag is not None:
        params["minmag"] = min_mag
    r = requests.get(API, params=params, timeout=10)
    r.raise_for_status()
    events = []
    for e in r.json():
        lat, lon = float(e.get("latitude", 0)), float(e.get("longitude", 0))
        events.append({
            "id": e.get("eventID"),
            "time": _utc_to_tr(e.get("date")),
            "magnitude": float(e.get("magnitude", 0)),
            "type": e.get("type"),
            "depth_km": float(e.get("depth", 0)),
            "place": e.get("location") or ", ".join(
                x for x in (e.get("district"), e.get("province")) if x),
            "lat": lat,
            "lon": lon,
            "distance_km": round(distance_km(HOME_LAT, HOME_LON, lat, lon), 1),
            "source": "AFAD",
        })
    return events


def verify(detected_at, before_min=2, after_min=8):
    """Best felt-at-home quake for a local detection, or None.

    Asks AFAD and EMSC; an AFAD match is preferred (official source), an EMSC match is used
    while AFAD has not published yet. Raises only if BOTH sources are unreachable.
    The fog service calls this repeatedly (AFAD_CHECK_DELAYS) until a match appears.
    """
    import emsc
    start, end = detected_at - timedelta(minutes=before_min), detected_at + timedelta(minutes=after_min)
    events, errors = [], []
    for name, fetch in (("AFAD", fetch_events), ("EMSC", emsc.fetch_events)):
        try:
            events += fetch(start, end)
        except Exception as e:
            errors.append(f"{name}: {e.__class__.__name__}")
    if len(errors) == 2:
        raise ConnectionError("; ".join(errors))
    felt = [e for e in events if e["distance_km"] <= felt_radius_km(e["magnitude"])]
    if not felt:
        return None
    # AFAD first, then the quake most likely felt at home (stronger and closer).
    return max(felt, key=lambda e: (e["source"] == "AFAD", e["magnitude"] - e["distance_km"] / 100))


if __name__ == "__main__":
    hours = float(sys.argv[1]) if len(sys.argv) > 1 else 24
    now = datetime.now(timezone.utc)
    events = fetch_events(now - timedelta(hours=hours), now)
    print(f"{len(events)} event(s) within {RADIUS_KM:.0f} km of home in the last {hours:g} h")
    for e in events:
        felt = "felt at home" if e["distance_km"] <= felt_radius_km(e["magnitude"]) else "too far to feel"
        print(f"[{felt}] {e['time']}  M{e['magnitude']:.1f}  {e['depth_km']:.0f} km deep  "
              f"{e['distance_km']:.0f} km away  {e['place']}")
