#!/usr/bin/env python3
"""
Ground cover and trees for the PALM static drivers. Imported by
Staticdrivergenerator.py; run on its own for a quick summary.

Sources, in order of trust
  1. The ENVI-met land-cover map of an earlier HFT campus study (LC_aoi.shp):
     street, grass, trees, other_paved, building. Covers the child domain
     (99.5 %) and the middle of the parent. Inside it that map decides
     paved / green; OSM only refines the paving material.
  2. OpenStreetMap (Incoming/OSM/osm_bau4_area.json, download_osm_bau4.py) for
     the rest of the parent: landuse, parks, parking, squares, roads (lines
     buffered to a typical width), water, rail.
  3. Anything neither source maps (private yards, block interiors) is
     UNMAPPED below: asphalt/concrete mix. Its share is printed per domain.

Trees
  Positions: the ENVI-met study's 104 listed trees (treets.shp: ENVI-met type +
  height) inside its map; OSM natural=tree points and tree_row lines outside it.
  Crown tops and outlines are measured from LGL DOM1 (laser, flights
  2016-04-06 / 2023-02-11, both leaf-off) minus DGM1: every 1 m pixel more than
  CANOPY_MIN above ground, outside building footprints (+ BUILDING_MARGIN), and
  within TREE_REACH of a listed tree or on green ground, is canopy. It belongs
  to the nearest listed tree; its top is the measured height there. Crown base
  (fraction of that tree's measured height) and LAI stay assumptions
  (TREE_SHAPE): the laser only sees the top of the crown, and no map has LAI.
  Leaf area density is uniform from base to top, so leaf area per m2 of
  canopy footprint = LAI.
  Listed trees with no canopy in DOM1 (planted after 2023, too small, or gone):
  ENVI-met trees keep a parametric crown from their listed height (cylinder /
  ellipsoid, as the ENVI-met shapes in Table 08 of that study); OSM's are dropped.
  Without the DOM1 tiles the generator stops with an error.
  lad is written terrain-following on PALM's [0, dz/2, 3dz/2, ...] axis
  (index 0 = ground, always 0), and set to 0 in building columns.

PALM codes (PIDS): vegetation_type 1 bare soil, 3 short grass, 7 deciduous
broadleaf, 16 deciduous shrubs; pavement_type 1 asphalt/concrete mix,
2 asphalt, 3 concrete, 4 sett, 5 paving stones, 6 cobblestone, 7 metal,
8 wood, 9 gravel, 10 fine gravel, 11 pebblestone, 12 woodchips, 13 tartan,
14 artificial turf, 15 clay; water_type 1 lake, 2 river, 4 pond, 5 fountain.
Internally a cover is one int: kind * 100 + type (kind 1 veg, 2 pav, 3 water).
Needs: numpy, scipy, shapely >= 2, pyshp, pyproj, pillow.
"""
import csv
import json
import math
import os
import numpy as np
import pipeline_config
import shapefile
import shapely
from pyproj import Transformer
from scipy import ndimage
from scipy.spatial import cKDTree
from shapely.geometry import LineString, Point, Polygon, shape
from shapely.ops import polygonize, unary_union

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CFG = pipeline_config.load()
ENVIMET = CFG["paths"]["envimet_dir"]
OSM = CFG["paths"]["osm_json"]
DOM = CFG["paths"]["dom_dir"]
DGM = os.path.join(CFG["paths"]["dgm_dir"], "dgm1_bau4_area.npz")
NODATA_BELOW = -9000      # DOM1 / DGM1 pixels at or below this are nodata (GDAL_NODATA -9999), not heights
CANOPY_MIN = CFG["trees"]["canopy_min"]              # m above ground: lower is shrubs, cars, walls
TREE_REACH = CFG["trees"]["tree_reach"]              # m: canopy this close to a listed tree is a tree crown
TOP_RADIUS = CFG["trees"]["top_radius"]              # m around the trunk point searched for the tree's own top
SLENDER = CFG["trees"]["slender"]                    # patches narrower than this x their height are structures, not crowns
BUILDING_MARGIN = CFG["trees"]["building_margin"]    # m around footprints ignored (wall edges in the laser data)
OTHER_LAI = CFG["trees"]["other_lai"]                # canopy on green ground with no listed tree nearby

