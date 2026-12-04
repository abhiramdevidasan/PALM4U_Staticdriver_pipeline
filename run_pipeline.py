"""One-command runner for the static-driver pipeline: lod2 -> dgm -> osm -> merge -> generate -> check -> plot.

    python run_pipeline.py [--from STEP | --only STEP] [--domains D ...]

Download steps are skipped when their output exists (delete the file to download again).
Every run that gets past the settings and argument checks writes build_log.json and pipeline_used.toml into out_dir, also when it fails.
The previous pair is first moved to out_dir/build_logs/, named by the time that run finished, so no log is lost.
"""
import argparse
import glob
import hashlib
import importlib.metadata
import json
import os
import shutil
import subprocess
import sys
import traceback
from datetime import datetime, timezone

import pipeline_config

STEP_NAMES = ["lod2", "dgm", "osm", "merge", "generate", "check", "plot"]
PACKAGES = ["numpy", "shapely", "netCDF4", "pyproj", "pyshp", "scipy", "Pillow", "matplotlib", "requests"]
DGM_NAME = "dgm1_bau4_area.npz"
LOG_NAME = "build_log.json"
USED_NAME = "pipeline_used.toml"
ARCHIVE_DIR = "build_logs"

CHECK_PROBLEMS = []  # filled by the check runner, read by main() for the log


# ---- step runners (step modules are imported lazily: each reads pipeline.toml at import) ----

def _run_lod2(cfg, domains):
    import download_bau4_surroundings_lod2
    download_bau4_surroundings_lod2.main()


def _run_dgm(cfg, domains):
    import download_dgm1_bau4
    download_dgm1_bau4.main()


def _run_osm(cfg, domains):
    import download_osm_bau4
    download_osm_bau4.main()


def _run_merge(cfg, domains):
    import merge_bau4_surroundings
    merge_bau4_surroundings.main()


def _run_generate(cfg, domains):
    import Staticdrivergenerator
    return Staticdrivergenerator.main(domains)


def _run_check(cfg, domains):
    import check_static
    names = list(domains or cfg["domains"])
    if "parent" not in names:  # nesting is always judged against the parent file
        names.insert(0, "parent")
    problems = check_static.check_folder(cfg["paths"]["out_dir"], {d: cfg["domains"][d] for d in names})
    CHECK_PROBLEMS[:] = problems
    for p in problems:
        print(f"{p.file}: {p.rule} ({p.cells} cells) {p.detail}")
    if problems:
        raise SystemExit(f"{len(problems)} driver problems")


def _run_plot(cfg, domains):
    import plot_static_overview
    plot_static_overview.main(domains)


RUNNERS = {"lod2": _run_lod2, "dgm": _run_dgm, "osm": _run_osm, "merge": _run_merge,
           "generate": _run_generate, "check": _run_check, "plot": _run_plot}


# ---- step selection and input checks ----

def select_steps(from_step, only):
    if from_step and only:
        raise SystemExit("Use either --from or --only, not both")
    for name in (from_step, only):
        if name and name not in STEP_NAMES:
            raise SystemExit(f"Unknown step '{name}'. Steps: {', '.join(STEP_NAMES)}")
    if only:
        return [only]
    return STEP_NAMES[STEP_NAMES.index(from_step):] if from_step else list(STEP_NAMES)


def download_output(step, cfg):
    p = cfg["paths"]
    return {"lod2": p["lgl_lod2"], "dgm": os.path.join(p["dgm_dir"], DGM_NAME),
            "osm": p["osm_json"]}.get(step)


def step_inputs(step, cfg):
    p = cfg["paths"]
    if step == "merge":
        return [p["uni_lod1"], p["uni_lod2"], p["lgl_lod2"]]
    if step == "generate":
        m = p["merged_dir"]
        return [os.path.join(m, "bau4_LoD1_with_surroundings.gml"),
                os.path.join(m, "bau4_LoD2_with_surroundings.gml"),
                os.path.join(m, "merge_report.csv"),
                download_output("dgm", cfg), p["osm_json"],
                os.path.join(p["envimet_dir"], "LC_aoi.shp"),
                os.path.join(p["envimet_dir"], "treets.shp"),
                p["dom_dir"]]
    return []


def missing_inputs(step, cfg):
    return [f for f in step_inputs(step, cfg) if not os.path.exists(f)]


# ---- build log ----

def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _expand(path, cfg):
    """Files behind one input: a folder or a shapefile becomes all its member files."""
    p = cfg["paths"]
    if path == p["dom_dir"]:
        return sorted(glob.glob(os.path.join(path, "*.tif")) + glob.glob(os.path.join(path, "*.tfw"))) \
            if os.path.isdir(path) else [path]
    if os.path.dirname(path) == p["envimet_dir"] and os.path.basename(path) in ("LC_aoi.shp", "treets.shp"):
        stem = os.path.splitext(os.path.basename(path))[0]
        found = sorted(glob.glob(os.path.join(p["envimet_dir"], stem + ".*")))
        return found or [path]
    return [path]


def input_files(cfg):
    seen, entries = set(), []
    for step in STEP_NAMES:
        for path in step_inputs(step, cfg):
            for f in _expand(path, cfg):
                if f in seen:
                    continue
                seen.add(f)
                rel = pipeline_config.shown(f, cfg["root"]).replace(os.sep, "/")
                if os.path.isfile(f):
                    entries.append({"path": rel, "bytes": os.path.getsize(f), "sha256": _sha256(f)})
                else:
                    entries.append({"path": rel, "missing": True})
    return entries


