'''
Created on Dec 21, 2026

@author: robhoeye
from Gemini query
'''
import csv
import io
import struct
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
import zlib

# --- CONFIGURATION ---
LOCATIONS_FILE = "my_locations.kml"  # Exported from Google Earth Pro (.kml or .kmz)
NOHRSC_SOURCE = "nohrsc_nsm_2026122105.kmz"  # Local KMZ file path OR full https://... URL
TARGET_FOLDER_KEYWORD = "Snow Depth"  # e.g., "Snow Depth", "Snow Water Equivalent", "Snowfall"
OUTPUT_CSV = "nohrsc_snow_table.csv"


import os
import ssl
import urllib.request


def load_bytes(source):
    """Loads bytes from either a local file path or an HTTP/HTTPS URL."""
    if source.startswith(("http://", "https://")):
        parts = source.split("://", 1)
        clean_url = parts[0] + "://" + parts[1].replace("//", "/")

        # Use macOS system certificates if available, otherwise bypass verification for public NOAA PNGs
        mac_ca = "/etc/ssl/cert.pem"
        if os.path.exists(mac_ca):
            ctx = ssl.create_default_context(cafile=mac_ca)
        else:
            ctx = ssl._create_unverified_context()

        with urllib.request.urlopen(clean_url, timeout=20, context=ctx) as resp:
            return resp.read()
    with open(source, "rb") as f:
        return f.read()


def extract_locations(filepath):
    """Parses Point pins (and Path/Polygon centroids) from a Google Earth Pro KML or KMZ."""
    raw = load_bytes(filepath)
    if zipfile.is_zipfile(io.BytesIO(raw)):
        with zipfile.ZipFile(io.BytesIO(raw), "r") as z:
            kml_name = [n for n in z.namelist() if n.endswith(".kml")][0]
            root = ET.fromstring(z.read(kml_name))
    else:
        root = ET.fromstring(raw)

    points = []
    for pm in root.findall(".//{*}Placemark"):
        name_el = pm.find("{*}name")
        coords_el = pm.find(".//{*}coordinates")
        if coords_el is not None and coords_el.text:
            base_name = name_el.text.strip() if (name_el is not None and name_el.text) else "Unnamed"
            # Split on whitespace first to separate multiple coordinate tuples in paths/polygons
            tuples = coords_el.text.strip().split()
            parsed = []
            for t in tuples:
                parts = t.split(",")
                if len(parts) >= 2:
                    parsed.append((float(parts[0]), float(parts[1])))  # (lon, lat)

            if len(parsed) == 1:
                lon, lat = parsed[0]
                points.append((base_name, lat, lon))
            elif len(parsed) > 1:
                # For paths/polygons, sample the midpoint/centroid (or use parsed[0] for start)
                avg_lon = sum(p[0] for p in parsed) / len(parsed)
                avg_lat = sum(p[1] for p in parsed) / len(parsed)
                points.append((f"{base_name} (Center)", avg_lat, avg_lon))
    return points


def decode_png_pure_python(png_bytes):
    """Pure-Python PNG decoder supporting Indexed (3), RGB (2), and RGBA (6)."""
    assert png_bytes[:8] == b"\x89PNG\r\n\x1a\n", "Not a valid PNG file"
    pos = 8
    width = height = bit_depth = color_type = 0
    palette = []
    idat_chunks = []

    while pos < len(png_bytes):
        length, chunk_type = struct.unpack(">I4s", png_bytes[pos : pos + 8])
        chunk_data = png_bytes[pos + 8 : pos + 8 + length]
        pos += 12 + length

        if chunk_type == b"IHDR":
            width, height, bit_depth, color_type, _, _, _ = struct.unpack(">IIBBBBB", chunk_data)
        elif chunk_type == b"PLTE":
            palette = [
                (chunk_data[i], chunk_data[i + 1], chunk_data[i + 2])
                for i in range(0, len(chunk_data), 3)
            ]
        elif chunk_type == b"IDAT":
            idat_chunks.append(chunk_data)
        elif chunk_type == b"IEND":
            break

    raw_scanlines = zlib.decompress(b"".join(idat_chunks))
    bpp = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color_type]
    stride = width * bpp

    rows = []
    idx = 0
    prev_row = bytearray(stride)

    def paeth(a, b, c):
        p = a + b - c
        pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
        return a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)

    for _ in range(height):
        filter_type = raw_scanlines[idx]
        row = bytearray(raw_scanlines[idx + 1 : idx + 1 + stride])
        idx += 1 + stride

        if filter_type == 1:
            for i in range(bpp, stride):
                row[i] = (row[i] + row[i - bpp]) & 0xFF
        elif filter_type == 2:
            for i in range(stride):
                row[i] = (row[i] + prev_row[i]) & 0xFF
        elif filter_type == 3:
            for i in range(stride):
                a = row[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + ((a + prev_row[i]) >> 1)) & 0xFF
        elif filter_type == 4:
            for i in range(stride):
                a = row[i - bpp] if i >= bpp else 0
                b = prev_row[i]
                c = prev_row[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + paeth(a, b, c)) & 0xFF

        rows.append(row)
        prev_row = row

    def get_pixel_info(x, y):
        row = rows[y]
        if color_type == 3:
            pal_idx = row[x]
            rgb = palette[pal_idx] if pal_idx < len(palette) else (0, 0, 0)
            return pal_idx, rgb
        elif color_type == 2:
            return None, (row[x * 3], row[x * 3 + 1], row[x * 3 + 2])
        elif color_type == 6:
            return None, (row[x * 4], row[x * 4 + 1], row[x * 4 + 2])
        return None, (0, 0, 0)

    return width, height, get_pixel_info, palette


