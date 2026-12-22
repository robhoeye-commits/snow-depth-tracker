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
SVG_FILE = "charts/snow_trend_12w.svg"
WEEKS_TO_FETCH = 12
DEFAULT_THRESHOLD_IN = 2.0

NOHRSC_DEPTH_SCALE = [
    ((255, 255, 255), "0.0 in", 0.0),      ((235, 245, 255), "Trace - 2 in", 1.0),
    ((210, 235, 255), "Trace - 2 in", 1.0), ((180, 215, 255), "2 - 4 in", 3.0),
    ((140, 190, 255), "4 - 8 in", 6.0),     ((100, 160, 255), "8 - 12 in", 10.0),
    ((50, 120, 240),  "12 - 20 in", 16.0),  ((0, 75, 210),    "20 - 30 in", 25.0),
    ((0, 35, 165),    "30 - 40 in", 35.0),  ((85, 0, 175),    "40 - 60 in", 50.0),
    ((145, 0, 165),   "60 - 80 in", 70.0),  ((205, 0, 130),   "80 - 100 in", 90.0),
    ((245, 55, 65),   "100 - 150 in", 125.0), ((255, 145, 0), "150 - 200 in", 175.0),
    ((255, 225, 100), "> 200 in", 200.0),
]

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
    meta = {"threshold": DEFAULT_THRESHOLD_IN, "notify": [], "notes": ""}
    if not desc_text:
        return meta
    clean = html.unescape(re.sub(r"<[^>]+>", "\n", desc_text))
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
                if num: meta["threshold"] = float(num.group(0))
            elif k in ("notify", "emails"):
                meta["notify"] = [e.strip() for e in re.split(r"[,;\s]+", v) if "@" in e]
            elif k == "notes":
                note_lines.append(v)
        else:
            note_lines.append(line)
    meta["notes"] = " ".join(note_lines)
    return meta

def extract_enabled_locations(filepath):
    root = parse_xml(load_bytes(filepath))
    sites = []
    def walk(node):
        vis = node.find("{*}visibility")
        if vis is not None and vis.text and vis.text.strip() == "0":
            return
        if node.tag.split("}")[-1] == "Placemark":
            name_el = node.find("{*}name")
            coords_el = node.find(".//{*}coordinates")
            desc_el = node.find("{*}description")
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
            for ch in node: walk(ch)
    walk(root)
    return sorted(sites, key=lambda s: s["lat"], reverse=True)

def rgb_to_depth(rgb, pal_idx, alpha):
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

def fetch_snapshot_for_date(target_date, sites):
    for offset in (0, 1):
        d_str = (target_date - dt.timedelta(days=offset)).strftime("%Y%m%d")
        for hour in ("05", "06", "12"):
            kmz_url = f"https://www.nohrsc.noaa.gov/snow_model/GE/{d_str}/nohrsc_nsm_{d_str}{hour}.kmz"
            try:
                tiles = collect_depth_tiles(parse_xml(load_bytes(kmz_url)))
                if not tiles: continue
                tile_cache, results = {}, {}
                for s in sites:
                    hit = next((t for t in tiles if t["south"] <= s["lat"] <= t["north"] and t["west"] <= s["lon"] <= t["east"]), None)
                    if not hit: continue
                    if hit["href"] not in tile_cache:
                        tile_cache[hit["href"]] = decode_png(load_bytes(hit["href"]))
                    wid, hgt, get_px = tile_cache[hit["href"]]
                    x = min(max(int(((s["lon"] - hit["west"]) / (hit["east"] - hit["west"])) * wid), 0), wid - 1)
                    y = min(max(int(((hit["north"] - s["lat"]) / (hit["north"] - hit["south"])) * hgt), 0), hgt - 1)
                    pi, rgb, alpha = get_px(x, y)
                    results[s["name"]] = rgb_to_depth(rgb, pi, alpha)
                return target_date.strftime("%Y-%m-%d"), results, kmz_url
            except Exception:
                continue
    return target_date.strftime("%Y-%m-%d"), {}, kmz_url







