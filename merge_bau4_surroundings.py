#!/usr/bin/env python3
"""
Combine the university Bau 4 model with LGL-BW LoD2 neighbours.

    university NeqModPlus CityGML  -> Bau 4 (LoD1 or LoD2 variant)
    LGL-BW LoD2 WFS download       -> every other building (fixed in all runs)

Steps
 1. Read the LGL file and the two university Bau 4 files (all EPSG:25832).
 2. Find LGL's own copy of Bau 4 by footprint overlap and drop it.
 3. Report how the two Bau 4 versions compare (footprint, ground, roof top)
    and whether the ground heights of the two sources agree.
 4. Write two CityGML 2.0 files, identical except for Bau 4:
        bau4_LoD1_with_surroundings.gml
        bau4_LoD2_with_surroundings.gml
    Every building gets a gen:stringAttribute "source"
    ("HFT NeqModPlus" or "LGL-BW LoD2"); Bau 4 gets gml:id "HFT_Bau_04".
 5. Write merge_report.csv (one row per building).

Usage:
    python3 merge_bau4_surroundings.py
No arguments: all paths and thresholds are set in pipeline.toml
([paths].lgl_lod2, uni_lod1, uni_lod2, merged_dir and [merge]).
Needs: numpy, shapely.
"""
import csv
import os
import sys
import copy
import xml.etree.ElementTree as ET
import numpy as np
from shapely.geometry import Polygon
from shapely.ops import unary_union
import pipeline_config

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = pipeline_config.load()
UNI = {"LoD1": CFG["paths"]["uni_lod1"], "LoD2": CFG["paths"]["uni_lod2"]}
OUT_DIR = CFG["paths"]["merged_dir"]
SAME_BUILDING = CFG["merge"]["same_building"]   # overlap share (of the smaller footprint) that marks LGL's Bau 4
TOUCH_M2 = CFG["merge"]["touch_m2"]             # any other overlap above this is reported as a conflict

NS = {
    "core": "http://www.opengis.net/citygml/2.0",
    "bldg": "http://www.opengis.net/citygml/building/2.0",
    "gen": "http://www.opengis.net/citygml/generics/2.0",
    "gml": "http://www.opengis.net/gml",
    "xlink": "http://www.w3.org/1999/xlink",
    "xAL": "urn:oasis:names:tc:ciq:xsdschema:xAL:2.0",
    "app": "http://www.opengis.net/citygml/appearance/2.0",
    "xsi": "http://www.w3.org/2001/XMLSchema-instance",
}
for p, u in NS.items():
    ET.register_namespace(p, u)
G = "{%s}" % NS["gml"]
B = "{%s}" % NS["bldg"]
GEN = "{%s}" % NS["gen"]
CORE = "{%s}" % NS["core"]


def buildings(path):
    """Top-level bldg:Building elements (parts stay inside their parent)."""
    root = ET.parse(path).getroot()
    parts = {id(p) for bp in root.iter(f"{B}BuildingPart") for p in bp.iter(f"{B}Building")}
    out = []
    for b in root.iter(f"{B}Building"):
        if id(b) not in parts and not any(b is x for x in out):
            out.append(b)
    # drop Buildings nested inside another Building
    nested = {id(c) for b in out for c in b.iter(f"{B}Building") if c is not b}
    return [b for b in out if id(b) not in nested]


def coords(el):
    pts = []
    for pl in el.iter(f"{G}posList"):
        pts.append(np.array(pl.text.split(), float).reshape(-1, 3))
    for p in el.iter(f"{G}pos"):
        pts.append(np.array(p.text.split()[:3], float).reshape(1, 3))
    return np.vstack(pts) if pts else np.zeros((0, 3))


def footprint(el):
    """2D union of every polygon's projection (walls project to nothing)."""
    shapes = []
    for poly in el.iter(f"{G}Polygon"):
        pl = poly.find(f"{G}exterior//{G}posList")
        if pl is None:
            continue
        v = np.array(pl.text.split(), float).reshape(-1, 3)
        s = Polygon(v[:, :2])
        if s.area > 1e-4:
            shapes.append(s.buffer(0))
    return unary_union(shapes) if shapes else Polygon()


def gml_id(el):
    return el.get(f"{G}id") or "(no id)"


def set_source(b, text):
    a = ET.Element(f"{GEN}stringAttribute", {"name": "source"})
    ET.SubElement(a, f"{GEN}value").text = text
    # generic attributes go before the bldg:* properties
    first_b = next((i for i, c in enumerate(b) if c.tag.startswith(B)), len(b))
    b.insert(first_b, a)


def describe(b):
    c = coords(b)
    fp = footprint(b)
    return fp, (c[:, 2].min() if len(c) else np.nan), (c[:, 2].max() if len(c) else np.nan)


