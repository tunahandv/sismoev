"""Measure how fast AFAD and EMSC publish earthquakes (for the report).

Asks both sources every 20 seconds. For every NEW quake (one that happened after this program
started) it writes: quake time, the time it first appeared, and the difference (delay).

    python latency.py              # leave it running (e.g. overnight), Ctrl+C to stop
    python latency.py --summary    # summary of what was measured so far

Results: tests/latency.csv
"""
import csv
import statistics
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import afad
import emsc

POLL_S = 20
CSV = Path(__file__).parent / "tests" / "latency.csv"
FIELDS = ["source", "event_id", "quake_time", "first_seen", "delay_s", "magnitude", "distance_km", "place"]


def quake_time(e):
    return datetime.strptime(e["time"][:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=afad.TR)


def summary():
    if not CSV.exists():
        print("Henüz ölçüm yok.")
        return
    rows = list(csv.DictReader(CSV.open(encoding="utf-8")))
    for src in ("AFAD", "EMSC"):
        d = sorted(float(r["delay_s"]) for r in rows if r["source"] == src)
        if not d:
            print(f"{src}: ölçüm yok")
            continue
        print(f"{src}: {len(d)} deprem | medyan {statistics.median(d) / 60:.1f} dk | "
              f"en hızlı {d[0] / 60:.1f} dk | en yavaş {d[-1] / 60:.1f} dk | "
              f"ortalama {statistics.mean(d) / 60:.1f} dk")
    print(f"(Not: sorgu {POLL_S} sn'de bir yapıldığı için her değer en fazla {POLL_S} sn geç ölçülmüş olabilir.)")


def main():
    if "--summary" in sys.argv:
        return summary()
    CSV.parent.mkdir(exist_ok=True)
    new_file = not CSV.exists()
    out = CSV.open("a", newline="", encoding="utf-8")
    writer = csv.DictWriter(out, fieldnames=FIELDS)
    if new_file:
        writer.writeheader()
    started = datetime.now(timezone.utc)
    seen = set()
    print(f"Ölçüm başladı ({started.astimezone(afad.TR):%H:%M:%S}). {POLL_S} sn'de bir AFAD ve EMSC sorgulanıyor. "
          "Ctrl+C ile durdur.")
    try:
        while True:
            now = datetime.now(timezone.utc)
            for name, fetch in (("AFAD", afad.fetch_events), ("EMSC", emsc.fetch_events)):
                try:
                    events = fetch(now - timedelta(hours=2), now + timedelta(minutes=1))
                except Exception as e:
                    print(f"[{now.astimezone(afad.TR):%H:%M:%S}] {name} hatası: {e.__class__.__name__}")
                    continue
                for e in events:
                    key = (name, e["id"])
                    if key in seen:
                        continue
                    seen.add(key)
                    qt = quake_time(e)
                    if qt < started:          # published before we started: delay unknown
                        continue
                    delay = (now - qt).total_seconds()
                    writer.writerow({"source": name, "event_id": e["id"], "quake_time": e["time"],
                                     "first_seen": now.astimezone(afad.TR).strftime("%Y-%m-%dT%H:%M:%S"),
                                     "delay_s": round(delay), "magnitude": e["magnitude"],
                                     "distance_km": e["distance_km"], "place": e["place"]})
                    out.flush()
                    print(f"[{now.astimezone(afad.TR):%H:%M:%S}] {name}: M{e['magnitude']:.1f} {e['place']} "
                          f"— {delay / 60:.1f} dk sonra yayınlandı")
            time.sleep(POLL_S)
    except KeyboardInterrupt:
        print()
        summary()


if __name__ == "__main__":
    main()