# 1 m raster over the DGM1 box (download_dgm1_bau4.py), cell edges on whole metres
BOX = CFG["area"]["box"]

VEG, PAV, WAT = 1, 2, 3
GRASS, BARE, SHRUB, FOREST = 103, 101, 116, 107
MIX, ASPHALT, CONCRETE, PAVING = 201, 202, 203, 205
POND, FOUNTAIN = 304, 305
UNMAPPED = CFG["landcover"]["unmapped_code"]

SURFACE = {"asphalt": 202, "concrete": 203, "concrete:plates": 203, "concrete:lanes": 203,
           "sett": 204, "paving_stones": 205, "tiles": 205, "paved": 205, "grass_paver": 205,
           "cobblestone": 206, "unhewn_cobblestone": 206, "metal": 207, "wood": 208,
           "gravel": 209, "compacted": 209, "fine_gravel": 210, "pebblestone": 211,
           "woodchips": 212, "tartan": 213, "rubber": 213, "artificial_turf": 214, "clay": 215,
           "grass": GRASS, "ground": BARE, "dirt": BARE, "earth": BARE, "sand": BARE}
# carriageway width (m) when OSM has no width/lanes
ROAD_WIDTH = {"primary": 14, "primary_link": 7, "secondary": 12, "secondary_link": 7,
              "tertiary": 10, "tertiary_link": 6, "unclassified": 6, "residential": 7,
              "living_street": 6, "service": 4, "pedestrian": 5, "track": 3, "cycleway": 2,
              "footway": 2, "path": 1.5, "steps": 2, "bridleway": 2}
FOOT = {"pedestrian", "footway", "path", "steps", "cycleway", "bridleway", "track"}
GREEN_LANDUSE = {"grass", "green", "greenery", "meadow", "village_green", "flowerbed",
                 "cemetery", "recreation_ground", "allotments", "plant_nursery"}
GREEN_LEISURE = {"park", "garden", "playground", "dog_park"}

# ENVI-met tree types of the ENVI-met study -> crown shape, crown diameter / height,
# crown base / height, LAI (assumptions; see docstring)
TREE_SHAPE = {code: (v["shape"], v["crown_diameter_ratio"], v["crown_base_ratio"], v["lai"])
              for code, v in CFG["trees"]["shapes"].items()}
OSM_TREE = dict(height=CFG["trees"]["osm_tree_height"], kind=CFG["trees"]["osm_tree_kind"])  # OSM has no heights
TREE_ROW_SPACING = CFG["trees"]["tree_row_spacing"]     # m between trees on a tree_row


def kind(code):
    return np.asarray(code) // 100


# ---------------------------------------------------------------- raster ----
class Raster:
    def __init__(self):
        x0, y0, x1, y1 = BOX
        self.x = np.arange(x0, x1) + 0.5
        self.y = np.arange(y0, y1) + 0.5
        self.code = np.full((len(self.y), len(self.x)), UNMAPPED, np.int16)
        self.source = np.zeros(self.code.shape, np.int8)      # 0 unmapped, 1 OSM, 2 ENVI-met

    def mask(self, geom):
        x0, y0, x1, y1 = geom.bounds
        i = np.where((self.x >= x0) & (self.x <= x1))[0]
        j = np.where((self.y >= y0) & (self.y <= y1))[0]
        if not len(i) or not len(j):
            return None
        X, Y = np.meshgrid(self.x[i], self.y[j])
        m = shapely.contains_xy(geom, X, Y)
        return (slice(j[0], j[-1] + 1), slice(i[0], i[-1] + 1)), m

    def paint(self, geom, code, source):
        r = self.mask(geom)
        if r is None:
            return
        sl, m = r
        self.code[sl][m] = code
        self.source[sl][m] = source


