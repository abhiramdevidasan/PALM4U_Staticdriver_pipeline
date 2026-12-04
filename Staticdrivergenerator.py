#!/usr/bin/env python3
"""
PALM static drivers for the Bau 4 (Building 4, HFT Stuttgart) runs: university
Bau 4 + LGL-BW neighbours on DGM1 terrain.

Settings (paths, domains, Bau 4 ids, tree and land-cover assumptions) are in
pipeline.toml; the values below are the defaults it ships with.

Inputs (made by the other scripts in this folder)
  Working Folder/Merged CityGML/bau4_LoD1_with_surroundings.gml
  Working Folder/Merged CityGML/bau4_LoD2_with_surroundings.gml
  Working Folder/Merged CityGML/merge_report.csv     (LGL roof height of Bau 4)
  Incoming/DGM1/dgm1_bau4_area.npz                   (1 m terrain)

Height rules (a design decision for the Bau 4 case)
  * Every building stands on the LOWEST DGM1 point under its ground
    footprint (the rule LGL already uses; checked: median gap -0.06 m).
  * Bau 4 keeps the university shape but is moved down so its ridge matches
    LGL's measured roof (274.64 m): shift = LGL top - university top
    (about -1.68 m). The same shift is used for LoD1 and LoD2.
  * Walls inside the ground footprint are extended down to that base;
    overhangs (canopy, outer stair) keep their own underside.
  * Terrain (zt) is the DGM1 mean over each grid cell, set flat to the
    building base under every building, relative to origin_z = floor of the
    lowest terrain in the PARENT domain (shared by all domains, as nesting needs).
  * buildings_2d = building height above its base (top face of highest cell).
    buildings_3d is written when any column has a gap (overhangs); its z axis is
    [0, dz/2, 3dz/2, ...] with a ground level at index 0, as PALM requires.

IDs and types
  Bau 4: building_id 4, building_type 5 (office 1951-2000; built 1962).
  Neighbours: building_id 101, 102, ...; type from the ALKIS function code
  (1xxx residential -> 2, otherwise -> 5). Neighbours are identical in every
  run, so their type only has to be plausible.

Ground cover and trees: from landcover.py. The ENVI-met study's
land-cover map and listed trees around Bau 4, OpenStreetMap for the rest of
the parent, asphalt/concrete mix where neither maps anything; soil loam
(soil_type 3) under every non-water cell. Trees go in as 3D leaf area density
(lad), so the _p3d needs &plant_canopy_parameters canopy_mode = 'read_from_file'.

Domains (set in pipeline.toml, [domains.<name>])
  parent      4 m, 192 x 192 cells (768 m), centred on Bau 4
  child       1 m, 192 x 192 cells (192 m), centred on Bau 4, on the parent grid
  child_dz2   as child with dz = 2 m (vertical-resolution sensitivity check)

Usage
  python run_pipeline.py                                  # whole pipeline
  python Staticdrivergenerator.py                         # all domains, LoD1 + LoD2
  python Staticdrivergenerator.py parent child            # chosen domains
Output: the out_dir of pipeline.toml, bau4_<lod>_<domain>_static.nc
Needs: numpy, shapely >= 2, netCDF4, and for landcover.py pyshp, pyproj.
"""
import csv
import math
import os
import sys
import xml.etree.ElementTree as ET
import numpy as np
import shapely
from shapely.geometry import Polygon
from shapely.ops import unary_union
import landcover
import pipeline_config

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CFG = pipeline_config.load()
MERGED = CFG["paths"]["merged_dir"]
GML = {"lod1": os.path.join(MERGED, "bau4_LoD1_with_surroundings.gml"),
       "lod2": os.path.join(MERGED, "bau4_LoD2_with_surroundings.gml")}
REPORT = os.path.join(MERGED, "merge_report.csv")
DGM = os.path.join(CFG["paths"]["dgm_dir"], "dgm1_bau4_area.npz")
OUT = CFG["paths"]["out_dir"]

