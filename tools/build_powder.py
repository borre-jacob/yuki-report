"""List the resorts where powder is expected, for the e-mail alert (tools/alerts/worker.js).

Usage: python3 tools/build_powder.py index.html data/snow data/powder.json
The rule is the app's own "Puderdag" at the top of the resort: at least POWDER_CM of new snow in a day, cold and
light snow, and a snowpack of at least BASE_OK_CM. The files in data/snow are for the middle of the mountain and
have neither wind nor snow depth, so they only pick the candidates; those are then asked about at the top.
A file younger than MAX_AGE_H hours is kept, which holds down the number of calls to Open-Meteo.

Writes {"at": …, "resorts": {id: {"name", "area", "utc_offset_seconds", "days": [{"d", "cm", "kind", "windy"}],
"fall": {date: cm}}}}, where "days" are the powder days and "fall" is all new snow in each of the coming days.
"""
import json, os, re, subprocess, sys, time
from datetime import datetime, timedelta, timezone

UA = "YukiReport/1.0 (ski trip app; github.com/borre-jacob/yuki-report)"
AHEAD = 3         # today and this many days after, so the mail can come three days before the snow
CANDIDATE_CM = 7  # mid-mountain snow that is worth a closer look at the top
MAX_AGE_H = 5

html = open(sys.argv[1], encoding="utf-8").read()
snow_dir, out_file = sys.argv[2], sys.argv[3]
number = lambda name: float(re.search(r"const %s = (\d+)" % name, html).group(1))
POWDER_CM, BASE_OK_CM, WINDY_MS = number("POWDER_CM"), number("BASE_OK_CM"), number("WINDY_MS")
now = datetime.now(timezone.utc)

try:
    old = json.load(open(out_file, encoding="utf-8"))
    age = now - datetime.fromisoformat(old["at"].replace("Z", "+00:00"))
    if age < timedelta(hours=MAX_AGE_H):
        print("powder.json is", int(age.total_seconds() / 60), "minutes old, keeping it", file=sys.stderr)
        sys.exit(0)
except (OSError, ValueError, KeyError):
    pass

resorts = {}
for row in re.findall(r'^  \{id:"\w+".*\},$', html, re.M):
    f = dict(re.findall(r'(\w+):("[^"]*"|-?[\d.]+)', row))
    resorts[json.loads(f["id"])] = {"name": json.loads(f["name"]), "lat": f["lat"], "lon": f["lon"], "top": f["top"]}

candidates, area_of = [], {}
for area in ("japan", "scandinavia", "alps", "namerica"):
    try:
        data = json.load(open(os.path.join(snow_dir, area + ".json"), encoding="utf-8"))["resorts"]
    except (OSError, ValueError, KeyError):
        print("no snow file for", area, file=sys.stderr)
        continue
    for rid, f in data.items():
        if rid not in resorts:
            continue
        today = (now + timedelta(seconds=f.get("utc_offset_seconds", 0))).strftime("%Y-%m-%d")
        days = dict(zip(f["daily"]["time"], f["daily"]["snowfall_sum"]))
        dates = sorted(d for d in days if d >= today)[:AHEAD + 1]
        if any((days[d] or 0) >= CANDIDATE_CM for d in dates):
            candidates.append(rid)
            area_of[rid] = area


def fetch(ids):
    part = [resorts[i] for i in ids]
    url = ("https://api.open-meteo.com/v1/forecast?latitude=" + ",".join(r["lat"] for r in part)
           + "&longitude=" + ",".join(r["lon"] for r in part)
           + "&elevation=" + ",".join(r["top"] for r in part)
           + "&hourly=snowfall,temperature_2m,wind_speed_10m,rain,snow_depth&daily=snowfall_sum"
           + f"&forecast_days={AHEAD + 1}&timezone=auto&wind_speed_unit=ms")
    for attempt in range(4):
        out = subprocess.run(["curl", "-sS", "-m", "120", "-A", UA, url], capture_output=True, text=True).stdout
        try:
            data = json.loads(out)
            if isinstance(data, dict) and data.get("error"):
                raise ValueError(data.get("reason"))
            return data if isinstance(data, list) else [data]
        except Exception as e:
            print("retry", attempt, str(e)[:80], file=sys.stderr)
            time.sleep(30 * (attempt + 1))
    sys.exit("Open-Meteo did not answer, keeping the old file")


def all_snow(f):
    """New snow per day from today through AHEAD days on, powder or not, for the total in the mail."""
    today = (now + timedelta(seconds=f.get("utc_offset_seconds", 0))).strftime("%Y-%m-%d")
    days = sorted((d, cm) for d, cm in zip(f["daily"]["time"], f["daily"]["snowfall_sum"]) if d >= today)
    return {d: round(cm or 0, 1) for d, cm in days[:AHEAD + 1]}


def powder_days(f):
    """The app's powderOn(), snowDays() and snowKind() for the coming days."""
    h, offset = f["hourly"], f.get("utc_offset_seconds", 0)
    today = (now + timedelta(seconds=offset)).strftime("%Y-%m-%d")
    index = {t: i for i, t in enumerate(h["time"])}
    out = []
    for d, cm in zip(f["daily"]["time"], f["daily"]["snowfall_sum"]):
        i0 = index.get(d + "T00:00")
        if d < today or i0 is None or (cm or 0) < POWDER_CM:
            continue
        hours = range(i0, min(len(h["time"]), i0 + 24))
        depth = h["snow_depth"][i0 + 12] if i0 + 12 < len(h["time"]) else h["snow_depth"][i0]
        if depth is not None and depth * 100 < BASE_OK_CM:
            continue
        fall = [(h["snowfall"][i] or 0, h["temperature_2m"][i] or 0, h["wind_speed_10m"][i] or 0) for i in hours]
        total = sum(v for v, _, _ in fall)
        rain = sum(h["rain"][i] or 0 for i in hours)
        t = sum(v * temp for v, temp, _ in fall) / total if total else None
        wind = sum(v * w for v, _, w in fall) / total if total else 0
        kind = None if total < 1 or t is None else "wet" if t > 0.5 or rain >= 2 else "dry" if t <= -7 else "powder" if t <= -3 else "heavy"
        if kind in (None, "dry", "powder"):
            out.append({"d": d, "cm": round(cm), "kind": kind, "windy": wind >= WINDY_MS})
    return out


result = {}
for i in range(0, len(candidates), 100):
    ids = candidates[i:i + 100]
    answers = fetch(ids)
    if len(answers) != len(ids):
        sys.exit("unexpected answer, keeping the old file")
    for rid, f in zip(ids, answers):
        days = powder_days(f)
        if days:
            result[rid] = {"name": resorts[rid]["name"], "area": area_of[rid], "utc_offset_seconds": f.get("utc_offset_seconds", 0), "days": days, "fall": all_snow(f)}
    time.sleep(10)  # Open-Meteo fair use

json.dump({"at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "resorts": result}, open(out_file, "w", encoding="utf-8"),
          separators=(",", ":"), ensure_ascii=False)
print(len(candidates), "candidates,", len(result), "resorts with powder", file=sys.stderr)
