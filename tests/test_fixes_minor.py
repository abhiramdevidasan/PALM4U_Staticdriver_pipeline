"""Tests for the minor fixes: lower-left lat/lon, single LGL row, lost-building reasons and the log."""
import csv
from types import SimpleNamespace

import pytest

import Staticdrivergenerator as G
import run_pipeline
from tests.test_run_pipeline import env, make_inputs, read_log  # noqa: F401  (env is a fixture)


def test_lower_left_latlon():
    lat, lon = G.lower_left_latlon(512224, 5402636)
    assert lat == pytest.approx(48.77661, abs=2e-5)
    assert lon == pytest.approx(9.16638, abs=2e-5)
    lat, lon = G.lower_left_latlon(512512, 5402924)
    assert lat == pytest.approx(48.77919, abs=2e-5)
    assert lon == pytest.approx(9.17031, abs=2e-5)


def _report(path, roles):
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["role", "top_z"])
        w.writeheader()
        for r in roles:
            w.writerow({"role": r, "top_z": "300.5"})


def test_lgl_top_requires_one_row(tmp_path, monkeypatch):
    rep = tmp_path / "merge_report.csv"
    monkeypatch.setattr(G, "REPORT", str(rep))
    _report(rep, ["LGL copy of Bau 4", "LGL copy of Bau 4 (dup)", "neighbour"])
    with pytest.raises(SystemExit, match=r"found 2;"):
        G.lgl_bau4_top()
    _report(rep, ["neighbour"])
    with pytest.raises(SystemExit, match=r"found 0;"):
        G.lgl_bau4_top()
    _report(rep, ["LGL copy of Bau 4", "neighbour"])
    assert G.lgl_bau4_top() == 300.5


def test_lost_reason():
    b = SimpleNamespace(base=0.0, zmax=1.9)
    assert G.lost_reason(b, 4.0) == "lower than dz/2"
    b.zmax = 11.9
    assert G.lost_reason(b, 4.0) == "no cell centre inside footprint"


def test_log_has_lost_buildings(env, monkeypatch):  # noqa: F811
    cfg, _, _ = env
    make_inputs(cfg, downloads=True)
    lost = {"bau4_lod1_parent_static.nc": [
        {"gml_id": "DEBW_1", "footprint_m2": 12.5, "height_m": 1.9, "reason": "lower than dz/2"}]}
    monkeypatch.setitem(run_pipeline.RUNNERS, "generate", lambda c, d: {"lost_buildings": lost})
    assert run_pipeline.main([]) == 0
    assert read_log(cfg)["lost_buildings"] == lost
    monkeypatch.setitem(run_pipeline.RUNNERS, "generate", lambda c, d: None)
    assert run_pipeline.main([]) == 0
    assert read_log(cfg)["lost_buildings"] == {}  # nothing leaks from the earlier run


def test_building_between_cell_centres_is_lost(monkeypatch):
    import numpy as np
    import shapely
    dom = dict(x0=0.0, y0=0.0, nx=4, ny=4, dx=4.0, dz=4.0)   # cell centres at 2, 6, 10, 14
    monkeypatch.setitem(G.DOMAINS, "tiny", dom)
    tiny = SimpleNamespace(gml_id="B1", fp=shapely.box(3.0, 3.0, 4.0, 4.0), base=0.0, zmax=9.0)
    terrain = SimpleNamespace(block_mean=lambda d: np.zeros((4, 4)))
    r = G.build("tiny", [tiny], terrain, 0.0)
    assert r["stats"]["lost"] == [dict(gml_id="B1", footprint_m2=1.0, height_m=9.0,
                                       reason="no cell centre inside footprint")]


def test_unknown_tree_type_named():
    import landcover
    with pytest.raises(SystemExit, match="'NOPE'.*trees.shapes"):
        landcover.Tree(0.0, 0.0, 10.0, "NOPE", "ENVI-met")
