'''
Created on Dec 21, 2026

@author: robhoeye
from Gemini query
'''
import csv, io, math, os, ssl, struct, urllib.request, zipfile, zlib
from urllib.parse import urlparse
import xml.etree.ElementTree as ET

LOCATIONS_FILE = "my_locations.kml"
NOHRSC_SOURCE = "nohrsc_nsm_2026122105.kmz"
TARGET_FOLDER_KEYWORD = "Snow Depth"

def get_base_name(source):
    path = urlparse(source).path if source.startswith(("http://", "https://")) else source
    return os.path.splitext(os.path.basename(path))[0]

OUTPUT_CSV = f"{get_base_name(NOHRSC_SOURCE)}_snow_depth_at_{get_base_name(LOCATIONS_FILE)}.csv"

NOHRSC_DEPTH_SCALE = [
    ((255, 255, 255), "0.0 in (No Snow)", 0.0), ((235, 245, 255), "Trace - 2 in", 1.0),
    ((210, 235, 255), "Trace - 2 in", 1.0),    ((180, 215, 255), "2 - 4 in", 3.0),
    ((140, 190, 255), "4 - 8 in", 6.0),        ((100, 160, 255), "8 - 12 in", 10.0),
    ((50, 120, 240),  "12 - 20 in", 16.0),     ((0, 75, 210),    "20 - 30 in", 25.0),
    ((0, 35, 165),    "30 - 40 in", 35.0),     ((85, 0, 175),    "40 - 60 in", 50.0),
    ((145, 0, 165),   "60 - 80 in", 70.0),     ((205, 0, 130),   "80 - 100 in", 90.0),
    ((245, 55, 65),   "100 - 150 in", 125.0),  ((255, 145, 0),   "150 - 200 in", 175.0),
    ((255, 225, 100), "> 200 in", 200.0),
]

def load_bytes(source):
    if source.startswith(("http://", "https://")):
        p = source.split("://", 1)
        url = p[0] + "://" + p[1].replace("//", "/")
        ctx = ssl.create_default_context(cafile="/etc/ssl/cert.pem") if os.path.exists("/etc/ssl/cert.pem") else ssl._create_unverified_context()
        with urllib.request.urlopen(url, timeout=20, context=ctx) as resp:
            return resp.read()
    with open(source, "rb") as f:
        return f.read()

def parse_xml(raw):
    if zipfile.is_zipfile(io.BytesIO(raw)):
        with zipfile.ZipFile(io.BytesIO(raw), "r") as z:
            kml = [n for n in z.namelist() if n.endswith(".kml")][0]
            return ET.fromstring(z.read(kml))
    return ET.fromstring(raw)

def extract_enabled_locations(filepath):
    root = parse_xml(load_bytes(filepath))
    points = []
    def walk(node):
        vis = node.find("{*}visibility")
        if vis is not None and vis.text and vis.text.strip() == "0":
            return
        if node.tag.split("}")[-1] == "Placemark":
            name_el, coords_el = node.find("{*}name"), node.find(".//{*}coordinates")
            if coords_el is not None and coords_el.text:
                name = name_el.text.strip() if (name_el is not None and name_el.text) else "Unnamed"
                pts = [(float(c.split(",")[0]), float(c.split(",")[1])) for c in coords_el.text.strip().split() if len(c.split(",")) >= 2]
                if len(pts) == 1:
                    points.append((name, pts[0][1], pts[0][0]))
                elif len(pts) > 1:
                    points.append((f"{name} (Center)", sum(p[1] for p in pts)/len(pts), sum(p[0] for p in pts)/len(pts)))
        else:
            for child in node:
                walk(child)
    walk(root)
    return points

def rgb_to_snow_depth(rgb, pal_idx=None):
    if pal_idx == 0 or rgb in ((255, 255, 255), (0, 0, 0)):
        return "0.0 in (No Snow)", 0.0
    r, g, b = rgb
    best = min(NOHRSC_DEPTH_SCALE, key=lambda item: math.hypot(r - item[0][0], g - item[0][1], b - item[0][2]))
    return best[1], best[2]

