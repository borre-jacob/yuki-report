"""Average snow depth per month for the resorts in Norway and Sweden, from NVE's seNorge (1 km grid, daily, modelled).

Usage: python3 tools/fetch_snowdepth.py index.html data/climate.json
Run by hand after fetch_climate.py (the numbers hardly change). Adds to the resorts already in data/climate.json:
  "d": [average snow depth in cm in Oct, Nov, Dec, Jan, Feb, Mar, Apr, May], "dh": height in m of the grid cells used
over the same ten seasons as the new snow. seNorge is modelled natural snow on the ground, not the depth in the pistes.

Which cells: the resort's point and points along its lifts (data/osm/places/<id>.json) give candidate 1 km cells; the
up to three whose terrain height is closest to the resort's mid height are averaged. A resort with no cell within
MAX_OFF metres of the mid height, or outside the grid, gets no depth. seNorge covers Norway and the parts of Sweden
near the border. Resumable: resorts that already have "d" are skipped (REFETCH=1 does them all again).

Source: Norwegian Water Resources and Energy Directorate (NVE), seNorge, licence NLOD / CC BY 4.0.
"""
import json, math, os, re, subprocess, sys, time
from datetime import date, datetime, timedelta

UA = "YukiReport/1.0 (ski trip app; github.com/borre-jacob/yuki-report)"
API = "https://gts.nve.no/api/GridTimeSeries/{x}/{y}/{a}/{b}/sd.json"
FIRST, LAST = 2015, 2024                       # the seasons of data/climate.json
MONTHS = (10, 11, 12, 1, 2, 3, 4, 5)
MAX_PROBES = 14                                # candidate cells asked for their height, per resort
NEAR, MAX_OFF, CELLS = 150, 250, 3             # cells within NEAR m of mid height (else the closest, within MAX_OFF)


def utm33(lat, lon):
    """WGS84 to UTM zone 33 (EUREF89), the coordinates of the seNorge grid."""
    a, f, k0 = 6378137.0, 1 / 298.257222101, 0.9996
    e2 = f * (2 - f)
    ep2 = e2 / (1 - e2)
    p, l, l0 = math.radians(lat), math.radians(lon), math.radians(15)
    n = a / math.sqrt(1 - e2 * math.sin(p) ** 2)
    t, c, A = math.tan(p) ** 2, ep2 * math.cos(p) ** 2, math.cos(p) * (l - l0)
    m = a * ((1 - e2 / 4 - 3 * e2 ** 2 / 64 - 5 * e2 ** 3 / 256) * p - (3 * e2 / 8 + 3 * e2 ** 2 / 32 + 45 * e2 ** 3 / 1024) * math.sin(2 * p)
             + (15 * e2 ** 2 / 256 + 45 * e2 ** 3 / 1024) * math.sin(4 * p) - (35 * e2 ** 3 / 3072) * math.sin(6 * p))
    x = k0 * n * (A + (1 - t + c) * A ** 3 / 6 + (5 - 18 * t + t * t + 72 * c - 58 * ep2) * A ** 5 / 120) + 500000
    y = k0 * (m + n * math.tan(p) * (A * A / 2 + (5 - t + 9 * c + 4 * c * c) * A ** 4 / 24 + (61 - 58 * t + t * t + 600 * c - 330 * ep2) * A ** 6 / 720))
    return x, y


