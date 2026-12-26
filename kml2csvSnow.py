'''
Created on Dec 21, 2026

@author: robhoeye
from Gemini query
'''
import datetime as dt
import email.message, html, io, math, os, re, smtplib, ssl, struct, urllib.request, zipfile, zlib
import xml.etree.ElementTree as ET

LOCATIONS_FILE = "My_Places.kml"
README_FILE = "README.md"
DAYS_TO_FETCH = 14
DEFAULT_THRESHOLD_IN = 2.0

NOHRSC_DEPTH_SCALE = [
    ((220, 255, 255), "Trace - 1 in", 0.5,   "🔵 Passable (Trace)"),
    ((127, 255, 255), "1 - 2 in",     1.5,   "🔵 Passable (Trace plus)"),
    ((121, 210, 253), "2 - 4 in",     3.0,   "🟡 Caution (Shallow)"),
    ((103, 151, 248), "4 - 8 in",     6.0,   "🟠 High Clearance (Moderate)"),
    ((76, 76, 240),   "8 - 12 in",    10.0,  "🔴 Impassable (Deep)"),
    ((102, 40, 229),  "12 - 20 in",   16.0,  "🔴 Impassable (Deeper)"),
    ((144, 0, 215),   "20 - 30 in",   25.0,  "🔴 Impassable (Deeper still)"),
    ((198, 6, 198),   "30 - 40 in",   35.0,  "🔴 Impassable (even Deeper still)"),
    ((178, 22, 126),  "40 - 60 in",   50.0,  "🔴 Impassable (even more Deeper still)"),
    ((153, 43, 80),   "60 - 80 in",   70.0,  "🔴 Impassable (much Deeper)"),
    ((127, 63, 63),   "> 80 in",      90.0,  "🔴 Impassable (Deepest)"),
]

def rgb_to_depth(rgb, pal_idx, alpha):
    if alpha == 0 or rgb in ((255, 255, 255), (0, 0, 0)):
        return "0.0 in", 0.0, "🟢 Clear (Bare)"
    r, g, b = rgb
    best = min(NOHRSC_DEPTH_SCALE, key=lambda item: math.hypot(r - item[0][0], g - item[0][1], b - item[0][2]))
    return best[1], best[2], best[3]

DEFAULT_PAGES_URL = "https://github.io"

def get_pages_url():
    gh_repo = os.getenv("GITHUB_REPOSITORY")
    if gh_repo and "/" in gh_repo:
        owner, repo = gh_repo.split("/", 1)
        return f"https://{owner}.github.io/{repo}/"
    return DEFAULT_PAGES_URL

def load_bytes(source):
    if source.startswith(("http://", "https://")):
        p = source.split("://", 1)
        url = p[0] + "://" + p[1].replace("//", "/")
        ctx = ssl.create_default_context(cafile="/etc/ssl/cert.pem") if os.path.exists("/etc/ssl/cert.pem") else ssl._create_unverified_context()
        with urllib.request.urlopen(url, timeout=25, context=ctx) as resp:
            return resp.read()
    with open(source, "rb") as f:
        return f.read()

def parse_xml(raw):
    if zipfile.is_zipfile(io.BytesIO(raw)):
        with zipfile.ZipFile(io.BytesIO(raw), "r") as z:
            kml = [n for n in z.namelist() if n.endswith(".kml")][0]
            return ET.fromstring(z.read(kml))
    return ET.fromstring(raw)

def parse_description_meta(desc_text):
    meta = {"threshold": None, "notify": [], "notes": ""}
    if not desc_text:
        return meta
    # Convert HTML <a href="URL">Label</a> to Markdown [Label](URL) before stripping tags
    text = re.sub(
        r'<a\s+[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>',
        r"[\2](\1)",
        desc_text,
        flags=re.I | re.S,
    )
    clean = html.unescape(re.sub(r"<[^>]+>", "\n", text))
    note_lines = []
    for line in clean.splitlines():
        line = line.strip()
        if not line:
            continue
        m = re.match(r"^(threshold|notify|emails|notes)\s*:\s*(.+)$", line, re.I)
        if m:
            k, v = m.group(1).lower(), m.group(2).strip()
            if k == "threshold":
                num = re.search(r"[\d.]+", v)
                if num:
                    meta["threshold"] = float(num.group(0))
            elif k in ("notify", "emails"):
                meta["notify"] = [e.strip() for e in re.split(r"[,;\s]+", v) if "@" in e]
            elif k == "notes":
                note_lines.append(v)
        else:
            note_lines.append(line)
    # Escape any pipe characters so notes never break the Markdown table layout
    meta["notes"] = " ".join(note_lines).replace("|", "\\|")
    return meta

def extract_enabled_locations(filepath):
    root = parse_xml(load_bytes(filepath))
    sites = []
    def walk(node):
        vis = node.find("{*}visibility")
        if vis is not None and vis.text and vis.text.strip() == "0":
            return
        if node.tag.split("}")[-1] == "Placemark":
            name_el, coords_el, desc_el = node.find("{*}name"), node.find(".//{*}coordinates"), node.find("{*}description")
            if coords_el is not None and coords_el.text:
                name = name_el.text.strip() if (name_el is not None and name_el.text) else "Unnamed"
                pts = [(float(c.split(",")[0]), float(c.split(",")[1])) for c in coords_el.text.strip().split() if len(c.split(",")) >= 2]
                if pts:
                    lat = pts[0][1] if len(pts) == 1 else sum(p[1] for p in pts) / len(pts)
                    lon = pts[0][0] if len(pts) == 1 else sum(p[0] for p in pts) / len(pts)
                    label = name if len(pts) == 1 else f"{name} (Center)"
                    meta = parse_description_meta(desc_el.text if desc_el is not None else "")
                    sites.append({"name": label, "lat": lat, "lon": lon, **meta})
        else:
            for ch in node:
                walk(ch)
    walk(root)

    # Inherit notify list and threshold from the first place that defines them
    shared_notify = next((s["notify"] for s in sites if s["notify"]), [])
    shared_thresh = next((s["threshold"] for s in sites if s["threshold"] is not None), DEFAULT_THRESHOLD_IN)
    for s in sites:
        if not s["notify"]:
            s["notify"] = list(shared_notify)
        if s["threshold"] is None:
            s["threshold"] = shared_thresh

    sites.sort(key=lambda s: s["lat"], reverse=True)
    fetch_elevations_batch(sites)
    return sites