# ---------------------------------------------------------------- OSM -------
def osm_features():
    """(geometry in EPSG:25832, tags) for every OSM way / relation / node."""
    t = Transformer.from_crs(4326, 25832, always_xy=True)
    with open(OSM, encoding="utf-8") as f:
        data = json.load(f)

    def line(geom):
        x, y = t.transform([p["lon"] for p in geom], [p["lat"] for p in geom])
        return list(zip(x, y))

    out = []
    for el in data["elements"]:
        tags = el.get("tags", {})
        if el["type"] == "node":
            out.append((Point(t.transform(el["lon"], el["lat"])), tags))
        elif el["type"] == "way" and "geometry" in el:
            pts = line(el["geometry"])
            if len(pts) >= 4 and pts[0] == pts[-1] and is_area(tags):
                out.append((Polygon(pts).buffer(0), tags))
            elif len(pts) >= 2:
                out.append((LineString(pts), tags))
        elif el["type"] == "relation":
            rings = {"outer": [], "inner": []}
            for m in el.get("members", []):
                if m.get("type") == "way" and "geometry" in m:
                    rings["inner" if m.get("role") == "inner" else "outer"].append(
                        LineString(line(m["geometry"])))
            outer = unary_union(list(polygonize(rings["outer"])))
            if not outer.is_empty:
                inner = unary_union(list(polygonize(rings["inner"])))
                out.append((outer.difference(inner).buffer(0), tags))
    return out


def is_area(tags):
    if tags.get("area") == "no":
        return False
    if tags.get("area") == "yes":
        return True
    return any(k in tags for k in ("landuse", "leisure", "amenity", "place", "area:highway",
                                   "water", "building")) or \
        tags.get("natural") not in (None, "tree_row", "coastline") or \
        tags.get("railway") == "platform"


def hidden(tags):
    """Underground, indoor or roofed: not part of the ground PALM sees."""
    try:
        if float(tags.get("layer", 0)) < 0:
            return True
    except ValueError:
        pass
    return (tags.get("tunnel") not in (None, "no") or tags.get("covered") not in (None, "no")
            or tags.get("indoor") not in (None, "no") or tags.get("location") == "underground"
            or tags.get("parking") in ("underground", "multi-storey")
            or tags.get("highway") in ("corridor", "elevator") or "building" in tags)


def area_code(tags):
    s = SURFACE.get(tags.get("surface"))
    if tags.get("natural") == "water" or "water" in tags:
        return FOUNTAIN if tags.get("water") == "fountain" else POND
    if tags.get("amenity") == "fountain":
        return FOUNTAIN
    if tags.get("landuse") in GREEN_LANDUSE or tags.get("leisure") in GREEN_LEISURE \
            or tags.get("natural") == "grassland":
        return s if s and kind(s) == VEG else GRASS
    if tags.get("natural") == "scrub":
        return SHRUB
    if tags.get("natural") == "wood" or tags.get("landuse") == "forest":
        return FOREST
    if tags.get("leisure") == "pitch":
        return s or GRASS
    if tags.get("amenity") == "parking":
        return s or ASPHALT
    if tags.get("place") == "square" or "area:highway" in tags or tags.get("railway") == "platform":
        return s or PAVING
    if "highway" in tags:                                   # highway=pedestrian area=yes etc.
        return s or (PAVING if tags["highway"] in FOOT else ASPHALT)
    return None                                             # urban landuse: leave as is


def road_width(tags):
    try:
        return float(tags["width"].split()[0].replace(",", "."))
    except (KeyError, ValueError):
        pass
    hw = tags["highway"]
    try:
        if hw not in FOOT:
            return max(float(tags["lanes"]) * 3.25, 3.0)
    except (KeyError, ValueError):
        pass
    return ROAD_WIDTH.get(hw)