def collect_tiles_with_folders(node, folder_path="", results=None):
    """Recursively maps every GroundOverlay tile to its parent Folder names."""
    if results is None:
        results = []
    tag = node.tag.split("}")[-1]

    if tag in ("Folder", "Document"):
        name_el = node.find("{*}name")
        fname = name_el.text.strip() if (name_el is not None and name_el.text) else ""
        new_path = f"{folder_path} > {fname}".strip(" >") if fname else folder_path
        for child in node:
            collect_tiles_with_folders(child, new_path, results)

    elif tag == "GroundOverlay":
        name_el = node.find("{*}name")
        href_el = node.find(".//{*}Icon/{*}href")
        box_el = node.find("{*}LatLonBox")
        if href_el is not None and box_el is not None:
            tname = name_el.text.strip() if name_el is not None else "Tile"
            results.append({
                "folder": folder_path,
                "tile": tname,
                "href": href_el.text.strip(),
                "north": float(box_el.find("{*}north").text),
                "south": float(box_el.find("{*}south").text),
                "east": float(box_el.find("{*}east").text),
                "west": float(box_el.find("{*}west").text),
            })
    else:
        for child in node:
            collect_tiles_with_folders(child, folder_path, results)
    return results


# --- MAIN EXECUTION ---
kmz_bytes = load_bytes(NOHRSC_SOURCE)
if zipfile.is_zipfile(io.BytesIO(kmz_bytes)):
    with zipfile.ZipFile(io.BytesIO(kmz_bytes), "r") as z:
        kml_name = [n for n in z.namelist() if n.endswith(".kml")][0]
        nsm_root = ET.fromstring(z.read(kml_name))
else:
    nsm_root = ET.fromstring(kmz_bytes)

all_tiles = collect_tiles_with_folders(nsm_root)

# List unique folders found in the KMZ
folders = sorted(set(t["folder"] for t in all_tiles))
print("Available Folders in KMZ:")
for f in folders:
    print("  -", f)

# Filter tiles to your chosen layer (e.g. "Snow Depth" or "Snow Water Equivalent")
matching_tiles = [
    t for t in all_tiles
    if TARGET_FOLDER_KEYWORD.lower() in t["folder"].lower()
    or TARGET_FOLDER_KEYWORD.lower() in t["href"].lower()
]
if not matching_tiles:
    print(f"\nWarning: '{TARGET_FOLDER_KEYWORD}' not matched; using all {len(all_tiles)} tiles.")
    matching_tiles = all_tiles

print(f"\nUsing {len(matching_tiles)} tiles matching '{TARGET_FOLDER_KEYWORD}'.")

# Cache downloaded/decoded PNG tiles so each tile is fetched only once
tile_cache = {}
locations = extract_locations(LOCATIONS_FILE)

with open(OUTPUT_CSV, "w", newline="") as f:
    writer = csv.writer(f)
    writer.writerow(["Location", "Latitude", "Longitude", "Folder", "Tile", "Palette_Index", "RGB"])

    for name, lat, lon in locations:
        # Find the exact tile whose LatLonBox contains (lat, lon)
        hit = next(
            (t for t in matching_tiles if t["south"] <= lat <= t["north"] and t["west"] <= lon <= t["east"]),
            None,
        )
        if not hit:
            writer.writerow([name, lat, lon, "Out of Bounds", "N/A", "N/A", "N/A"])
            continue

        href = hit["href"]
        if href not in tile_cache:
            print(f"Fetching remote tile: {href} ...")
            png_bytes = load_bytes(href)
            tile_cache[href] = decode_png_pure_python(png_bytes)
            # Print palette table once from the first fetched tile
            if len(tile_cache) == 1 and tile_cache[href][3]:
                print("Tile PNG Palette (Index -> RGB):")
                for idx, rgb in enumerate(tile_cache[href][3][:30]):
                    print(f"  Index {idx:3d}: RGB{rgb}")

        width, height, get_pixel, _ = tile_cache[href]
        x = min(max(int(((lon - hit["west"]) / (hit["east"] - hit["west"])) * width), 0), width - 1)
        y = min(max(int(((hit["north"] - lat) / (hit["north"] - hit["south"])) * height), 0), height - 1)
        pal_idx, rgb = get_pixel(x, y)
        writer.writerow([name, lat, lon, hit["folder"], hit["tile"], pal_idx, f"{rgb[0]},{rgb[1]},{rgb[2]}"])

print(f"\nDone! Saved {len(locations)} locations to {OUTPUT_CSV}.")