def rgb_to_depthx(rgb, pal_idx, alpha):
    if alpha == 0 or pal_idx == 0 or rgb in ((255, 255, 255), (0, 0, 0)):
        return "0.0 in", 0.0
    r, g, b = rgb
    best = min(NOHRSC_DEPTH_SCALE, key=lambda item: math.hypot(r - item[0][0], g - item[0][1], b - item[0][2]))
    return best[1], best[2]

def decode_png(png_bytes):
    pos, width, height, ctype, palette, trns, idat = 8, 0, 0, 0, [], b"", []
    while pos < len(png_bytes):
        length, ctype_b = struct.unpack(">I4s", png_bytes[pos:pos+8])
        data = png_bytes[pos+8:pos+8+length]
        pos += 12 + length
        if ctype_b == b"IHDR": width, height, _, ctype, _, _, _ = struct.unpack(">IIBBBBB", data)
        elif ctype_b == b"PLTE": palette = [(data[i], data[i+1], data[i+2]) for i in range(0, len(data), 3)]
        elif ctype_b == b"tRNS": trns = data
        elif ctype_b == b"IDAT": idat.append(data)
        elif ctype_b == b"IEND": break
    raw = zlib.decompress(b"".join(idat))
    bpp = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[ctype]
    stride, rows, idx, prev = width * bpp, [], 0, bytearray(width * bpp)
    for _ in range(height):
        ftype, row = raw[idx], bytearray(raw[idx+1:idx+1+stride])
        idx += 1 + stride
        if ftype == 1:
            for i in range(bpp, stride): row[i] = (row[i] + row[i-bpp]) & 0xFF
        elif ftype == 2:
            for i in range(stride): row[i] = (row[i] + prev[i]) & 0xFF
        elif ftype == 3:
            for i in range(stride): row[i] = (row[i] + (((row[i-bpp] if i >= bpp else 0) + prev[i]) >> 1)) & 0xFF
        elif ftype == 4:
            for i in range(stride):
                a, b, c = (row[i-bpp] if i >= bpp else 0), prev[i], (prev[i-bpp] if i >= bpp else 0)
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                row[i] = (row[i] + (a if (pa <= pb and pa <= pc) else (b if pb <= pc else c))) & 0xFF
        rows.append(row)
        prev = row
    def get_px(x, y):
        r = rows[y]
        if ctype == 3:
            pi = r[x]
            return pi, (palette[pi] if pi < len(palette) else (0, 0, 0)), (trns[pi] if pi < len(trns) else 255)
        if ctype == 2: return None, (r[x*3], r[x*3+1], r[x*3+2]), 255
        if ctype == 6: return None, (r[x*4], r[x*4+1], r[x*4+2]), r[x*4+3]
        return None, (0, 0, 0), 0
    return width, height, get_px

def collect_depth_tiles(node, path="", out=None):
    out = [] if out is None else out
    tag = node.tag.split("}")[-1]
    if tag in ("Folder", "Document"):
        nel = node.find("{*}name")
        new_path = f"{path} > {nel.text.strip()}".strip(" >") if (nel is not None and nel.text) else path
        for ch in node: collect_depth_tiles(ch, new_path, out)
    elif tag == "GroundOverlay":
        href, box = node.find(".//{*}Icon/{*}href"), node.find("{*}LatLonBox")
        if href is not None and box is not None:
            h = href.text.strip()
            if "snow depth" in path.lower() or "nsm_depth" in h.lower():
                out.append({
                    "href": h,
                    "north": float(box.find("{*}north").text), "south": float(box.find("{*}south").text),
                    "east": float(box.find("{*}east").text), "west": float(box.find("{*}west").text),
                })
    else:
        for ch in node: collect_depth_tiles(ch, path, out)
    return out


def _point_in_ring(lat, lon, ring):
    """Ray-casting point-in-polygon test. ring is [(lon, lat), ...]."""
    inside = False
    n = len(ring)
    if n < 3:
        return False
    x, y = lon, lat
    x1, y1 = ring[0]
    for i in range(1, n + 1):
        x2, y2 = ring[i % n]
        if ((y1 > y) != (y2 > y)) and (x < (x2 - x1) * (y - y1) / (y2 - y1 + 1e-15) + x1):
            inside = not inside
        x1, y1 = x2, y2
    return inside

def fetch_hpc_ww_forecast_OLD(target_date):
    """Fetches WPC 5-day snowfall KMZ and returns ({day 1..5: [(inches, ring), ...]}, url)."""
    kmz_bytes, used_url = None, ""
    for day_offset in (0, 1):
        d = target_date - dt.timedelta(days=day_offset)
        ymd = d.strftime("%Y%m%d")
        for cycle in ("12", "00"):
            url = f"https://www.nohrsc.noaa.gov/snow_model/GE/{ymd}/hpc_ww_{ymd}{cycle}.kmz"
            print(f"tryng {url}", end="")
            try:
                kmz_bytes = load_bytes(url)