def paint_osm(r, feats):
    areas, lines = [], []
    for g, tags in feats:
        if g.is_empty or hidden(tags):
            continue
        if g.geom_type in ("Polygon", "MultiPolygon"):
            c = area_code(tags)
            if c is not None:
                # water on top, then paved areas, then green; small areas over big ones
                layer = 2 if kind(c) == WAT else 1 if kind(c) == PAV else 0
                areas.append((layer, -g.area, g, c))
        elif g.geom_type == "LineString":
            if "highway" in tags and road_width(tags):
                c = SURFACE.get(tags.get("surface")) or (PAVING if tags["highway"] in FOOT else ASPHALT)
                w = road_width(tags)
                lines.append((0 if tags["highway"] in FOOT else w, g.buffer(w / 2, cap_style="flat"), c))
            elif tags.get("railway") in ("rail", "light_rail", "tram") and \
                    tags.get("embedded") not in ("yes",):
                lines.append((-1, g.buffer(1.5, cap_style="flat"), 209))     # ballast
            elif tags.get("waterway") in ("stream", "river", "canal", "ditch"):
                lines.append((99, g.buffer(1.0, cap_style="flat"), 302))
    for _, _, g, c in sorted(areas, key=lambda a: (a[0] > 1, a[0], a[1])):
        if kind(c) != WAT:
            r.paint(g, c, 1)
    for _, g, c in sorted(lines, key=lambda a: a[0]):        # footways under roads
        r.paint(g, c, 1)
    for _, _, g, c in areas:
        if kind(c) == WAT:
            r.paint(g, c, 1)


# -------------------------------------------------------------- ENVI-met ----
def envimet_landcover():
    s = shapefile.Reader(os.path.join(ENVIMET, "LC_aoi"))
    return [(shape(sh.__geo_interface__).buffer(0), rec["class"])
            for sh, rec in zip(s.shapes(), s.records())]


def paint_envimet(r, lc):
    """His class decides green / paved; OSM keeps the paving material and any water."""
    for g, cls in lc:
        hit = r.mask(g)
        if hit is None:
            continue
        sl, m = hit
        code, src = r.code[sl], r.source[sl]
        k = kind(code)
        if cls in ("grass", "trees"):                       # ground under trees is grass
            new = np.where(k == WAT, code, GRASS)
        else:                                               # street, other_paved, building ground
            fallback = ASPHALT if cls == "street" else CONCRETE
            new = np.where((k == PAV) & (src == 1), code, np.where(k == WAT, code, fallback))
        code[m] = new[m]
        src[m] = 2


# ---------------------------------------------------------------- trees -----
class Tree:
    def __init__(self, x, y, height, envi, source):
        self.x, self.y, self.h, self.envi, self.source = x, y, float(height), envi, source
        if envi not in TREE_SHAPE:
            raise SystemExit(f"Tree type {envi!r} ({source} tree at {x:.1f}, {y:.1f}) has no entry in "
                             f"[trees.shapes] of pipeline.toml. Known: {', '.join(TREE_SHAPE)}")
        self.shape, wr, br, self.lai = TREE_SHAPE[envi]
        self.r = wr * self.h / 2
        self.base = br * self.h
        depth = self.h - self.base
        # uniform LAD with leaf area / footprint = LAI (ellipsoid holds 2/3 of the cylinder)
        self.lad = self.lai / depth * (1.5 if self.shape == "ellipsoid" else 1.0)


