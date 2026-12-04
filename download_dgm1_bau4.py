#!/usr/bin/env python3
"""
Download LGL-BW DGM1 terrain (1 m) for the Bau 4 area and cut it to the
same 800 m x 800 m box as download_bau4_surroundings_lod2.py.

Source: LGL Open GeoData, 2 km tiles named
    https://opengeodata.lgl-bw.de/data/dgm/dgm1_32_<E>_<N>_2_bw.zip
where E is an odd km easting and N an even km northing (lower-left corner).
This naming is taken from the QGIS plugin "Open Geodata Downloader BW";
if a tile comes back 404, download it by hand from opengeodata.lgl-bw.de,
put the zip in Incoming/DGM1/ and run the script again: zips already
there are used without downloading.

Usage:
    python3 download_dgm1_bau4.py
No arguments: the box and the output folder are set in pipeline.toml
([area] and [paths].dgm_dir).

Output in Incoming/DGM1/:
    dgm1_32_*_2_bw.zip          raw tiles
    dgm1_bau4_area.asc          clipped grid, ESRI ASCII (opens in QGIS)
    dgm1_bau4_area.npz          same grid for Python (x, y cell centres, z)
and a printout of the terrain inside Bau 4's bounding box (BAU4 below; a
diagnostic only, it prints nothing for another area).
Needs: requests, numpy.
"""
import io
import os
import re
import sys
import zipfile
import numpy as np
import requests
import pipeline_config

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = pipeline_config.load()
OUT = CFG["paths"]["dgm_dir"]
URL = "https://opengeodata.lgl-bw.de/data/dgm/dgm1_32_{e}_{n}_2_bw.zip"
BOX = [float(v) for v in CFG["area"]["box"]]
BAU4 = (512591.0, 5402991.5, 512630.0, 5403049.1)   # university Bau 4 bounding box
NODATA = -9999.0


def tiles(x0, y0, x1, y1):
    """2 km tiles (odd km easting, even km northing) that touch the box."""
    es = range(int(x0 // 1000) - 1, int(x1 // 1000) + 1)
    ns = range(int(y0 // 1000) - 1, int(y1 // 1000) + 1)
    return [(e, n) for e in es if e % 2 == 1 for n in ns if n % 2 == 0
            if e * 1000 < x1 and (e + 2) * 1000 > x0 and n * 1000 < y1 and (n + 2) * 1000 > y0]


def fetch(e, n):
    name = f"dgm1_32_{e}_{n}_2_bw.zip"
    path = os.path.join(OUT, name)
    if os.path.exists(path):
        print(f"  {name}: already here")
        return path
    url = URL.format(e=e, n=n)
    r = requests.get(url, timeout=300, headers={"User-Agent": "HFT Stuttgart thesis"})
    if r.status_code != 200:
        print(f"  {name}: HTTP {r.status_code} -> download by hand, see the note at the top")
        return None
    with open(path, "wb") as f:
        f.write(r.content)
    print(f"  {name}: {len(r.content) / 1e6:.1f} MB")
    return path


def read_points(path, x0, y0, x1, y1):
    """XYZ points from every .xyz/.txt in the zip, kept only inside the box."""
    out = []
    with zipfile.ZipFile(path) as z:
        for member in z.namelist():
            if not member.lower().endswith(".xyz"):     # skip metadata/licence files
                continue
            text = z.read(member).decode("ascii", "ignore")
            text = re.sub(r"[;,\t]", " ", text)
            # keep only lines that start with a number (drops any header lines)
            lines = [ln for ln in text.splitlines() if ln[:1].isdigit()]
            if not lines:
                continue
            p = np.loadtxt(io.StringIO("\n".join(lines)), usecols=(0, 1, 2))
            keep = (p[:, 0] >= x0 - 1) & (p[:, 0] <= x1 + 1) & (p[:, 1] >= y0 - 1) & (p[:, 1] <= y1 + 1)
            out.append(p[keep])
            print(f"    {member}: {len(p):,} points, {keep.sum():,} in the box")
    return np.vstack(out) if out else np.zeros((0, 3))


def grid(pts):
    xs, ys = np.unique(pts[:, 0]), np.unique(pts[:, 1])
    dx = np.median(np.diff(xs)) if len(xs) > 1 else 1.0
    if abs(dx - 1.0) > 1e-3:
        print(f"WARNING: point spacing is {dx} m, not 1 m")
    xi = np.rint((pts[:, 0] - xs[0]) / dx).astype(int)
    yi = np.rint((pts[:, 1] - ys[0]) / dx).astype(int)
    z = np.full((yi.max() + 1, xi.max() + 1), NODATA)
    z[yi, xi] = pts[:, 2]
    x = xs[0] + np.arange(z.shape[1]) * dx
    y = ys[0] + np.arange(z.shape[0]) * dx
    return x, y, z, dx


def main():
    os.makedirs(OUT, exist_ok=True)
    x0, y0, x1, y1 = BOX
    print(f"box (EPSG:25832): {x0:.0f} {y0:.0f} {x1:.0f} {y1:.0f}")
    pts, failed = [], []
    for e, n in tiles(x0, y0, x1, y1):
        p = fetch(e, n)
        if p:
            pts.append(read_points(p, x0, y0, x1, y1))
        else:
            failed.append(f"dgm1_32_{e}_{n}_2_bw.zip")
    if failed:  # write nothing: a partial grid would be skipped on every later run
        sys.exit("Missing DGM1 tile(s): " + ", ".join(failed) + f". Download them by hand into {OUT} "
                 "and run the dgm step again.")
    if not pts or not sum(len(p) for p in pts):
        sys.exit("No terrain points found for the box.")
    pts = np.vstack(pts)
    x, y, z, dx = grid(pts)
    missing = int((z == NODATA).sum())

    # ESRI ASCII grid: rows from north to south, corner = cell edge
    asc = os.path.join(OUT, "dgm1_bau4_area.asc")
    with open(asc, "w") as f:
        f.write(f"ncols {z.shape[1]}\nnrows {z.shape[0]}\n"
                f"xllcorner {x[0] - dx / 2:.3f}\nyllcorner {y[0] - dx / 2:.3f}\n"
                f"cellsize {dx:g}\nNODATA_value {NODATA:g}\n")
        np.savetxt(f, z[::-1], fmt="%.2f")
    np.savez_compressed(os.path.join(OUT, "dgm1_bau4_area.npz"), x=x, y=y, z=z)
    ok = z[z != NODATA]
    print(f"\ngrid {z.shape[1]} x {z.shape[0]} at {dx:g} m, cell centres from ({x[0]:.2f}, {y[0]:.2f})")
    print(f"terrain {ok.min():.2f}-{ok.max():.2f} m, missing cells {missing}")
    print(f"wrote {pipeline_config.shown(asc, CFG["root"])} and dgm1_bau4_area.npz")

    bx0, by0, bx1, by1 = BAU4
    sub = z[(y >= by0)[:, None] & (y <= by1)[:, None] & (x >= bx0)[None] & (x <= bx1)[None]]
    sub = sub[sub != NODATA]
    if len(sub):
        print(f"\nTerrain inside the Bau 4 bounding box: min {sub.min():.2f}, mean {sub.mean():.2f}, "
              f"max {sub.max():.2f} m  (slope across it {sub.max() - sub.min():.1f} m)")
        print("  compare with the 'ground z (min)' row printed by merge_bau4_surroundings.py")


if __name__ == "__main__":
    main()