# lower-left corner (cell edge) in EPSG:25832, whole metres, child on the 4 m parent grid
DOMAINS = CFG["domains"]
BAU4_GMLID, BAU4_ID, BAU4_TYPE = (CFG["bau4"]["gml_id"], CFG["bau4"]["building_id"],
                                  CFG["bau4"]["building_type"])
ORIGIN_TIME = CFG["driver"]["origin_time"]
FILL_F, FILL_B, FILL_I = -9999.0, -127, -9999

NS_G, NS_B, NS_C = ("{http://www.opengis.net/gml}", "{http://www.opengis.net/citygml/building/2.0}",
                    "{http://www.opengis.net/citygml/2.0}")


# ---------------------------------------------------------------- reading ---
def ring(el):
    return np.array(el.text.split(), float).reshape(-1, 3)


def poly2d(p):
    ext = p.find(f"{NS_G}exterior//{NS_G}posList")
    if ext is None:
        return None, None
    e = ring(ext)
    holes = [ring(h)[:, :2] for h in p.findall(f"{NS_G}interior//{NS_G}posList")]
    return e, Polygon(e[:, :2], holes).buffer(0)


class Building:
    def __init__(self, el):
        self.gml_id = el.get(f"{NS_G}id")
        f = el.find(f"{NS_B}function")
        self.function = f.text.split("_")[-1] if f is not None and f.text else ""
        self.planes, shapes, ground = [], [], []
        self.zmax = max(float(ring(pl)[:, 2].max()) for pl in el.iter(f"{NS_G}posList"))
        for p in el.iter(f"{NS_G}Polygon"):
            e, shp = poly2d(p)
            if shp is None or shp.area < 1e-4:
                continue
            # plane from the Newell normal; skip (near-)vertical walls, rays never cross them
            n = np.zeros(3)
            for a, b in zip(e, np.roll(e, -1, axis=0)):
                n += [(a[1] - b[1]) * (a[2] + b[2]), (a[2] - b[2]) * (a[0] + b[0]),
                      (a[0] - b[0]) * (a[1] + b[1])]
            if np.linalg.norm(n) == 0 or abs(n[2]) / np.linalg.norm(n) < 0.05:
                continue
            mx, my, mz = e[:, 0].mean(), e[:, 1].mean(), e[:, 2].mean()
            c = np.array([-n[0] / n[2], -n[1] / n[2], mz])     # z = c0 (x-mx) + c1 (y-my) + c2
            self.planes.append([shp, mx, my, c])
            shapes.append(shp)
        for gs in el.iter(f"{NS_B}GroundSurface"):
            for p in gs.iter(f"{NS_G}Polygon"):
                _, shp = poly2d(p)
                if shp is not None and shp.area > 1e-4:
                    ground.append(shp)
        self.fp = unary_union(shapes) if shapes else Polygon()
        self.ground = unary_union(ground) if ground else self.fp
        self.base = None

    def shift(self, dz):
        self.zmax += dz
        for pl in self.planes:
            pl[3][2] += dz


def read_buildings(path):
    root = ET.parse(path).getroot()
    out = []
    for m in root.findall(f"{NS_C}cityObjectMember"):
        b = m.find(f"{NS_B}Building")
        if b is not None:
            bd = Building(b)
            if bd.planes:
                out.append(bd)
    return out


def lgl_bau4_top():
    with open(REPORT, newline="") as f:
        rows = [r for r in csv.DictReader(f) if r["role"].startswith("LGL copy of Bau 4")]
    if len(rows) != 1:
        sys.exit(f"{REPORT} must have exactly one 'LGL copy of Bau 4' row, found {len(rows)}; "
                 "run merge_bau4_surroundings.py first.")
    return float(rows[0]["top_z"])


def lower_left_latlon(x0, y0):
    """(lat, lon) of a lower-left corner given in EPSG:25832."""
    from pyproj import Transformer
    lon, lat = Transformer.from_crs(25832, 4326, always_xy=True).transform(x0, y0)
    return lat, lon