def main():
    lgl_path = CFG["paths"]["lgl_lod2"]
    if not os.path.exists(lgl_path):
        sys.exit(f"LGL file not found: {lgl_path}\nRun download_bau4_surroundings_lod2.py first.")

    uni = {k: buildings(p)[0] for k, p in UNI.items()}
    u_fp, u_z0, u_z1 = describe(uni["LoD2"])
    print(f"University Bau 4 (LoD2): footprint {u_fp.area:.0f} m2, ground {u_z0:.2f} m, top {u_z1:.2f} m")

    lgl = buildings(lgl_path)
    print(f"LGL file: {len(lgl)} buildings ({os.path.basename(lgl_path)})")

    keep, dropped, conflicts, rows, seen = [], [], [], [], set()
    for b in lgl:
        if gml_id(b) in seen:            # same building delivered twice (WFS paging)
            continue
        seen.add(gml_id(b))
        fp, z0, z1 = describe(b)
        if fp.is_empty:
            continue
        ov = fp.intersection(u_fp).area
        share = ov / max(min(fp.area, u_fp.area), 1e-9)
        role = "neighbour"
        if share >= SAME_BUILDING:
            role = "LGL copy of Bau 4 (dropped)"
            dropped.append((b, fp, z0, z1, ov))
        else:
            if ov > TOUCH_M2:
                role = f"neighbour, overlaps Bau 4 by {ov:.1f} m2"
                conflicts.append((gml_id(b), ov))
            keep.append(b)
        c = fp.centroid
        rows.append([gml_id(b), role, f"{c.x:.1f}", f"{c.y:.1f}", f"{fp.area:.1f}",
                     f"{z0:.2f}", f"{z1:.2f}", f"{z1 - z0:.2f}"])

    # ---- comparison of the two Bau 4 versions --------------------------------
    print("\nBau 4: university vs LGL")
    if not dropped:
        print("  LGL file has no building on the Bau 4 footprint. Is Bau 4 inside the bbox?")
    for b, fp, z0, z1, ov in dropped:
        iou = ov / fp.union(u_fp).area
        print(f"  {'':22}{'university':>12}{'LGL':>12}")
        print(f"  {'footprint m2':22}{u_fp.area:12.1f}{fp.area:12.1f}")
        print(f"  {'overlap (IoU)':22}{'':12}{iou:12.2f}")
        print(f"  {'ground z (min) m':22}{u_z0:12.2f}{z0:12.2f}")
        print(f"  {'top z (max) m':22}{u_z1:12.2f}{z1:12.2f}")
        print(f"  {'height m':22}{u_z1 - u_z0:12.2f}{z1 - z0:12.2f}")
        flags = []
        if iou < 0.85:
            flags.append("footprints differ noticeably: check which matches the 2024 site")
        if abs(z0 - u_z0) > 1.0:
            flags.append(f"ground heights differ by {z0 - u_z0:+.2f} m: height datum or terrain mismatch")
        if abs((z1 - z0) - (u_z1 - u_z0)) > 1.0:
            flags.append("building heights differ by more than 1 m")
        for f in flags or ["versions agree within 1 m and IoU >= 0.85"]:
            print(f"  -> {f}")

    # ---- ground-height consistency near Bau 4 ---------------------------------
    near = [float(r[5]) for r in rows if r[1].startswith("neighbour")
            and np.hypot(float(r[2]) - u_fp.centroid.x, float(r[3]) - u_fp.centroid.y) < 100]
    if near:
        print(f"\nLGL neighbours within 100 m: {len(near)}, ground z median {np.median(near):.2f} m "
              f"(range {min(near):.2f}-{max(near):.2f}); university Bau 4 ground {u_z0:.2f} m")
    for i, ov in conflicts:
        print(f"WARNING: {i} overlaps the university Bau 4 footprint by {ov:.1f} m2")

    # ---- write the two merged files -------------------------------------------
    os.makedirs(OUT_DIR, exist_ok=True)
    for lod, ub in uni.items():
        model = ET.Element(f"{CORE}CityModel")
        ET.SubElement(model, f"{G}name").text = (
            f"Bau 4 ({lod}, HFT NeqModPlus) with LGL-BW LoD2 surroundings")
        bau4 = copy.deepcopy(ub)
        bau4.set(f"{G}id", CFG["bau4"]["gml_id"])
        set_source(bau4, "HFT NeqModPlus")
        ET.SubElement(model, f"{CORE}cityObjectMember").append(bau4)
        for b in keep:
            nb = copy.deepcopy(b)
            set_source(nb, "LGL-BW LoD2")
            ET.SubElement(model, f"{CORE}cityObjectMember").append(nb)
        tree = ET.ElementTree(model)
        ET.indent(tree, space="  ")
        out = os.path.join(OUT_DIR, f"bau4_{lod}_with_surroundings.gml")
        with open(out, "wb") as f:             # binary: LF on every platform, as on Linux
            tree.write(f, encoding="utf-8", xml_declaration=True)
        print(f"wrote {pipeline_config.shown(out, CFG["root"])}  (Bau 4 + {len(keep)} neighbours)")

    rep = os.path.join(OUT_DIR, "merge_report.csv")
    with open(rep, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["gml_id", "role", "centroid_x", "centroid_y", "footprint_m2",
                    "ground_z", "top_z", "height_m"])
        w.writerows(rows)
    print(f"wrote {pipeline_config.shown(rep, CFG['root'])}")


if __name__ == "__main__":
    main()
