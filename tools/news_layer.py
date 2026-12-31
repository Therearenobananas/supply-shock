"""Political and economic threat layer for the live map.

Free feeds, no keys: one Google News RSS query per threat type. Every record
keeps the headline, the outlet, the date and the article link, so a reader can
check the claim. These are reports, not official alerts, and each record says so.

Scored against the company's own sites and lanes, the same way the disaster
records are, so a tariff story that never touches this supply chain stays off
the map.
"""

from __future__ import annotations

import math
import re
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

MITIGATION = {
    "tropical cyclone": "Ports shut ahead of landfall and the queue behind the closure is what costs the week. Book the alternate routing before the terminal closes and add a week of cover on this lane.",
    "flood": "Inland road and rail delays run a fortnight past the water dropping. Expect the terminal to work through a backlog and hold two extra weeks on this lane.",
    "wildfire": "Near a port or a factory cluster, fire shows up first as power cuts and road closures. Check the terminal's status and hold two extra weeks on this lane.",
    "epidemic": "Labour availability and screening slow throughput before anything closes. Add a week to the transit time on this lane and watch the port's dwell times.",
    "earthquake": "Even without damage, inland transport and terminal systems slow for a week or more. Check the port's status before the next booking.",
    "volcano": "Ash closes air freight and reroutes sea freight. Confirm the lane's alternate port before the next booking.",
    "drought": "Drought rarely stops a shipment but it raises power and water costs at the terminals. Worth a line in the quarterly review, not an action today.",
    "conflict": "Conflict risk on a lane shows up as war-risk insurance premiums and reroutes before it shows up as a delay. Price the alternate routing now and check whether your cover still applies on this lane.",
    "port or dock strike": "A strike is a queue: berths stop, then the backlog takes weeks to clear. Book the alternate port before the deadline and hold two extra weeks on this lane.",
    "sanctions or export controls": "Sanctions change what can legally move and who can carry it. Check the goods and the counterparty against the current list before the next booking, and keep the paperwork for the shipment you already have at sea.",
    "canal or strait restriction": "A restriction at a chokepoint adds transit days or forces the long way round. Price the Cape or the alternate canal routing now, and hold a week of cover on this lane.",
    "trade restriction": "A restriction or ban reroutes volume and changes the landed cost. Confirm which tariff code and origin the next shipment will clear under before it sails.",
    "tariff change": "A tariff change moves the landed cost on this lane. Rerun the model with the new rate before the next purchase order, and check whether the origin can be shifted.",
    "freight rate spike": "Rates on this lane are moving. Lock the rate for the shipments you know about and price the rest at the higher number, so the margin is not a surprise.",
    "currency shock": "A currency move changes both the landed cost and what your customer can pay. Recheck the price list against the current rate before the next quote goes out.",
    "fuel price spike": "Fuel is a direct surcharge on every box. Expect the bunker adjustment on the next invoice and pass it through rather than absorbing it.",
    "fire detection": "Satellite picked up fire activity near this port in the last 24 hours. Confirm with the terminal whether it is affecting power, roads or berths before the next booking.",
}

NEWS_KINDS = {
    "conflict": ("conflict", 0.90),
    "strike": ("port or dock strike", 0.80),
    "sanctions": ("sanctions or export controls", 0.75),
    "chokepoint": ("canal or strait restriction", 0.80),
    "trade restriction": ("trade restriction", 0.65),
    "tariff": ("tariff change", 0.60),
    "freight spike": ("freight rate spike", 0.60),
    "currency": ("currency shock", 0.55),
    "fuel": ("fuel price spike", 0.60),
}

CATEGORY = {
    "tropical cyclone": "environmental", "flood": "environmental", "wildfire": "environmental",
    "epidemic": "environmental", "earthquake": "environmental", "volcano": "environmental",
    "drought": "environmental", "fire detection": "environmental",
    "conflict": "political", "port or dock strike": "political", "sanctions or export controls": "political",
    "canal or strait restriction": "political", "trade restriction": "political",
    "tariff change": "economic", "freight rate spike": "economic", "currency shock": "economic",
    "fuel price spike": "economic",
}

NEWS_QUERIES = [
    ("conflict", "shipping attacked Red Sea Houthi"),
    ("strike", "port strike dockworkers"),
    ("sanctions", "shipping sanctions export controls"),
    ("chokepoint", "Suez Canal restrictions shipping"),
    ("trade restriction", "import ban shipping trade restrictions"),
    ("tariff", "tariffs imports container shipping"),
    ("freight spike", "container freight rates surge"),
    ("currency", "currency devaluation exports"),
    ("fuel", "bunker fuel prices shipping"),
]

