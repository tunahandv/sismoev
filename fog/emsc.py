"""EMSC (European-Mediterranean Seismological Centre) as a second quake source.

Used when AFAD is slow or unreachable. Same event format as afad.fetch_events(),
plus "source": "EMSC". Service: https://www.seismicportal.eu/fdsnws/event/1/

    python emsc.py 24      # EMSC events near home in the last 24 hours
"""
import sys
from datetime import datetime, timedelta, timezone

import requests

import afad

API = "https://www.seismicportal.eu/fdsnws/event/1/query"


def fetch_events(start, end, radius_km=afad.RADIUS_KM, center=None):
    lat0, lon0 = center or (afad.HOME_LAT, afad.HOME_LON)
    params = {
        "format": "json",
        "starttime": start.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"),
        "endtime": end.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"),
        "lat": lat0, "lon": lon0,
        "maxradius": round(radius_km / 111.2, 2),   # degrees
        "orderby": "time",
        "limit": 500,
    }
    r = requests.get(API, params=params, timeout=10)
    if r.status_code == 204:                        # FDSN: no events
        return []
    r.raise_for_status()
    events = []
    for f in r.json().get("features", []):
        p = f["properties"]
        lat, lon = float(p["lat"]), float(p["lon"])
        t = datetime.fromisoformat(p["time"].replace("Z", "+00:00"))
        events.append({
            "id": p.get("unid"),
            "time": t.astimezone(afad.TR).strftime("%Y-%m-%dT%H:%M:%S"),
            "magnitude": float(p.get("mag") or 0),
            "type": p.get("magtype"),
            "depth_km": float(p.get("depth") or 0),
            "place": (p.get("flynn_region") or "").title(),
            "lat": lat, "lon": lon,
            "distance_km": round(afad.distance_km(afad.HOME_LAT, afad.HOME_LON, lat, lon), 1),
            "source": "EMSC",
        })
    return events


if __name__ == "__main__":
    hours = float(sys.argv[1]) if len(sys.argv) > 1 else 24
    now = datetime.now(timezone.utc)
    ev = fetch_events(now - timedelta(hours=hours), now)
    print(f"{len(ev)} EMSC event(s) within {afad.RADIUS_KM:.0f} km in the last {hours:g} h")
    for e in ev[:30]:
        print(f"{e['time']}  M{e['magnitude']:.1f}  {e['distance_km']:.0f} km  {e['place']}")