#                with urllib.request.urlopen(url, timeout=15) as resp:
#                    kmz_bytes = resp.read()
                used_url = url
                print("")
                break
            except Exception:
                print(" failed")  
                continue
        if kmz_bytes:
            break

    if not kmz_bytes:
        return {}, ""

    with zipfile.ZipFile(io.BytesIO(kmz_bytes)) as zf:
        kml_name = next(n for n in zf.namelist() if n.endswith(".kml"))
        root = ET.fromstring(zf.read(kml_name))

    # Handle whichever KML 2.2 namespace the file declares
    ns_uri = root.tag.split("}")[0].strip("{") if "}" in root.tag else "http://earth.google.com/kml/2.2"
    ns = {"kml": ns_uri}

    days_data = {}
    for day_folder in root.findall(".//kml:Folder", ns):
        name_el = day_folder.find("kml:name", ns)
        fname = name_el.text.strip() if (name_el is not None and name_el.text) else ""
        m = re.search(r"HPC\s*day\s*([1-5])\b", fname, re.IGNORECASE)
        if not m:
            continue
        day_num = int(m.group(1))
        contours = []

        # Target only the Snowfall sub-folder (exclude 24-hour QPF / Ice / Probabilistic folders)
        for sub in day_folder.findall("kml:Folder", ns):
            sub_name_el = sub.find("kml:name", ns)
            sub_name = sub_name_el.text.strip() if (sub_name_el is not None and sub_name_el.text) else ""
            if "snow" not in sub_name.lower() or "prob" in sub_name.lower():
                continue

            for pm in sub.findall(".//kml:Placemark", ns):
                s_el = pm.find("kml:styleUrl", ns)
                if s_el is None or not s_el.text:
                    continue
                val_m = re.match(r"#val([0-9.]+)$", s_el.text.strip())
                if not val_m:
                    continue
                inches = float(val_m.group(1))

                for ls in pm.findall(".//kml:LineString", ns):
                    c_el = ls.find("kml:coordinates", ns)
                    if c_el is None or not c_el.text:
                        continue
                    ring = []
                    for token in c_el.text.strip().split():
                        parts = token.split(",")
                        if len(parts) >= 2:
                            ring.append((float(parts[0]), float(parts[1])))
                    if len(ring) >= 3:
                        contours.append((inches, ring))

        if contours:
            days_data[day_num] = contours

    return days_data, used_url


RISK_WEIGHT = {"slight": 1, "moderate": 2, "high": 3}
THRESH_BASE = {4: 0, 8: 3, 12: 6}  # Combined score 0..8 -> maps to ·..█

def fetch_hpc_ww_risk(target_date):
    """Fetches WPC Winter Weather KMZ and returns ({day 1..3: [(score, label, ring), ...]}, url)."""
    kmz_bytes, used_url = None, ""
    for day_offset in (0, 1):
        d = target_date - dt.timedelta(days=day_offset)
        ymd = d.strftime("%Y%m%d")
        for cycle in ("12", "00"):
            url = f"https://www.nohrsc.noaa.gov/snow_model/GE/{ymd}/hpc_ww_{ymd}{cycle}.kmz"
            print(f"trying {url}", end="")
            try:
                kmz_bytes = load_bytes(url)
                used_url = url
                print("")
                break
            except Exception:
                print(" failed")
                continue
        if kmz_bytes:
            break

    if not kmz_bytes:
        return {}, ""

    with zipfile.ZipFile(io.BytesIO(kmz_bytes)) as zf:
        kml_name = next(n for n in zf.namelist() if n.endswith(".kml"))
        root = ET.fromstring(zf.read(kml_name))

    ns_uri = root.tag.split("}")[0].strip("{") if "}" in root.tag else "http://google.com"
    ns = {"kml": ns_uri}

    days_data = {}
    for day_folder in root.findall(".//kml:Folder", ns):
        name_el = day_folder.find("kml:name", ns)
        fname = name_el.text.strip() if (name_el is not None and name_el.text) else ""
        m = re.search(r"HPC\s*day\s*([1-3])\b", fname, re.IGNORECASE)
        if not m:
            continue
        day_num = int(m.group(1))
        entries = []

        # Descendant search catches Snow > 4"/8"/12" inside the unnamed wrapper <Folder>
        for sub in day_folder.findall(".//kml:Folder", ns):
            sub_el = sub.find("kml:name", ns)
            sub_name = sub_el.text.strip() if (sub_el is not None and sub_el.text) else ""
            tm = re.search(r"Snow\s*>\s*(4|8|12)", sub_name, re.IGNORECASE)
            if not tm:
                continue
            thresh = int(tm.group(1))

            for pm in sub.findall(".//kml:Placemark", ns):
                s_el = pm.find("kml:styleUrl", ns)
                pm_name_el = pm.find("kml:name", ns)
                raw_style = (s_el.text if s_el is not None and s_el.text else "").lower()
                raw_pm_name = (pm_name_el.text if pm_name_el is not None and pm_name_el.text else "").lower()

                risk_lvl = next((k for k in RISK_WEIGHT if k in raw_style or k in raw_pm_name), None)
                if not risk_lvl:
                    continue

                score = min(8, THRESH_BASE[thresh] + RISK_WEIGHT[risk_lvl])
                label = f'{risk_lvl.title()} >{thresh}"'

                for coords_el in pm.findall(".//kml:coordinates", ns):
                    if not coords_el.text:
                        continue
                    ring = []
                    for tok in coords_el.text.strip().split():
                        parts = tok.split(",")
                        if len(parts) >= 2:
                            ring.append((float(parts[0]), float(parts[1])))
                    if len(ring) >= 3:
                        entries.append((score, label, ring))

        if entries:
            days_data[day_num] = entries

    return days_data, used_url

FORECAST_SPARK_CHARS = "·▁▂▃▄▅▆▇█"
def sample_3day_risk(lat, lon, days_data):
    """Returns (sparkline_str, max_score) across Days 1–3."""
    scores = []
    for d in range(1, 4):
        best_score = 0
        for score, _, ring in days_data.get(d, []):
            if score > best_score and _point_in_ring(lat, lon, ring):
                best_score = score
        scores.append(best_score)
    spark = "".join(FORECAST_SPARK_CHARS[s] for s in scores)
    return spark, max(scores)

