"""Surface types under eaves; DOM1 must cover every domain."""
import types

import numpy as np
import pytest

import landcover
import Staticdrivergenerator as gen
from tests.conftest import ROOT, needs


def test_dom_tiles_missing_folder(tmp_path):
    with pytest.raises(SystemExit, match="dom"):
        landcover.dom_tiles(str(tmp_path / "dom_missing"))


def test_dom_tiles_rejects_2m_tile(tmp_path):
    (tmp_path / "tile_a.tif").write_bytes(b"")
    (tmp_path / "tile_a.tfw").write_text("2.0\n0\n0\n-2.0\n512000.5\n5403000.5\n")
    with pytest.raises(SystemExit, match="tile_a"):
        landcover.dom_tiles(str(tmp_path))


def test_dom_tiles_rejects_missing_tfw(tmp_path):
    (tmp_path / "tile_b.tif").write_bytes(b"")
    with pytest.raises(SystemExit, match="tile_b"):
        landcover.dom_tiles(str(tmp_path))


def test_lad_rejects_dom_gap_in_window():
    d = dict(dx=1, dz=1, nx=4, ny=4, x0=landcover.BOX[0] + 2, y0=landcover.BOX[1] + 2)
    x0, y0, x1, y1 = landcover.BOX
    shape = (y1 - y0, x1 - x0)
    missing = np.zeros(shape, bool)
    missing[3, 3] = True                                   # inside the 4x4 window at (2, 2)
    land = object.__new__(landcover.LandCover)
    land.raster = types.SimpleNamespace(code=np.zeros(shape, np.int16))
    land.canopy = types.SimpleNamespace(missing=missing)
    with pytest.raises(SystemExit, match="DOM1/DGM1 has no data"):
        land.lad(d, np.zeros((4, 4), bool))


MERGED = ROOT / "Working Folder" / "Merged CityGML" / "bau4_LoD2_with_surroundings.gml"
DGM = ROOT / "Incoming" / "DGM1" / "dgm1_bau4_area.npz"


@needs(MERGED, DGM)
def test_ground_mask_in_build():
    terrain = gen.Terrain(gen.DGM)
    blds = gen.read_buildings(str(MERGED))
    bau4 = [b for b in blds if b.gml_id == gen.BAU4_GMLID][0]
    others = [b for b in blds if b is not bau4]
    for b in blds:
        b.base = terrain.lowest_under(b.ground)
    bau4.id, bau4.type = gen.BAU4_ID, gen.BAU4_TYPE
    for k, b in enumerate(others):
        b.id, b.type = 101 + k, 2 if b.function[:1] == "1" else 5
    # same roof shift as main(): LoD2 ridge to LGL
    bau4.shift(gen.lgl_bau4_top() - gen.max_z(bau4))
    origin_z = float(np.floor(terrain.block_mean(gen.DOMAINS["parent"]).min()))
    r = gen.build("child", [bau4] + others, terrain, origin_z)
    assert (r["cols"] & ~r["ground"]).sum() == 22


def test_ndom_marks_dgm_nodata_as_missing(tmp_path, monkeypatch):
    from PIL import Image
    dom = tmp_path / "dom"
    dom.mkdir()
    Image.fromarray(np.full((4, 4), 300.0, np.float32)).save(dom / "t.tif")
    (dom / "t.tfw").write_text("1.0\n0\n0\n-1.0\n0.5\n3.5\n")
    z = np.full((4, 4), 290.0, np.float32)
    z[1, 2] = -9999.0                                      # DGM1 cell without terrain point
    np.savez(tmp_path / "dgm.npz", x=np.arange(4) + 0.5, y=np.arange(4) + 0.5, z=z)
    monkeypatch.setattr(landcover, "BOX", (0, 0, 4, 4))
    monkeypatch.setattr(landcover, "DOM", str(dom))
    monkeypatch.setattr(landcover, "DGM", str(tmp_path / "dgm.npz"))
    h = landcover.ndom()
    assert np.isnan(h).sum() == 1 and np.isnan(h[1, 2])
    assert np.nanmax(h) == 10.0


def test_ndom_marks_dom_nodata_as_missing(tmp_path, monkeypatch):
    from PIL import Image
    dom = tmp_path / "dom"
    dom.mkdir()
    d = np.full((4, 4), 300.0, np.float32)
    d[2, 1] = -9999.0                                      # DOM1 pixel with GDAL_NODATA
    Image.fromarray(d).save(dom / "t.tif")
    (dom / "t.tfw").write_text("1.0\n0\n0\n-1.0\n0.5\n3.5\n")
    np.savez(tmp_path / "dgm.npz", x=np.arange(4) + 0.5, y=np.arange(4) + 0.5,
             z=np.full((4, 4), 290.0, np.float32))
    monkeypatch.setattr(landcover, "BOX", (0, 0, 4, 4))
    monkeypatch.setattr(landcover, "DOM", str(dom))
    monkeypatch.setattr(landcover, "DGM", str(tmp_path / "dgm.npz"))
    h = landcover.ndom()
    assert np.isnan(h).sum() == 1 and np.isnan(h[1, 1])    # tile rows run north -> south
    assert np.nanmax(h) == 10.0