def read_trees(lc_union):
    trees = []
    s = shapefile.Reader(os.path.join(ENVIMET, "treets"))
    for sh, rec in zip(s.shapes(), s.records()):
        trees.append(Tree(*sh.points[0], rec["heght"], rec["envi_id"], "ENVI-met"))
    inside = lc_union.buffer(1.0)
    for g, tags in osm_features():
        if g.geom_type == "Point" and tags.get("natural") == "tree" and not inside.contains(g):
            trees.append(Tree(g.x, g.y, OSM_TREE["height"], OSM_TREE["kind"], "OSM"))
        elif g.geom_type == "LineString" and tags.get("natural") == "tree_row":
            n = max(int(g.length // TREE_ROW_SPACING), 1)
            for k in range(n + 1):
                p = g.interpolate(k / n, normalized=True)
                if not inside.contains(p):
                    trees.append(Tree(p.x, p.y, OSM_TREE["height"], OSM_TREE["kind"], "OSM row"))
    return trees


def lad_grid(trees, d, cols, nzl=None):
    """Leaf area density (zlad, y, x) of parametric crowns for domain d; cols = building columns."""
    dx, dz, nx, ny = d["dx"], d["dz"], d["nx"], d["ny"]
    if nzl is None:
        nzl = int(math.ceil(max([t.h for t in trees] + [dz]) / dz)) + 1
    lad = np.zeros((nzl + 1, ny, nx), np.float32)            # index 0 = ground level
    ns = max(4, 2 * int(dx))                                  # sub-samples per cell side
    off = (np.arange(ns) + 0.5) / ns * dx
    zlo, zhi = np.arange(nzl) * dz, (np.arange(nzl) + 1) * dz
    used = []
    for t in trees:
        i0 = int(math.floor((t.x - t.r - d["x0"]) / dx))
        i1 = int(math.floor((t.x + t.r - d["x0"]) / dx))
        j0 = int(math.floor((t.y - t.r - d["y0"]) / dx))
        j1 = int(math.floor((t.y + t.r - d["y0"]) / dx))
        i0, i1, j0, j1 = max(i0, 0), min(i1, nx - 1), max(j0, 0), min(j1, ny - 1)
        if i0 > i1 or j0 > j1:
            continue
        used.append(t)
        for jj in range(j0, j1 + 1):
            for ii in range(i0, i1 + 1):
                X = d["x0"] + ii * dx + off[None, :]
                Y = d["y0"] + jj * dx + off[:, None]
                rr = np.hypot(X - t.x, Y - t.y).ravel() / max(t.r, 1e-6)
                rr = rr[rr < 1]
                if not len(rr):
                    continue
                if t.shape == "cylinder":
                    lo = np.full(rr.shape, t.base)
                    hi = np.full(rr.shape, t.h)
                else:
                    zc, a = (t.base + t.h) / 2, (t.h - t.base) / 2
                    half = a * np.sqrt(1 - rr ** 2)
                    lo, hi = zc - half, zc + half
                ov = np.clip(np.minimum(hi[:, None], zhi) - np.maximum(lo[:, None], zlo), 0, None)
                lad[1:, jj, ii] += t.lad * ov.sum(0) / dz / ns ** 2
    lost = float(lad[:, cols].sum() * dx * dx * dz)
    lad[:, cols] = 0.0
    return lad, used, lost


# ---------------------------------------------------------------- canopy ----
def dom_tiles(dom_dir):
    """The DOM1 .tif tiles in dom_dir; stops if the folder, a .tfw or the 1 m grid is wrong."""
    if not os.path.isdir(dom_dir):
        raise SystemExit(f"DOM1 folder not found: {dom_dir}")
    tiles = sorted(os.path.join(dom_dir, n) for n in os.listdir(dom_dir) if n.endswith(".tif"))
    if not tiles:
        raise SystemExit(f"No DOM1 .tif tiles in {dom_dir}")
    for t in tiles:
        tfw = t[:-4] + ".tfw"
        if not os.path.isfile(tfw):
            raise SystemExit(f"DOM1 tile {os.path.basename(t)} has no .tfw world file ({tfw})")
        with open(tfw) as f:
            w = [float(v) for v in f.read().split()]
        if w[0] != 1.0 or w[3] != -1.0:
            raise SystemExit(f"DOM1 tile {os.path.basename(t)} is not a 1 m grid (pixel size {w[0]}, {w[3]})")
    return tiles


def ndom():
    """Height above ground, DOM1 - DGM1, on the Raster grid (rows south -> north); NaN without DOM."""
    from PIL import Image
    x0, y0, x1, y1 = BOX
    top = np.full((y1 - y0, x1 - x0), np.nan, np.float32)
    for tile in dom_tiles(DOM):
        with open(tile[:-4] + ".tfw") as f:
            w = [float(v) for v in f.read().split()]
        a = np.array(Image.open(tile), np.float32)[::-1]
        a[a <= NODATA_BELOW] = np.nan                         # DOM1 nodata is a gap, not a low surface
        ti = int(round(w[4] - 0.5 - x0))                      # tile west edge, in raster cells
        tj = int(round(w[5] + 0.5 - a.shape[0] - y0))         # tile south edge
        si, sj = max(0, -ti), max(0, -tj)
        ti, tj = max(ti, 0), max(tj, 0)
        nw, nh = min(a.shape[1] - si, top.shape[1] - ti), min(a.shape[0] - sj, top.shape[0] - tj)
        if nw > 0 and nh > 0:
            top[tj:tj + nh, ti:ti + nw] = a[sj:sj + nh, si:si + nw]
    g = np.load(DGM)
    di, dj = int(round(x0 - (g["x"][0] - 0.5))), int(round(y0 - (g["y"][0] - 0.5)))
    z = g["z"][dj:dj + top.shape[0], di:di + top.shape[1]].copy()
    z[z <= NODATA_BELOW] = np.nan                                    # DGM1 download fills empty cells with -9999
    return top - z


class Canopy:
    """Per 1 m pixel: crown top, crown base (m above ground) and lad, measured from DOM1 - DGM1."""

    def __init__(self, raster, trees, footprints):
        h = ndom()
        self.missing = np.isnan(h)
        built = np.zeros(h.shape, bool)
        for fp in footprints:
            hit = raster.mask(fp.buffer(BUILDING_MARGIN))
            if hit is not None:
                built[hit[0]][hit[1]] = True
        X, Y = np.meshgrid(raster.x, raster.y)
        dist, idx = cKDTree([(t.x, t.y) for t in trees]).query(
            np.c_[X.ravel(), Y.ravel()], distance_upper_bound=TREE_REACH)
        dist, idx = dist.reshape(h.shape), idx.reshape(h.shape)
        near = np.isfinite(dist)
        can = np.isfinite(h) & (h > CANOPY_MIN) & ~built & (near | (kind(raster.code) == VEG))
        # not trees: strips under 3 m wide (wall edges just outside the footprints), specks
        # under 4 m2, and slender patches (width < SLENDER x height: towers, shafts, masts)
        # unless a listed tree stands in them (columnar trees such as poplars are slender too)
        can = ndimage.binary_opening(can, structure=np.ones((3, 3), bool))
        lab, n = ndimage.label(can)
        size = np.bincount(lab.ravel())
        top = ndimage.maximum(np.where(can, h, 0), lab, np.arange(n + 1))
        listed = ndimage.maximum(dist <= TOP_RADIUS, lab, np.arange(n + 1)).astype(bool)
        slender = (2 * np.sqrt(size / np.pi) < SLENDER * top) & ~listed
        slender[0] = False
        self.not_trees = int(slender[1:].sum())
        can &= (size[lab] >= 4) & ~slender[lab]
        owner = np.where(can & near, idx, -1)
        own = owner >= 0
        # tree height = highest canopy within TOP_RADIUS of the trunk point (the max over the whole
        # crown picks up taller neighbours); crown cells only if nothing is that close
        hmax = np.zeros(len(trees))
        np.maximum.at(hmax, owner[own], h[own])
        close = own & (dist <= TOP_RADIUS)
        hnear = np.zeros(len(trees))
        np.maximum.at(hnear, owner[close], h[close])
        hmax = np.where(hnear > 0, hnear, hmax)
        self.area = np.bincount(owner[own], minlength=len(trees))
        self.height = hmax
        # base from the owning tree's measured height; free canopy uses the local maximum
        bfrac = np.array([TREE_SHAPE[t.envi][2] for t in trees])
        lai = np.array([TREE_SHAPE[t.envi][3] for t in trees])
        hloc = ndimage.maximum_filter(np.where(can, h, 0), size=7)
        own_i = np.clip(owner, 0, None)
        # a pixel taller than its owner belongs to a bigger neighbour's crown
        htree = np.maximum(np.where(own, hmax[own_i], hloc), h)
        # one leaf density per crown (LAI over the full crown depth); edge pixels with a low top
        # get a shallower column, so the crown thins out towards its rim
        base = np.where(own, bfrac[own_i], 0.3) * htree
        dens = np.where(own, lai[own_i], OTHER_LAI) / np.maximum(htree - base, 1.0)
        base = np.clip(np.minimum(base, h - 1.0), 0, None)
        self.top = np.where(can, h, 0.0)
        self.base = np.where(can, base, 0.0)
        self.lad = np.where(can, dens, 0.0)
        self.free = int((can & ~own).sum())
        self.fallback = [t for t, a in zip(trees, self.area) if a == 0 and t.source == "ENVI-met"]
        self.dropped = [t for t, a in zip(trees, self.area) if a == 0 and t.source != "ENVI-met"]

    def lad_grid(self, sl, k, dz, nzl):
        """Layer-mean lad (nzl, ny, nx) on a domain window sl of the 1 m raster, block size k."""
        top, base, lad = self.top[sl], self.base[sl], self.lad[sl]
        out = np.empty((nzl,) + top.shape, np.float32)
        for n in range(nzl):
            ov = np.clip(np.minimum(top, (n + 1) * dz) - np.maximum(base, n * dz), 0, None)
            out[n] = lad * ov / dz
        if k > 1:
            nz, ny, nx = out.shape
            out = out.reshape(nz, ny // k, k, nx // k, k).mean(axis=(2, 4))
        return out


# ---------------------------------------------------------------- domains ---
class LandCover:
    def __init__(self, footprints=()):
        self.raster = Raster()
        paint_osm(self.raster, osm_features())
        self.lc = envimet_landcover()
        self.lc_union = unary_union([g for g, _ in self.lc])
        paint_envimet(self.raster, self.lc)
        self.trees = read_trees(self.lc_union)
        self.canopy = Canopy(self.raster, self.trees, footprints)

    def window(self, d):
        k = int(d["dx"])
        i0, j0 = int(d["x0"] - BOX[0]), int(d["y0"] - BOX[1])
        if i0 < 0 or j0 < 0 or i0 + d["nx"] * k > self.raster.code.shape[1] \
                or j0 + d["ny"] * k > self.raster.code.shape[0]:
            raise SystemExit("Domain reaches outside the land-cover box.")
        return (slice(j0, j0 + d["ny"] * k), slice(i0, i0 + d["nx"] * k)), k

    def lad(self, d, cols):
        """lad (zlad, y, x) for domain d, the trees in it, and leaf area (m2) dropped in buildings."""
        sl, k = self.window(d)
        c = self.canopy
        if c.missing[sl].any():
            raise SystemExit(f"DOM1/DGM1 has no data for {int(c.missing[sl].sum())} m2 of domain "
                             f"{d['x0']},{d['y0']} ({d['nx']}x{d['ny']} at {d['dx']} m); "
                             f"download the missing tiles into {DOM}")
        extra = c.fallback
        hmax = max([float(np.nanmax(c.top[sl]))] + [t.h for t in extra] + [d["dz"]])
        nzl = int(math.ceil(hmax / d["dz"])) + 1
        lad, used, _ = lad_grid(extra, d, np.zeros_like(cols), nzl) if extra else \
            (np.zeros((nzl + 1, d["ny"], d["nx"]), np.float32), [], 0.0)
        lad[1:] += c.lad_grid(sl, k, d["dz"], nzl)
        lost = float(lad[:, cols].sum() * d["dx"] ** 2 * d["dz"])
        lad[:, cols] = 0.0
        x0, y0 = d["x0"], d["y0"]
        x1, y1 = x0 + d["nx"] * d["dx"], y0 + d["ny"] * d["dx"]
        inside = [t for t, a in zip(self.trees, c.area) if a > 0 and x0 <= t.x < x1 and y0 <= t.y < y1]
        return lad, inside + used, lost

    def write_tree_table(self, path):
        """Listed vs measured size of every tree (measured = DOM1 - DGM1)."""
        c = self.canopy
        with open(path, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["source", "envi_id", "x", "y", "listed_height_m", "measured_height_m",
                        "crown_area_m2", "crown_diameter_m", "used_as"])
            for t, h, a in zip(self.trees, c.height, c.area):
                used = "measured" if a else "parametric (not in DOM1)" if t.source == "ENVI-met" else "dropped"
                w.writerow([t.source, t.envi, f"{t.x:.1f}", f"{t.y:.1f}",
                            f"{t.h:.1f}" if t.source == "ENVI-met" else "",
                            f"{h:.1f}" if a else "", int(a), f"{2 * math.sqrt(a / math.pi):.1f}" if a else "",
                            used])

    def for_domain(self, d):
        """Cover code and source per cell (majority of the 1 m cells for dx > 1)."""
        sl, k = self.window(d)
        code, src = self.raster.code[sl], self.raster.source[sl]
        if k == 1:
            return code.copy(), src.copy()
        blocks = code.reshape(d["ny"], k, d["nx"], k).transpose(0, 2, 1, 3).reshape(d["ny"], d["nx"], -1)
        sblk = src.reshape(d["ny"], k, d["nx"], k).transpose(0, 2, 1, 3).reshape(d["ny"], d["nx"], -1)
        out = np.empty((d["ny"], d["nx"]), np.int16)
        osrc = np.empty_like(out, dtype=np.int8)
        for j in range(d["ny"]):
            for i in range(d["nx"]):
                v, n = np.unique(blocks[j, i], return_counts=True)
                out[j, i] = v[n.argmax()]
                osrc[j, i] = np.bincount(sblk[j, i], minlength=3).argmax()
        return out, osrc


NAMES = {101: "bare soil", 103: "short grass", 107: "deciduous trees (area)", 116: "shrubs",
         201: "asphalt/concrete mix (unmapped)", 202: "asphalt", 203: "concrete", 204: "sett",
         205: "paving stones", 206: "cobblestone", 207: "metal", 208: "wood", 209: "gravel",
         210: "fine gravel", 211: "pebblestone", 212: "woodchips", 213: "tartan",
         214: "artificial turf", 215: "clay", 302: "river", 304: "pond", 305: "fountain"}


def summary(code, src, cols):
    open_ = ~cols
    n = open_.sum()
    rows = []
    for c in np.unique(code[open_]):
        rows.append((int((code[open_] == c).sum()), NAMES.get(int(c), str(c))))
    by_src = {name: int((src[open_] == s).sum()) for s, name in enumerate(("unmapped", "OSM", "ENVI-met"))}
    return n, sorted(rows, reverse=True), by_src


if __name__ == "__main__":
    lc = LandCover()
    print(f"{len(lc.trees)} trees: " + ", ".join(
        f"{s} {sum(t.source == s for t in lc.trees)}" for s in ("ENVI-met", "OSM", "OSM row")))
    code, src = lc.raster.code, lc.raster.source
    n, rows, by_src = summary(code, src, np.zeros(code.shape, bool))
    for cnt, name in rows:
        print(f"  {100 * cnt / n:5.1f} %  {name}")
    print("  sources:", {k: f"{100 * v / n:.1f} %" for k, v in by_src.items()})
