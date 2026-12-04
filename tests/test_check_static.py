import check_static as cs
from tests.conftest import V2, needs
from tests.driver_factory import FILL_B, tiny_fields, write_driver


def rules(problems):
    return [p.rule for p in problems]


def run(tmp_path, mutate=None, attrs=None, fills=None):
    f = tiny_fields()
    if mutate:
        mutate(f)
    return cs.check_driver(write_driver(tmp_path / "d.nc", f, attrs, fills))


def check_one(tmp_path, rule, cells, **kw):
    problems = run(tmp_path, **kw)
    assert rules(problems) == [rule]
    assert problems[0].cells == cells


def test_valid_tiny_driver_has_no_problems(tmp_path):
    assert run(tmp_path) == []


def test_surface_missing(tmp_path):
    check_one(tmp_path, "surface_missing", 1, mutate=lambda f: f["vegetation_type"].__setitem__((0, 0), FILL_B))


def test_surface_multiple(tmp_path):
    check_one(tmp_path, "surface_multiple", 1, mutate=lambda f: f["pavement_type"].__setitem__((0, 0), 1))


def test_surface_on_building(tmp_path):
    def m(f):
        f["vegetation_type"][1, 1] = 3
        f["soil_type"][1, 1] = 3
    check_one(tmp_path, "surface_on_building", 1, mutate=m)


def test_soil_missing(tmp_path):
    check_one(tmp_path, "soil_missing", 1, mutate=lambda f: f["soil_type"].__setitem__((0, 0), FILL_B))


def test_soil_on_water(tmp_path):
    def m(f):
        f["vegetation_type"][0, 0] = FILL_B
        f["water_type"][0, 0] = 1          # soil stays 3
    check_one(tmp_path, "soil_on_water", 1, mutate=m)


def test_lad_invalid(tmp_path):
    check_one(tmp_path, "lad_invalid", 1, mutate=lambda f: f["lad"].__setitem__((1, 0, 0), -1.0))


def test_lad_ground_level(tmp_path):
    check_one(tmp_path, "lad_ground_level", 1, mutate=lambda f: f["lad"].__setitem__((0, 0, 0), 0.2))


def test_lad_in_building(tmp_path):
    check_one(tmp_path, "lad_in_building", 1, mutate=lambda f: f["lad"].__setitem__((1, 1, 1), 0.3))


def test_b3d_top_mismatch(tmp_path):
    check_one(tmp_path, "b3d_top_mismatch", 1, mutate=lambda f: f["buildings_2d"].__setitem__((1, 1), 3.0))


def test_mask_mismatch(tmp_path):
    check_one(tmp_path, "mask_mismatch", 1, mutate=lambda f: f["building_type"].__setitem__((1, 1), FILL_B))


def test_zlad_axis(tmp_path):
    check_one(tmp_path, "zlad_axis", 1, mutate=lambda f: f["zlad"].__setitem__(3, 9.0))


def test_fill_value(tmp_path):
    check_one(tmp_path, "fill_value", 1, fills={"zt": -999.0})


def test_attr_missing(tmp_path):
    check_one(tmp_path, "attr_missing", 1, attrs={"origin_lat": None})


def _eaves(f):
    f["buildings_3d"][:, 0, 0] = 0
    f["buildings_3d"][2, 0, 0] = 1       # solid only at k=2: ground level open
    f["buildings_2d"][0, 0] = 2.0
    f["building_id"][0, 0] = 2
    f["building_type"][0, 0] = 1


def test_eaves_column_with_surface_is_valid(tmp_path):
    assert run(tmp_path, mutate=_eaves) == []


def test_eaves_column_without_surface_flagged(tmp_path):
    def m(f):
        _eaves(f)
        f["vegetation_type"][0, 0] = FILL_B
        f["soil_type"][0, 0] = FILL_B
    check_one(tmp_path, "surface_missing", 1, mutate=m)


def test_nest_offset(tmp_path):
    p = write_driver(tmp_path / "p.nc", tiny_fields(2.0))
    c = write_driver(tmp_path / "c.nc", tiny_fields(1.0), attrs={"origin_x": 3.0})
    assert rules(cs.check_nesting(p, c)) == ["nest_offset"]