def max_z(b):
    """Highest vertex of the building (after any shift)."""
    return b.zmax


def lost_reason(b, dz):
    return "lower than dz/2" if max_z(b) - b.base < dz / 2 else "no cell centre inside footprint"


def lost_entry(b, dz):
    return dict(gml_id=b.gml_id, footprint_m2=round(b.fp.area, 1),
                height_m=round(max_z(b) - b.base, 1), reason=lost_reason(b, dz))


# ---------------------------------------------------------------- terrain ---
class Terrain:
    def __init__(self, path):
        d = np.load(path)
        self.x, self.y, self.z = d["x"], d["y"], d["z"]
        if (self.z == FILL_F).any():
            raise SystemExit("DGM1 grid has missing cells.")
        self.ex, self.ey = self.x[0] - 0.5, self.y[0] - 0.5      # grid edge

    def lowest_under(self, shape):
        x0, y0, x1, y1 = shape.bounds
        i = np.where((self.x >= x0) & (self.x <= x1))[0]
        j = np.where((self.y >= y0) & (self.y <= y1))[0]
        if len(i) and len(j):
            X, Y = np.meshgrid(self.x[i], self.y[j])
            inside = shapely.contains_xy(shape, X, Y)
            if inside.any():
                return float(self.z[np.ix_(j, i)][inside].min())
        c = shape.representative_point()                         # tiny footprint
        return float(self.z[np.abs(self.y - c.y).argmin(), np.abs(self.x - c.x).argmin()])

    def block_mean(self, d):
        k = int(d["dx"])
        i0, j0 = int(round(d["x0"] - self.ex)), int(round(d["y0"] - self.ey))
        sub = self.z[j0:j0 + d["ny"] * k, i0:i0 + d["nx"] * k]
        if i0 < 0 or j0 < 0 or sub.shape != (d["ny"] * k, d["nx"] * k):
            raise SystemExit("Domain reaches outside the DGM1 area; enlarge the download box.")
        return sub.reshape(d["ny"], k, d["nx"], k).mean(axis=(1, 3))


# ---------------------------------------------------------------- voxels ----
def intervals(b, X, Y):
    """Solid intervals (absolute z) for each column centre (X, Y)."""
    Z = np.full((len(b.planes), X.size), np.nan)
    for k, (shp, mx, my, c) in enumerate(b.planes):
        m = shapely.contains_xy(shp, X, Y)
        Z[k, m] = c[0] * (X[m] - mx) + c[1] * (Y[m] - my) + c[2]
    out = []
    for col in Z.T:
        zs = np.sort(col[~np.isnan(col)])
        if len(zs):
            zs = zs[np.r_[True, np.diff(zs) > 1e-3]]          # shared edges count once
        out.append(list(zip(zs[0::2], zs[1::2])))
    return out


