"""Load and validate pipeline.toml, the single settings file of the static-driver pipeline."""
import os
import tomllib

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT = os.path.join(HERE, "pipeline.toml")

PATH_KEYS = ("lgl_lod2", "uni_lod1", "uni_lod2", "merged_dir", "dgm_dir", "osm_json", "envimet_dir",
             "dom_dir", "out_dir")
DOMAIN_KEYS = ("dx", "dz", "nx", "ny", "x0", "y0")
SHAPE_KEYS = ("shape", "crown_diameter_ratio", "crown_base_ratio", "lai")
SECTIONS = {
    "area": ("centre_x", "centre_y", "half_width"),
    "bau4": ("gml_id", "building_id", "building_type"),
    "merge": ("same_building", "touch_m2"),
    "driver": ("origin_time",),
    "landcover": ("unmapped_code",),
    "trees": ("canopy_min", "tree_reach", "top_radius", "slender", "building_margin", "other_lai",
              "osm_tree_height", "osm_tree_kind", "tree_row_spacing"),
}


def shown(path, root):
    """path relative to root for printing; the absolute path if they are on different drives."""
    try:
        return os.path.relpath(path, root)
    except ValueError:
        return os.path.abspath(path)


class ConfigError(SystemExit):
    """A settings problem; the message names the dotted key."""


def _need(table, keys, where):
    for k in keys:
        if k not in table:
            raise ConfigError(f"pipeline.toml: missing key {where}.{k}")


def _table(parent, key, where):
    t = parent.get(key)
    if not isinstance(t, dict):
        raise ConfigError(f"pipeline.toml: missing table {where}")
    return t


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _whole(v):
    return float(v) == int(v)


def _area(raw):
    a = _table(raw, "area", "area")
    _need(a, SECTIONS["area"], "area")
    if not all(_num(a[k]) for k in SECTIONS["area"]):
        raise ConfigError("pipeline.toml: area values must be numbers")
    cx, cy, h = a["centre_x"], a["centre_y"], a["half_width"]
    edges = (cx - h, cy - h, cx + h, cy + h)
    if not all(_whole(e) for e in edges):
        raise ConfigError(f"pipeline.toml: area box edges must be whole metres, got {edges}")
    return dict(a, box=tuple(int(e) for e in edges))


def _domain(name, d):
    where = f"domains.{name}"
    _need(d, DOMAIN_KEYS, where)
    for k in ("dx", "nx", "ny", "x0", "y0"):
        if not _is_int(d[k]):
            raise ConfigError(f"pipeline.toml: {where}.{k} must be a whole number, got {d[k]!r}")
    if d["dx"] <= 0:
        raise ConfigError(f"pipeline.toml: {where}.dx must be a positive integer, got {d['dx']!r}")
    if d["nx"] <= 0 or d["ny"] <= 0:
        raise ConfigError(f"pipeline.toml: {where}.nx and ny must be positive")
    if not _num(d["dz"]) or d["dz"] <= 0:
        raise ConfigError(f"pipeline.toml: {where}.dz must be positive, got {d['dz']!r}")
    dz = int(d["dz"]) if _whole(d["dz"]) else float(d["dz"])
    return dict(dx=d["dx"], dz=dz, nx=d["nx"], ny=d["ny"], x0=d["x0"], y0=d["y0"])


def _extent(d):
    return d["x0"], d["y0"], d["x0"] + d["nx"] * d["dx"], d["y0"] + d["ny"] * d["dx"]


def _domains(raw, box):
    t = _table(raw, "domains", "domains")
    if "parent" not in t:
        raise ConfigError("pipeline.toml: missing domain domains.parent")
    doms = {n: _domain(n, d) for n, d in t.items()}
    for n, d in doms.items():
        x0, y0, x1, y1 = _extent(d)
        if x0 < box[0] or y0 < box[1] or x1 > box[2] or y1 > box[3]:
            raise ConfigError(f"pipeline.toml: domains.{n} extent {(x0, y0, x1, y1)} is outside the area box {box}")
    p = doms["parent"]
    px0, py0, px1, py1 = _extent(p)
    for n, d in doms.items():
        if n == "parent":
            continue
        x0, y0, x1, y1 = _extent(d)
        if x0 < px0 or y0 < py0 or x1 > px1 or y1 > py1:
            raise ConfigError(f"pipeline.toml: domains.{n} is not inside domains.parent")
        if (d["x0"] - p["x0"]) % p["dx"] or (d["y0"] - p["y0"]) % p["dx"]:
            raise ConfigError(f"pipeline.toml: domains.{n} x0/y0 is not on the parent grid "
                              f"(offset must be a multiple of parent.dx = {p['dx']})")
    return doms


def _paths(raw):
    t = _table(raw, "paths", "paths")
    _need(t, ("root",) + PATH_KEYS, "paths")
    return t


def _shapes(trees):
    s = trees.get("shapes")
    if not isinstance(s, dict) or not s:
        raise ConfigError("pipeline.toml: missing table trees.shapes")
    for code, v in s.items():
        _need(v, SHAPE_KEYS, f"trees.shapes.{code}")
        if v["shape"] not in ("cylinder", "ellipsoid"):
            raise ConfigError(f"pipeline.toml: trees.shapes.{code}.shape must be \"cylinder\" or "
                              f"\"ellipsoid\", got {v['shape']!r}")
    return {code: {k: v[k] for k in SHAPE_KEYS} for code, v in s.items()}


def load(path=None):
    """Read and validate the settings; never checks that the data files exist."""
    path = path or os.environ.get("PIPELINE_CONFIG") or DEFAULT
    path = os.path.abspath(path)
    try:
        with open(path, "rb") as f:
            raw = tomllib.load(f)
    except OSError as e:
        raise ConfigError(f"pipeline.toml: cannot read {path}: {e}")
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"pipeline.toml: {path} is not valid TOML: {e}")
    for name, keys in SECTIONS.items():
        _need(_table(raw, name, name), keys, name)
    pt = _paths(raw)
    root = os.path.normpath(os.path.join(os.path.dirname(path), pt["root"]))
    area = _area(raw)
    cfg = dict(
        config_path=path,
        root=root,
        paths={k: os.path.normpath(os.path.join(root, v)) for k, v in pt.items() if k != "root"},
        area=area,
        domains=_domains(raw, area["box"]),
    )
    for name in ("bau4", "merge", "driver", "landcover"):
        cfg[name] = {k: raw[name][k] for k in SECTIONS[name]}
    trees = raw["trees"]
    cfg["trees"] = {k: trees[k] for k in SECTIONS["trees"]}
    cfg["trees"]["shapes"] = _shapes(trees)
    if cfg["trees"]["osm_tree_kind"] not in cfg["trees"]["shapes"]:
        raise ConfigError(f"pipeline.toml: trees.osm_tree_kind {cfg['trees']['osm_tree_kind']!r} "
                          f"is not in trees.shapes ({', '.join(cfg['trees']['shapes'])})")
    return cfg
