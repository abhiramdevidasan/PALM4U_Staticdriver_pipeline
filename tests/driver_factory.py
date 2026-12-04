"""Build tiny valid PALM static drivers for tests, written the way Staticdrivergenerator.write does."""
import numpy as np
from netCDF4 import Dataset

FILL_F, FILL_B, FILL_I = -9999.0, -127, -9999
ATTRS = dict(Conventions="CF-1.7", title="tiny test driver", rotation_angle=0.0, origin_x=0.0,
             origin_y=0.0, origin_z=0.0, origin_lat=48.78, origin_lon=9.17,
             origin_time="2019-07-18 11:00:00 +00", creation_date="26-11-07 10:00:00 +00")
# name -> (dtype, fill, dims); order is write order
VARS = {
    "zt": ("f4", FILL_F, ("y", "x")), "buildings_2d": ("f4", FILL_F, ("y", "x")),
    "buildings_3d": ("i1", FILL_B, ("z", "y", "x")), "building_id": ("i4", FILL_I, ("y", "x")),
    "building_type": ("i1", FILL_B, ("y", "x")), "vegetation_type": ("i1", FILL_B, ("y", "x")),
    "pavement_type": ("i1", FILL_B, ("y", "x")), "water_type": ("i1", FILL_B, ("y", "x")),
    "soil_type": ("i1", FILL_B, ("y", "x")), "lad": ("f4", FILL_F, ("zlad", "y", "x")),
}


def tiny_fields(dz=1.0):
    """A valid 4x4 driver: one 2 m building at (j=1, i=1), vegetation 3 elsewhere, one tree cell."""
    n = 4
    f = {k: np.full((n, n), v[1], dtype=v[0]) for k, v in VARS.items() if len(v[2]) == 2}
    f["x"] = (np.arange(n) + 0.5) * dz
    f["y"] = (np.arange(n) + 0.5) * dz
    f["z"] = np.r_[0.0, (np.arange(n - 1) + 0.5) * dz].astype("f4")
    f["zlad"] = f["z"].copy()
    f["zt"][:] = 0.0
    f["buildings_2d"][1, 1] = 2 * dz
    f["building_id"][1, 1] = 1
    f["building_type"][1, 1] = 1
    f["vegetation_type"][:] = 3
    f["vegetation_type"][1, 1] = FILL_B
    f["soil_type"][:] = 3
    f["soil_type"][1, 1] = FILL_B
    b3d = np.zeros((n, n, n), dtype="i1")
    b3d[:3, 1, 1] = 1                      # index 0 = ground level, copy of index 1
    f["buildings_3d"] = b3d
    lad = np.zeros((n, n, n), dtype="f4")
    lad[2, 3, 3] = 0.5
    f["lad"] = lad
    return f


def write_driver(path, fields, attrs=None, fills=None):
    """Write fields (dict name -> array) with the generator's dtypes/fills; attrs override or (None) drop
    global attributes; fills overrides a variable's _FillValue."""
    a = {**ATTRS, **(attrs or {})}
    fills = fills or {}
    with Dataset(str(path), "w", format="NETCDF4") as ds:
        for k, val in a.items():
            if val is not None:
                setattr(ds, k, val)
        for dim in ("x", "y", "z", "zlad"):
            if dim in fields:
                ds.createDimension(dim, len(fields[dim]))
                ds.createVariable(dim, "f4", (dim,))[:] = fields[dim]
        for name, (dtype, fill, dims) in VARS.items():
            if name not in fields:
                continue
            v = ds.createVariable(name, dtype, dims, fill_value=np.dtype(dtype).type(fills.get(name, fill)))
            v[:] = fields[name]
    return str(path)
