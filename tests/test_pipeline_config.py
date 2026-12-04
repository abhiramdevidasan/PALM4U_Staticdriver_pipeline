"""Tests for the settings loader. Fixed values come from tests/reference.toml (frozen v2.1 settings)."""
import pytest

from pipeline_config import ConfigError, load
from tests.conftest import ROOT, SCRIPTS

TOML = SCRIPTS / "tests" / "reference.toml"


def _edited(tmp_path, old, new):
    """Copy reference.toml into tmp_path with the first `old` replaced by `new`."""
    text = TOML.read_text(encoding="utf-8")
    assert old in text
    p = tmp_path / "pipeline.toml"
    p.write_text(text.replace(old, new, 1), encoding="utf-8")
    return p


def test_default_file_loads():
    cfg = load(TOML)
    assert cfg["area"]["box"] == (512210, 5402620, 513010, 5403420)
    assert list(cfg["domains"]) == ["parent", "child", "child_dz2"]
    assert cfg["domains"]["child_dz2"] == dict(dx=1, dz=2, nx=192, ny=192, x0=512512, y0=5402924)
    assert cfg["paths"]["out_dir"] == str(ROOT / "Working Folder" / "Static drivers v2.1")
    assert cfg["trees"]["shapes"]["02SMDS"] == dict(
        shape="ellipsoid", crown_diameter_ratio=0.8, crown_base_ratio=0.2, lai=4.0)


def test_env_var_selects_file(tmp_path, monkeypatch):
    p = _edited(tmp_path, 'out_dir = "Working Folder/Static drivers v2.1"', 'out_dir = "elsewhere"')
    monkeypatch.setenv("PIPELINE_CONFIG", str(p))
    assert load()["paths"]["out_dir"].endswith("elsewhere")


def test_paths_independent_of_cwd(monkeypatch, tmp_path):
    monkeypatch.delenv("PIPELINE_CONFIG", raising=False)
    here = load()["paths"]
    monkeypatch.chdir(tmp_path)
    assert load()["paths"] == here


def test_child_off_parent_grid_rejected(tmp_path):
    p = _edited(tmp_path, "x0 = 512512", "x0 = 512513")
    with pytest.raises(ConfigError, match=r"domains\.child.*parent grid"):
        load(p)


def test_domain_outside_box_rejected(tmp_path):
    p = _edited(tmp_path, "nx = 192", "nx = 200")
    with pytest.raises(ConfigError, match=r"domains\.parent.*box"):
        load(p)


def test_fractional_dx_rejected(tmp_path):
    p = _edited(tmp_path, "[domains.child]\ndx = 1\n", "[domains.child]\ndx = 1.5\n")
    with pytest.raises(ConfigError, match=r"domains\.child\.dx"):
        load(p)


def test_missing_key_named(tmp_path):
    p = _edited(tmp_path, "canopy_min = 2.5        # m above ground: lower is shrubs, cars, walls\n", "")
    with pytest.raises(ConfigError, match=r"trees\.canopy_min"):
        load(p)


def test_box_edges_whole_metres(tmp_path):
    p = _edited(tmp_path, "half_width = 400.0", "half_width = 400.5")
    with pytest.raises(ConfigError, match="area"):
        load(p)


def test_unknown_crown_shape_rejected(tmp_path):
    p = _edited(tmp_path, '"02SMDS" = { shape = "ellipsoid"', '"02SMDS" = { shape = "elipsoid"')
    with pytest.raises(ConfigError, match=r"trees\.shapes\.02SMDS\.shape"):
        load(p)


def test_osm_tree_kind_must_be_a_shape(tmp_path):
    p = _edited(tmp_path, 'osm_tree_kind = "02OMDM"', 'osm_tree_kind = "XXXX"')
    with pytest.raises(ConfigError, match=r"osm_tree_kind"):
        load(p)