def decode_png(png_bytes):
    pos, width, height, ctype, palette, trns, idat = 8, 0, 0, 0, [], b"", []
    while pos < len(png_bytes):
        length, ctype_b = struct.unpack(">I4s", png_bytes[pos:pos+8])
        data = png_bytes[pos+8:pos+8+length]
        pos += 12 + length
        if ctype_b == b"IHDR":
            width, height, _, ctype, _, _, _ = struct.unpack(">IIBBBBB", data)
        elif ctype_b == b"PLTE":
            palette = [(data[i], data[i+1], data[i+2]) for i in range(0, len(data), 3)]
        elif ctype_b == b"tRNS":
            trns = data
        elif ctype_b == b"IDAT":
            idat.append(data)
        elif ctype_b == b"IEND":
            break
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
        if ctype == 2:
            return None, (r[x*3], r[x*3+1], r[x*3+2]), 255
        if ctype == 6:
            return None, (r[x*4], r[x*4+1], r[x*4+2]), r[x*4+3]
        return None, (0, 0, 0), 0
    return width, height, get_px

def collect_tiles(node, path="", out=None):
    out = [] if out is None else out
    tag = node.tag.split("}")[-1]
    if tag in ("Folder", "Document"):
        nel = node.find("{*}name")
        new_path = f"{path} > {nel.text.strip()}".strip(" >") if (nel is not None and nel.text) else path
        for ch in node: collect_tiles(ch, new_path, out)
    elif tag == "GroundOverlay":
        href, box = node.find(".//{*}Icon/{*}href"), node.find("{*}LatLonBox")
        if href is not None and box is not None:
            out.append({
                "folder": path, "href": href.text.strip(),
                "north": float(box.find("{*}north").text), "south": float(box.find("{*}south").text),
                "east": float(box.find("{*}east").text), "west": float(box.find("{*}west").text),
            })
    else:
        for ch in node: collect_tiles(ch, path, out)
    return out

def main():
    tiles = [t for t in collect_tiles(parse_xml(load_bytes(NOHRSC_SOURCE))) if TARGET_FOLDER_KEYWORD.lower() in t["folder"].lower() or TARGET_FOLDER_KEYWORD.lower() in t["href"].lower()]
    locations = sorted(extract_enabled_locations(LOCATIONS_FILE), key=lambda i: i[1], reverse=True)
    print(f"Loaded {len(locations)} enabled location(s) (sorted North -> South).")
    cache = {}
    with open(OUTPUT_CSV, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Location", "Snow_Depth_Range", "Snow_Depth_Est_In", "Latitude", "Longitude", "Palette_Index", "RGB"])
        for name, lat, lon in locations:
            hit = next((t for t in tiles if t["south"] <= lat <= t["north"] and t["west"] <= lon <= t["east"]), None)
            if not hit:
                w.writerow([name, "Out of Bounds", "", round(lat, 6), round(lon, 6), "", ""])
                continue
            if hit["href"] not in cache:
                print(f"Fetching: {hit['href']} ...")
                cache[hit["href"]] = decode_png(load_bytes(hit["href"]))
            wid, hgt, get_px = cache[hit["href"]]
            x = min(max(int(((lon - hit["west"]) / (hit["east"] - hit["west"])) * wid), 0), wid - 1)
            y = min(max(int(((hit["north"] - lat) / (hit["north"] - hit["south"])) * hgt), 0), hgt - 1)
            pi, rgb, alpha = get_px(x, y)
            drange, dmid = ("0.0 in (No Snow)", 0.0) if alpha == 0 else rgb_to_snow_depth(rgb, pi)
            w.writerow([name, drange, dmid, round(lat, 6), round(lon, 6), pi, f"{rgb[0]},{rgb[1]},{rgb[2]}"])
    print(f"Saved {len(locations)} rows to {OUTPUT_CSV}.")

if __name__ == "__main__":
    main()


