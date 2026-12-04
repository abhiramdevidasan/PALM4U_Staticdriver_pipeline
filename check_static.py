"""Check written PALM static drivers against the PIDS consistency rules (usage: check_static.py [FOLDER])."""
import os
import sys
from typing import NamedTuple

import numpy as np
from netCDF4 import Dataset

REQUIRED_ATTRS = ("origin_x", "origin_y", "origin_z", "origin_lat", "origin_lon", "origin_time",
                  "rotation_angle")
FILLS = {"f4": -9999.0, "i1": -127, "i4": -9999}
TOL = 1e-3


class Problem(NamedTuple):
    file: str
    rule: str
    cells: int
    detail: str


def _valid(ds, name):
    """Boolean validity mask of a 2-D variable (all False if the variable is absent)."""
    if name not in ds.variables:
        shape = (ds.dimensions["y"].size, ds.dimensions["x"].size)
        return np.zeros(shape, bool)
    return ~np.ma.getmaskarray(ds.variables[name][:])


def _ground_solid(ds):
    """Cells whose ground level is a building."""
    if "buildings_3d" in ds.variables:
        b3 = ds.variables["buildings_3d"][0]
        return ~np.ma.getmaskarray(b3) & (np.ma.filled(b3, 0) == 1)
    return _valid(ds, "buildings_2d")


def _built(ds):
    """Columns with any building (ground-solid or eaves); their terrain is not nest-comparable."""
    return _ground_solid(ds) | _valid(ds, "buildings_2d")


def _dz(ds):
    """Vertical spacing from z (or zlad); None if neither axis has three points."""
    for ax in ("z", "zlad"):
        if ax in ds.variables and ds.variables[ax].size >= 3:
            a = np.asarray(ds.variables[ax][:], dtype="f8")
            return float(a[2] - a[1])
    return None


def check_driver(path):
    name = os.path.basename(path)
    out = []

    def add(rule, cells, detail):
        if cells:
            out.append(Problem(name, rule, int(cells), detail))

    with Dataset(path) as ds:
        b2, bid, bt = (_valid(ds, v) for v in ("buildings_2d", "building_id", "building_type"))
        add("mask_mismatch", (b2 != bid).sum() + ((b2 != bt) & (bid == b2)).sum(),
            "valid cells of buildings_2d, building_id, building_type differ")
        veg, pav, wat, soil = (_valid(ds, v) for v in
                               ("vegetation_type", "pavement_type", "water_type", "soil_type"))
        n_surf = veg.astype(int) + pav + wat
        solid = _ground_solid(ds)
        add("surface_missing", (~solid & (n_surf == 0)).sum(), "open cell without vegetation/pavement/water")
        add("surface_multiple", (n_surf > 1).sum(), "cell with more than one surface type")
        add("surface_on_building", (solid & (n_surf > 0)).sum(), "building cell with a surface type")
        add("soil_missing", ((veg | pav) & ~soil).sum(), "vegetation/pavement cell without soil")
        add("soil_on_water", (wat & soil).sum(), "water cell with soil")

        if "lad" in ds.variables:
            v = ds.variables["lad"]
            v.set_auto_mask(False)  # a stray fill value must show up as negative
            lad = np.asarray(v[:], dtype="f8")
            add("lad_invalid", (np.isnan(lad) | (lad < 0)).sum(), "NaN or negative lad")
            add("lad_ground_level", (lad[0] != 0).sum(), "lad[0] is not 0")
            add("lad_in_building", (b2 & (lad != 0).any(axis=0)).sum(), "lad above a building column")

        dz = _dz(ds)
        if "buildings_3d" in ds.variables and dz is not None:
            b3 = np.ma.filled(ds.variables["buildings_3d"][:], 0) == 1
            has = b3.any(axis=0)
            k = b3.shape[0] - 1 - np.argmax(b3[::-1], axis=0)
            top = np.ma.filled(ds.variables["buildings_2d"][:], np.nan).astype("f8")
            bad = (has != b2) | (has & b2 & (np.abs(top - k * dz) > TOL))
            add("b3d_top_mismatch", bad.sum(), "highest solid cell of buildings_3d disagrees with buildings_2d")

        if "zlad" in ds.variables and dz is not None:
            zl = np.asarray(ds.variables["zlad"][:], dtype="f8")
            want = np.r_[0.0, (np.arange(zl.size - 1) + 0.5) * dz]
            add("zlad_axis", not np.allclose(zl, want, atol=1e-4), f"zlad != [0, dz/2, 3dz/2, ...] for dz={dz}")

        bad_fill = [n for n, v in ds.variables.items()
                    if n not in ds.dimensions and v.dtype.str[1:] in ("f4", "i1", "i4")
                    and (not hasattr(v, "_FillValue") or float(v._FillValue) != FILLS[v.dtype.str[1:]])]
        add("fill_value", len(bad_fill), "wrong or missing _FillValue: " + ", ".join(bad_fill))

        miss = [a for a in REQUIRED_ATTRS if a not in ds.ncattrs()]
        add("attr_missing", len(miss), "missing global attributes: " + ", ".join(miss))
    return out


