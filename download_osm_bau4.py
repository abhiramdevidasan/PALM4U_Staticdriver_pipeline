#!/usr/bin/env python3
"""
Download OpenStreetMap ground cover and trees for the Bau 4 area (same
800 m x 800 m box as download_dgm1_bau4.py), for the parts of the PALM parent
domain that the ENVI-met land-cover map does not cover.

Source: Overpass API (OpenStreetMap contributors, ODbL). One query, saved raw,
so the static driver can be rebuilt offline and the thesis can cite the date.
If the file already exists it is not downloaded again (delete it to refresh).

What is fetched
  areas : landuse, natural, leisure, amenity=parking, place=square,
          area:highway, highway areas, water
  lines : highway (with lanes/width where mapped), waterway, railway
  points: natural=tree; lines natural=tree_row

Usage:
    python download_osm_bau4.py
No arguments: the area and the output file are set in pipeline.toml
([area] and [paths].osm_json).
Output in Incoming/OSM/:
    osm_bau4_area.json      raw Overpass answer (lat/lon)
Needs: requests, pyproj.
"""
import json
import os
import sys
import time
import requests
from pyproj import Transformer
import pipeline_config

CFG = pipeline_config.load()
PATH = CFG["paths"]["osm_json"]
OUT = os.path.dirname(PATH)
URLS = ["https://overpass-api.de/api/interpreter",
        "https://overpass.private.coffee/api/interpreter",
        "https://maps.mail.ru/osm/tools/overpass/api/interpreter"]
CX, CY, HALF = (float(CFG["area"][k]) for k in ("centre_x", "centre_y", "half_width"))

QUERY = """[out:json][timeout:120][bbox:{s},{w},{n},{e}];
(
  way[landuse]; relation[landuse];
  way[natural]; relation[natural];
  way[leisure]; relation[leisure];
  way[amenity=parking]; relation[amenity=parking];
  way[place=square];
  way["area:highway"];
  way[highway];
  way[waterway]; way[water]; relation[water];
  way[railway];
  node[natural=tree];
);
out body geom;
"""


def main():
    if os.path.exists(PATH):
        print(f"{PATH} exists; delete it to download again.")
        return
    t = Transformer.from_crs(25832, 4326, always_xy=True)
    w, s = t.transform(CX - HALF, CY - HALF)
    e, n = t.transform(CX + HALF, CY + HALF)
    q = QUERY.format(s=round(s, 6), w=round(w, 6), n=round(n, 6), e=round(e, 6))
    print(f"Overpass box lat {s:.5f}-{n:.5f}, lon {w:.5f}-{e:.5f}")
    wait = 10
    for attempt in range(6):                        # servers are often busy: back off, switch mirror
        url = URLS[attempt % len(URLS)]
        try:
            r = requests.post(url, data={"data": q}, timeout=180,
                              headers={"User-Agent": "HFT-Stuttgart-thesis-palm-static-driver"})
            if r.status_code == 200:
                break
            print(f"  {url}: {r.status_code}, retrying in {wait} s")
        except requests.RequestException as err:
            print(f"  {url}: {err.__class__.__name__}, retrying in {wait} s")
        time.sleep(wait)
        wait *= 2
    else:
        sys.exit("Overpass did not answer; try again later.")
    data = r.json()
    os.makedirs(OUT, exist_ok=True)
    with open(PATH, "w", encoding="utf-8") as f:
        json.dump(data, f)
    kinds = {}
    for el in data["elements"]:
        kinds[el["type"]] = kinds.get(el["type"], 0) + 1
    print(f"Saved {PATH}: {kinds}, OSM timestamp {data.get('osm3s', {}).get('timestamp_osm_base')}")


if __name__ == "__main__":
    main()
