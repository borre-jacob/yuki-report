"""Build the published site: the app plus one page per resort and language, for search engines.

Usage: python3 tools/build_site.py <repo dir> <out dir>
Copies the app (index.html, data/, fonts/, icons/, …) to <out dir> and adds:
  /sv/ and /en/                 the start page in each language, with links to every resort
  /sv/<id>/ and /en/<id>/       one page per resort, with its own title, description, links between the languages,
                                schema.org data and a short text with the latest snow numbers, so search engines see
                                the content without running the app. The app starts as usual and replaces the text.
  sitemap.xml, robots.txt
The big inline style and script of index.html go to app.<hash>.css and app.<hash>.js, so the ~1,000 pages share
one cached copy. The name changes with the content, so a new version is never mixed with an old cached one.
index.html in the repo stays one self-contained file for local testing.
"""
import hashlib, html, json, math, os, re, shutil, subprocess, sys
from datetime import datetime, timedelta, timezone

SITE = "https://yukireport.com"
src, out = sys.argv[1], sys.argv[2]
SKIP = {".git", ".github", ".claude", "tools", "_site", "__pycache__", "README.md", ".gitignore", ".DS_Store"}
now = datetime.now(timezone.utc)
today = now.strftime("%Y-%m-%d")

if os.path.exists(out):
    shutil.rmtree(out)
shutil.copytree(src, out, ignore=lambda d, names: [n for n in names if n in SKIP or n == "dl"])

page = open(os.path.join(src, "index.html"), encoding="utf-8").read()