def check_nesting(parent_path, child_path):
    name = os.path.basename(child_path)
    out = []
    with Dataset(parent_path) as p, Dataset(child_path) as c:
        missing = [f"{who}:{n}" for who, ds in (("parent", p), ("child", c))
                   for n in ("origin_x", "origin_y", "origin_z", "x", "y", "zt")
                   if n not in ds.ncattrs() and n not in ds.variables]
        if missing:  # already reported per file (attr_missing); nesting cannot be judged
            return [Problem(name, "nest_skipped", len(missing), "missing " + ", ".join(missing))]
        dxp = float(p.variables["x"][1] - p.variables["x"][0])
        dxc = float(c.variables["x"][1] - c.variables["x"][0])
        off = [(float(c.getncattr(a)) - float(p.getncattr(a))) / dxp for a in ("origin_x", "origin_y")]
        bad = [a for a, o in zip("xy", off) if abs(o - round(o)) > 1e-6]
        if bad:
            out.append(Problem(name, "nest_offset", len(bad),
                               f"child origin is not a multiple of parent dx={dxp:g} in {','.join(bad)}"))
        if float(p.origin_z) != float(c.origin_z):
            out.append(Problem(name, "nest_origin_z", 1, f"origin_z {p.origin_z} (parent) != {c.origin_z}"))

        r = dxp / dxc
        ny, nx = c.dimensions["y"].size, c.dimensions["x"].size
        if not bad and abs(r - round(r)) < 1e-6 and round(r) >= 1:
            r = int(round(r))
            oi, oj = int(round(off[0])), int(round(off[1]))
            mj, mi = ny // r, nx // r  # parent cells fully covered by the child
            if mj and mi and oj >= 0 and oi >= 0 and oj + mj <= p.dimensions["y"].size \
                    and oi + mi <= p.dimensions["x"].size:
                sl = (slice(oj, oj + mj), slice(oi, oi + mi))
                zt_p = p.variables["zt"][:][sl]
                zt_c = np.ma.filled(c.variables["zt"][:][:mj * r, :mi * r], np.nan).astype("f8")
                blocks = zt_c.reshape(mj, r, mi, r)
                # building columns (incl. eaves) are skipped: the generator and PALM flatten zt under
                # every building_id column, so their terrain is not comparable
                open_c = ~_built(c)[:mj * r, :mi * r]
                full_open = open_c.reshape(mj, r, mi, r).all(axis=(1, 3))
                ok = ~np.ma.getmaskarray(zt_p) & ~_built(p)[sl] & full_open
                diff = np.abs(np.ma.filled(zt_p, np.nan).astype("f8") - blocks.mean(axis=(1, 3)))
                n = int((ok & (diff > 1e-4)).sum())
                if n:
                    out.append(Problem(name, "nest_terrain", n, "parent zt differs from child block mean"))
    return out


def check_folder(folder, domains, lods=("lod1", "lod2")):
    out = []
    for lod in lods:
        paths = {d: os.path.join(folder, f"bau4_{lod}_{d}_static.nc") for d in domains}
        for d, path in paths.items():
            if os.path.exists(path):
                out += check_driver(path)
            else:
                out.append(Problem(os.path.basename(path), "file_missing", 1, f"{path} not found"))
        if "parent" in paths and os.path.exists(paths["parent"]):
            for d, path in paths.items():
                if d != "parent" and os.path.exists(path):
                    out += check_nesting(paths["parent"], path)
    return out


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    import pipeline_config
    cfg = pipeline_config.load()
    folder = args[0] if args else cfg["paths"]["out_dir"]
    problems = check_folder(folder, cfg["domains"])
    for p in problems:
        print(f"{p.file}: {p.rule} ({p.cells} cells) {p.detail}")
    print(f"{len(problems)} problems")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