# Place names that put a news story on the map. Longest match wins, so
# "Panama Canal" beats "Panama".
PLACES = {
    "red sea": (15.0, 41.0), "suez canal": (30.5, 32.3), "suez": (30.0, 32.5),
    "panama canal": (9.1, -79.7), "strait of hormuz": (26.5, 56.5), "hormuz": (26.5, 56.5),
    "strait of malacca": (2.5, 101.0), "malacca": (2.5, 101.0),
    "south china sea": (15.0, 115.0), "east china sea": (28.0, 124.0),
    "black sea": (43.0, 34.0), "mediterranean": (35.0, 18.0), "baltic": (58.0, 20.0),
    "shanghai": (31.2, 121.5), "ningbo": (29.9, 121.6), "yantian": (22.6, 114.3),
    "hong kong": (22.3, 114.2), "shenzhen": (22.5, 114.1), "busan": (35.1, 129.0),
    "singapore": (1.3, 103.8), "port klang": (3.0, 101.4), "colombo": (6.95, 79.85),
    "jebel ali": (25.0, 55.06), "dubai": (25.2, 55.3), "rotterdam": (51.95, 4.14),
    "antwerp": (51.26, 4.4), "hamburg": (53.55, 9.99), "felixstowe": (51.96, 1.35),
    "los angeles": (33.74, -118.27), "long beach": (33.75, -118.2), "new york": (40.67, -74.04),
    "savannah": (32.08, -81.09), "houston": (29.76, -95.37), "vancouver": (49.28, -123.12),
    "montreal": (45.5, -73.57), "santos": (-23.96, -46.3), "callao": (-12.05, -77.15),
    "china": (35.0, 105.0), "taiwan": (23.7, 121.0), "japan": (36.0, 138.0),
    "south korea": (36.0, 128.0), "vietnam": (16.0, 107.0), "indonesia": (0.0, 115.0),
    "malaysia": (4.0, 102.0), "philippines": (12.0, 122.0), "bangladesh": (24.0, 90.0),
    "pakistan": (30.0, 70.0), "sri lanka": (7.8, 80.7), "india": (20.0, 78.0),
    "turkey": (39.0, 35.0), "egypt": (27.0, 30.0), "greece": (39.0, 22.0),
    "italy": (42.0, 12.0), "spain": (40.0, -4.0), "germany": (51.0, 10.0),
    "netherlands": (52.0, 5.0), "united kingdom": (54.0, -2.0), "france": (46.0, 2.0),
    "united states": (39.0, -98.0), "canada": (56.0, -106.0), "mexico": (23.0, -102.0),
    "brazil": (-10.0, -52.0), "argentina": (-34.0, -64.0), "chile": (-33.0, -71.0),
    "south africa": (-29.0, 24.0), "nigeria": (9.0, 8.0), "kenya": (0.0, 37.0),
    "djibouti": (11.6, 43.0), "yemen": (15.5, 48.0), "israel": (31.5, 35.0),
    "lebanon": (33.9, 35.5), "iran": (32.0, 53.0), "iraq": (33.0, 44.0),
    "saudi arabia": (24.0, 45.0), "united arab emirates": (24.0, 54.0), "qatar": (25.3, 51.2),
    "oman": (21.0, 57.0), "russia": (60.0, 90.0), "ukraine": (49.0, 32.0), "poland": (52.0, 19.0),
}

BANDS = [(55, "High"), (35, "Elevated"), (18, "Moderate"), (8, "Low")]
LEVEL_WEIGHT = {"High": 25, "Elevated": 12, "Moderate": 5, "Low": 1}

LANE_RADIUS_KM = 400
PORT_RADIUS_KM = 250
FIRE_RADIUS_KM = 120

def parse_rss(xml):
    """Tiny RSS reader: title, link, pubDate and description per item."""
    import re
    items = []
    for raw in re.findall(r"<item>(.*?)</item>", xml, re.S):
        def take(tag):
            found = re.search(r"<" + tag + r"[^>]*>(.*?)</" + tag + ">", raw, re.S)
            if not found:
                return ""
            text = found.group(1)
            text = re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", text, flags=re.S)
            text = re.sub(r"<[^>]+>", " ", text)
            import html as _html
            return _html.unescape(text).strip()
        items.append({
            "title": take("title"),
            "link": take("link"),
            "pub": take("pubDate"),
            "desc": take("description"),
            "source": take("source"),
        })
    return items
MARITIME = re.compile(r"\b(ship|ships|shipping|vessel|vessels|port|ports|container|containers|freight|cargo|"
                      r"tanker|tankers|canal|strait|terminal|terminals|maritime|tariff|tariffs|duty|duties|"
                      r"imports|exports|supply chain|trade route|carrier|carriers|dockworkers?|customs)\b", re.I)


def find_place(text):
    low = text.lower()
    best = None
    for name, coords in PLACES.items():
        if name in low and (best is None or len(name) > len(best[0])):
            best = (name, coords)
    return best


