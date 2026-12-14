# Mapping Lahore's Urban Expansion, 2020–2024

Lahore is spreading fast into the farmland around it, but there is no yearly land-cover map to show how much land is
changing or where. This project builds one from free Sentinel-2 satellite images: a machine-learning model labels
every 10 m pixel of the district as built-up, cropland, vegetation, bare or water for 2020 and 2024. Comparing the two
years shows where farmland turned into built-up land. A sample of 950 reviewed reference points then turns the map
into an area estimate with an honest error margin. The results are published in a Django WebGIS, where anyone can
explore the predicted maps, the change patches and how accurate the map is.

**Fatimah Zaheer** (Reg. no. 537812) · Web GIS · Instructor: Dr. Shahid Nawaz Khan ·
Institute of Geographical Information Systems (IGIS), SCEE, NUST

### Poster

[![Poster: Mapping Lahore's Urban Expansion, 2020–2024](docs/poster/poster.jpg)](docs/poster/poster.pdf)

Click the image for the full A0 poster (PDF).

## 1. What this is

**Problem.** Lahore is growing fast, and much of the growth happens on farmland. This project asks: how much cropland
became built-up land between 2020 and 2024, and how sure can we be of that number?

**Study area.** Lahore district plus a 2 km buffer, clipped at the Pakistan border: 2,108 km².

**Method in one line.** Sentinel-2 satellite images from 2020, 2021 and 2024 are classified into five land-cover
classes (built-up, cropland, vegetation, bare, water) with a machine-learning model. The 2020 and 2024 maps are
compared to find change, and the change area is corrected for map errors with a sample of reference points.

**Result.**

- **14.5 ± 16.0 km² of cropland became built-up land between 2020 and 2024** (95% confidence interval).
- The 2024 map is **77.7% ± 4.2% accurate** against 950 reviewed reference points.
- The final model is a **tuned XGBoost** classifier, with **macro-F1 0.905** on spatial test blocks that were locked away
  before any model was trained.

The project has three deliverables: the ML pipeline (`pipeline/`), a web app that publishes the maps and supports the
review of reference points (`webapp/`), and an A0 poster (`docs/poster/`).

## 2. Repository layout

```text
.
├── README.md
├── data/                    empty in git: unzip the data zip here (section 3)
├── pipeline/                ML pipeline, steps 01-08 and 10, plus common.py, models.py, plots.py
├── webapp/                  Django + PostGIS + GeoServer web app (its own README.md has the details)
│   ├── accounts/ audit/ geodata/ portal/   Django apps
│   ├── config/ templates/ static/ tests/
│   └── geoserver/           layer set-up script, styles, layer access rules
├── tools/ai_labelling/      chips, sheets and submission script for the reference-point labelling
└── docs/poster/             A0 poster: poster.pdf, poster-preview.png and its sources
```

## 3. Getting the data

The data is not in git. Download the data zip from the shared Google Drive folder **"Lahore Urban Expansion"** and unzip it
at the repository root, so that a `data/` folder appears next to `webapp/` and `pipeline/`. See `data/README.md` for
what it contains. The web app expects `data/outputs/`, `data/raw/` and `data/db/lulc_db.dump`.

## 4. Run the web app

You need Python 3.12 or newer, GDAL, PostgreSQL 17 or newer with PostGIS 3 (needed to read the dump), and Java 17 or 21
for GeoServer. On Windows and macOS the easiest way to get Python and GDAL together is conda-forge.

All commands run from the repository root unless a `cd` says otherwise.

**1. Python environment.**

```bash
python3 -m venv webapp/.venv
webapp/.venv/bin/pip install -r webapp/requirements.txt     # on Windows: webapp\.venv\Scripts\pip
cd webapp
cp .env.example .env     # then edit DJANGO_SECRET_KEY and the passwords (they must match the roles below)
```

**2. Database.** Create the database roles and the empty `lulc` database (as the PostgreSQL superuser; change the
passwords in `webapp/docker/postgis/10_roles.sql` first, and use the same ones in `.env`), then restore the dump:

```bash
psql -U postgres -f webapp/docker/postgis/10_roles.sql
pg_restore -U postgres -d lulc --no-owner --role=lulc_app data/db/lulc_db.dump
```

`pg_restore` must be version 17 or newer. Two warnings are expected and harmless: an unknown `transaction_timeout`
setting (when the server is PostgreSQL 16) and "must be owner of extension postgis". The dump has no audit history,
login sessions or two-factor secrets. The dump holds the tables, the row-level security rules, the reference points
with their labels, and the demo accounts (section 8). If you prefer an empty database with synthetic demo data, skip
`pg_restore` and follow "Quick start" in `webapp/README.md`.

**3. GeoServer.** Download GeoServer 2.26.2 (platform independent binary) into `tools/geoserver-2.26.2/` and start it
with its own data directory, `data/geoserver_data/` (it is not in the data zip: it holds GeoServer's security files,
so each installation creates its own). The full step-by-step guide, including the security
files and the gateway account, is in `webapp/README.md` under "GeoServer without Docker". Short version:

```bash
cd tools/geoserver-2.26.2
java -Xmx2g -DGEOSERVER_DATA_DIR="$(cd ../.. && pwd)/data/geoserver_data" -Djetty.http.host=127.0.0.1 -jar start.jar
```

On first start the data directory is empty: set the GeoServer admin password, then publish the layers with
`python geoserver/setup_geoserver.py` (run from `webapp/`, see the webapp README for the environment variables).

**4. Start the site.**

```bash
cd webapp
.venv/bin/python manage.py migrate        # only if you did not restore the dump
.venv/bin/python manage.py runserver
```

Open <http://127.0.0.1:8000>. The Map, Explore and Validation pages need GeoServer running and the files in `data/outputs/`.
Tests: `.venv/bin/python manage.py test` (119 tests; the database role needs `CREATEDB`).

Docker alternative: `cd webapp && docker compose up -d db geoserver` starts PostGIS and GeoServer (see the webapp README;
this route is written but less tested).

## 5. Re-run the pipeline

You only need this to recompute the results; the data zip already holds them. The pipeline needs Python 3.12 or newer
and downloads Sentinel-2 data over the internet (no account needed).

```bash
python3 -m venv pipeline/.venv
pipeline/.venv/bin/pip install -r pipeline/requirements.txt
cd pipeline
```

| Step | Command | What it does |
| --- | --- | --- |
| 01 | `python 01_download.py` | Downloads the study-area outline, admin units, ESA WorldCover 2021 and builds the cloud-masked Sentinel-2 seasonal median composites (2020, 2021, 2024) |
| 02 | `python 02_sample.py` | Takes training labels from WorldCover, draws the spatial sample and locks away 20% of the 2 km blocks as the test set |
| 03 | `python 03_train.py` | Trains, tunes (grid, random, Optuna) and validates 17 models; picks the final model |
| 04 | `python 04_explain.py` | Feature importance, SHAP and unsupervised views of the final model |
| 05 | `python 05_predict.py` | Predicts class maps and probabilities for the whole area for 2020, 2021 and 2024 |
| 06 | `python 06_change_and_area.py` | Change map, change patches, reference points to label, validation blocks, `metrics.json` and figures |
| 07 | `python 07_association_rules.py` | Association rules on 1 km grid cells: which place traits go with new built-up land |
| 08 | `python 08_area_estimate.py` | Bias-corrected area estimates with 95% confidence intervals, after the reference points are labelled |
| 10 | `python 10_extra_ring_points.py` | Optional: adds extra reference points to one stratum to tighten its estimate |

(Use the `python` of `pipeline/.venv` for each step. There is no step 09.) Every step reads and writes `data/` through
`common.py`, finished work is cached, and `--help` lists each script's options. The labelled reference points are loaded
into the web app with `python manage.py load_results ../data/outputs` from `webapp/`.

## 6. Pipeline overview

- **Preprocessing.** Sentinel-2 L2A scenes are found through a public STAC catalogue. Cloud, shadow and cirrus pixels are
  masked with the scene classification layer, and each pixel gets the median of its clear observations in two seasons
  (A: mid-February to mid-April, B: mid-September to end of October). The two seasonal composites give 32 features per
  pixel (bands, indices and seasonal differences) on a 10 m grid in UTM 43N. The baseline year is 2020, not 2019,
  because spring 2019 imagery was too cloudy for a reliable composite.
- **Models.** The model is trained on 2021, the year ESA WorldCover provides labels for. 17 models are compared:
  a majority-class baseline, logistic regression (L1, L2), decision trees, random forest, ExtraTrees, XGBoost (default,
  scaled, tuned), RBF SVM, MLP, and voting and stacking ensembles. Validation uses 2 km spatial blocks, so that
  neighbouring pixels never sit on both sides of a split. The tuned XGBoost was chosen as the final model (macro-F1
  0.905 on the locked test blocks).
- **Post-processing.** Class maps are smoothed with a majority filter and small patches are removed. A pixel counts as
  changed only if the winning class probability is at least 0.6 in both 2020 and 2024; the rest is "uncertain change".
  Confident change is vectorised into patches of at least 0.5 ha.
- **Area estimation.** Counting changed pixels gives a biased area, because the maps have errors. A stratified sample of
  reference points is labelled by interpreters, and the area and its 95% confidence interval are computed with the
  Olofsson et al. (2014) estimator. The study area is split into a central core and a surrounding ring, each with its own
  strata.

## 7. Reference labelling

The reference points were labelled in two ways. In this prototype, the interpreter labels were **AI-assisted**: an AI
model looked at before-and-after image chips of each point (2020 and 2024, chips carry no map class, so labelling is
blind) and proposed a class and a confidence. Every submitted label is marked in its comment as
"[AI-assisted label, prototype run]". A **human reviewer** then checked the labels in the web app's Review page and
resolved disagreements. The accuracy figures above are measured against these 950 reviewed points. Because the first
labels came from an AI-assisted prototype run, a production study should have independent human interpreters label
the points.

The tools for this are in `tools/ai_labelling/` (`make_chips.py`, `make_sheets.py`, `submit_labels.py`). Their inputs
and outputs live under `data/work/labelling/`.

## 8. Demo accounts

The database dump contains demo accounts, one for each role (administrator, reviewer, interpreters, viewer, newcomer).
Passwords are shared separately. Reviewer and administrator accounts must set up two-factor authentication on first
sign-in.

## 9. Credits and data licences

- **Copernicus Sentinel-2** L2A imagery (via a public STAC catalogue). Contains modified Copernicus Sentinel data.
- **ESA WorldCover 2021**, licence CC BY 4.0. Used for training labels and as an agreement check.
- **OpenStreetMap** roads and rivers, licence ODbL, © OpenStreetMap contributors.
- **Esri World Imagery Wayback**: high-resolution imagery shown to interpreters for reference. The image chips in the
  data zip (`data/work/labelling/chips/`) are small crops of it, included only for the review page; Esri's terms of
  use apply, so do not redistribute them.
- Administrative boundaries from geoBoundaries (Pakistan ADM3) and a Pakistan districts file.

## 10. Author

Fatimah Zaheer (Reg. no. 537812)
Web GIS, IGIS-SCEE, NUST
