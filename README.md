# PALM-4U static driver pipeline (Building 4, HFT Stuttgart)

Python scripts that build the PALM-4U static drivers (NetCDF input files) for Building 4 of HFT Stuttgart and its surroundings. Building 4 is called "Bau 4" in the code and file names. One settings file (`pipeline.toml`) and one command (`python run_pipeline.py`) do the whole build. The command downloads the open data, merges the university's Building 4 model into the LGL city model, makes terrain, buildings, ground cover and 3D trees, checks the result and draws overview maps.

This code built the **v2.1** drivers of an M.Sc. thesis on air-conditioning waste heat in PALM-4U 25.10.1. Each building can be built at LoD1 or LoD2, for a 4 m parent domain with a 1 m child nest.

No input data and no drivers are in this repository (see [Inputs](#inputs)).

## What it makes

Six NetCDF static drivers in the output folder (`[paths].out_dir`):

| File | Domain |
|---|---|
| `bau4_lod{1,2}_parent_static.nc` | 4 m parent, 192 × 192 cells |
| `bau4_lod{1,2}_child_static.nc` | 1 m child, 192 × 192 cells, dz = 1 m |
| `bau4_lod{1,2}_child_dz2_static.nc` | the same child with dz = 2 m (sensitivity check) |

Only Building 4 switches between LoD1 and LoD2. The neighbouring buildings are LoD2 in every driver. Each driver holds terrain (`zt`), `buildings_2d`/`buildings_3d`, `building_id`, `building_type`, the `vegetation_type`/`pavement_type`/`water_type` ground cover and a 3D leaf area density `lad` for trees.

The same folder also gets `trees_measured.csv` (every tree with its source and measured height), overview PNGs, `build_log.json` and `pipeline_used.toml`.

## Data flow

```
lod2      -> LGL LoD2 CityGML around Building 4          download_bau4_surroundings_lod2.py
dgm       -> DGM1 terrain, 1 m (.npz + .asc)             download_dgm1_bau4.py
osm       -> OpenStreetMap ground cover + trees (.json)  download_osm_bau4.py
merge     -> LoD1 and LoD2 CityGML with the university   merge_bau4_surroundings.py
             model of Building 4 swapped in
generate  -> six *_static.nc + trees_measured.csv        Staticdrivergenerator.py (+ landcover.py)
check     -> prints problems, fails on any               check_static.py
plot      -> overview_lod2_{parent,child}.png            plot_static_overview.py
```

## Inputs

| Input | `pipeline.toml` key | Source | How you get it |
|---|---|---|---|
| LoD2 buildings | `lgl_lod2` | LGL Baden-Württemberg open data (WFS `WFS_INSP_BW_Gebauede_3D_LoD2`), licence dl-de/by-2-0 | downloaded by the `lod2` step |
| DGM1 terrain, 1 m | `dgm_dir` | LGL Open GeoData (`dgm1_32_<E>_<N>_2_bw.zip`), dl-de/by-2-0 | downloaded by the `dgm` step (see below if a tile fails) |
| Ground cover, trees | `osm_json` | OpenStreetMap via Overpass, © OpenStreetMap contributors, ODbL | downloaded by the `osm` step |
| DOM1 surface model, 1 m (tree heights) | `dom_dir` | LGL Open GeoData, <https://opengeodata.lgl-bw.de> (DOM1, 2 km zip `dom1_32_511_5402_2_bw`), dl-de/by-2-0 | download by hand (see below) |
| Building 4, LoD1 and LoD2 CityGML | `uni_lod1`, `uni_lod2` | HFT Stuttgart (not public) | ask the project team |
| Land-cover map `LC_aoi.shp` and tree points `treets.shp` | `envimet_dir` (the folder holding both) | an earlier HFT ENVI-met study of the campus (not public) | ask the project team |

**DOM1 by hand.** Unzip the 2 km DOM1 download and put the 1 km tiles (`dom1_32_<E>_<N>_1_bw_<year>.tif`, each with its `.tfw` world file) directly in `dom_dir`. The generator reads every `.tif` in that folder, so keep only the tiles of one edition there. Older or overlapping tiles would change the result. A tile without its `.tfw`, or one that is not a 1 m grid, stops the run with a message.

**If a DGM1 tile fails to download** (HTTP 404), the `dgm` step stops, names the missing tiles and writes nothing. Download those zips by hand from opengeodata.lgl-bw.de into `dgm_dir` and run the step again; zips already there are used without downloading.

**Without the two non-public inputs** only the three download steps run. `merge` needs the Building 4 CityGML, and `generate` needs the land-cover map and tree points. The runner checks this before each of these steps and lists every missing file.

The pipeline stops with an error if DOM1 or DGM1 has a gap over any domain.

## Folder layout

All paths in `pipeline.toml` are relative to `[paths].root`, and `root` is relative to the folder of `pipeline.toml`. With the shipped `root = ".."`, the repository sits inside a project folder next to the data:

```
<project folder>/
├── PALM4U_Staticdriver_pipeline/   this repository
├── Incoming/                       downloads and the non-public inputs
│   ├── LGL/  DGM1/  OSM/           made by the download steps
│   ├── HFT Bau 4 City GML/         Building 4 CityGML (uni_lod1, uni_lod2)
│   ├── ENVI-met/                   LC_aoi.shp, treets.shp (envimet_dir)
│   └── Opedata/Vegetation/…        DOM1 tiles (dom_dir)
└── Working Folder/                 merged CityGML and the drivers
```

To use another layout, change `[paths]` in `pipeline.toml`, or point `PIPELINE_CONFIG` at your own copy of the settings file. Absolute paths work too, also on another drive.

## Install

Python 3.12 or newer is needed (the pinned scipy and pyproj need 3.12). The v2.1 drivers were built with Python 3.14.3 and the package versions in `requirements.txt`.

```
python -m venv .venv
.venv\Scripts\activate          # Windows; on Linux: source .venv/bin/activate
pip install -r requirements.txt
```

## How to run

```
python run_pipeline.py                            # all steps
python run_pipeline.py --from generate            # this step and all after it
python run_pipeline.py --only check               # one step
python run_pipeline.py --only generate --domains child
```

- A download step is skipped when its output file already exists. To download again, delete that file. There is no `--force`, so the pipeline never deletes your data.
- **If you change `[area]`, delete the three download outputs** (the LGL `.gml`, `dgm1_bau4_area.npz` and the OSM `.json`). The runner only checks that the files exist, not which area they cover.
- Before the `merge` and `generate` steps the runner checks that their input files exist. If any are missing, it stops and lists them.
- A failing step stops the run. The exit code is 0 on success and 1 otherwise.
- To use another settings file: `PIPELINE_CONFIG=path/to/file.toml` (PowerShell: `$env:PIPELINE_CONFIG = "path\to\file.toml"`).

`check_static.py <folder>` checks a folder of drivers on its own. `compare_drivers.py <folder A> <folder B>` compares the NetCDF and CSV files of folder A with those of the same name in folder B, variable by variable. It was used to prove that a refactor reproduced the earlier drivers exactly.

## Settings (`pipeline.toml`)

- `[paths]`: the project folder (`root`) and every input and output path.
- `[area]`: centre and half-width of the EPSG:25832 data box (whole metres) for all downloads and the land-cover raster.
- `[domains.*]`: the grid of `parent`, `child` and `child_dz2` (dx, dz, nx, ny, lower-left x0/y0 in EPSG:25832). Every domain must lie inside the data box, and each child must lie inside the parent and on its grid.
- `[bau4]`: Building 4's GML id, `building_id` and `building_type`.
- `[merge]`: overlap thresholds used to find LGL's own copy of Building 4 and to report conflicts.
- `[driver]`: the `origin_time` attribute.
- `[landcover]`: the code for ground that no map covers (`201` = PALM `pavement_type` 1).
- `[trees]`, `[trees.shapes]`: canopy thresholds, plus crown shape (`cylinder` or `ellipsoid`), crown size and LAI for each ENVI-met tree type. `osm_tree_kind` must be one of these types.

An invalid or missing setting stops the run with a message naming the key.

## Build log

Each run writes `build_log.json` and a copy of the settings (`pipeline_used.toml`) into the output folder. It also does this when a step fails. The log records:

- start and end time, status, and the failed step with its error and traceback
- steps run and skipped, domains, checker problems, and buildings lost per domain
- the git commit of this code and whether tracked files were modified
- the SHA-256 of the settings file
- every input and output file with its size and SHA-256
- the Python and package versions

Before writing, the runner moves the previous `build_log.json` and `pipeline_used.toml` into `build_logs/`, named by the time that run finished. Even a quick `--only check` therefore never loses the log of the build that made the drivers.

To cite a build, keep `build_log.json` and `pipeline_used.toml` (or their copies in `build_logs/`) with the drivers.

## Reproducing the v2.1 drivers

Fresh downloads will not give exactly the same drivers:

- OpenStreetMap changes all the time.
- The LGL service can return updated buildings, or the same buildings in a different order. Neighbours get `building_id` 101, 102, … in file order, so even the same buildings can end up with different IDs.

To reproduce v2.1 exactly, ask the author for the input files of that build: the LGL `.gml`, the OSM `.json`, the DGM1 zips, the DOM1 tiles and the two non-public inputs. Put them where `pipeline.toml` expects them, so that the downloads are skipped. Then check each file against its SHA-256 in the v2.1 `build_log.json`, run `python run_pipeline.py --from merge`, and compare the result with the v2.1 folder using `compare_drivers.py`.

## Adapting to another building or area

The pipeline is written for Building 4, but most of it is set in `pipeline.toml`. Things to know before adapting it:

- **Baden-Württemberg only.** The downloads use LGL-BW services (the LoD2 WFS and the DGM1/DOM1 tile names), and all coordinates are EPSG:25832 (UTM zone 32N).
- **The university model and the roof shift.** The merge swaps the first building of the university CityGML into the LGL model in place of LGL's own copy. The generator then moves the university building down so that its ridge matches LGL's measured roof. Generate stops unless the merge found exactly one LGL copy of the building (see "Height rules" at the top of `Staticdrivergenerator.py`).
- **IDs and types.** The target building gets `[bau4].building_id`. Neighbours get 101, 102, …, so keep `building_id` below 101. A neighbour's `building_type` is 2 (residential) when its ALKIS function code starts with 1, and 5 (office) otherwise. `soil_type` is 3 (loam) everywhere.
- **The ENVI-met shapefiles** must have this structure:
  - `LC_aoi.shp`: polygons with a field `class` holding `grass`, `trees`, `street`, `other_paved` or `building`.
  - `treets.shp`: points with the fields `envi_id` (ENVI-met tree type) and `heght` (height in m; the spelling is the original's).
  - Every tree type used must have an entry in `[trees.shapes]`; an unknown type stops the run and names the tree.
- **Fixed in the code:** the NetCDF `title` and `source` attributes, which describe the Building 4 case (in `Staticdrivergenerator.py`, function `write`). The `bau4_` file names are only names. The plot step draws LoD2 only (parent and child unless `--domains` says otherwise). The terrain printout at the end of the `dgm` step uses Building 4's bounding box and prints nothing for another area.
- **The tests** read fixed values from `tests/reference.toml` (a frozen copy of the v2.1 settings), not from `pipeline.toml`, so changing your settings does not break them.

## Using the drivers in PALM-4U 25.10.1

These points were checked in PALM 25.10.1 runs on 12–13 Nov 2026 (LoD1 and LoD2 nests, 120 s load tests):

- **Stack size.** Run `ulimit -s 2097152` (2 GB) in every new terminal before `palmrun`. With the default 8 MB stack, the nested run crashes with SIGSEGV in `radiation_interaction_cache`.
- **`palmrun -B`.** Without `-B`, palmrun deletes its temporary directory when a job ends with an error, MONITORING and OUTPUT included. One run crashed at exit (in HDF5's `H5_term_library`, after all time steps had finished) and lost its output this way. With `-B` the files survive.
- **`_p3d` settings this code does not write:** `canopy_mode = 'read_from_file'`. In the nesting setup the child sits 288 m from the parent corner (`lower_left_x = lower_left_y = 288.0`). In 25.10.1, `domain_layouts` takes 7 values per domain (the 7th is `nest_shift_z`); the old 6-value form only works through a deprecated fallback with warning PMC0032.
- **`buildings_3d`.** PALM maps the layers by index, not by z value: layer 0 is the ground level, and layer k ≥ 1 is the cell centred at (k − 0.5) dz. The drivers follow this. PALM snaps terrain to whole cells and filters its topography (it raises single-cell pits and fills one-cell gaps), so the building as PALM sees it can differ slightly from the driver.
- **`lad`.** PALM reads only `len(zlad)` and copies `lad` by index, so index 0 is unused and index 1 is the first air cell. Where topography filtering creates a building cell in a column that has leaves, PALM zeroes the whole column (info PCM0012). This happened to 34 of 6,582 parent columns and to none in the child.
- **Ground under LoD2 eaves.** These cells carry both `building_type` and `pavement_type`. PALM 25.10.1 accepts this.
- **Radiation on the LoD2 child.** With radiation on, the LoD2 child can crash during radiation initialisation (`raytrace_2d` reads past `nz_urban_t`). A USER_CODE patch, not included here, bounds the loop.

## Assumptions and known limits

- Tree heights come from the laser surface model (DOM1 minus DGM1). DOM1 was flown leaf-off, so canopy heights are a lower bound.
- Crown base, crown diameter and LAI are set per tree type in `[trees.shapes]`. These are assumptions, not measurements.
- Open ground that neither the land-cover map nor OSM covers becomes pavement type 1 (`unmapped_code`).
- A few canopy cells next to walls are artefacts of the laser data (`building_margin` removes most of them).

## Tests

```
pip install pytest
python -m pytest
```

Tests that need the real input data are skipped when the data is missing.

## Acknowledgements

This work started from a static-driver editor written by a member of the HFT Stuttgart team. The land-cover map and tree layer come from an earlier HFT ENVI-met study of the campus.

## Licence

The code is released under the MIT licence (see `LICENSE`). Data you download with it keeps its own licence: LGL-BW data under dl-de/by-2-0, and OpenStreetMap data under ODbL (© OpenStreetMap contributors).
