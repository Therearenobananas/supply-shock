"""Refresh the live threat layer.

Two public sources, both free, both cited on every record:

  GDACS  - the UN/EU disaster alert feed. Gives hazard type, alert level,
           coordinates, start and end dates, and a public report URL.
  NASA FIRMS - satellite fire detections for the last 24 hours.

The job scores every event against the company's own sites (factories and
ports), keeps the ones that matter, and writes docs/threats.json. Nothing is
invented: each record carries its source, its date and its URL, and the score
is printed in the record so anyone can check the arithmetic.

Run:  python3 tools/refresh_threats.py [--sites docs/sites.json] [--out docs/threats.json]
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone

GDACS_URL = "https://www.gdacs.org/gdacsapi/api/events/geteventlist/SEARCH"
FIRMS_AREA = "https://firms.modaps.eosdis.nasa.gov/api/area/csv/{key}/{source}/{bbox}/1"

GDACS_KINDS = {
    "TC": ("tropical cyclone", 1.00),
    "FL": ("flood", 0.80),
    "WF": ("wildfire", 0.90),
    "EP": ("epidemic", 0.75),
    "EQ": ("earthquake", 0.55),
    "VO": ("volcano", 0.55),
    "DR": ("drought", 0.35),
}
ALERT_WEIGHT = {"Red": 1.0, "Orange": 0.7, "Green": 0.35}

MITIGATION = {
    "tropical cyclone": "Book the alternate routing before the terminal closes, and add a week of cover on the lines that sail through it. Cyclones shut ports for days; the queue behind the closure is what costs the week.",
    "flood": "Expect inland road and rail delays for a fortnight after the water drops. Hold two extra weeks on the affected line and ask the factory what their own inbound freight looks like.",
    "wildfire": "Fires near a factory cluster usually show up first as power cuts and road closures, not as damage to the plant. Confirm backup power with the factory and hold two extra weeks of the line.",
    "epidemic": "Labour availability and port screening slow throughput before anything closes. Ask the factory for their current headcount and book the shipment earlier than the lead time suggests.",
    "earthquake": "Check the factory's structural and power status directly. Even without damage, inland transport in the region slows for a week or more.",
    "volcano": "Ash closes air freight and reroutes sea freight. Confirm the lane's alternate port before the next booking.",
    "drought": "Drought rarely stops a shipment but it does raise power costs and water-intensive input prices. Worth a line in the quarterly review, not an action today.",
    "fire detection": "Satellite picked up fire activity near this site in the last 24 hours. Confirm with the factory whether it is affecting power, roads or the plant before the next booking.",
}

BANDS = [(55, "High"), (35, "Elevated"), (18, "Moderate"), (8, "Low")]


def haversine(a, b):
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    d = 2 * math.asin(math.sqrt(
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2))
    return 6371.0 * d


def fetch(url, timeout=30):
    request = urllib.request.Request(url, headers={"User-Agent": "supply-shock threat refresh"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read().decode("utf-8", "replace")


def _seg_distance(p, a, b):
    """Distance in km from a point to a straight segment, in a local flat frame.

    Longitudes are unwrapped against the segment start first, otherwise a leg
    that crosses the date line is measured the long way round the planet and a
    storm in Turkey looks like it is sitting on the Pacific.
    """
    lat0 = math.radians((a[0] + b[0]) / 2)
    kx = 111.32 * math.cos(lat0)
    ky = 110.57

    def unwrap(lon, near):
        while lon - near > 180:
            lon -= 360
        while near - lon > 180:
            lon += 360
        return lon

    ax, ay = a[1] * kx, a[0] * ky
    bx, by = unwrap(b[1], a[1]) * kx, b[0] * ky
    px, py = unwrap(p[1], a[1]) * kx, p[0] * ky
    dx, dy = bx - ax, by - ay
    if dx == 0 and dy == 0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def nearest_lane(lat, lon, lanes):
    """Closest lane and the distance to it, so a storm sitting on the route counts."""
    best = None
    for lane in lanes:
        points = lane["waypoints"]
        for i in range(len(points) - 1):
            distance = _seg_distance((lat, lon), points[i], points[i + 1])
            if best is None or distance < best[0]:
                best = (distance, lane["id"])
    return best


def nearest_site(lat, lon, sites):
    best = None
    for site in sites:
        distance = haversine((lat, lon), (site["lat"], site["lon"]))
        if best is None or distance < best[0]:
            best = (distance, site)
    return best


def band(score):
    for floor, name in BANDS:
        if score >= floor:
            return name
    return None


def gdacs_threats(sites, lanes=(), days=45, site_radius_km=600, lane_radius_km=450):
    today = date.today()
    query = urllib.parse.urlencode({
        "fromDate": (today - timedelta(days=days)).isoformat(),
        "toDate": today.isoformat(),
        "alertlevel": "Green;Orange;Red",
    })
    payload = json.loads(fetch(GDACS_URL + "?" + query))
    threats = []
    for feature in payload.get("features", []):
        props = feature.get("properties", {})
        coords = (feature.get("geometry") or {}).get("coordinates") or []
        if len(coords) < 2:
            continue
        lon, lat = coords[0], coords[1]
        distance, site = nearest_site(lat, lon, sites)
        lane_hit = nearest_lane(lat, lon, lanes) if lanes else None
        on_route = lane_hit and lane_hit[0] <= lane_radius_km
        if distance > site_radius_km and not on_route:
            continue
        reach = min(distance / site_radius_km, (lane_hit[0] / lane_radius_km) if lane_hit else 9)
        code = props.get("eventtype", "")
        kind, hazard = GDACS_KINDS.get(code, (props.get("eventtype", "event").lower(), 0.5))
        alert = props.get("alertlevel", "Green")
        proximity = max(0.0, 1 - min(1.0, reach))
        score = round(100 * hazard * ALERT_WEIGHT.get(alert, 0.35) * (0.35 + 0.65 * proximity), 1)
        level = band(score)
        if not level:
            continue
        url = (props.get("url") or {}).get("report") or "https://www.gdacs.org/"
        threats.append({
            "id": "gdacs-" + str(props.get("eventid")) + "-" + str(props.get("episodeid")),
            "source": "GDACS",
            "source_url": url,
            "date": (props.get("fromdate") or "")[:10],
            "updated": (props.get("todate") or "")[:10],
            "kind": kind,
            "title": props.get("eventname") or props.get("name") or kind,
            "place": props.get("country") or "",
            "lat": lat,
            "lon": lon,
            "distance_km": round(distance),
            "nearest_site": site["name"],
            "lane": lane_hit[1] if on_route else None,
            "lane_km": round(lane_hit[0]) if lane_hit else None,
            "alert": alert,
            "score": score,
            "level": level,
            "basis": (f"{alert} alert {kind} from GDACS, {round(distance)} km from {site['name']}"
                      + (f" and {round(lane_hit[0])} km from the {lane_hit[1]} lane." if on_route else ".")),
            "mitigation": MITIGATION.get(kind, MITIGATION["flood"]),
        })
    return threats


def firms_threats(sites, key, radius_km=150, box=1.5):
    if not key:
        return []
    clusters = []
    for site in sites:
        west, east = site["lon"] - box, site["lon"] + box
        south, north = site["lat"] - box, site["lat"] + box
        bbox = f"{west:.2f},{south:.2f},{east:.2f},{north:.2f}"
        url = FIRMS_AREA.format(key=key, source="VIIRS_SNPP_NRT", bbox=bbox)
        try:
            text = fetch(url, timeout=30)
        except urllib.error.HTTPError:
            continue
        rows = list(csv.DictReader(io.StringIO(text)))
        near = [row for row in rows if row.get("latitude")
                and haversine((float(row["latitude"]), float(row["longitude"])),
                              (site["lat"], site["lon"])) <= radius_km]
        if len(near) < 3:
            continue
        # cluster centre is the mean detection, which is where the fire actually is
        lat = sum(float(r["latitude"]) for r in near) / len(near)
        lon = sum(float(r["longitude"]) for r in near) / len(near)
        distance, closest = nearest_site(lat, lon, sites)
        count = len(near)
        score = min(100.0, round(12 + 5.5 * count, 1))
        level = band(score)
        if not level:
            continue
        clusters.append({
            "id": "firms-" + site["name"].lower().replace(" ", "-"),
            "source": "NASA FIRMS",
            "source_url": "https://firms.modaps.eosdis.nasa.gov/map/#d:24hrs;@" + f"{lon:.2f},{lat:.2f},8z",
            "date": max(r.get("acq_date", "") for r in near),
            "updated": max(r.get("acq_date", "") for r in near),
            "kind": "fire detection",
            "title": f"{count} fire detections within {radius_km} km of {closest['name']}",
            "place": closest["name"],
            "lat": lat,
            "lon": lon,
            "distance_km": round(distance),
            "nearest_site": closest["name"],
            "alert": "satellite",
            "score": score,
            "level": level,
            "basis": f"NASA FIRMS VIIRS picked up {count} thermal detections within {radius_km} km of {closest['name']} in the last 24 hours.",
            "mitigation": MITIGATION["fire detection"],
        })
    return clusters


def standing_threats(path):
    """Conditions that are true between news cycles: tariffs, rerouting, canal
    restrictions. They stay on the map whether or not a story ran today."""
    if not os.path.exists(path):
        return []
    with open(path) as handle:
        records = json.load(handle).get("threats", [])
    out = []
    for rec in records:
        out.append({
            "id": rec["id"],
            "title": rec["title"],
            "category": rec.get("category", "economic"),
            "kind": rec.get("kind", ""),
            "level": rec.get("level", "Elevated"),
            "alert": "standing",
            "basis": rec.get("basis", ""),
            "mitigation": rec.get("mitigation", ""),
            "source": rec.get("source", ""),
            "source_url": rec.get("source_url", ""),
            "date": rec.get("date", ""),
            "lat": rec.get("lat"),
            "lon": rec.get("lon"),
            "place": rec.get("place", ""),
            "lane": (rec.get("lanes") or [None])[0],
            "lane_name": rec.get("place", ""),
            "lane_km": 0,
            "nearest_site": rec.get("place", ""),
            "distance_km": 0,
            "score": 0,
            "standing": True,
        })
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sites", default="docs/sites.json")
    parser.add_argument("--out", default="docs/threats.json")
    parser.add_argument("--key", default=os.environ.get("FIRMS_MAP_KEY", ""))
    args = parser.parse_args()

    import sys as _sys, os as _os
    _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
    with open(args.sites) as handle:
        config = json.load(handle)
    sites = config["sites"]

    lanes = config.get("lanes", [])
    threats = []
    problems = []
    try:
        threats += gdacs_threats(sites, lanes)
    except Exception as exc:  # a dead feed must not blank the layer
        problems.append(f"GDACS: {exc}")
    try:
        threats += firms_threats(sites, args.key)
    except Exception as exc:
        problems.append(f"FIRMS: {exc}")
    try:
        from news_layer import news_threats
        threats += news_threats(sites, lanes)
    except Exception as exc:  # a dead feed must not blank the layer
        problems.append(f"news: {exc}")

    standing = standing_threats(os.path.join(os.path.dirname(os.path.abspath(args.out)), "standing-threats.json"))

    for threat in threats:
        threat.setdefault("category", "environmental")

    threats.sort(key=lambda t: -t["score"])
    threats += standing
    payload = {
        "company": config.get("company", ""),
        "fetched_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "sources": [
            {"name": "GDACS", "url": "https://www.gdacs.org/",
             "what": "UN and EU disaster alerts, all hazard types, with alert levels"},
            {"name": "NASA FIRMS", "url": "https://firms.modaps.eosdis.nasa.gov/",
             "what": "satellite fire detections, last 24 hours"},
            {"name": "Bing News", "url": "https://www.bing.com/news",
             "what": "political and economic reporting, one feed per threat type, outlet and date on every record, links straight to the article"},
        ],
        "radius_km": {"site": 600, "lane": 450, "fire": 150},
        "by_category": {cat: sum(1 for t in threats if t.get("category") == cat and not t.get("standing"))
                        for cat in ("environmental", "political", "economic")},
        "standing_count": len(standing),
        "problems": problems,
        "threats": threats,
    }
    with open(args.out, "w") as handle:
        json.dump(payload, handle, indent=1)
    print(f"wrote {args.out}: {len(threats)} threats, {len(problems)} source problems")
    for threat in threats[:5]:
        print(" ", threat["level"], threat["score"], threat["kind"], "|", threat["nearest_site"], "|", threat["date"])


if __name__ == "__main__":
    main()
