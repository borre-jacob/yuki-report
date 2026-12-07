"""Place a hand-picked list of resorts from their lifts in OpenStreetMap, and keep the lift lines for the resort map.

Usage: python3 tools/pick_resorts.py data/namerica_pick.json data/osm/namerica.json data/osm/lifts.json
in:   [{"id", "name", "region", "country", "lat", "lon" (approximate), "match" (part of the OSM ski area name),
        "radius" (km, optional)}]
out:  the same rows with lat/lon at the centre of the lifts, base/top = lowest/highest lift station and liftCount.
Adds each resort's lift lines to lifts.json (then run tools/fetch_parking.py and tools/build_places.py).

A resort's lifts are those inside a ski area (landuse=winter_sports) whose name holds "match"; where OSM has no such
area, those within 3.5 km of the given point. A lift is only given to one resort, so neighbours that share a valley
(Alta and Snowbird) keep their own.
Heights come from Open-Meteo's elevation API. Overpass and elevation answers are kept in data/dl/ (not in git).
"""
import hashlib, json, math, os, subprocess, sys, time

UA = os.environ.get("UA", "ski-resort-tools/1.0")
OVERPASS = ["https://overpass-api.de/api/interpreter", "https://maps.mail.ru/osm/tools/overpass/api/interpreter"]
# Lifts that carry skiers up the mountain set the heights; carpets and rope tows are only drawn on the map
MAIN = ["chair_lift", "gondola", "cable_car", "mixed_lift", "drag_lift", "t-bar", "j-bar", "platter"]
DRAWN = MAIN + ["magic_carpet", "rope_tow"]


def curl(url, data=None):
    cmd = ["curl", "-sS", "-m", "200", "-A", UA, url]
    if data:
        cmd += ["--data-urlencode", "data=" + data]
    return subprocess.run(cmd, capture_output=True, text=True).stdout


def overpass(q):
    path = os.path.join("data", "dl", "overpass-" + hashlib.sha1(q.encode()).hexdigest()[:16] + ".json")
    if os.path.exists(path):
        return json.load(open(path, encoding="utf-8"))
    for attempt in range(6):
        try:
            els = json.loads(curl(OVERPASS[attempt % 2], q))["elements"]
            os.makedirs(os.path.dirname(path), exist_ok=True)
            json.dump(els, open(path, "w", encoding="utf-8"))
            return els
        except Exception:
            print("overpass retry", attempt, file=sys.stderr)
            time.sleep(15 * (attempt + 1))
    raise SystemExit("Overpass failed")


def km(a, b, c, d):
    t = math.radians
    h = math.sin(t(c - a) / 2) ** 2 + math.cos(t(a)) * math.cos(t(c)) * math.sin(t(d - b) / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(h))


def inside(p, ring):
    hit = False
    for (y1, x1), (y2, x2) in zip(ring, ring[1:] + ring[:1]):
        if (y1 > p[0]) != (y2 > p[0]) and p[1] < x1 + (p[0] - y1) * (x2 - x1) / (y2 - y1):
            hit = not hit
    return hit


def rings(e):
    """The outlines of a ski area: a way's own points, or a relation's outer ways joined end to end"""
    if e["type"] == "way":
        return [[(p["lat"], p["lon"]) for p in e.get("geometry", [])]]
    parts = [[(p["lat"], p["lon"]) for p in m["geometry"]] for m in e.get("members", [])
             if m.get("role") != "inner" and len(m.get("geometry") or []) >= 2]
    out = []
    while parts:
        ring = parts.pop()
        joined = True
        while joined and ring[0] != ring[-1]:
            joined = False
            for i, q in enumerate(parts):
                if q[0] == ring[-1] or q[-1] == ring[-1]:
                    ring += (q if q[0] == ring[-1] else q[::-1])[1:]
                    parts.pop(i)
                    joined = True
                    break
        out.append(ring)
    return out


