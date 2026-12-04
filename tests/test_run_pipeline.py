"""Tests for run_pipeline: step selection, input checks, skipping downloads and the build log."""
import hashlib
import json
import os

import pytest

import pipeline_config
import run_pipeline
from tests.conftest import SCRIPTS

PATHS = """[paths]
root = "."
lgl_lod2 = "in/lgl.gml"
uni_lod1 = "in/lod1.gml"
uni_lod2 = "in/lod2.gml"
merged_dir = "merged"
dgm_dir = "dgm"
osm_json = "in/osm.json"
envimet_dir = "envimet"
dom_dir = "dom"
out_dir = "out"
"""


def _touch(path, text="x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


def make_inputs(cfg, downloads=False):
    """Create dummy files for every input except (unless asked) the three download outputs."""
    p = cfg["paths"]
    for k in ("uni_lod1", "uni_lod2"):
        _touch(p[k])
    for n in ("bau4_LoD1_with_surroundings.gml", "bau4_LoD2_with_surroundings.gml", "merge_report.csv"):
        _touch(os.path.join(p["merged_dir"], n))
    for n in ("LC_aoi.shp", "LC_aoi.dbf", "treets.shp"):
        _touch(os.path.join(p["envimet_dir"], n))
    _touch(os.path.join(p["dom_dir"], "a.tif"))
    _touch(os.path.join(p["dom_dir"], "a.tfw"))
    if downloads:
        for step in ("lod2", "dgm", "osm"):
            _touch(run_pipeline.download_output(step, cfg))


@pytest.fixture
def env(tmp_path, monkeypatch):
    text = (SCRIPTS / "tests" / "reference.toml").read_text(encoding="utf-8")
    body = text[text.index("[area]"):]
    cfg_path = tmp_path / "pipeline.toml"
    cfg_path.write_text(PATHS + "\n" + body, encoding="utf-8")
    monkeypatch.setenv("PIPELINE_CONFIG", str(cfg_path))
    cfg = pipeline_config.load()
    calls = []

    def recorder(step):
        return lambda c, domains: calls.append((step, domains))

    monkeypatch.setattr(run_pipeline, "RUNNERS", {s: recorder(s) for s in run_pipeline.STEP_NAMES})
    return cfg, calls, cfg_path


def read_log(cfg):
    with open(os.path.join(cfg["paths"]["out_dir"], "build_log.json"), encoding="utf-8") as f:
        return json.load(f)


def test_select_steps():
    assert run_pipeline.select_steps(None, None) == run_pipeline.STEP_NAMES
    assert len(run_pipeline.STEP_NAMES) == 7
    assert run_pipeline.select_steps("generate", None) == ["generate", "check", "plot"]
    assert run_pipeline.select_steps(None, "check") == ["check"]
    with pytest.raises(SystemExit):
        run_pipeline.select_steps("bogus", None)
    with pytest.raises(SystemExit):
        run_pipeline.select_steps("merge", "check")


def test_downloads_skipped_when_present(env):
    cfg, calls, _ = env
    make_inputs(cfg, downloads=True)
    assert run_pipeline.main([]) == 0
    assert [s for s, _ in calls] == ["merge", "generate", "check", "plot"]
    log = read_log(cfg)
    assert log["steps_skipped"] == ["lod2", "dgm", "osm"]
    assert log["steps_run"] == ["merge", "generate", "check", "plot"]
    assert log["status"] == "ok"


def test_missing_inputs_stop_before_step(env):
    cfg, calls, _ = env
    make_inputs(cfg, downloads=True)
    os.remove(os.path.join(cfg["paths"]["envimet_dir"], "LC_aoi.shp"))
    assert run_pipeline.main(["--only", "generate"]) == 1
    assert calls == []
    log = read_log(cfg)
    assert "LC_aoi.shp" in log["error"]
    assert log["failed_step"] == "generate"


def test_failing_step_stops_and_logs(env, monkeypatch):
    cfg, calls, _ = env
    make_inputs(cfg, downloads=True)

    def boom(c, domains):
        raise SystemExit("boom")

    monkeypatch.setitem(run_pipeline.RUNNERS, "merge", boom)
    assert run_pipeline.main([]) == 1
    assert "generate" not in [s for s, _ in calls]
    log = read_log(cfg)
    assert log["status"] == "failed"
    assert log["failed_step"] == "merge"
    assert log["error"] == "boom"


def test_log_contents(env):
    cfg, _, cfg_path = env
    make_inputs(cfg, downloads=True)
    assert run_pipeline.main([]) == 0
    log = read_log(cfg)
    assert log["config_sha256"] == hashlib.sha256(cfg_path.read_bytes()).hexdigest()
    used = os.path.join(cfg["paths"]["out_dir"], "pipeline_used.toml")
    assert open(used, "rb").read() == cfg_path.read_bytes()
    assert log["inputs"]
    assert all("sha256" in i or i.get("missing") for i in log["inputs"])
    names = [i["path"] for i in log["inputs"]]
    assert "dom/a.tif" in names and "envimet/LC_aoi.dbf" in names
    assert "numpy" in log["packages"] and log["python"]


def test_log_marks_stale_outputs(env, monkeypatch):
    cfg, _, _ = env
    make_inputs(cfg, downloads=True)
    out = cfg["paths"]["out_dir"]
    _touch(os.path.join(out, "old.nc"))  # exists before the run and is not touched by it

    def gen(c, domains):
        _touch(os.path.join(out, "new.nc"))

    monkeypatch.setitem(run_pipeline.RUNNERS, "generate", gen)
    assert run_pipeline.main([]) == 0
    outputs = {o["name"]: o for o in read_log(cfg)["outputs"]}
    assert outputs["old.nc"]["written_this_run"] is False
    assert outputs["new.nc"]["written_this_run"] is True
    assert "build_log.json" not in outputs


def test_pipeline_used_listed_and_fresh(env):
    cfg, _, cfg_path = env
    make_inputs(cfg, downloads=True)
    assert run_pipeline.main([]) == 0
    assert any(o["name"] == "pipeline_used.toml" for o in read_log(cfg)["outputs"])
    assert run_pipeline.main([]) == 0
    used = {o["name"]: o for o in read_log(cfg)["outputs"]}["pipeline_used.toml"]
    assert used["written_this_run"] is True
    assert used["sha256"] == hashlib.sha256(cfg_path.read_bytes()).hexdigest()


def test_keyboard_interrupt_logged_as_failed(env, monkeypatch):
    cfg, _, _ = env
    make_inputs(cfg, downloads=True)

    def stop(c, domains):
        raise KeyboardInterrupt

    monkeypatch.setitem(run_pipeline.RUNNERS, "merge", stop)
    with pytest.raises(KeyboardInterrupt):
        run_pipeline.main([])
    log = read_log(cfg)
    assert log["status"] == "failed"
    assert log["failed_step"] == "merge"
    assert log["error"] == "KeyboardInterrupt"


def test_domains_passed_through(env):
    cfg, calls, _ = env
    make_inputs(cfg, downloads=True)
    assert run_pipeline.main(["--only", "generate", "--domains", "child"]) == 0
    assert calls == [("generate", ["child"])]


def test_unknown_domain_rejected_by_runner(env):
    cfg, calls, _ = env
    make_inputs(cfg, downloads=True)
    assert run_pipeline.main(["--only", "plot", "--domains", "parnet"]) == 1
    assert calls == []
    log = read_log(cfg)
    assert log["status"] == "failed"
    assert log["error"] == "Unknown domain(s): parnet. Configured: parent, child, child_dz2"


def test_log_has_code_version(env):
    cfg, _, _ = env
    make_inputs(cfg, downloads=True)
    assert run_pipeline.main([]) == 0
    cv = read_log(cfg)["code_version"]
    assert set(cv) == {"commit", "dirty"}


def test_code_version_none_without_git(monkeypatch):
    def nogit(*a, **k):
        raise FileNotFoundError("git")
    monkeypatch.setattr(run_pipeline.subprocess, "run", nogit)
    assert run_pipeline.code_version() == {"commit": None, "dirty": None}


def test_exception_logs_traceback(env, monkeypatch):
    cfg, _, _ = env
    make_inputs(cfg, downloads=True)

    def boom(c, domains):
        raise ValueError("kaboom")

    monkeypatch.setitem(run_pipeline.RUNNERS, "merge", boom)
    assert run_pipeline.main([]) == 1
    log = read_log(cfg)
    assert "ValueError: kaboom" in log["error"] and "Traceback" in log["traceback"]


def test_previous_log_is_archived_not_overwritten(env):
    cfg, _, _ = env
    make_inputs(cfg, downloads=True)
    assert run_pipeline.main(["--only", "check"]) == 0
    first = read_log(cfg)
    assert run_pipeline.main(["--only", "check"]) == 0
    arch = os.path.join(cfg["paths"]["out_dir"], "build_logs")
    names = sorted(os.listdir(arch))
    assert len(names) == 2 and names[0].endswith("_build_log.json") and names[1].endswith("_pipeline_used.toml")
    with open(os.path.join(arch, names[0]), encoding="utf-8") as f:
        assert json.load(f) == first
    assert not any(o["name"].startswith("build_logs") for o in read_log(cfg)["outputs"])
