#!/usr/bin/env python3
"""
Download LGL-BW LoD2 buildings around HFT Bau 4 (open-data WFS
WFS_INSP_BW_Gebauede_3D_LoD2) into one CityGML 2.0 file, EPSG:25832.

Runs on any machine with internet access and `requests`.

Area: 800 m x 800 m centred on Bau 4 (512610, 5403020). That covers
a 4 m parent domain of up to 200 x 200 cells. The area and the output
path are set in pipeline.toml ([area] and [paths].lgl_lod2); no arguments.

Output (path from pipeline.toml, [paths].lgl_lod2):
    lgl_lod2_bau4_surroundings.gml

Then run merge_bau4_surroundings.py to swap in the university Bau 4.
"""
import os
import sys
import requests
import xml.etree.ElementTree as ET
import pipeline_config

CFG = pipeline_config.load()

WFS_BASE = "https://owsproxy.lgl-bw.de/owsproxy/wfs/WFS_INSP_BW_Gebauede_3D_LoD2"
BBOX = [float(v) for v in CFG["area"]["box"]]   # floats: the WFS request text is unchanged

NS = {"wfs": "http://www.opengis.net/wfs/2.0"}
PAGE = 1000
TIMEOUT = 120
HEADERS = {"User-Agent": "PALM4U_Staticdriver_pipeline (HFT Stuttgart thesis)"}
OUT = CFG["paths"]["lgl_lod2"]


def get(session, bbox_str, count, start=0):
    params = {
        "SERVICE": "WFS", "REQUEST": "GetFeature", "VERSION": "2.0.0",
        "TYPENAMES": "bldg:Building", "SRSNAME": "urn:ogc:def:crs:EPSG::25832",
        "BBOX": bbox_str, "COUNT": str(count), "STARTINDEX": str(start),
    }
    return session.get(WFS_BASE, params=params, headers=HEADERS, timeout=TIMEOUT)


def main():
    s = requests.Session()
    x0, y0, x1, y1 = BBOX
    print(f"bbox (EPSG:25832): {x0:.0f} {y0:.0f} {x1:.0f} {y1:.0f}")
    # The server may expect easting,northing or northing,easting: try both.
    for label, b in (("E,N", f"{x0},{y0},{x1},{y1}"), ("N,E", f"{y0},{x0},{y1},{x1}")):
        r = get(s, b, 5)
        ok = r.status_code == 200 and b"ExceptionReport" not in r.content
        print(f"  axis order {label}: HTTP {r.status_code}{'' if ok else ' (rejected)'}")
        if ok and ET.fromstring(r.content).findall("wfs:member", NS):
            bbox_str = b
            break
    else:
        sys.exit("No axis order returned buildings. Check the bbox and the response above.")

    members, start = [], 0
    while True:
        r = get(s, bbox_str, PAGE, start)
        r.raise_for_status()
        page = ET.fromstring(r.content).findall("wfs:member", NS)
        members += page
        print(f"  fetched {len(page)} (total {len(members)})")
        if len(page) < PAGE:
            break
        start += PAGE

    root = ET.Element("{http://www.opengis.net/wfs/2.0}FeatureCollection")
    root.extend(members)
    tree = ET.ElementTree(root)
    ET.indent(tree, space="  ")
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    tree.write(OUT, encoding="utf-8", xml_declaration=True)
    print(f"\nWrote {len(members)} buildings to {OUT}")


if __name__ == "__main__":
    main()