def _package_versions():
    out = {}
    for name in PACKAGES:
        try:
            out[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            out[name] = None
    return out


def snapshot(out_dir):
    """{name: (mtime_ns, size)} of the files in out_dir; empty if it does not exist."""
    snap = {}
    if os.path.isdir(out_dir):
        for e in os.scandir(out_dir):
            if e.is_file():
                st = e.stat()
                snap[e.name] = (st.st_mtime_ns, st.st_size)
    return snap


def code_version():
    """Git commit of this code and whether tracked files are modified; None values without git."""
    here = os.path.dirname(os.path.abspath(__file__))
    try:
        def git(*args):
            return subprocess.run(["git", *args], cwd=here, capture_output=True, text=True,
                                  timeout=20, check=True).stdout
        return {"commit": git("rev-parse", "HEAD").strip(),
                "dirty": bool(git("status", "--porcelain", "--untracked-files=no").strip())}
    except Exception:
        return {"commit": None, "dirty": None}


def archive_previous_log(out_dir):
    """Move an existing build_log.json and pipeline_used.toml to out_dir/build_logs/,
    prefixed with the time that run finished (file time if the log cannot be read)."""
    log = os.path.join(out_dir, LOG_NAME)
    if not os.path.isfile(log):
        return None
    try:
        with open(log, encoding="utf-8") as f:
            stamp = json.load(f).get("finished") or ""
    except (OSError, ValueError):
        stamp = ""
    if not stamp:
        stamp = datetime.fromtimestamp(os.path.getmtime(log), timezone.utc).isoformat()
    stamp = stamp[:19].replace(":", "").replace("-", "")  # 20261107T120501
    arch = os.path.join(out_dir, ARCHIVE_DIR)
    os.makedirs(arch, exist_ok=True)
    for name in (LOG_NAME, USED_NAME):
        src = os.path.join(out_dir, name)
        if os.path.isfile(src):
            dst = os.path.join(arch, f"{stamp}_{name}")
            k = 1
            while os.path.exists(dst):
                dst = os.path.join(arch, f"{stamp}_{k}_{name}")
                k += 1
            os.replace(src, dst)
    return arch


def write_build_log(cfg, record, before=None):
    """before: snapshot(out_dir) taken at the start of the run; a file is written_this_run
    if it is new or its (mtime_ns, size) changed since."""
    before = before or {}
    out_dir = cfg["paths"]["out_dir"]
    os.makedirs(out_dir, exist_ok=True)
    archive_previous_log(out_dir)
    shutil.copyfile(cfg["config_path"], os.path.join(out_dir, USED_NAME))
    outputs = []
    for name, state in sorted(snapshot(out_dir).items()):
        if name == LOG_NAME:
            continue
        path = os.path.join(out_dir, name)
        outputs.append({"name": name, "bytes": state[1], "sha256": _sha256(path),
                        "written_this_run": before.get(name) != state})
    log = dict(record,
               config_path=cfg["config_path"],
               config_sha256=_sha256(cfg["config_path"]),
               inputs=input_files(cfg),
               outputs=outputs,
               code_version=code_version(),
               python=sys.version,
               packages=_package_versions())
    path = os.path.join(out_dir, LOG_NAME)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(log, f, indent=2)
    return path


# ---- main ----

def _now():
    return datetime.now(timezone.utc).isoformat()


def main(argv=None):
    ap = argparse.ArgumentParser(description="Run the static-driver pipeline.")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--from", dest="from_step", metavar="STEP", help="start at this step: " + ", ".join(STEP_NAMES))
    g.add_argument("--only", metavar="STEP", help="run just this step")
    ap.add_argument("--domains", nargs="+", metavar="D", help="domains for generate/check/plot (default: all)")
    args = ap.parse_args(argv)

    cfg = pipeline_config.load()
    print(f"settings: {cfg['config_path']}")
    CHECK_PROBLEMS.clear()
    record = dict(started=_now(), finished=None, status="failed", failed_step=None, error=None,
                  steps_run=[], steps_skipped=[], domains=args.domains or list(cfg["domains"]),
                  check_problems=[], lost_buildings={})
    before = snapshot(cfg["paths"]["out_dir"])
    step = None
    try:
        steps = select_steps(args.from_step, args.only)
        unknown = [d for d in args.domains or [] if d not in cfg["domains"]]
        if unknown:
            raise SystemExit(f"Unknown domain(s): {', '.join(unknown)}. Configured: {', '.join(cfg['domains'])}")
        for step in steps:
            out = download_output(step, cfg)
            if out and os.path.exists(out):
                print(f"[{step}] skipped, {out} exists")
                record["steps_skipped"].append(step)
                continue
            missing = missing_inputs(step, cfg)
            if missing:
                raise SystemExit(f"Step '{step}' is missing input(s): " + "; ".join(missing))
            print(f"[{step}] running")
            result = RUNNERS[step](cfg, args.domains)
            if step == "generate":
                record["lost_buildings"] = (result or {}).get("lost_buildings", {})
            record["steps_run"].append(step)
        step = None
        record["status"] = "ok"
    except SystemExit as e:
        record.update(status="failed", failed_step=step, error=str(e.code))
        print(e.code, file=sys.stderr)
    except Exception as e:
        record.update(status="failed", failed_step=step, error=f"{type(e).__name__}: {e}",
                      traceback=traceback.format_exc())
        traceback.print_exc()
    except BaseException as e:  # KeyboardInterrupt etc.: log it, then let it propagate
        record.update(failed_step=step, error=type(e).__name__)
        raise
    finally:
        record["finished"] = _now()
        record["check_problems"] = [p._asdict() for p in CHECK_PROBLEMS]
        log = write_build_log(cfg, record, before)
        print(f"build log: {log}")
    return 0 if record["status"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
