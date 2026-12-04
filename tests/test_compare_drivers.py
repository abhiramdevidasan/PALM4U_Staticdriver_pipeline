import shutil

import compare_drivers as cd
from tests.driver_factory import tiny_fields, write_driver


def two_dirs(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    return a, b


def test_identical_copies_equal(tmp_path):
    a, b = two_dirs(tmp_path)
    write_driver(a / "d.nc", tiny_fields())
    shutil.copy(a / "d.nc", b / "d.nc")
    assert cd.compare_dirs(str(a), str(b)) == []


def test_creation_date_ignored(tmp_path):
    a, b = two_dirs(tmp_path)
    write_driver(a / "d.nc", tiny_fields())
    write_driver(b / "d.nc", tiny_fields(), attrs={"creation_date": "99-01-01 00:00:00 +00"})
    assert cd.compare_dirs(str(a), str(b)) == []


def test_other_global_attribute_reported(tmp_path):
    a, b = two_dirs(tmp_path)
    write_driver(a / "d.nc", tiny_fields())
    write_driver(b / "d.nc", tiny_fields(), attrs={"origin_x": 5.0})
    assert any("origin_x" in m for m in cd.compare_dirs(str(a), str(b)))


def test_changed_cell_reported(tmp_path):
    a, b = two_dirs(tmp_path)
    write_driver(a / "d.nc", tiny_fields())
    f = tiny_fields()
    f["vegetation_type"][0, 0] = 5
    write_driver(b / "d.nc", f)
    msgs = cd.compare_dirs(str(a), str(b))
    assert len(msgs) == 1 and "vegetation_type" in msgs[0]


def test_fill_value_change_reported(tmp_path):
    a, b = two_dirs(tmp_path)
    write_driver(a / "d.nc", tiny_fields())
    write_driver(b / "d.nc", tiny_fields(), fills={"zt": -999.0})
    assert any("zt" in m for m in cd.compare_dirs(str(a), str(b)))


def test_missing_file_reported(tmp_path):
    a, b = two_dirs(tmp_path)
    write_driver(a / "d.nc", tiny_fields())
    msgs = cd.compare_dirs(str(a), str(b))
    assert len(msgs) == 1 and "d.nc" in msgs[0]


def test_csv_byte_difference_reported(tmp_path):
    a, b = two_dirs(tmp_path)
    (a / "t.csv").write_bytes(b"a,b\n1,2\n")
    (b / "t.csv").write_bytes(b"a,b\r\n1,2\r\n")
    msgs = cd.compare_dirs(str(a), str(b))
    assert len(msgs) == 1 and "t.csv" in msgs[0]


def test_main_counts(tmp_path, capsys):
    a, b = two_dirs(tmp_path)
    write_driver(a / "d.nc", tiny_fields())
    shutil.copy(a / "d.nc", b / "d.nc")
    assert cd.main([str(a), str(b)]) == 0
    assert "1 files compared, 0 differences" in capsys.readouterr().out
    (a / "t.csv").write_bytes(b"x")
    assert cd.main([str(a), str(b)]) == 1


def test_missing_folder_exits_naming_it(tmp_path):
    import pytest
    with pytest.raises(SystemExit, match="nope"):
        cd.compare_dirs(str(tmp_path / "nope"), str(tmp_path))
