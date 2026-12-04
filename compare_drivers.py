"""Prove two output folders are identical (usage: compare_drivers.py DIR_A DIR_B [--patterns P ...])."""
import argparse
import fnmatch
import os
import sys

import numpy as np
from netCDF4 import Dataset

IGNORED_GLOBAL = ("creation_date",)


def _same(a, b):
    return np.array_equal(np.asarray(a), np.asarray(b))


def _attrs(obj, skip=()):
    return {k: obj.getncattr(k) for k in obj.ncattrs() if k not in skip}


def _diff_attrs(where, a, b):
    out = []
    for k in sorted(set(a) | set(b)):
        if k not in a or k not in b:
            out.append(f"{where}: attribute {k} only in {'B' if k in b else 'A'}")
        elif not _same(a[k], b[k]):
            out.append(f"{where}: attribute {k} differs ({a[k]!r} vs {b[k]!r})")
    return out


def compare_nc(a, b):
    out = []
    with Dataset(a) as da, Dataset(b) as db:
        dims_a = {k: v.size for k, v in da.dimensions.items()}
        dims_b = {k: v.size for k, v in db.dimensions.items()}
        for k in sorted(set(dims_a) | set(dims_b)):
            if dims_a.get(k) != dims_b.get(k):
                out.append(f"dimension {k}: {dims_a.get(k)} vs {dims_b.get(k)}")
        out += _diff_attrs("global", _attrs(da, IGNORED_GLOBAL), _attrs(db, IGNORED_GLOBAL))
        for k in sorted(set(da.variables) | set(db.variables)):
            if k not in da.variables or k not in db.variables:
                out.append(f"variable {k} only in {'B' if k in db.variables else 'A'}")
                continue
            va, vb = da.variables[k], db.variables[k]
            if va.dtype != vb.dtype:
                out.append(f"variable {k}: dtype {va.dtype} vs {vb.dtype}")
            if va.dimensions != vb.dimensions:
                out.append(f"variable {k}: dims {va.dimensions} vs {vb.dimensions}")
            out += _diff_attrs(f"variable {k}", _attrs(va), _attrs(vb))
            if va.shape != vb.shape or va.dimensions != vb.dimensions:
                continue
            xa, xb = va[:], vb[:]
            ma, mb = np.ma.getmaskarray(xa), np.ma.getmaskarray(xb)
            if not np.array_equal(ma, mb):
                out.append(f"variable {k}: masks differ ({int((ma != mb).sum())} cells)")
            elif not np.array_equal(np.ma.filled(xa, 0), np.ma.filled(xb, 0), equal_nan=True):
                n = int((np.ma.filled(xa, 0) != np.ma.filled(xb, 0)).sum())
                out.append(f"variable {k}: data differs ({n} cells)")
    return out


def _files(folder, patterns):
    if not os.path.isdir(folder):
        raise SystemExit(f"compare_drivers: folder not found: {folder}")
    return sorted(f for f in os.listdir(folder)
                  if any(fnmatch.fnmatch(f, p) for p in patterns) and os.path.isfile(os.path.join(folder, f)))


def _compare(a, b, patterns):
    """Returns (files compared, differences)."""
    files_a = _files(a, patterns)
    out = []
    for f in files_a:
        pa, pb = os.path.join(a, f), os.path.join(b, f)
        if not os.path.exists(pb):
            out.append(f"{f}: missing in B")
        elif f.endswith(".nc"):
            out += [f"{f}: {m}" for m in compare_nc(pa, pb)]
        else:
            with open(pa, "rb") as fa, open(pb, "rb") as fb:
                if fa.read() != fb.read():
                    out.append(f"{f}: bytes differ")
    return len(files_a), out


def compare_dirs(a, b, patterns=("*.nc", "*.csv")):
    return _compare(a, b, patterns)[1]


def main(argv=None):
    ap = argparse.ArgumentParser(description="Compare the drivers and CSVs of two folders.")
    ap.add_argument("dir_a")
    ap.add_argument("dir_b")
    ap.add_argument("--patterns", nargs="+", default=["*.nc", "*.csv"])
    args = ap.parse_args(sys.argv[1:] if argv is None else argv)
    n, diffs = _compare(args.dir_a, args.dir_b, args.patterns)
    for d in diffs:
        print(d)
    print(f"{n} files compared, {len(diffs)} differences")
    return 0 if not diffs else 1


if __name__ == "__main__":
    sys.exit(main())