def build(domain, buildings, terrain, origin_z):
    d = DOMAINS[domain]
    dx, dz, nx, ny = d["dx"], d["dz"], d["nx"], d["ny"]
    xs = d["x0"] + (np.arange(nx) + 0.5) * dx
    ys = d["y0"] + (np.arange(ny) + 0.5) * dx
    hmax = max(max_z(b) - b.base for b in buildings)
    nz = int(math.ceil(hmax / dz)) + 2
    zc = (np.arange(nz) + 0.5) * dz
    vox = np.zeros((nz, ny, nx), bool)
    bid = np.full((ny, nx), FILL_I, np.int32)
    btype = np.full((ny, nx), FILL_B, np.int8)
    zt = terrain.block_mean(d) - origin_z
    stats = {"conflict_cells": 0, "lost": [], "edge_cells": 0}
    edges = shapely.box(d["x0"], d["y0"], d["x0"] + nx * dx, d["y0"] + ny * dx)

    for n, b in enumerate(buildings):
        x0, y0, x1, y1 = b.fp.bounds
        i = np.where((xs >= x0) & (xs <= x1))[0]
        j = np.where((ys >= y0) & (ys <= y1))[0]
        if not len(i) or not len(j):                    # no cell centre inside the bounding box
            if b.fp.intersects(edges):
                stats["lost"].append(lost_entry(b, dz))
            continue
        J, I = np.meshgrid(j, i, indexing="ij")
        X, Y = xs[I].ravel(), ys[J].ravel()
        on_ground = shapely.contains_xy(b.ground, X, Y)
        placed = 0
        for jj, ii, g, ivs in zip(J.ravel(), I.ravel(), on_ground, intervals(b, X, Y)):
            if not ivs:
                continue
            rel = [(a - b.base, t - b.base) for a, t in ivs]
            if g:                                       # wall reaches the ground
                rel[0] = (min(rel[0][0], 0.0), rel[0][1])
            rel = [(max(a, 0.0), t) for a, t in rel if t > 0]
            col = np.zeros(nz, bool)
            for a, t in rel:
                col |= (zc > a) & (zc < t)
            if not col.any():
                continue
            if bid[jj, ii] != FILL_I:                   # another building already here
                stats["conflict_cells"] += 1
                continue
            vox[:, jj, ii] = col
            bid[jj, ii] = b.id
            btype[jj, ii] = b.type
            zt[jj, ii] = b.base - origin_z
            placed += 1
        if placed == 0 and b.fp.intersects(edges):
            stats["lost"].append(lost_entry(b, dz))

    cols = vox.any(0)
    top = np.where(cols, (nz - np.argmax(vox[::-1], axis=0)) * dz, FILL_F)
    gaps = bool((cols & (vox.sum(0) * dz < np.where(cols, top, 0) - 1e-6)).any() or (vox[0] != cols).any())
    edge = np.zeros_like(cols)
    edge[0, :] = edge[-1, :] = edge[:, 0] = edge[:, -1] = True
    stats["edge_cells"] = int((cols & edge).sum())
    return dict(xs=xs, ys=ys, vox=vox, cols=cols, ground=vox[0], top=top, bid=bid, btype=btype, zt=zt,
                gaps=gaps, nz=nz, stats=stats, d=d)