# --- Minify ---
# esbuild (pinned, fetched by npx on GitHub's runner) takes out comments and white space and shortens expressions, but never
# renames anything, so the app behaves exactly as written. If esbuild is missing (a local build without node) or fails,
# or its answer is not smaller, the file is published as it is.
ESBUILD = ["npx", "--yes", "esbuild@0.24.0"]
def minify(body, kind):
    flags = ["--loader=js", "--minify-whitespace", "--minify-syntax"] if kind == "js" else ["--loader=css", "--minify"]
    try:
        r = subprocess.run(ESBUILD + flags, input=body.encode("utf-8"), capture_output=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as e:
        print(f"No minifying of the {kind} ({type(e).__name__})", file=sys.stderr)
        return body
    small = r.stdout.decode("utf-8")
    if r.returncode != 0 or not small.strip() or len(small) >= len(body):
        print(f"No minifying of the {kind}: " + r.stderr.decode("utf-8", "replace")[:300], file=sys.stderr)
        return body
    print(f"Minified the {kind}: {len(body)} -> {len(small)} characters", file=sys.stderr)
    return small

# --- Move the main style and the app script out of the page ---
def externalize(page, tag, pattern, ext):
    m = re.search(pattern, page, re.S)
    body = minify(m.group(1), ext)
    h = hashlib.sha256(body.encode()).hexdigest()[:10]
    name = f"app.{h}.{ext}"
    open(os.path.join(out, name), "w", encoding="utf-8").write(body)
    ref = f'<link rel="stylesheet" href="{name}">' if tag == "style" else f'<script src="{name}"></script>'
    return page[:m.start()] + ref + page[m.end():]

page = externalize(page, "style", r"<style>\n(.*?)</style>", "css")
page = externalize(page, "script", r"<script>\n(// ---------- Language ----------.*?)</script>(?=\s*</body>)", "js")
# Nothing from the map libraries may hold up the first paint: their scripts and the app's own run with "defer"
# (still in order, so the app finds the libraries), and their stylesheets load without blocking. The text built
# into each page shows at once. index.html in the repo keeps plain tags, since its app script is inline.
page = re.sub(r'<script src="(https://[^"]+)"></script>', r'<script defer src="\1"></script>', page)
page = re.sub(r'<script src="(app\.[0-9a-f]+\.js)"></script>', r'<script defer src="\1"></script>', page)
page = re.sub(r'<link rel="stylesheet" href="(https://[^"]+)">',
              '<link rel="stylesheet" href="\\1" media="print" onload="this.media=\'all\'">', page)
hosts = sorted(set(re.findall(r'(?:src|href)="(https://[^/"]+)/[^"]*"(?: media="print")?', page)) & {
    "https://cdnjs.cloudflare.com", "https://cdn.jsdelivr.net", "https://unpkg.com"})
page = page.replace("<title>", "".join(f'<link rel="preconnect" href="{h}">\n' for h in hosts) + "<title>", 1)

# --- Resorts as the app lists them ---
CC_EN = {"Sverige": "Sweden", "Norge": "Norway", "Finland": "Finland", "Österrike": "Austria", "Schweiz": "Switzerland",
         "Frankrike": "France", "Italien": "Italy", "Japan": "Japan", "USA": "USA", "Kanada": "Canada"}
CC_ISO = {"Sverige": "SE", "Norge": "NO", "Finland": "FI", "Österrike": "AT", "Schweiz": "CH", "Frankrike": "FR", "Italien": "IT", "Japan": "JP", "USA": "US", "Kanada": "CA"}
AREA = {"japan": ("Japan", "Japan"), "scandinavia": ("Skandinavien", "Scandinavia"), "alps": ("Alperna", "The Alps"), "namerica": ("Nordamerika", "North America")}
src_html = open(os.path.join(src, "index.html"), encoding="utf-8").read()
resorts = []
for row in re.findall(r'^  \{id:"\w+".*\},$', src_html, re.M):
    f = {k: json.loads(v) for k, v in re.findall(r'(\w+):("[^"]*"|-?[\d.]+)', row)}
    f.setdefault("area", "japan")
    f.setdefault("country", "Japan")
    resorts.append(f)


def load(kind, area):
    try:
        return json.load(open(os.path.join(src, "data", kind, area + ".json")))
    except Exception:
        return {}


snow = {a: load("snow", a) for a in AREA}
obs = {a: load("obs", a) for a in AREA}
cams = {a: load("cams", a) for a in AREA}

# One small webcam file per resort (data/cams/r/<id>.json), so the app does not download a whole area's list for one
# resort. Every resort gets one, empty when it has no cameras, so the app never asks for a file that is not there. The
# area files stay as they are: the workflow restores them from the published site before the next daily fetch.
os.makedirs(os.path.join(out, "data", "cams", "r"), exist_ok=True)
for r in resorts:
    c = cams[r["area"]]
    json.dump({"tpl": c.get("tpl", {}), "cams": c.get("resorts", {}).get(r["id"], [])},
              open(os.path.join(out, "data", "cams", "r", r["id"] + ".json"), "w"), separators=(",", ":"), ensure_ascii=False)


# --- "Om orten": the hand-written content of a resort (about/<id>.json) ---
# The app builds the same page on the client (loadAbout in index.html); here the text goes into the page for search engines.
# about/ids.json tells the app which resorts have a hand-written text, so it never asks for a file that is not there.
ABOUT_DIR = os.path.join(src, "about")
about_ids = sorted(f[:-5] for f in os.listdir(ABOUT_DIR) if f.endswith(".json") and f != "ids.json") if os.path.isdir(ABOUT_DIR) else []
os.makedirs(os.path.join(out, "about"), exist_ok=True)
json.dump(about_ids, open(os.path.join(out, "about", "ids.json"), "w"))


try:
    climate = json.load(open(os.path.join(src, "data", "climate.json")))
except Exception:
    climate = {}


def load_json(*path):
    try:
        return json.load(open(os.path.join(src, *path), encoding="utf-8"))
    except Exception:
        return {}


fnugg = load_json("data", "lifts", "norway.json").get("resorts", {})   # open lifts and pistes, snow depth (Norway)
osm_lifts = load_json("data", "osm", "lifts.json")

MONTHS = {"sv": "januari februari mars april maj juni juli augusti september oktober november december".split(),
          "en": "January February March April May June July August September October November December".split()}
WEEKDAYS = {"sv": "mån tis ons tor fre lör sön".split(), "en": "Mon Tue Wed Thu Fri Sat Sun".split()}
# (OSM aerialway types, Swedish one and many, English one and many) — the same groups as LIFT_GROUPS in index.html
LIFT_GROUPS = [
    (("gondola", "cable_car", "mixed_lift"), ("gondol eller kabinbana", "gondoler och kabinbanor"), ("gondola or cable car", "gondolas and cable cars")),
    (("chair_lift",), ("stollift", "stolliftar"), ("chairlift", "chairlifts")),
    (("t-bar", "j-bar", "platter", "drag_lift", "rope_tow"), ("släplift", "släpliftar"), ("drag lift", "drag lifts")),
    (("magic_carpet",), ("rullband", "rullband"), ("magic carpet", "magic carpets")),
]


def day_text(d, lang, year=False):
    return f"{d.day} {MONTHS[lang][d.month - 1]}" + (f" {d.year}" if year else "")


def iso_day(s):
    try:
        return datetime.strptime(s[:10], "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def listed(parts, lang):
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + (" och " if lang == "sv" else " and ") + parts[-1]


def lift_facts(r):
    """How many lifts (and pistes) the resort has. Fnugg's own totals go first in Norway; the split by type is from
    OpenStreetMap and is left out when its total is more than 20 % off the resort's own."""
    if r.get("kind") == "tour":
        return None
    rows = osm_lifts.get(r["id"], [])
    groups = [sum(1 for x in rows if x[0] in types) for types, _, _ in LIFT_GROUPS]
    d = fnugg.get(r["id"]) or {}
    official, pistes = d.get("count") or 0, (d.get("slopes") or [0, 0])[1]
    total = official or sum(groups)
    if not total:
        return None
    if official and abs(sum(groups) - official) > 0.2 * official:
        groups = None
    return {"total": total, "groups": groups if groups and any(groups) else None, "official": bool(official), "pistes": pistes}


def lift_sentences(r, lang):
    lf = lift_facts(r)
    if not lf:
        return []
    split = ""
    if lf["groups"]:
        split = listed([f"{n} {(sv if lang == 'sv' else en)[n > 1]}" for n, (_, sv, en) in zip(lf["groups"], LIFT_GROUPS) if n], lang)
    if lf["official"]:
        out_ = [T(lang, f"{r['name']} har {lf['total']} liftar" + (f" och {lf['pistes']} nedfarter" if lf["pistes"] else "") + " (enligt fnugg.no).",
                  f"{r['name']} has {lf['total']} lifts" + (f" and {lf['pistes']} pistes" if lf["pistes"] else "") + " (from fnugg.no).")]
        if split:
            out_.append(T(lang, f"Lifttyper enligt OpenStreetMap: {split}.", f"Lift types from OpenStreetMap: {split}."))
        return out_
    return [T(lang, f"I området finns {lf['total']} {'liftar' if lf['total'] > 1 else 'lift'} enligt OpenStreetMap: {split}.",
              f"OpenStreetMap lists {lf['total']} {'lifts' if lf['total'] > 1 else 'lift'} in the area: {split}.")]


def hours_text(hours, lang):
    """"mån–fre 9:00–15:30, lör–sön 9:30–16:00" from Fnugg's hours per weekday, or "" when they are not all known."""
    days = []
    for i in range(7):
        h = hours.get(str(i))
        if not h or (not h[2] and not (h[0] and h[1])):
            return ""
        days.append(T(lang, "stängt", "closed") if h[2] else f"{h[0].lstrip('0')}–{h[1].lstrip('0')}")
    runs, start = [], 0
    for i in range(1, 8):
        if i == 7 or days[i] != days[start]:
            names = WEEKDAYS[lang][start] + (f"–{WEEKDAYS[lang][i - 1]}" if i - 1 > start else "")
            runs.append(f"{names} {days[start]}")
            start = i
    return ", ".join(runs)


def now_status(r):
    """What is true right now at a Norwegian resort, from fnugg.no. Counts of what is open only while the resort says
    it is open; a snow report older than a week is last season's or forgotten (the same rules as the app)."""
    d = fnugg.get(r["id"])
    if not d or r.get("kind") == "tour":
        return {}
    out_ = {}
    zones = [z for z in (d.get("snow") or {}).values() if iso_day(z[2]) and (now.date() - iso_day(z[2])).days <= 7]
    for key, i in (("depth", 0), ("terrain", 1)):
        have = [z for z in zones if z[i] > 0]
        if have:
            out_[key] = (min(z[i] for z in have), max(z[i] for z in have), max(iso_day(z[2]) for z in have))
    upd = iso_day(d.get("upd"))
    if d.get("isOpen") and upd and (now.date() - upd).days <= 2:
        slopes = d.get("slopes") or [0, 0]
        out_["open"] = (d.get("open", 0), d.get("count", 0), slopes[0], slopes[1], upd)
        out_["hours"] = d.get("hours") or {}
    elif not d.get("isOpen"):
        out_["closed"] = True
    opens, closes = iso_day(d.get("opens")), iso_day(d.get("closes"))
    if opens and closes and opens.year < 2049 and closes >= now.date():
        out_["season"] = (opens, closes)
    return out_


span = lambda lo, hi: f"{lo}" if lo == hi else f"{lo}–{hi}"


def now_lines(r, lang):
    """The sentences under "right now" on a resort's pages: snow depth, what is open and the season."""
    n, m, out_ = now_status(r), depth(r), []
    if "depth" in n:
        lo, hi, d = n["depth"]
        out_.append(T(lang, f"Snödjup i pisten: {span(lo, hi)} cm, rapporterat av anläggningen {day_text(d, lang)}.",
                      f"Snow depth on the pistes: {span(lo, hi)} cm, reported by the resort on {day_text(d, lang)}."))
    if "terrain" in n:
        lo, hi, d = n["terrain"]
        out_.append(T(lang, f"Snödjup i terrängen: {span(lo, hi)} cm ({day_text(d, lang)}).",
                      f"Snow depth off the pistes: {span(lo, hi)} cm ({day_text(d, lang)})."))
    if m and "depth" not in n:   # a station beside the resort's own piste figure would only look like a contradiction
        name, alt_m, cm, d = m
        out_.append(T(lang, f"Snödjup: {cm} cm, uppmätt" + (f" på {alt_m} m" if alt_m else "") + f" vid {name} {day_text(d, lang)}.",
                      f"Snow depth: {cm} cm, measured" + (f" at {alt_m} m" if alt_m else "") + f" at {name} on {day_text(d, lang)}."))
    if "open" in n:
        lifts, all_lifts, pistes, all_pistes, d = n["open"]
        what = []
        if all_pistes:
            what.append(T(lang, f"{pistes} av {all_pistes} nedfarter", f"{pistes} of {all_pistes} pistes"))
        if all_lifts:
            what.append(T(lang, f"{lifts} av {all_lifts} liftar", f"{lifts} of {all_lifts} lifts"))
        if what:
            out_.append(T(lang, f"Öppna backar och liftar {day_text(d, lang)}: {listed(what, lang)}.",
                          f"Open on {day_text(d, lang)}: {listed(what, lang)}."))
        hrs = hours_text(n["hours"], lang)
        if hrs:
            out_.append(T(lang, f"Liftarnas öppettider: {hrs}.", f"Lift opening hours: {hrs}."))
    if "closed" in n:
        out_.append(T(lang, f"Öppna backar: fnugg.no har inte markerat {r['name']} som öppet just nu.",
                      f"Open slopes: fnugg.no does not list {r['name']} as open right now."))
    if "season" in n:
        a, b = n["season"]
        out_.append(T(lang, f"Säsongen: {day_text(a, lang, True)} – {day_text(b, lang, True)}.",
                      f"The season: {day_text(a, lang, True)} – {day_text(b, lang, True)}."))
    return out_


def km(a, b):
    p1, p2 = math.radians(a["lat"]), math.radians(b["lat"])
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(b["lon"] - a["lon"]) / 2) ** 2
    return 12742 * math.asin(math.sqrt(h))


def nearby(r, count=4):
    """The closest lift resorts within 100 km, as (resort, km in a straight line)."""
    near = sorted(((km(r, x), x) for x in resorts if x["id"] != r["id"] and x.get("kind") != "tour"), key=lambda p: p[0])
    return [(x, max(1, round(d))) for d, x in near[:count] if d <= 100]


def nearby_html(r, lang):
    near = nearby(r)
    if not near:
        return ""
    return (f"<h2>{E(T(lang, 'Skidorter nära ' + r['name'], 'Ski resorts near ' + r['name']))}</h2><p>"
            + " · ".join(f'<a href="/{lang}/{x["id"]}/">{E(x["name"])}</a> {d} km' for x, d in near) + "</p>")


def month_snow(r, lang):
    """Average new snow (and, where there is a source, snow depth) month by month, as sentences."""
    c = None if r["area"] == "japan" else climate.get("resorts", {}).get(r["id"])
    if not c:
        return []
    names = (MONTHS[lang][9:] + MONTHS[lang][:5])[:len(c["m"])]
    out_ = [T(lang, "Nysnö i snitt per månad: ", "Average new snow by month: ") + ", ".join(f"{n} {v} cm" for n, v in zip(names, c["m"])) + "."]
    if c.get("d"):
        out_.append(T(lang, "Snödjup i terrängen i snitt per månad: ", "Average snow depth off the pistes by month: ")
                    + ", ".join(f"{n} {v} cm" for n, v in zip(names, c["d"])) + ".")
    return out_


def about_facts(r, lang):
    """Plain sentences for every resort: the heights, and the average snowfall from data/climate.json when the resort is in it."""
    vert = r["top"] - r["base"]
    out_ = [T(lang, f"Turen startar på {r['base']} m och toppen är {r['top']} m: {vert} m höjdmeter upp.",
              f"The tour starts at {r['base']} m and the top is {r['top']} m: {vert} m of climbing.")
            if r.get("kind") == "tour" else
            T(lang, f"Fallhöjden är {vert} m, från toppen på {r['top']} m till dalnivån på {r['base']} m.",
              f"The vertical drop is {vert} m, from the top at {r['top']} m down to the base at {r['base']} m.")]
    out_ += lift_sentences(r, lang)
    c = None if r["area"] == "japan" else climate.get("resorts", {}).get(r["id"])   # not for Japan: the reanalysis gives far too little there
    if c:
        months = ["oktober", "november", "december", "januari", "februari", "mars", "april", "maj"] if lang == "sv" else \
                 ["October", "November", "December", "January", "February", "March", "April", "May"]
        best = max(range(len(c["m"])), key=lambda i: c["m"][i])
        out_.append(T(lang, f"I snitt faller cirka {c['s']} cm nysnö per säsong på ortens mellanhöjd ({round((r['base'] + r['top']) / 2)} m), mest i {months[best]} (cirka {c['m'][best]} cm). "
                            f"Siffrorna är modellerade (Open-Meteo och ERA5) och gäller snitt för {climate['n']} säsonger, {climate['seasons']}.",
                      f"On average about {c['s']} cm of new snow falls per season at the resort's mid height ({round((r['base'] + r['top']) / 2)} m), most in {months[best]} (about {c['m'][best]} cm). "
                      f"The figures are modelled (Open-Meteo and ERA5), averaged over {climate['n']} seasons, {climate['seasons']}."))
    if c and c.get("d"):
        deep = max(range(len(c["d"])), key=lambda i: c["d"][i])
        out_.append(T(lang, f"Snödjupet i terrängen vid cirka {c['dh']} m är i snitt störst i {months[deep]}, ungefär {c['d'][deep]} cm natursnö (modellerat av NVE, seNorge).",
                      f"Snow depth in the terrain at about {c['dh']} m is on average greatest in {months[deep]}, roughly {c['d'][deep]} cm of natural snow (modelled by NVE, seNorge)."))
    return out_


def about_text(r, lang):
    """The hand-written Om orten content of a resort (about/<id>.json) as (heading, [paragraph]) pairs, or [] without one."""
    try:
        d = json.load(open(os.path.join(ABOUT_DIR, r["id"] + ".json"), encoding="utf-8")).get(lang) or {}
    except Exception:
        return []
    blocks = []
    if d.get("passar"):
        blocks.append((T(lang, "Passar för", "Suits"), [f"{k}: {v}" for k, v in d["passar"]]))
    if d.get("text"):
        blocks.append((T(lang, "Om orten", "The resort"), d["text"]))
    if d.get("sasong"):
        blocks.append((T(lang, "Säsong", "Season"), [d["sasong"]]))
    if d.get("bra"):
        blocks.append((T(lang, "Bra att veta", "Good to know"), d["bra"]))
    return blocks


def snow_numbers(r):
    """New snow at mid height: the next 3 days from today and the 3 days before, from the central snow file."""
    d = snow[r["area"]].get("resorts", {}).get(r["id"])
    if not d:
        return None
    local = (now + timedelta(seconds=d.get("utc_offset_seconds", 0))).strftime("%Y-%m-%d")
    days, sums = d["daily"]["time"], d["daily"]["snowfall_sum"]
    if local not in days:
        return None
    i = days.index(local)
    nxt = sum(x or 0 for x in sums[i:i + 3])
    past = sum(x or 0 for x in sums[max(0, i - 3):i])
    return round(nxt), round(past)


def depth(r):
    """The measured snow depth from the station in the ski area, as on the resort page: only a reading from the
    last 36 hours, as (station, metres above sea level, cm, date)."""
    o = obs[r["area"]]
    for k in o.get("resorts", {}).get(r["id"], [])[:1]:
        s = o["stations"].get(k)
        vals = [(i, v) for i, v in enumerate((s or {}).get("v", [])) if v is not None]
        if vals:
            i, cm = vals[-1]
            try:   # a broken station entry must not stop the whole site from being built
                t = datetime.fromisoformat(s["t0"].replace("Z", "+00:00")) + timedelta(hours=i * s["dt"])
                fresh = now - t <= timedelta(hours=36)
            except (KeyError, TypeError, ValueError):
                continue
            if fresh:
                return s["n"], s.get("a"), cm, t.date()
    return None


E = html.escape
T = lambda lang, sv, en: sv if lang == "sv" else en
country = lambda r, lang: r["country"] if lang == "sv" else CC_EN.get(r["country"], r["country"])


def head(p, lang, title, desc, path, alt, ld=None):
    """Title, description, canonical address, the other language and data for sharing and search engines."""
    url = SITE + path
    tags = [f'<link rel="canonical" href="{url}">']
    for l, pth in alt.items():
        tags.append(f'<link rel="alternate" hreflang="{l}" href="{SITE + pth}">')
    tags += [f'<meta property="og:type" content="website">', f'<meta property="og:site_name" content="Yuki Report">',
             f'<meta property="og:title" content="{E(title)}">', f'<meta property="og:description" content="{E(desc)}">',
             f'<meta property="og:url" content="{url}">', f'<meta property="og:image" content="{SITE}/icons/icon-512.png">',
             f'<meta property="og:locale" content="{"sv_SE" if lang == "sv" else "en_GB"}">', '<meta name="twitter:card" content="summary">']
    if ld:
        tags.append('<script type="application/ld+json">' + json.dumps(ld, ensure_ascii=False) + "</script>")
    p = re.sub(r"<title>.*?</title>", f"<title>{E(title)}</title>", p, count=1)
    p = re.sub(r'<meta name="description" content="[^"]*">', f'<meta name="description" content="{E(desc)}">\n' + "\n".join(tags), p, count=1)
    p = p.replace('<html lang="sv">', f'<html lang="{lang}">', 1)
    if lang == "en":   # the menu button has a name before the app starts (the app sets it again)
        p = p.replace('id="menubtn" class="menubtn" aria-label="Inställningar"', 'id="menubtn" class="menubtn" aria-label="Settings"', 1)
    return p


def with_app(p, inner):
    return p.replace('<main id="app"></main>', f'<main id="app"><div class="pre">{inner}</div></main>', 1)


def resort_list(lang, only=None):
    """Links to every resort (or the ones in `only`), by area, country and region."""
    out_ = []
    for a, (sv, en) in AREA.items():
        rs = [r for r in resorts if r["area"] == a and (only is None or r in only)]
        if not rs:
            continue
        out_.append(f"<h2>{E(T(lang, sv, en))}</h2>")
        for c in dict.fromkeys(r["country"] for r in rs):
            cr = [r for r in rs if r["country"] == c]
            if a != "japan":
                out_.append(f"<h3>{E(country(cr[0], lang))}</h3>")
            for reg in dict.fromkeys(r["region"] for r in cr):
                links = " · ".join(f'<a href="/{lang}/{r["id"]}/">{E(r["name"])}</a>' for r in cr if r["region"] == reg)
                out_.append(f"<p><b>{E(reg)}</b>: {links}</p>")
    return "\n".join(out_)


urls = []   # (path, {lang: path}) for the sitemap

# --- Start pages ---
START = {
    "sv": ("Yuki Report – snörapport, puder och lavinprognos för skidåkare",
           "Snöprognos timme för timme, puder, lavinläge, uppmätt snö och webbkameror för skidorter i Japan, Skandinavien, Alperna och Nordamerika."),
    "en": ("Yuki Report – snow forecast, powder and avalanche conditions for skiers",
           "Hour-by-hour snow forecasts, powder, avalanche conditions, measured snow and webcams for ski resorts in Japan, Scandinavia, the Alps and North America."),
}
alt_start = {"sv": "/sv/", "en": "/en/", "x-default": "/"}
for lang, (title, desc) in START.items():
    p = head(page, lang, title, desc, f"/{lang}/", alt_start)
    p = with_app(p, f"<h1>{E(title)}</h1><p>{E(desc)}</p>\n{resort_list(lang)}")
    os.makedirs(os.path.join(out, lang), exist_ok=True)
    open(os.path.join(out, lang, "index.html"), "w", encoding="utf-8").write(p)
urls.append(("/", alt_start))
# The root picks the language in the browser, as before; for search engines it is the default for both
p = head(page, "sv", START["sv"][0], START["sv"][1], "/", alt_start)
p = with_app(p, f"<h1>Yuki Report</h1><p>{E(START['sv'][1])}</p><p>{E(START['en'][1])}</p>"
                f'<p><a href="/sv/">Svenska</a> · <a href="/en/">English</a></p>')
open(os.path.join(out, "index.html"), "w", encoding="utf-8").write(p)

# --- One page per resort and language ---
for r in resorts:
    alt = {"sv": f"/sv/{r['id']}/", "en": f"/en/{r['id']}/", "x-default": f"/en/{r['id']}/"}
    om_alt = {"sv": f"/sv/{r['id']}/om/", "en": f"/en/{r['id']}/om/", "x-default": f"/en/{r['id']}/om/"}
    om_rich = bool(about_text(r, "sv")) or (r["area"] != "japan" and r["id"] in climate.get("resorts", {}))
    sn, dp, ncam = snow_numbers(r), depth(r), len(cams[r["area"]].get("resorts", {}).get(r["id"], []))
    mid = round((r["base"] + r["top"]) / 2)
    same = [x for x in resorts if x["region"] == r["region"] and x["id"] != r["id"]]
    tour, snow_avg = r.get("kind") == "tour", r["area"] in ("scandinavia", "alps")
    for lang in ("sv", "en"):
        place = f"{r['region']}, {country(r, lang)}" if r["area"] != "japan" else f"{r['region']}, Japan"
        if tour:
            title = T(lang, f"{r['name']} topptur: snödjup, snöprognos och lavinläge | Yuki Report",
                      f"{r['name']} ski tour: snow depth, forecast and avalanche conditions | Yuki Report")
        elif r["id"] in fnugg:
            title = T(lang, f"{r['name']}: snödjup, öppna backar och snöprognos | Yuki Report",
                      f"{r['name']} snow report: snow depth, open slopes and forecast | Yuki Report")
        else:
            title = T(lang, f"{r['name']}: snödjup, snörapport och snöprognos | Yuki Report",
                      f"{r['name']} snow report: snow depth and forecast | Yuki Report")
        snow_txt = ""
        if sn:
            snow_txt = T(lang, f"{sn[0]} cm nysnö väntas de kommande 3 dygnen på {mid} m, och {sn[1]} cm har fallit de senaste 3 dygnen.",
                         f"{sn[0]} cm of new snow is expected over the next 3 days at {mid} m, and {sn[1]} cm has fallen in the last 3 days.")
        right_now = now_lines(r, lang)
        # The numbers go first in the description, as search results cut it off
        lead = " ".join(right_now[:2]) + " " if right_now else ""
        desc = T(lang, f"{r['name']} ({place}) snörapport. " + lead + (snow_txt + " " if snow_txt else "")
                 + "Snöprognos timme för timme, lavinläge och webbkameror.",
                 f"{r['name']} ({place}) snow report. " + lead + (snow_txt + " " if snow_txt else "")
                 + "Hour-by-hour snow forecast, avalanche conditions and webcams.")
        ld = {"@context": "https://schema.org", "@type": "Mountain" if r.get("kind") == "tour" else "SkiResort", "name": r["name"], "url": SITE + alt[lang],
              "geo": {"@type": "GeoCoordinates", "latitude": r["lat"], "longitude": r["lon"]},
              "address": {"@type": "PostalAddress", "addressRegion": r["region"], "addressCountry": CC_ISO.get(r["country"], "JP")}}
        p = head(page, lang, title, desc, alt[lang], alt, ld)
        parts = [f"<h1>{E(r['name'])}{(' ' + E(r['jp'])) if r.get('jp') else ''}</h1>",
                 f"<p>{E(place)} · " + (f"{T(lang, 'topptur', 'ski touring')} · start {r['base']} m" if r.get("kind") == "tour" else f"{T(lang, 'dal', 'base')} {r['base']} m")
                 + f" · {T(lang, 'topp', 'top')} {r['top']} m</p>"]
        credit = (f'<p>{E(T(lang, "Backar, liftar och snödjup i pisten", "Pistes, lifts and piste snow depth"))}: '
                  f'<a href="https://fnugg.no{E(fnugg[r["id"]].get("path") or "/")}">fnugg.no</a></p>') if r["id"] in fnugg else ""
        if right_now or snow_txt:
            parts.append(f"<h2>{E(T(lang, r['name'] + ' snörapport just nu', r['name'] + ' snow report right now'))}</h2>"
                         + "".join(f"<p>{E(t)}</p>" for t in right_now + ([snow_txt] if snow_txt else [])) + credit)
        if ncam:
            parts.append("<p>" + E(T(lang, f"{ncam} webbkameror vid backen." if ncam > 1 else "En webbkamera vid backen.",
                                     f"{ncam} webcams at the slopes." if ncam > 1 else "One webcam at the slopes.")) + "</p>")
        # The facts are short here; the whole text is on the page of its own, /<lang>/<id>/om/
        ab = about_text(r, lang)
        parts.append(f"<h2>{E(T(lang, 'Fakta om ' + r['name'], r['name'] + ' facts'))}</h2>"
                     + "".join(f"<p>{E(t)}</p>" for t in about_facts(r, lang))
                     + f'<p><a href="{om_alt[lang]}">{E(T(lang, "Mer om " + r["name"] + ": fallhöjd, liftar och fakta", "More about " + r["name"] + ": vertical drop, lifts and facts"))}</a></p>')
        parts.append(nearby_html(r, lang))
        parts.append("<p>" + E(T(lang, f"Yuki Report visar snöprognosen för {r['name']} timme för timme, snötyp och puderdagar, vad vädermodellerna säger, lavinläget, snödjupet och en karta med liftar och parkering.",
                                 f"Yuki Report shows the snow forecast for {r['name']} hour by hour, snow type and powder days, what the weather models say, the avalanche conditions, the snow depth and a map with lifts and parking.")) + "</p>")
        if same:
            parts.append(f"<h2>{E(T(lang, 'Fler orter i ' + r['region'], 'More resorts in ' + r['region']))}</h2><p>"
                         + " · ".join(f'<a href="/{lang}/{x["id"]}/">{E(x["name"])}</a>' for x in same) + "</p>")
        parts.append(f'<p><a href="/{lang}/">{E(T(lang, "Alla skidorter", "All ski resorts"))}</a> · '
                     f'<a href="{alt["en" if lang == "sv" else "sv"]}">{"English" if lang == "sv" else "Svenska"}</a></p>')
        p = with_app(p, "\n".join(parts))
        os.makedirs(os.path.join(out, lang, r["id"]), exist_ok=True)
        open(os.path.join(out, lang, r["id"], "index.html"), "w", encoding="utf-8").write(p)
        # The page of its own: Om orten at /<lang>/<id>/om/ (the app opens the tab from that address). It goes in the
        # sitemap only when there is something of its own on it (a text, or the snow average); else noindex.
        facts = about_facts(r, lang)
        if tour:
            om_title = T(lang, f"Om {r['name']}: höjdmeter, säsong och snö | Yuki Report", f"About {r['name']}: climb, season and snowfall | Yuki Report")
        elif snow_avg:
            om_title = T(lang, f"Om {r['name']}: fallhöjd, liftar och snö per säsong | Yuki Report",
                         f"About {r['name']}: vertical drop, lifts and snowfall | Yuki Report")
        else:
            om_title = T(lang, f"Om {r['name']}: fallhöjd, liftar och fakta | Yuki Report", f"About {r['name']}: vertical drop, lifts and facts | Yuki Report")
        om_desc = " ".join(facts)[:290].rsplit(" ", 1)[0] if facts else om_title
        po = head(page, lang, om_title, om_desc, om_alt[lang], om_alt)
        if not om_rich:
            po = po.replace("<title>", '<meta name="robots" content="noindex, follow">\n<title>', 1)
        om_parts = [f"<h1>{E(T(lang, 'Om ' + r['name'], 'About ' + r['name']))}</h1><p>{E(place)}</p>"]
        om_parts += [f"<p>{E(t)}</p>" for t in facts + month_snow(r, lang)]
        if right_now:
            om_parts.append(f"<h2>{E(T(lang, r['name'] + ' just nu', r['name'] + ' right now'))}</h2>"
                            + "".join(f"<p>{E(t)}</p>" for t in right_now) + credit)
        om_parts += [f"<h2>{E(h)}</h2>" + "".join(f"<p>{E(t)}</p>" for t in ps) for h, ps in ab]
        om_parts.append(nearby_html(r, lang))
        om_parts.append(f'<p><a href="{alt[lang]}">{E(T(lang, r["name"] + " snörapport och snöprognos", r["name"] + " snow report and forecast"))}</a> · '
                        f'<a href="{om_alt["en" if lang == "sv" else "sv"]}">{"English" if lang == "sv" else "Svenska"}</a></p>')
        os.makedirs(os.path.join(out, lang, r["id"], "om"), exist_ok=True)
        open(os.path.join(out, lang, r["id"], "om", "index.html"), "w", encoding="utf-8").write(with_app(po, "\n".join(om_parts)))
    urls.append((alt["sv"], alt))
    urls.append((alt["en"], alt))
    if om_rich:
        urls.append((om_alt["sv"], om_alt))
        urls.append((om_alt["en"], om_alt))
urls += [("/sv/", alt_start), ("/en/", alt_start)]

# An unknown address gets the app, which shows the start page (GitHub Pages answers 404 with this file)
shutil.copy(os.path.join(out, "index.html"), os.path.join(out, "404.html"))

# --- Sitemap and robots.txt ---
sm = ['<?xml version="1.0" encoding="UTF-8"?>',
      '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:xhtml="http://www.w3.org/1999/xhtml">']
for path, alt in urls:
    sm.append(f"<url><loc>{SITE + path}</loc><lastmod>{today}</lastmod>"
              + "".join(f'<xhtml:link rel="alternate" hreflang="{l}" href="{SITE + p_}"/>' for l, p_ in alt.items()) + "</url>")
sm.append("</urlset>")
open(os.path.join(out, "sitemap.xml"), "w").write("\n".join(sm) + "\n")
open(os.path.join(out, "robots.txt"), "w").write(f"User-agent: *\nAllow: /\n\nSitemap: {SITE}/sitemap.xml\n")
print(f"built {len(resorts)} resorts x 2 languages, {len(urls)} URLs in the sitemap", file=sys.stderr)
