"""The download and merge scripts take their settings from pipeline.toml.

The modules are reloaded under tests/refactor_check.toml, whose paths differ
from the default file, so hard-coded values cannot pass by coincidence.
"""
import importlib
import os

import pytest

import download_bau4_surroundings_lod2
import download_dgm1_bau4
import download_osm_bau4
import merge_bau4_surroundings
from pipeline_config import load
from tests.conftest import SCRIPTS

ALT = SCRIPTS / "tests" / "refactor_check.toml"
MODULES = (download_bau4_surroundings_lod2, download_dgm1_bau4,
           download_osm_bau4, merge_bau4_surroundings)


@pytest.fixture
def mods(monkeypatch):
    monkeypatch.setenv("PIPELINE_CONFIG", str(ALT))
    loaded = [importlib.reload(m) for m in MODULES]
    yield loaded
    monkeypatch.delenv("PIPELINE_CONFIG")
    for m in MODULES:
        importlib.reload(m)


def test_download_boxes_from_config(mods):
    lgl, dgm, _, _ = mods
    assert tuple(dgm.BOX) == tuple(lgl.BBOX) == load(ALT)["area"]["box"]


def test_download_outputs_from_config(mods):
    lgl, dgm, _, _ = mods
    paths = load(ALT)["paths"]
    assert lgl.OUT == paths["lgl_lod2"]
    assert dgm.OUT == paths["dgm_dir"]


def test_osm_path_from_config(mods):
    _, _, osm, _ = mods
    cfg = load(ALT)
    a = cfg["area"]
    assert osm.PATH == cfg["paths"]["osm_json"]
    assert osm.OUT == os.path.dirname(cfg["paths"]["osm_json"])
    assert (osm.CX, osm.CY, osm.HALF) == (a["centre_x"], a["centre_y"], a["half_width"])


def test_merge_paths_from_config(mods):
    *_, merge = mods
    cfg = load(ALT)
    assert merge.UNI["LoD1"] == cfg["paths"]["uni_lod1"]
    assert merge.UNI["LoD2"] == cfg["paths"]["uni_lod2"]
    assert merge.OUT_DIR == cfg["paths"]["merged_dir"]
    assert merge.SAME_BUILDING == cfg["merge"]["same_building"]
    assert merge.TOUCH_M2 == cfg["merge"]["touch_m2"]