# ---------------------------------------------------------------- writing ---
def write(path, r, origin_z, cover, lad):
    from netCDF4 import Dataset
    d, ny, nx = r["d"], r["d"]["ny"], r["d"]["nx"]
    cols, ground = r["cols"], r["ground"]       # ground: solid at ground level (not under eaves)
    kind, typ = cover // 100, (cover % 100).astype("i1")
    with Dataset(path, "w", format="NETCDF4") as ds:
        ds.Conventions = "CF-1.7"
        ds.title = "PALM static driver: HFT Bau 4 with LGL-BW surroundings on DGM1"
        ds.creation_date = __import__("datetime").datetime.now(
            __import__("datetime").timezone.utc).strftime("%Y-%m-%d %H:%M:%S +00")
        ds.rotation_angle = 0.0                     # required by PALM (NCF0524 without it)
        ds.origin_x, ds.origin_y, ds.origin_z = float(d["x0"]), float(d["y0"]), float(origin_z)
        ds.origin_lat, ds.origin_lon = lower_left_latlon(d["x0"], d["y0"])
        ds.origin_time = ORIGIN_TIME
        ds.source = ("HFT NeqModPlus Bau 4 + LGL-BW LoD2 neighbours + LGL DGM1 (2023); ground cover "
                     "and trees: HFT ENVI-met campus model (2024) + OpenStreetMap contributors (ODbL)")
        ds.createDimension("x", nx)
        ds.createDimension("y", ny)
        ds.createVariable("x", "f4", ("x",))[:] = (np.arange(nx) + 0.5) * d["dx"]
        ds.createVariable("y", "f4", ("y",))[:] = (np.arange(ny) + 0.5) * d["dx"]
        ds["x"].units = ds["y"].units = "m"

        def var(name, data, dtype, fill, dims=("y", "x"), **att):
            v = ds.createVariable(name, dtype, dims, fill_value=fill)
            v[:] = data
            for a, val in att.items():
                setattr(v, a, val)

        var("zt", r["zt"], "f4", FILL_F, units="m", long_name="terrain_height")
        var("buildings_2d", r["top"], "f4", FILL_F, units="m", long_name="buildings", lod=np.int32(1))
        if r["gaps"]:
            # PALM's axis for 3d buildings: index 0 = ground level (z = 0), index k >= 1 = cell
            # centre (k - 0.5) dz (PAC0337 otherwise; same as the team's static-driver editor). The ground
            # level is building wherever the lowest cell is.
            v = np.concatenate([r["vox"][:1], r["vox"]]).astype("i1")
            ds.createDimension("z", r["nz"] + 1)
            ds.createVariable("z", "f4", ("z",))[:] = np.r_[0.0, (np.arange(r["nz"]) + 0.5) * d["dz"]]
            ds["z"].units = "m"
            var("buildings_3d", v, "i1", np.int8(FILL_B), dims=("z", "y", "x"),
                long_name="buildings", lod=np.int32(2))
        var("building_id", r["bid"], "i4", np.int32(FILL_I), long_name="building id")
        var("building_type", r["btype"], "i1", np.int8(FILL_B), long_name="building type")
        # exactly one surface type per non-building cell; loam under everything but water
        var("vegetation_type", np.where(~ground & (kind == 1), typ, FILL_B), "i1", np.int8(FILL_B),
            long_name="vegetation type")
        var("pavement_type", np.where(~ground & (kind == 2), typ, FILL_B), "i1", np.int8(FILL_B),
            long_name="pavement type")
        var("water_type", np.where(~ground & (kind == 3), typ, FILL_B), "i1", np.int8(FILL_B),
            long_name="water type")
        var("soil_type", np.where(~ground & (kind != 3), 3, FILL_B), "i1", np.int8(FILL_B),
            long_name="soil type", lod=np.int32(1))
        # trees: terrain-following, same [0, dz/2, 3dz/2, ...] axis as buildings_3d
        ds.createDimension("zlad", lad.shape[0])
        ds.createVariable("zlad", "f4", ("zlad",))[:] = np.r_[0.0, (np.arange(lad.shape[0] - 1) + 0.5) * d["dz"]]
        ds["zlad"].units = "m"
        var("lad", lad, "f4", FILL_F, dims=("zlad", "y", "x"), units="m2/m3",
            long_name="leaf area density")