def _fetch(url, timeout=25):
    request = urllib.request.Request(url, headers={"User-Agent": 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122 Safari/537.36'})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read().decode("utf-8", "replace")


def _direct_link(link):
    """Bing's RSS hands back a click wrapper; the real article URL rides in it."""
    if not link:
        return ""
    if "bing.com/news/apiclick" in link:
        query = urllib.parse.parse_qs(urllib.parse.urlparse(link).query)
        target = (query.get("url") or [""])[0]
        return target if target.startswith("http") else ""
    return link if link.startswith("http") else ""


def news_threats(sites, lanes=(), days=21, keep=8, site_radius_km=900, lane_radius_km=450):
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    found = {}
    for kind, query in NEWS_QUERIES:
        url = ("https://www.bing.com/news/search?q=" + urllib.parse.quote(query)
               + "&format=RSS&count=30")
        try:
            xml = _fetch(url)
        except Exception:
            continue
        for item in parse_rss(xml):
            item["link"] = _direct_link(item["link"])
            if not item["link"]:
                continue
            title = item["title"]
            if not title or title in found:
                continue
            try:
                published = parsedate_to_datetime(item["pub"])
            except Exception:
                continue
            if published.tzinfo is None:
                published = published.replace(tzinfo=timezone.utc)
            if published < cutoff:
                continue
            if not MARITIME.search(title + " " + item["desc"]):
                continue
            place = find_place(title + " " + item["desc"])
            if not place:
                continue
            lat, lon = place[1]
            site_km, site = _nearest(lat, lon, [(s["lat"], s["lon"], s["name"]) for s in sites])
            lane_km, lane = _nearest_lane(lat, lon, lanes)
            found[title] = (kind, place, published, item, site_km, site, lane_km, lane)

    threats = []
    now = datetime.now(timezone.utc)
    for title, (kind, place, published, item, site_km, site, lane_km, lane) in found.items():
        label, hazard = NEWS_KINDS[kind]
        age_days = max(0, (now - published).days)
        recency = 1.0 if age_days <= 7 else 0.8 if age_days <= 14 else 0.6
        near_site = max(0.0, 1 - min(1.0, site_km / site_radius_km))
        near_lane = max(0.0, 1 - min(1.0, lane_km / lane_radius_km))
        proximity = max(near_site, near_lane)
        score = round(100 * hazard * recency * (0.35 + 0.65 * proximity), 1)
        level = band(score)
        if not level:
            continue
        outlet = item["source"] or ""
        if not outlet:
            host = urllib.parse.urlparse(item["link"]).netloc
            outlet = host.replace("www.", "").split(".")[0].title() if host else "News report"
        clean_title = title
        if outlet and clean_title.endswith(" - " + outlet):
            clean_title = clean_title[: -(len(outlet) + 3)]
        threats.append({
            "id": "news-" + str(abs(hash(title)) % 10 ** 12),
            "source": outlet,
            "source_url": item["link"],
            "date": published.date().isoformat(),
            "updated": published.date().isoformat(),
            "kind": label,
            "category": CATEGORY.get(label, "political"),
            "title": clean_title,
            "place": place[0].title(),
            "lat": place[1][0],
            "lon": place[1][1],
            "nearest_site": site[2],
            "distance_km": round(site_km),
            "lane": lane["id"],
            "lane_name": lane.get("name", lane["id"]),
            "lane_km": round(lane_km),
            "alert": "reported",
            "score": score,
            "level": level,
            "basis": (f"Reported by {outlet or 'a news feed'} on {published.date().isoformat()}: a {label} story "
                      f"naming {place[0].title()}, {round(site_km)} km from the {site[2]} site and "
                      f"{round(lane_km)} km from the {lane.get('name', lane['id'])} lane. "
                      f"This is a news report, not an official alert."),
            "mitigation": MITIGATION.get(label, MITIGATION["flood"]),
        })
    threats.sort(key=lambda t: -t["score"])
    return threats[:keep]


def _nearest(lat, lon, points):
    best = (10 ** 9, None)
    for plat, plon, name in points:
        d = _km(lat, lon, plat, plon)
        if d < best[0]:
            best = (d, (plat, plon, name))
    return best


def _nearest_lane(lat, lon, lanes):
    best = (10 ** 9, None)
    for lane in lanes:
        pts = lane.get("points") or lane.get("waypoints") or []
        for a, b in zip(pts, pts[1:]):
            d = _seg_km((lat, lon), a, b)
            if d < best[0]:
                best = (d, lane)
    if best[1] is None and lanes:
        return (10 ** 9, lanes[0])
    return best


def _km(lat1, lon1, lat2, lon2):
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def _seg_km(p, a, b):
    # flat-earth projection around p is accurate enough at these distances
    kx = math.cos(math.radians(p[0])) * 111.32
    ky = 110.57
    px, py = 0.0, 0.0
    ax, ay = (a[1] - p[1]) * kx, (a[0] - p[0]) * ky
    bx, by = (b[1] - p[1]) * kx, (b[0] - p[0]) * ky
    dx, dy = bx - ax, by - ay
    if dx == 0 and dy == 0:
        return math.hypot(ax, ay)
    t = max(0.0, min(1.0, -(ax * dx + ay * dy) / (dx * dx + dy * dy)))
    return math.hypot(ax + t * dx, ay + t * dy)


def band(score):
    for floor, name in BANDS:
        if score >= floor:
            return name
    return None