def write_svg_chart(svg_path, dates, sites, series):
    os.makedirs(os.path.dirname(svg_path), exist_ok=True)
    W, H, PAD_L, PAD_R, PAD_T, PAD_B = 780, 340, 55, 210, 30, 55
    plot_w, plot_h = W - PAD_L - PAD_R, H - PAD_T - PAD_B
    all_vals = [v[1] for d in dates for v in series.get(d, {}).values()]
    max_y = max([12.0] + all_vals) * 1.15
    colors = ["#1f77b4", "#d62728", "#2ca02c", "#9467bd", "#ff7f0e", "#8c564b", "#17becf", "#e377c2"]
    x_pos = lambda i: PAD_L + (i / max(1, len(dates) - 1)) * plot_w
    y_pos = lambda v: PAD_T + plot_h - (v / max_y) * plot_h

    svg = [f'<svg xmlns="http://w3.org" width="{W}" height="{H}" style="background:#fff;font-family:sans-serif;font-size:11px">']
    step = max(1, int(max_y // 5))
    for tick in range(0, int(max_y) + 1, step):
        y = y_pos(tick)
        svg.append(f'<line x1="{PAD_L}" y1="{y:.1f}" x2="{W-PAD_R}" y2="{y:.1f}" stroke="#eee"/>')
        svg.append(f'<text x="{PAD_L-8}" y="{y+4:.1f}" text-anchor="end" fill="#555">{tick}"</text>')
    for i, d in enumerate(dates):
        if i % 2 == 0 or i == len(dates) - 1:
            svg.append(f'<text x="{x_pos(i):.1f}" y="{H-25}" text-anchor="middle" fill="#555">{d[5:]}</text>')
    for idx, s in enumerate(sites):
        col = colors[idx % len(colors)]
        pts = [(x_pos(i), y_pos(series[d][s["name"]][1])) for i, d in enumerate(dates) if s["name"] in series.get(d, {})]
        if len(pts) >= 2:
            poly = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
            svg.append(f'<polyline fill="none" stroke="{col}" stroke-width="2" points="{poly}"/>')
        for x, y in pts:
            svg.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3" fill="{col}"/>')
        ly = PAD_T + 20 + idx * 18
        svg.append(f'<rect x="{W-PAD_R+8}" y="{ly-9}" width="10" height="10" fill="{col}"/>')
        svg.append(f'<text x="{W-PAD_R+23}" y="{ly}" fill="#222">{s["name"][:24]}</text>')
    svg.append("</svg>")
    with open(svg_path, "w", encoding="utf-8") as f:
        f.write("\n".join(svg))

def send_threshold_alerts(sites, prev_date, curr_date, prev_data, curr_data):
    smtp_host, smtp_user, smtp_pass = os.getenv("SMTP_HOST"), os.getenv("SMTP_USER"), os.getenv("SMTP_PASS")
    smtp_port = int(os.getenv("SMTP_PORT", "587"))
    if not (smtp_host and smtp_user and smtp_pass):
        print("SMTP secrets not configured; skipping email notifications.")
        return

    by_recipient = {}
    for s in sites:
        name, thresh = s["name"], s["threshold"]
        if not s["notify"] or name not in prev_data or name not in curr_data:
            continue
        prev_range, prev_in = prev_data[name]
        curr_range, curr_in = curr_data[name]
        crossed_open = prev_in >= thresh and curr_in < thresh
        crossed_closed = prev_in < thresh and curr_in >= thresh
        if crossed_open or crossed_closed:
            direction = "NOW ACCESSIBLE (dropped below threshold)" if crossed_open else "NOW SNOWBOUND (rose above threshold)"
            line = (
                f"- {name}: {direction}\n"
                f"  Previous ({prev_date}): {prev_range} (~{prev_in:.1f}\") -> Current ({curr_date}): {curr_range} (~{curr_in:.1f}\")\n"
                f"  Site Threshold: {thresh:.1f}\" | Coordinates: {s['lat']:.5f}, {s['lon']:.5f}\n"
                f"  Details: {s['notes'] or 'None'}\n"
            )
            for addr in s["notify"]:
                by_recipient.setdefault(addr, []).append(line)

    if not by_recipient:
        print("No threshold crossings detected between last week and this week.")
        return

    with smtplib.SMTP(smtp_host, smtp_port, timeout=20) as server:
        server.starttls()
        server.login(smtp_user, smtp_pass)
        for recipient, alerts in by_recipient.items():
            msg = email.message.EmailMessage()
            msg["Subject"] = f"Snow Depth Threshold Alert ({curr_date})"
            msg["From"] = os.getenv("SMTP_FROM", smtp_user)
            msg["To"] = recipient
            msg.set_content("The following monitored sites crossed their snow depth threshold:\n\n" + "\n".join(alerts))
            server.send_message(msg)
            print(f"Sent threshold alert email to {recipient} ({len(alerts)} site(s)).")

def make_sparkline(vals):
    bars = "▁▂▃▄▅▆▇█"
    if not vals:
        return "N/A"
    hi = 15 #max(max(vals), 2.0)
    return "".join(bars[min(int((v / hi) * (len(bars) - 1)), len(bars) - 1)] for v in vals)

def write_markdown(md_path, dates, sites, series):
    is_github = os.getenv("GITHUB_ACTIONS") == "true"
    run_source = "GitHub Actions" if is_github else "Local Standalone Run"
    curr_d, prev_d = dates[-1], (dates[-2] if len(dates) >= 2 else None)
    curr_data, prev_data = series.get(curr_d, {}), (series.get(prev_d, {}) if prev_d else {})
    lines = [
        f"# NOHRSC Snow Depth Report ({curr_d})",
        f"*Generated via {run_source} ({dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%d %H:%M UTC')})*",
        "",
        "## 12-Week Snow Depth Trend",
        f"![12-Week Snow Depth Trend]({SVG_FILE})",
        "",
        "## Current Site Conditions (Sorted North -> South)",
#        "| Status | Location | Current Depth | Prev Week | 12-Wk Trend | Threshold | Details / Notes | Coordinates |",
        "| Status | Location | Current Depth | Prev Week | 14-day Trend | Threshold | Details / Notes | Coordinates |",
        "| :--- | :--- | :--- | :--- | :---: | :---: | :--- | :--- |",
    ]
    for s in sites:
        name, thresh = s["name"], s["threshold"]
        site_vals = [series[d][name][1] for d in dates if name in series.get(d, {})]
        spark = f"`{make_sparkline(site_vals)}`"
        if name not in curr_data:
            status, c_str, p_str = "⚪ N/A", "Out of Bounds", "N/A"
        else:
            drange, din = curr_data[name]
            status = "🟢 Accessible" if din < thresh else ("🟡 Caution" if din < 12.0 else "🔴 Snowbound")
            c_str = f'{drange} (~{din:.1f}")'
            p_str = f'~{prev_data[name][1]:.1f}"' if name in prev_data else "N/A"
        lines.append(
            f'| {status} | **{name}** | {c_str} | {p_str} | {spark} | < {thresh:.1f}" | {s["notes"]} | `{s["lat"]:.5f}, {s["lon"]:.5f}` |'
        )
    with open(md_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

def main():
    sites = extract_enabled_locations(LOCATIONS_FILE)
    print(f"Loaded {len(sites)} enabled site(s) from {LOCATIONS_FILE}.")
    today = dt.datetime.now(dt.timezone.utc).date()
    target_dates = [today - dt.timedelta(weeks=w) for w in range(WEEKS_TO_FETCH - 1, -1, -1)]
    target_dates = [today - dt.timedelta(days=w) for w in range(14 - 1, -1, -1)]
    dates, series = [], {}
    for d in target_dates:
        d_label, res, d_url = fetch_snapshot_for_date(d, sites)
        print(f"{d_url} Fetched {d_label}: {len(res)}/{len(sites)} sites sampled.")
        dates.append(d_label)
        series[d_label] = res
    write_svg_chart(SVG_FILE, dates, sites, series)
    write_markdown(README_FILE, dates, sites, series)
    if len(dates) >= 2:
        send_threshold_alerts(sites, dates[-2], dates[-1], series[dates[-2]], series[dates[-1]])

if __name__ == "__main__":
    main()