# ---------------------------------------------------------------- main ------
def main(domains=None):
    if domains is None:
        domains = list(DOMAINS)
    unknown = [d for d in domains if d not in DOMAINS]
    if unknown:
        raise SystemExit(f"Unknown domain(s): {', '.join(unknown)}. Configured: {', '.join(DOMAINS)}")
    terrain = Terrain(DGM)
    p = DOMAINS["parent"]
    parent_terrain = terrain.block_mean(p)
    lgl_top = lgl_bau4_top()
    land = None
    os.makedirs(OUT, exist_ok=True)

    shift = None
    lost_all = {}
    for lod, path in GML.items():
        blds = read_buildings(path)
        bau4 = [b for b in blds if b.gml_id == BAU4_GMLID]
        if len(bau4) != 1:
            sys.exit(f"{os.path.basename(path)}: Bau 4 ({BAU4_GMLID}) not found.")
        bau4 = bau4[0]
        if shift is None:                       # shift from the LoD2 ridge, used for both LoDs
            lod2_top = max_z([b for b in read_buildings(GML["lod2"]) if b.gml_id == BAU4_GMLID][0])
            shift = lgl_top - lod2_top
            print(f"Bau 4 roof shift: LGL {lgl_top:.2f} - university {lod2_top:.2f} = {shift:+.2f} m")
        bau4.shift(shift)
        others = [b for b in blds if b is not bau4]
        for b in others:
            b.base = terrain.lowest_under(b.ground)
        bau4.base = terrain.lowest_under(bau4.ground)
        bau4.id, bau4.type = BAU4_ID, BAU4_TYPE
        for k, b in enumerate(others):
            b.id = 101 + k
            b.type = 2 if b.function[:1] == "1" else 5
        blds = [bau4] + others                  # Bau 4 first: it wins any shared cell
        if land is None:                        # footprints only mask the laser canopy
            land = landcover.LandCover([b.fp for b in blds])
            c = land.canopy
            land.write_tree_table(os.path.join(OUT, "trees_measured.csv"))
            print(f"Trees from DOM1: {int((c.area > 0).sum())} of {len(land.trees)} listed trees seen, "
                  f"{len(c.fallback)} ENVI-met trees not seen (parametric), {len(c.dropped)} OSM dropped, "
                  f"{c.free} m2 canopy on green ground away from listed trees, "
                  f"{c.not_trees} slender patches dropped as structures")
        origin_z = math.floor(min(parent_terrain.min(),
                                  min(b.base for b in blds if b.fp.intersects(shapely.box(
                                      p["x0"], p["y0"], p["x0"] + p["nx"] * p["dx"],
                                      p["y0"] + p["ny"] * p["dx"]))))
                              )
        print(f"\n{lod.upper()}: {len(blds)} buildings; Bau 4 base {bau4.base:.2f} m, "
              f"top {max_z(bau4):.2f} m, height {max_z(bau4) - bau4.base:.2f} m; origin_z {origin_z} m")

        for dom in domains:
            r = build(dom, blds, terrain, origin_z)
            d, s = r["d"], r["stats"]
            name = f"bau4_{lod}_{dom}_static.nc"
            cover, src = land.for_domain(d)
            lad, used, lost = land.lad(d, r["cols"])
            write(os.path.join(OUT, name), r, origin_z, cover, lad)
            b4 = r["bid"] == BAU4_ID
            nb = len(set(np.unique(r["bid"])) - {FILL_I})
            print(f"  {name}: {d['nx']}x{d['ny']} at {d['dx']:g} m (dz {d['dz']:g}), "
                  f"{nb} buildings, Bau 4 {int(b4.sum())} columns, max {r['top'][b4].max():.0f} m"
                  f"{', buildings_3d' if r['gaps'] else ''}; zt {r['zt'].min():.1f}-{r['zt'].max():.1f} m")
            if s["conflict_cells"]:
                print(f"    {s['conflict_cells']} cells claimed by two buildings (first one kept)")
            if s["edge_cells"]:
                print(f"    {s['edge_cells']} building cells on the domain edge")
            lost_all[name] = s["lost"]
            if s["lost"]:
                print(f"    {len(s['lost'])} buildings lost (no cell filled):")
                for L in s["lost"]:
                    print(f"      {L['gml_id']}: {L['footprint_m2']} m2, {L['height_m']} m high, {L['reason']}")
            n, rows, by_src = landcover.summary(cover, src, r["ground"])
            print("    ground: " + ", ".join(f"{name} {100 * c / n:.0f} %" for c, name in rows if c / n >= 0.01))
            print("    source: " + ", ".join(f"{k} {100 * v / n:.0f} %" for k, v in by_src.items()))
            leaf = float(lad.sum() * d["dx"] ** 2 * d["dz"])
            print(f"    trees: {len(used)} ({sum(t.source == 'ENVI-met' for t in used)} ENVI-met), "
                  f"leaf area {leaf:.0f} m2, {lost:.0f} m2 dropped inside buildings, "
                  f"lad max {lad.max():.2f} m2/m3, {lad.shape[0]} zlad levels")

    c = DOMAINS.get("child")
    if c:
        print(f"\nNesting: child lower-left relative to parent = "
              f"({c['x0'] - p['x0']}, {c['y0'] - p['y0']}) m")
    return {"lost_buildings": lost_all}


if __name__ == "__main__":
    main(sys.argv[1:] or None)