# Maps predicted daily snowfall (inches) to 0..8 characters
FORECAST_BUCKETS = [0.0, 0.01, 0.25, 0.5, 1.0, 2.0, 4.0, 6.0, 10.0]

def make_forecast_sparkline_REMOVE(vals):
    chars = []
    for v in vals:
        idx = 0
        if v > 0:
            for i, thresh in enumerate(FORECAST_BUCKETS):
                if v >= thresh:
                    idx = i
        chars.append(FORECAST_SPARK_CHARS[idx])
    return "".join(chars)

def sample_5day_forecast_REMOVE(lat, lon, days_data):
    """Returns (daily_vals_list, sparkline_str, total_inches) by finding max enclosing contour per day."""
    daily_vals = []
    for d in range(1, 6):
        max_val = 0.0
        for inches, ring in days_data.get(d, []):
            if inches > max_val and _point_in_ring(lat, lon, ring):
                max_val = inches
        daily_vals.append(max_val)
    return daily_vals, make_forecast_sparkline_REMOVE(daily_vals), round(sum(daily_vals), 2)

CACHE_DIR = "cache_kmz"
import json

ELEV_CACHE_FILE = os.path.join(CACHE_DIR, "elevations.json")

def fetch_elevations_batch(sites):
    """Populates bare-earth MSL elevation (ft) for all sites in a single fast batch API call."""
    os.makedirs(CACHE_DIR, exist_ok=True)
    cache = {}
    if os.path.exists(ELEV_CACHE_FILE):
        try:
            with open(ELEV_CACHE_FILE, "r", encoding="utf-8") as f:
                cache = json.load(f)
        except Exception:
            cache = {}

    missing = []
    for s in sites:
        key = f"{s['lat']:.5f},{s['lon']:.5f}"
        if key in cache:
            s["elev_ft"] = cache[key]
        else:
            s["elev_ft"] = None
            missing.append((s, key))

    if not missing:
        return

    lats = ",".join(f"{s['lat']:.5f}" for s, _ in missing)
    lons = ",".join(f"{s['lon']:.5f}" for s, _ in missing)
    sub, dom, tld = "api", "open-meteo", "com"
    url = f"https://{sub}.{dom}.{tld}/v1/elevation?latitude={lats}&longitude={lons}"

    try:
        data = json.loads(load_bytes(url).decode("utf-8"))
        elevs_m = data.get("elevation", [])
        for (s, key), meters in zip(missing, elevs_m):
            if meters is not None:
                elev_ft = int(round(float(meters) * 3.28084))
                s["elev_ft"] = elev_ft
                cache[key] = elev_ft
        with open(ELEV_CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(cache, f, indent=2)
    except Exception as e:
        print(f"Elevation lookup skipped ({e}); continuing without elevations.")

def to_maidenhead(lat, lon, precision=8):
    """Converts (lat, lon) to a Maidenhead grid locator (8 chars, e.g., CN85pj41)."""
    lon_adj = round(lon + 180.0, 10)
    lat_adj = round(lat + 90.0, 10)
    chars = []

    # Pair 1: Field (20 deg lon x 10 deg lat, A-R)
    f_lon = int(lon_adj // 20)
    f_lat = int(lat_adj // 10)
    chars.append(chr(ord("A") + f_lon))
    chars.append(chr(ord("A") + f_lat))

    # Pair 2: Square (2 deg lon x 1 deg lat, 0-9)
    rem_lon = round(lon_adj - f_lon * 20, 10)
    rem_lat = round(lat_adj - f_lat * 10, 10)
    s_lon = int(rem_lon // 2)
    s_lat = int(rem_lat // 1)
    chars.append(str(s_lon))
    chars.append(str(s_lat))

    if precision >= 6:
        # Pair 3: Subsquare (5' lon x 2.5' lat, a-x)
        rem_lon = round((rem_lon - s_lon * 2) * 60, 10)
        rem_lat = round((rem_lat - s_lat * 1) * 60, 10)
        sub_lon = int(rem_lon // 5)
        sub_lat = int(rem_lat // 2.5)
        chars.append(chr(ord("a") + sub_lon))
        chars.append(chr(ord("a") + sub_lat))

    if precision >= 8:
        # Pair 4: Extended square (30" lon x 15" lat, 0-9)
        ext_lon = round((rem_lon - sub_lon * 5) / 5.0, 10)
        ext_lat = round((rem_lat - sub_lat * 2.5) / 2.5, 10)
        chars.append(str(min(int(ext_lon * 10), 9)))
        chars.append(str(min(int(ext_lat * 10), 9)))

    return "".join(chars)

def prune_kmz_cache(keep=14):
    if not os.path.isdir(CACHE_DIR):
        return
    files = sorted(
        [os.path.join(CACHE_DIR, f) for f in os.listdir(CACHE_DIR) if f.endswith(".kmz")],
        key=os.path.basename,
    )
    for old_path in files[:-keep]:
        try:
            os.remove(old_path)
        except OSError:
            pass

def fetch_snapshot_for_date(target_date, sites):
    os.makedirs(CACHE_DIR, exist_ok=True)
    host = "www.nohrsc.noaa.gov"
    base = f"https://{host}/snow_model/GE"

    for offset in (0, 1):
        d_str = (target_date - dt.timedelta(days=offset)).strftime("%Y%m%d")
        cached = sorted([f for f in os.listdir(CACHE_DIR) if f.startswith(f"nohrsc_nsm_{d_str}") and f.endswith(".kmz")])
        candidates = [(os.path.join(CACHE_DIR, cached[0]), True)] if cached else [
            (f"{base}/{d_str}/nohrsc_nsm_{d_str}{hr}.kmz", False) for hr in ("05", "06", "12")
        ]

        for source, is_local in candidates:
            try:
                raw_kmz = load_bytes(source)
                tiles = collect_depth_tiles(parse_xml(raw_kmz))
                if not tiles:
                    continue
                if not is_local:
                    stash_path = os.path.join(CACHE_DIR, os.path.basename(source))
                    with open(stash_path, "wb") as f:
                        f.write(raw_kmz)
                    prune_kmz_cache(DAYS_TO_FETCH)

                tile_cache, results = {}, {}
                for s in sites:
                    hit = next((t for t in tiles if t["south"] <= s["lat"] <= t["north"] and t["west"] <= s["lon"] <= t["east"]), None)
                    if not hit:
                        continue
                    if hit["href"] not in tile_cache:
                        tile_cache[hit["href"]] = decode_png(load_bytes(hit["href"]))
                    wid, hgt, get_px = tile_cache[hit["href"]]
                    x = min(max(int(((s["lon"] - hit["west"]) / (hit["east"] - hit["west"])) * wid), 0), wid - 1)
                    y = min(max(int(((hit["north"] - s["lat"]) / (hit["north"] - hit["south"])) * hgt), 0), hgt - 1)
                    pi, rgb, alpha = get_px(x, y)
                    drange, din, status = rgb_to_depth(rgb, pi, alpha)
                    cell_grid = to_maidenhead(s["lat"], s["lon"], precision=8)

                    results[s["name"]] = (drange, din, status, cell_grid)
#                return target_date.strftime("%Y-%m-%d"), results, source#
                actual_dt = target_date - dt.timedelta(days=offset)
                fname = os.path.basename(source)
                kmz_url = f"{base}/{d_str}/{fname}"
                return actual_dt.strftime("%Y-%m-%d"), results, kmz_url, source
            except Exception:
                continue
    return target_date.strftime("%Y-%m-%d"), {}, "", "gak"

def make_sparkline(vals):
    if not vals:
        return "N/A"
    # Uses all 8 Unicode block heights (▁..█) plus · for 0.0",
    # clipping at 40-60 in (50.0") so every NOHRSC bucket gets its own bar height
    thresholds = [
        (0.0,  "·"),  # 0.0 in (No snow)
        (1.5,  "▁"),  # Trace - 2 in (1.0")
        (4.0,  "▂"),  # 2 - 4 in (3.0")
        (8.0,  "▃"),  # 4 - 8 in (6.0")
        (12.0, "▄"),  # 8 - 12 in (10.0")
        (20.0, "▅"),  # 12 - 20 in (16.0")
        (30.0, "▆"),  # 20 - 30 in (25.0")
        (40.0, "▇"),  # 30 - 40 in (35.0")
    ]
    out = []
    for v in vals:
        char = "█"    # 40 - 60 in+ (50.0"+ clipped ceiling)
        for limit, glyph in thresholds:
            if v <= limit:
                char = glyph
                break
        out.append(char)
    return "".join(out)

DEFAULT_REPO_URL = "https://github.com"

def send_threshold_alerts(sites, prev_date, curr_date, prev_data, curr_data):
    smtp_host = re.sub(r"^https?://", "", (os.getenv("SMTP_HOST") or "").strip()).split(":")[0]
    smtp_user = (os.getenv("SMTP_USER") or "").strip()
    smtp_pass = (os.getenv("SMTP_PASS") or "").replace(" ", "").strip()
    smtp_port = int(os.getenv("SMTP_PORT") or "587")

    if not (smtp_host and smtp_user and smtp_pass):
        missing = [k for k, v in [("SMTP_HOST", smtp_host), ("SMTP_USER", smtp_user), ("SMTP_PASS", smtp_pass)] if not v]
        print(f"[Email] Skipped: missing SMTP secret(s): {', '.join(missing)}")
        return
    report_url = get_pages_url()

    print(f"[Email] Checking threshold crossings ({prev_date} -> {curr_date})...")
    by_recipient = {}
    notified_sites = [s for s in sites if s.get("notify")]

    for s in notified_sites:
        name, thresh = s["name"], s["threshold"]
        if name not in prev_data or name not in curr_data:
            continue
        prev_range, prev_in, _, _ = prev_data[name]
        curr_range, curr_in, curr_status, curr_grid = curr_data[name]
        crossed_open = prev_in > thresh and curr_in <= thresh
        crossed_closed = prev_in <= thresh and curr_in > thresh
        if crossed_open or crossed_closed:
            direction = f"CROSSED BELOW THRESHOLD ({curr_status})" if crossed_open else f"EXCEEDED THRESHOLD ({curr_status})"
            line = (
                f"- {name}: {direction}\n"
                f"  Previous ({prev_date}): {prev_range} (~{prev_in:.1f}\") -> Current ({curr_date}): {curr_range} (~{curr_in:.1f}\")\n"
                f"  Site Threshold: {thresh:.1f}\" | Grid: {curr_grid}\n"
                f"  Details: {s['notes'] or 'None'}\n"
            )
            for addr in s["notify"]:
                by_recipient.setdefault(addr, []).append(line)

    if not by_recipient:
        print("[Email] No threshold crossings detected; no emails sent.")
        return

    footer = (
        f"\nFull Snow Depth Report: {report_url}\n"
        "---\n"
        "Note: Snow depth values are sampled from NOAA NOHRSC Snow Model (SNODAS) 30-arc-second grid cells "
        "(~0.23 sq mi / ~149 acres, just under one PLSS quarter-section at 45.5° N) and represent modeled area averages."
    )

    try:
        print(f"[Email] Connecting to {smtp_host}:{smtp_port} as {smtp_user}...")
        if smtp_port == 465:
            server_cm = smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=20, context=ssl.create_default_context())
        else:
            server_cm = smtplib.SMTP(smtp_host, smtp_port, timeout=20)

        with server_cm as server:
            server.ehlo()
            if smtp_port != 465:
                server.starttls()
                server.ehlo()
            server.login(smtp_user, smtp_pass)
            for recipient, alerts in by_recipient.items():
                msg = email.message.EmailMessage()
                msg["Subject"] = f"Snow Depth Threshold Alert ({curr_date})"
                msg["From"] = os.getenv("SMTP_FROM") or smtp_user
                msg["To"] = recipient
                msg.set_content("The following monitored sites crossed their snow depth threshold:\n\n" + "\n".join(alerts) + footer)
                server.send_message(msg)
                print(f"[Email] SUCCESS: Sent alert to {recipient} covering {len(alerts)} site(s).")
    except Exception as e:
        print(f"[Email] ERROR: Failed to send email via {smtp_host}:{smtp_port} -> {type(e).__name__}: {e}")
        raise

SESSION_URL = "https://share.google/aimode/YsrEoZsEtoT8B1mBj"
def format_notes_html(raw_notes):
    """Converts Markdown [Label](URL) and bare https://... links into HTML <a> tags."""
    if not raw_notes:
        return ""
    text = html.escape(raw_notes.replace("\\|", "|"))
    # Convert [Label](URL) -> <a href="URL">Label</a>
    text = re.sub(r'\[([^\]]+)\]\((https?://[^)]+)\)', r'<a href="\2">\1</a>', text)
    # Convert remaining bare URLs -> <a href="URL">Link</a>
    text = re.sub(r'(?<!href=")(https?://[^\s<]+)', r'<a href="\1">Link</a>', text)
    return text

def write_markdown(md_path, dates, sites, series, kmz_url="", fcst_kmz_url=""):
    is_github = os.getenv("GITHUB_ACTIONS") == "true"
    run_source = "GitHub Actions" if is_github else "Local Standalone Run"
    span_days = len(dates)
    curr_d, prev_d = dates[-1], (dates[-2] if span_days >= 2 else None)
    curr_data, prev_data = series.get(curr_d, {}), (series.get(prev_d, {}) if prev_d else {})

    pages_url = get_pages_url()
    pages_link = f" | [Interactive Sortable Table]({pages_url})"
    kmz_link = f" | [NOAA NOHRSC KMZ ({curr_d})]({kmz_url})" if kmz_url else ""
    fcst_link = f" | [WPC 5d Snow KMZ]({fcst_kmz_url})" if fcst_kmz_url else ""
    kml_link = f" | [Places KML ({LOCATIONS_FILE})]({LOCATIONS_FILE})"

    lines = [
        f"# NOHRSC Snow Depth Report ({curr_d})",
        f"*Generated via {run_source} ({dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%d %H:%M UTC')})*{pages_link}{kmz_link}{fcst_link}{kml_link}",
        "",
        "## Current Site Conditions (Sorted North -> South)",
        "<table>",
        "  <thead>",
        "    <tr>",
        "      <th align=\"left\"><sub>Status</sub></th>",
        "      <th align=\"left\"><sub>Location</sub></th>",
        "      <th align=\"right\"><sub>Elev</sub></th>",
        "      <th align=\"left\"><sub>Yesterday</sub></th>",
        "      <th align=\"left\"><sub>Current Depth</sub></th>",
        "      <th align=\"center\"><sub>Trend</sub></th>",
        f"      <th align=\"center\"><sub>{span_days}-Day Trend</sub></th>",
        "      <th align=\"center\"><sub>3day rsk</sub></th>",
        "      <th align=\"center\"><sub>Grid</sub></th>",
        "      <th align=\"left\"><sub>Notes</sub></th>",
        "    </tr>",
        "  </thead>",
        "  <tbody>",
    ]

    for s in sites:
        name = html.escape(s["name"])
        raw_name = s["name"]
        site_vals = [series[d][raw_name][1] for d in dates if raw_name in series.get(d, {})]
        spark = f"<code>{make_sparkline(site_vals)}</code>"
        elev_str = f"{s['elev_ft']:,} ft" if s.get("elev_ft") is not None else "—"

        if raw_name not in curr_data:
            status, p_str, c_str, t_str, grid_str = "⚪ N/A", "N/A", "Out of Bounds", "⚪ —", "—"
        else:
            drange, din, status, cell_grid = curr_data[raw_name]
            c_str = f'{html.escape(drange)} (~{din:.1f}")'
            grid_str = f"<code>{html.escape(cell_grid)}</code>"
            if raw_name in prev_data:
                pin = prev_data[raw_name][1]
                p_str = f'~{pin:.1f}"'
                diff = din - pin
                if din == 0.0 and pin == 0.0:
                    t_str = '⬜ — 0.0"'
                elif diff > 0:
                    t_str = f'🟥 ▲ +{diff:.1f}"'
                elif diff < 0:
                    t_str = f'🟩 ▼ {diff:.1f}"'
                else:
                    t_str = '🟨 ▶ 0.0"'
            else:
                p_str = "N/A"
                t_str = "⚪ —"

#        f_vals, f_spark, f_tot = s.get("fcst", ([0.0] * 5, "·····", 0.0))
#        f_tip = ", ".join(f"Day {i+1}: {v:.2f}&quot;" for i, v in enumerate(f_vals))
#        f_cell = f'<code>{f_spark}</code> ({f_tot:.1f}")'
#            f"      <td align=\"center\" title=\"{f_tip}\" nowrap><sub>{f_cell}</sub></td>",
        f_spark, _ = s.get("fcst", ("...", 0))
        f_html = f"<code>{f_spark}</code>"
        notes_html = format_notes_html(s.get("notes", ""))
        lines.extend([
            "    <tr>",
            f"      <td nowrap><sub>{status}</sub></td>",
            f"      <td nowrap><sub><b>{name}</b></sub></td>",
            f"      <td align=\"right\" nowrap><sub>{elev_str}</sub></td>",
            f"      <td nowrap><sub>{p_str}</sub></td>",
            f"      <td nowrap><sub>{c_str}</sub></td>",
            f"      <td align=\"center\" nowrap><sub>{t_str}</sub></td>",
            f"      <td align=\"center\" nowrap>{spark}</td>",
            f"      <td align=\"center\" nowrap>{f_html}</td>",
            f"      <td align=\"center\" nowrap><sub>{grid_str}</sub></td>",
            f"      <td><sub>{notes_html}</sub></td>",
            "    </tr>",
        ])

    lines.extend([
        "  </tbody>",
        "</table>",
        "",
        '**Status Scale:** 🟢 Clear (Bare, 0") | 🔵 Passable (Trace, <2") | 🟡 Caution (Shallow, 2–4") | 🟠 High Clearance (Moderate, 4–8") | 🔴 Snowbound (Deep, >8")',
        "",
        f'**{span_days}-Day Trend Scale:** `·` 0" | `▁` <2" | `▂` 2–4" | `▃` 4–8" | `▄` 8–12" | `▅` 12–20" | `▆` 20–30" | `▇` 30–40" | `█` ≥40"',
        "",
       '**3d Risk Scale (WPC Heavy Snow):** `.` No risk | `▁` Slight >4" | `▂` Mod >4" | `▃` High >4" | `▄` Slight >8" | `▅` Mod >8" | `▆` High >8" | `▇` Slight/Mod >12" | `█` High >12"',
        "",
        "> **Data Resolution & Grid Disclosure:** Snow depth values are sampled from NOAA NOHRSC Snow Model (SNODAS) 30-arc-second gridded rasters (nominally 1 km × 1 km, or **0.39 sq mi / ~247 acres**; at ~45.5° N latitude, each pixel spans roughly **2,135 ft × 3,038 ft**, or **0.23 sq mi / ~149 acres / ~6.5 million sq ft**—just under one **PLSS quarter-section** [160 acres]). Values represent modeled area averages and may differ from localized drifts, wind-scoured ridges, or plowed roads. **Grid** values use 8-character Maidenhead locators (**30\" lon × 15\" lat**, or ~2,135 ft × ~1,519 ft / ~74.5 acres at 45.5° N); because Maidenhead cells are half the height of a 30\" × 30\" NOHRSC pixel and aligned to degree boundaries rather than raster edges (up to a **~15\" / ~1,500 ft offset**), two adjacent Maidenhead cells (especially consecutive even/odd final digits) often fall within the same NOHRSC snow pixel.",
        "",
        "---",
        f"*Built with assistance from [this AI design session]({SESSION_URL}).*",
    ])

    with open(md_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

def write_sortable_html(html_path, dates, sites, series, kmz_url="", fcst_kmz_url=""):
    is_github = os.getenv("GITHUB_ACTIONS") == "true"
    run_source = "GitHub Actions" if is_github else "Local Standalone Run"
    updated_utc = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    span_days = len(dates)
    curr_d, prev_d = dates[-1], (dates[-2] if span_days >= 2 else None)
    curr_data, prev_data = series.get(curr_d, {}), (series.get(prev_d, {}) if prev_d else {})
    rows_html = []

    for idx, s in enumerate(sites):
        raw_name = s["name"]
        name = html.escape(raw_name)
        site_vals = [series[d][raw_name][1] for d in dates if raw_name in series.get(d, {})]
        spark = make_sparkline(site_vals)
        elev_ft = s.get("elev_ft")
        elev_str = f"{elev_ft:,} ft" if elev_ft is not None else "—"
        elev_sort = elev_ft if elev_ft is not None else -9999

        if raw_name not in curr_data:
            status, din, p_str, c_str, diff_sort, t_str, grid_str = "⚪ N/A", -1, "N/A", "Out of Bounds", -999, "⚪ —", "—"
        else:
            drange, din, status, cell_grid = curr_data[raw_name]
            c_str = f'{html.escape(drange)} (~{din:.1f}")'
            grid_str = html.escape(cell_grid)
            if raw_name in prev_data:
                pin = prev_data[raw_name][1]
                p_str = f'~{pin:.1f}"'
                diff_sort = round(din - pin, 2)
                if din == 0.0 and pin == 0.0:
                    t_str = '⬜ — 0.0"'
                elif diff_sort > 0:
                    t_str = f'🟥 ▲ +{diff_sort:.1f}"'
                elif diff_sort < 0:
                    t_str = f'🟩 ▼ {diff_sort:.1f}"'
                else:
                    t_str = '🟨 ▶ 0.0"'
            else:
                p_str, diff_sort, t_str = "N/A", 0, "⚪ —"

        notes_html = format_notes_html(s.get("notes", ""))
        rows_html.append(f"""<tr>
  <td data-val="{din}">{status}</td>
  <td data-val="{idx}"><b>{name}</b></td>
  <td data-val="{elev_sort}" align="right">{elev_str}</td>
  <td data-val="{prev_data[raw_name][1] if raw_name in prev_data else -1}">{p_str}</td>
  <td data-val="{din}">{c_str}</td>
  <td data-val="{diff_sort}" align="center">{t_str}</td>
  <td align="center"><code>{spark}</code></td>
  <td align="center"><code>{grid_str}</code></td>
  <td>{notes_html}</td>
</tr>""")

    page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Cache-Control" content="no-cache, no-store, must-revalidate">
<meta http-equiv="Pragma" content="no-cache">
<meta http-equiv="Expires" content="0">
<title>NOHRSC Snow Depth Report ({curr_d})</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; margin: 16px; font-size: 13px; color: #1f2328; }}
  table {{ border-collapse: collapse; width: 100%; margin-bottom: 14px; }}
  th, td {{ border: 1px solid #ddd; padding: 5px 8px; white-space: nowrap; }}
  td:last-child {{ white-space: normal; }}
  th {{ background: #f4f6f8; cursor: pointer; user-select: none; }}
  th:hover {{ background: #e2e6ea; }}
  .legend {{ margin: 6px 0; font-size: 12px; }}
  blockquote {{ margin: 12px 0; padding: 8px 12px; border-left: 4px solid #d0d7de; color: #57606a; background: #f6f8fa; font-size: 12px; line-height: 1.5; }}
</style></head><body>
<h2>NOHRSC Snow Depth Report ({curr_d})</h2>
<p><em>Generated via {run_source} ({updated_utc})</em> | Click any column header to sort. | <a href="{kmz_url}">NOAA NOHRSC KMZ ({curr_d})</a> | <a href="{LOCATIONS_FILE}">Places KML ({LOCATIONS_FILE})</a></p>
<table id="snowTable"><thead><tr>
  <th onclick="sortCol(0,1)">Status ⇅</th><th onclick="sortCol(1,1)">Location ⇅</th>
  <th onclick="sortCol(2,1)">Elev ⇅</th><th onclick="sortCol(3,1)">Yesterday ⇅</th>
  <th onclick="sortCol(4,1)">Current Depth ⇅</th><th onclick="sortCol(5,1)">Trend ⇅</th>
  <th onclick="sortCol(6,0)">{span_days}-Day Trend ⇅</th><th onclick="sortCol(7,0)">Grid ⇅</th>
  <th onclick="sortCol(8,0)">Notes ⇅</th>
</tr></thead><tbody>{"".join(rows_html)}</tbody></table>
<p class="legend"><strong>Status Scale:</strong> 🟢 Clear (Bare, 0") | 🔵 Passable (Trace, &lt;2") | 🟡 Caution (Shallow, 2–4") | 🟠 High Clearance (Moderate, 4–8") | 🔴 Snowbound (Deep, &gt;8")</p>
<p class="legend"><strong>{span_days}-Day Trend Scale:</strong> <code>·</code> 0" | <code>▁</code> &lt;2" | <code>▂</code> 2–4" | <code>▃</code> 4–8" | <code>▄</code> 8–12" | <code>▅</code> 12–20" | <code>▆</code> 20–30" | <code>▇</code> 30–40" | <code>█</code> ≥40"</p>
<blockquote>
  <strong>Data Resolution &amp; Grid Disclosure:</strong> Snow depth values are sampled from NOAA NOHRSC Snow Model (SNODAS) 30-arc-second gridded rasters (nominally 1 km × 1 km, or <strong>0.39 sq mi / ~247 acres</strong>; at ~45.5° N latitude, each pixel spans roughly <strong>2,135 ft × 3,038 ft</strong>, or <strong>0.23 sq mi / ~149 acres / ~6.5 million sq ft</strong>—just under one <strong>PLSS quarter-section</strong> [160 acres]). Values represent modeled area averages and may differ from localized drifts, wind-scoured ridges, or plowed roads. <strong>Grid</strong> values use 8-character Maidenhead locators (<strong>30" lon × 15" lat</strong>, or ~2,135 ft × ~1,519 ft / ~74.5 acres at 45.5° N); because Maidenhead cells are half the height of a 30" × 30" NOHRSC pixel and aligned to degree boundaries rather than raster edges (up to a <strong>~15" / ~1,500 ft offset</strong>), two adjacent Maidenhead cells (especially consecutive even/odd final digits) often fall within the same NOHRSC snow pixel.
</blockquote>
<script>
let asc = {{}};
function sortCol(c, num) {{
  const tb = document.querySelector("#snowTable tbody");
  const rows = Array.from(tb.rows);
  asc[c] = !asc[c];
  rows.sort((a, b) => {{
    const va = num ? parseFloat(a.cells[c].dataset.val) : a.cells[c].innerText.toLowerCase();
    const vb = num ? parseFloat(b.cells[c].dataset.val) : b.cells[c].innerText.toLowerCase();
    return (va < vb ? -1 : va > vb ? 1 : 0) * (asc[c] ? 1 : -1);
  }});
  rows.forEach(r => tb.appendChild(r));
}}
</script></body></html>"""
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(page)

import argparse
def main():
    parser = argparse.ArgumentParser(description="Extract NOHRSC snow depths for enabled KML places.")
    parser.add_argument(
        "--days",
        type=int,
        default=DAYS_TO_FETCH,
        help=f"Number of daily snapshots to fetch (default: {DAYS_TO_FETCH})",
    )
    args = parser.parse_args()
    days_count = max(1, args.days)

    sites = extract_enabled_locations(LOCATIONS_FILE)
    print(f"Loaded {len(sites)} enabled site(s) from {LOCATIONS_FILE}.")
    today = dt.datetime.now(dt.timezone.utc).date()
    target_dates = [today - dt.timedelta(days=d) for d in range(days_count - 1, -1, -1)]
    dates, series, latest_kmz_url = [], {}, ""
    for d in target_dates:
        d_label, res, kmz_url, source = fetch_snapshot_for_date(d, sites)
        if not res or d_label in series:
            continue
        print(f"From {source} fetched {d_label}: {len(res)}/{len(sites)} sites sampled.")
        dates.append(d_label)
        series[d_label] = res
        latest_kmz_url = kmz_url
    fcst_data, fcst_kmz_url = fetch_hpc_ww_risk(today)
    for s in sites:
        s["fcst"] = sample_3day_risk(s["lat"], s["lon"], fcst_data)

    write_markdown(README_FILE, dates, sites, series, latest_kmz_url, fcst_kmz_url)
    write_sortable_html("index.html", dates, sites, series, latest_kmz_url, fcst_kmz_url)
    if len(dates) >= 2:
        send_threshold_alerts(sites, dates[-2], dates[-1], series[dates[-2]], series[dates[-1]])

if __name__ == "__main__":
    main()