def cell(lat, lon):
    """The centre of the 1 km grid cell a point lies in."""
    x, y = utm33(lat, lon)
    return int(x // 1000) * 1000 + 500, int(y // 1000) * 1000 + 500


def ask(xy, a, b):
    url = API.format(x=xy[0], y=xy[1], a=a, b=b)
    for attempt in range(4):
        p = subprocess.run(["curl", "-sS", "-L", "-m", "90", "-A", UA, url], capture_output=True, text=True)
        try:
            d = json.loads(p.stdout)
            if "Data" in d:
                return d
        except ValueError:
            pass
        if "No cell exists" in p.stdout:          # outside the grid (most of Sweden away from the border)
            return None
        last = (p.stdout or p.stderr)[:120]
        time.sleep(3 * (attempt + 1))
    print("  no answer:", xy, last, file=sys.stderr)
    return None


def candidates(r):
    """Cells under the resort's point and along its lifts, spread out, at most MAX_PROBES."""
    cells = [cell(r["lat"], r["lon"])]
    try:
        lifts = json.load(open(f"data/osm/places/{r['id']}.json")).get("lifts", [])
    except Exception:
        lifts = []
    along = []
    for lift in lifts:
        pts = lift[2]
        if pts:
            along += [pts[0], pts[len(pts) // 2], pts[-1]]
    for p in along:
        c = cell(p[0], p[1])
        if c not in cells:
            cells.append(c)
    if len(cells) <= 1:                        # no lifts known (a tour, or missing data): the cells around the point
        x, y = cells[0]
        cells += [(x + dx, y + dy) for dx in (-1000, 0, 1000) for dy in (-1000, 0, 1000) if dx or dy]
    if len(cells) > MAX_PROBES:
        step = (len(cells) - 1) / (MAX_PROBES - 1)
        cells = [cells[round(i * step)] for i in range(MAX_PROBES)]
    return cells


def monthly(d):
    """Average depth per month from one daily series."""
    start = datetime.strptime(d["StartDate"][:10], "%d.%m.%Y").date()
    by = {m: [] for m in MONTHS}
    for i, v in enumerate(d["Data"]):
        day = start + timedelta(days=i)
        if day.month in by and v is not None and 0 <= v < 5000:
            by[day.month].append(v)
    if any(len(by[m]) < 200 for m in MONTHS):  # ten seasons have about 300 days of each month
        return None
    return [sum(by[m]) / len(by[m]) for m in MONTHS]


def depth_for(r):
    mid = (r["base"] + r["top"]) / 2
    probed = []
    for c in candidates(r):
        d = ask(c, f"{LAST}-03-01", f"{LAST}-03-01")
        if d and d.get("Data") and d["Data"][0] != d.get("NoDataValue"):
            probed.append((abs(d["Altitude"] - mid), d["Altitude"], c))
        time.sleep(0.15)
    probed.sort()
    picked = [p for p in probed if p[0] <= NEAR][:CELLS] or [p for p in probed[:1] if p[0] <= MAX_OFF]
    series = []
    for _, alt, c in picked:
        d = ask(c, f"{FIRST}-10-01", f"{LAST + 1}-05-31")
        m = d and monthly(d)
        if m:
            series.append((alt, m))
        time.sleep(0.2)
    if not series:
        return None, (probed[0][1] if probed else None)
    n = len(series)
    return {"d": [round(sum(s[1][i] for s in series) / n) for i in range(len(MONTHS))],
            "dh": round(sum(s[0] for s in series) / n)}, None


def main():
    html = open(sys.argv[1], encoding="utf-8").read()
    path = sys.argv[2]
    data = json.load(open(path))
    todo = []
    for row in re.findall(r'^  \{id:"\w+".*\},$', html, re.M):
        f = {k: json.loads(v) for k, v in re.findall(r'(\w+):("[^"]*"|-?[\d.]+)', row)}
        if f.get("country") in ("Norge", "Sverige") and f["id"] in data["resorts"]:
            if os.environ.get("REFETCH") or "d" not in data["resorts"][f["id"]]:
                todo.append(f)
    only = os.environ.get("ONLY")
    if only:
        todo = [r for r in todo if r["id"] in only.split(",")]
    print(len(todo), "resorts to do", file=sys.stderr)
    for i, r in enumerate(todo, 1):
        res, nearest = depth_for(r)
        e = data["resorts"][r["id"]]
        e.pop("d", None), e.pop("dh", None)
        mid = round((r["base"] + r["top"]) / 2)
        if res:
            e.update(res)
            print(f"{i}/{len(todo)} {r['id']}: mid {mid} cells {res['dh']} depth {res['d']}", file=sys.stderr)
        else:
            print(f"{i}/{len(todo)} {r['id']}: no depth (mid {mid}, closest cell {nearest})", file=sys.stderr)
        data["depth_seasons"] = data["seasons"]
        json.dump(data, open(path, "w"), separators=(",", ":"))
    print("done:", sum("d" in v for v in data["resorts"].values()), "resorts have depth", file=sys.stderr)


main()
