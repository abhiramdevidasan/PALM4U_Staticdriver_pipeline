#!/usr/bin/env python3
"""
Overview maps of the static drivers (out_dir of pipeline.toml) (ground cover, trees, terrain), one PNG
per domain, for checking by eye before copying the drivers to the PALM machine.

Usage:
    python plot_static_overview.py            # LoD2 parent and child
Output: overview_<lod>_<domain>.png in the out_dir of pipeline.toml
Needs: numpy, netCDF4, matplotlib.
"""
import os
import sys
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import ListedColormap, BoundaryNorm
from matplotlib.patches import Patch
from netCDF4 import Dataset

import pipeline_config

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = pipeline_config.load()
DIR = CFG["paths"]["out_dir"]

# (label, colour) per cover; building first
CLASSES = [("building", "#6b6b6b"), ("short grass", "#8cc63f"), ("shrubs", "#4f8a2b"),
           ("bare soil", "#c8a46e"), ("asphalt", "#3a3a40"), ("concrete", "#bdbdb5"),
           ("paving stones", "#d9a066"), ("sett / cobbles", "#a0522d"),
           ("gravel / pebbles", "#d8cfa8"), ("other paving", "#b07cc6"),
           ("unmapped (asphalt/concrete mix)", "#e05a5a"), ("water", "#3d8bd9")]
VEG = {3: 1, 16: 2, 1: 3}
PAV = {2: 4, 3: 5, 5: 6, 4: 7, 6: 7, 9: 8, 10: 8, 11: 8, 1: 10}


def cover_index(ds):
    g = lambda v: np.ma.filled(ds[v][:].astype(float), np.nan)
    out = np.full(ds["zt"].shape, 9, int)                    # other paving by default
    veg, pav, wat = g("vegetation_type"), g("pavement_type"), g("water_type")
    for t, k in VEG.items():
        out[veg == t] = k
    out[~np.isnan(pav)] = 9
    for t, k in PAV.items():
        out[pav == t] = k
    out[~np.isnan(wat)] = 11
    out[~np.isnan(g("buildings_2d"))] = 0
    return out


def plot(lod, dom):
    path = os.path.join(DIR, f"bau4_{lod}_{dom}_static.nc")
    with Dataset(path) as ds:
        dx = float(ds["x"][1] - ds["x"][0])
        dz = float(ds["zlad"][2] - ds["zlad"][1])
        ext = [0, ds.dimensions["x"].size * dx, 0, ds.dimensions["y"].size * dx]
        cov = cover_index(ds)
        lai = np.ma.filled(ds["lad"][:], 0).sum(0) * dz
        zt = np.ma.filled(ds["zt"][:], np.nan)
        bid = np.ma.filled(ds["building_id"][:], -1)
        x0, y0 = ds.origin_x, ds.origin_y

    fig, ax = plt.subplots(1, 3, figsize=(19, 6.6), constrained_layout=True)
    cmap = ListedColormap([c for _, c in CLASSES])
    ax[0].imshow(cov, origin="lower", extent=ext, cmap=cmap,
                 norm=BoundaryNorm(np.arange(len(CLASSES) + 1) - 0.5, len(CLASSES)), interpolation="nearest")
    present = sorted(set(np.unique(cov)))
    ax[0].legend(handles=[Patch(color=CLASSES[k][1], label=CLASSES[k][0]) for k in present],
                 loc="upper left", bbox_to_anchor=(0, -0.06), ncol=3, fontsize=8, frameon=False)
    ax[0].set_title("Ground cover")

    shade = np.where(bid >= 0, 1.0, np.nan)
    ax[1].imshow(np.where(lai > 0, lai, np.nan), origin="lower", extent=ext, cmap="Greens",
                 vmin=0, vmax=max(5, np.nanmax(lai)), interpolation="nearest")
    ax[1].imshow(shade, origin="lower", extent=ext, cmap=ListedColormap(["#9a9a9a"]), interpolation="nearest")
    m = ax[1].images[0]
    fig.colorbar(m, ax=ax[1], shrink=0.8, label="leaf area per cell footprint (m²/m²)")
    ax[1].set_title("Trees (lad summed over height); buildings grey")

    t = ax[2].imshow(zt, origin="lower", extent=ext, cmap="terrain", interpolation="nearest")
    ax[2].contour(np.where(bid == CFG["bau4"]["building_id"], 1, 0), levels=[0.5], colors="red", linewidths=1.2,
                  extent=ext, origin="lower")
    fig.colorbar(t, ax=ax[2], shrink=0.8, label="zt above origin_z (m)")
    ax[2].set_title("Terrain; Bau 4 outlined red")

    for a in ax:
        a.set_xlabel("x (m)")
        a.set_ylabel("y (m)")
    fig.suptitle(f"{os.path.basename(path)}  ·  {dx:g} m grid  ·  origin {x0:.0f} E, {y0:.0f} N (EPSG:25832)")
    out = os.path.join(DIR, f"overview_{lod}_{dom}.png")
    fig.savefig(out, dpi=110)
    plt.close(fig)
    print(out)


def main(domains=None):
    for dom in domains or ["parent", "child"]:
        plot("lod2", dom)


if __name__ == "__main__":
    main(sys.argv[1:] or None)