def test_nest_origin_z(tmp_path):
    p = write_driver(tmp_path / "p.nc", tiny_fields(2.0))
    c = write_driver(tmp_path / "c.nc", tiny_fields(1.0), attrs={"origin_z": 5.0})
    assert rules(cs.check_nesting(p, c)) == ["nest_origin_z"]


def _open_child(dz):
    """A tiny driver without any building, so every cell is open."""
    f = tiny_fields(dz)
    f["buildings_3d"][:] = 0
    f["buildings_2d"][:] = -9999.0
    f["building_id"][:] = -9999
    f["building_type"][:] = FILL_B
    f["vegetation_type"][:] = 3
    f["soil_type"][:] = 3
    return f


def test_nest_terrain(tmp_path):
    p = write_driver(tmp_path / "p.nc", _open_child(2.0))
    f = _open_child(1.0)
    f["zt"][2:4, 2:4] = 1.0              # child block of parent cell (1,1)
    c = write_driver(tmp_path / "c.nc", f)
    probs = cs.check_nesting(p, c)
    assert rules(probs) == ["nest_terrain"]
    assert probs[0].cells == 1


def test_nesting_clean_for_matching_pair(tmp_path):
    p = write_driver(tmp_path / "p.nc", _open_child(2.0))
    c = write_driver(tmp_path / "c.nc", _open_child(1.0))
    assert cs.check_nesting(p, c) == []


def test_folder_file_missing(tmp_path):
    write_driver(tmp_path / "bau4_lod1_parent_static.nc", tiny_fields(2.0))
    probs = cs.check_folder(str(tmp_path), {"parent": {}, "child": {}}, lods=("lod1",))
    assert [(p.rule, p.file) for p in probs] == [("file_missing", "bau4_lod1_child_static.nc")]


def test_main_exit_codes(tmp_path, capsys):
    assert cs.main([str(tmp_path)]) == 1          # all files missing
    assert "problems" in capsys.readouterr().out


V2_FILES = {lod: {d: str(V2 / f"bau4_{lod}_{d}_static.nc") for d in ("parent", "child", "child_dz2")}
            for lod in ("lod1", "lod2")}


@needs(V2)
def test_v2_eaves_found():
    expect = {"child": 22, "child_dz2": 15, "parent": 1}
    for dom, n in expect.items():
        probs = cs.check_driver(V2_FILES["lod2"][dom])
        assert [(p.rule, p.cells) for p in probs] == [("surface_missing", n)], dom


@needs(V2)
def test_v2_lod1_clean():
    for dom, path in V2_FILES["lod1"].items():
        assert cs.check_driver(path) == [], dom


@needs(V2)
def test_v2_nesting_clean():
    for lod in ("lod1", "lod2"):
        f = V2_FILES[lod]
        assert cs.check_nesting(f["parent"], f["child"]) == []
        assert cs.check_nesting(f["parent"], f["child_dz2"]) == []


def test_nest_terrain_skips_eaves_column(tmp_path):
    p = write_driver(tmp_path / "p.nc", _open_child(2.0))
    f = _open_child(1.0)
    f["zt"][2, 2] = 5.0                  # differs from the parent, but the column is an eaves column
    f["buildings_3d"][2, 2, 2] = 1       # solid only at k=2: ground level stays open
    f["buildings_2d"][2, 2] = 2.0
    f["building_id"][2, 2] = 2
    f["building_type"][2, 2] = 1
    c = write_driver(tmp_path / "c.nc", f)
    assert cs.check_nesting(p, c) == []


def test_folder_child_without_origin_does_not_raise(tmp_path):
    write_driver(tmp_path / "bau4_lod1_parent_static.nc", _open_child(2.0))
    write_driver(tmp_path / "bau4_lod1_child_static.nc", _open_child(1.0), attrs={"origin_x": None})
    probs = cs.check_folder(str(tmp_path), {"parent": {}, "child": {}}, lods=("lod1",))
    assert sorted(rules(probs)) == ["attr_missing", "nest_skipped"]