def elevations(points):
    cache_path = os.path.join("data", "dl", "elevations.json")
    cache = json.load(open(cache_path)) if os.path.exists(cache_path) else {}
    key = lambda p: f"{p[0]:.5f},{p[1]:.5f}"
    todo = list(dict.fromkeys(key(p) for p in points if key(p) not in cache))
    for i in range(0, len(todo), 100):
        chunk = [k.split(",") for k in todo[i:i + 100]]
        for attempt in range(8):
            data = json.loads(curl("https://api.open-meteo.com/v1/elevation?latitude=" + ",".join(p[0] for p in chunk)
                                   + "&longitude=" + ",".join(p[1] for p in chunk)) or "{}")
            if "elevation" in data:
                break
            print("elevation retry", attempt, str(data)[:80], file=sys.stderr)
            time.sleep(20 * (attempt + 1))
        else:
            raise SystemExit("elevation API failed")
        cache.update(zip(todo[i:i + 100], data["elevation"]))
        os.makedirs(os.path.dirname(cache_path), exist_ok=True)
        json.dump(cache, open(cache_path, "w"))
        time.sleep(12)   # Open-Meteo counts every point as a call: stay under 600 a minute
    return [cache[key(p)] for p in points]


picks_path, out_path, lifts_path = sys.argv[1:4]
picks = json.load(open(picks_path, encoding="utf-8"))
near = lambda r: f'(around:{int(r.get("radius", 6) * 1000)},{r["lat"]},{r["lon"]})'
ways = overpass("[out:json][timeout:190];(" + "".join(
    f'way["aerialway"~"^({"|".join(DRAWN)})$"]{near(r)};' for r in picks) + ");out geom;")
areas = overpass("[out:json][timeout:190];(" + "".join(
    f'way["landuse"="winter_sports"]{near(r)};relation["landuse"="winter_sports"]{near(r)};' for r in picks) + ");out geom;")

lifts = []
for w in ways:
    pts = [(p["lat"], p["lon"]) for p in w.get("geometry", [])]
    if len(pts) >= 2:
        lifts.append({"kind": w["tags"]["aerialway"], "name": w["tags"].get("name", ""), "pts": pts, "mid": pts[len(pts) // 2]})

owner = {}   # lift index -> (rank, distance, resort id): a named ski area beats mere closeness
for r in picks:
    mine = [ring for e in areas if r["match"].lower() in e.get("tags", {}).get("name", "").lower()
            for ring in rings(e) if len(ring) > 3 and km(r["lat"], r["lon"], *ring[0]) < 20]
    r["byArea"] = False
    for i, g in enumerate(lifts):
        d = km(r["lat"], r["lon"], *g["mid"])
        if any(inside(g["mid"], ring) for ring in mine):
            rank, r["byArea"] = 0, True
        elif d <= 3.5:
            rank = 1
        else:
            continue
        if i not in owner or (rank, d) < owner[i][:2]:
            owner[i] = (rank, d, r["id"])

all_lifts = json.load(open(lifts_path, encoding="utf-8"))
out = []
for r in picks:
    got = [lifts[i] for i, o in owner.items() if o[2] == r["id"]]
    # A resort found by its ski area keeps only those lifts, so a neighbouring hill within reach stays out
    if r["byArea"]:
        got = [lifts[i] for i, o in owner.items() if o[2] == r["id"] and o[0] == 0]
    main = [g for g in got if g["kind"] in MAIN]
    if not main:
        print("NO LIFTS", r["id"], file=sys.stderr)
        continue
    ends = [p for g in main for p in (g["pts"][0], g["pts"][-1])]
    el = elevations(ends)
    row = {k: r[k] for k in ("id", "name", "region", "country")}
    row.update(lat=round(sum(p[0] for p in ends) / len(ends), 3), lon=round(sum(p[1] for p in ends) / len(ends), 3),
               base=int(round(min(el), -1)), top=int(round(max(el), -1)), liftCount=len(main))
    out.append(row)
    all_lifts[r["id"]] = [[g["kind"], g["name"], [[round(a, 5), round(b, 5)] for a, b in g["pts"]]] for g in got]
    print(f'{r["id"]:16} {len(main):3} lifts  {row["base"]}-{row["top"]} m  {"ski area" if r["byArea"] else "BY DISTANCE"}', file=sys.stderr)

json.dump(out, open(out_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
json.dump(all_lifts, open(lifts_path, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
print(len(out), "resorts", file=sys.stderr)
