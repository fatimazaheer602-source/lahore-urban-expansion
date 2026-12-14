# Lahore land-cover change: web platform

A Django + PostGIS + GeoServer web app around the Lahore land-cover change project. It publishes the pipeline's maps, lets the team label accuracy-assessment points by role, and puts the three Web GIS lectures into working code: web services, spatial databases, and identity, access and trust.

> **Demo data warning.** Until the ML pipeline produces real outputs, `seed_demo` loads **synthetic** shapes. Every page shows a banner while demo data is loaded. Nothing in the demo is a finding about Lahore.

## What it does

| Who | Can |
| --- | --- |
| Anyone | See the 1 km hotspot grid (aggregated), the service catalogue, public WMS/WFS layers |
| Registered (no role yet) | Sign in and see their profile. Nothing else until an admin assigns a role (deny by default) |
| Viewer | Full-resolution map (class maps, change patches, uncertainty), results, server-side analysis, pixel inspector; reference points with coordinates rounded to ~110 m |
| Interpreter | Label reference points **inside their own work zone**, blind to the map's class; edit or delete **their own** labels until a reviewer resolves the point |
| Reviewer | See every label, resolve disagreements, add/move/delete points, change anyone's label **with a reason**. Must use two-factor authentication |
| Administrator | Users, roles, work zones (Django admin), audit trail. Must use two-factor authentication |

## Pages

The baseline year is **2020**, not 2019: spring-2019 Sentinel-2 imagery was too cloudy to make a composite comparable with 2021 and 2024. The change period is 2020 to 2024.

| Page | Who | Shows |
| --- | --- | --- |
| Home | Everyone | Public 1 km hotspot grid |
| Services | Everyone | Service catalogue: OGC layers, REST resources, processes |
| Overview | Viewer+ | Headline cropland → built-up area (sample-based estimate with CI when available, otherwise a labelled pixel count), class area 2020/2021/2024, method pipeline diagram |
| Models | Viewer+ | Macro-F1 and training cost per model, tuning curves, feature importance, SVM C×γ, scaling, L1/L2, McNemar, SHAP and unsupervised figures, association rules (each section appears only when its metrics.json key exists) |
| Map | Viewer+ | WorldCover 2021 and change 2020→2024 WMS layers, class maps (WMS), change patches loaded for the current view, hotspots, swipe 2020/2024, server-side "change in view", pixel inspector |
| Explore | Viewer+ | Sankey of class transitions linked to the map; admin units shaded by the share that changed (a rate) with square-root circles for hectares changed (a count); hover info panel (Lab 3 pattern) |
| Validation | Viewer+ | Macro-F1 by validation scheme, confusion matrix, per-class accuracy, model comparison (Chart.js), a map of the spatial CV blocks by fold and by error rate, ROC/PR curves, sanity checks, area estimate, and reference points coloured by agreement with the map |
| Results | Viewer+ | Zone spatial join and model table |
| Label / Review | Interpreter / Reviewer | Reference-point labelling and resolution |
| Audit | Administrator | Append-only audit trail |

## Quick start (local, no Docker)

You need Python 3.12+ (Django 6 does not run on 3.11), PostgreSQL 16 with PostGIS 3, and GDAL (conda-forge is the easiest route on Windows and macOS; GDAL 3.9+ is recommended).

```bash
# 1. Database roles and the PostGIS database (run once, as the postgres superuser)
psql -U postgres -f docker/postgis/10_roles.sql

# 2. Python packages
pip install -r requirements.txt

# 3. Settings
cp .env.example .env        # then edit DJANGO_SECRET_KEY and the passwords

# 4. Tables, row-level security policies and role groups
python manage.py migrate

# 5. Synthetic demo data and one account per role (dev only)
python manage.py seed_demo --users --metrics --password "choose-a-12+-char-passphrase"

# 6. Run
python manage.py runserver
```

Open http://127.0.0.1:8000. Demo accounts: `admin_demo`, `reviewer_demo`, `interp_west`, `interp_east`, `viewer_demo`, `newcomer_demo`, all with the password you chose. Reviewer and admin accounts are sent to two-factor set-up on first sign-in; scan the QR code with any authenticator app.

`--metrics` also writes a **synthetic** `metrics.json` (marked `"demo": true`) so the Validation page has something to draw; delete it before showing real results. It never overwrites a real one.

When the pipeline has produced results:

```bash
python manage.py load_results ../data/outputs   # change_patches, reference_points, validation_blocks (.geojson)
python manage.py load_admin_units ../data/raw/pak_adm3.geojson --name-field shapeName --in-aoi ../data/raw/aoi.geojson
python manage.py spatial_lessons                 # prints the spatial-database lecture points on your data
```

## With Docker (PostGIS + GeoServer + web)

```bash
docker compose up -d db geoserver
python manage.py migrate && python manage.py seed_demo --users --password "…"
python geoserver/setup_geoserver.py     # publishes the layers and styles through GeoServer's REST API
```

Then copy `geoserver/security/layers.properties` into GeoServer's data directory (or enter the rules under *Security → Data*), and create a GeoServer user `gateway` with role `ROLE_GATEWAY` matching `GEOSERVER_GATEWAY_USER` / `GEOSERVER_GATEWAY_PASSWORD` in `.env`.

**Not tested here:** `docker-compose.yml` and the `Dockerfile` were written but not run against live containers. `geoserver/setup_geoserver.py` has been run against a live GeoServer without Docker (next section). The Django app, migrations, row-level security and the test suite were run against PostgreSQL 16 + PostGIS.

## GeoServer without Docker

The route used on the development machine: the official GeoServer download, run with Java, next to the host PostgreSQL. Tested with GeoServer 2.26.2 and OpenJDK 21 (GeoServer 2.26 needs Java 17 or 21).

Folder layout (relative to the repository root, which holds `webapp/`, `pipeline/` and `data/`):

| Path | What it is |
| --- | --- |
| `tools/geoserver-2.26.2/` | GeoServer program files, unpacked from `geoserver-2.26.2-bin.zip` |
| `data/geoserver_data/` | GeoServer's data directory: workspace, stores, layers, styles, users and security rules. Keep it out of the program folder so upgrades don't touch it |

**1. Install (once).** Download `geoserver-2.26.2-bin.zip` (platform independent binary) from [geoserver.org/download](https://geoserver.org/download/), check its MD5 against the one SourceForge lists, and unpack it:

```bash
cd <repository root>
mkdir -p tools data/geoserver_data
unzip geoserver-2.26.2-bin.zip -d tools/geoserver-2.26.2
```

**2. Start.** It listens on `127.0.0.1:8080` only; the browser reaches the layers through Django's `/ogc/wms` gateway, never GeoServer directly. Leave the terminal open (Ctrl+C stops it), or add `&` to run it in the background. First start takes 1-2 minutes.

```bash
cd tools/geoserver-2.26.2
java -Xmx2g \
  -DGEOSERVER_DATA_DIR="$(cd ../.. && pwd)/data/geoserver_data" \
  -Djetty.http.host=127.0.0.1 \
  -jar start.jar
```

Ready when <http://127.0.0.1:8080/geoserver/web> opens. To stop a background run, find its process id with `ss -ltnp | grep 8080` and `kill <pid>`.

**3. Security files (once, first start only).** An empty data directory does not get GeoServer's REST access rules, so every REST call answers 403 even with the right password. Stop GeoServer, copy the stock REST rules and the project's layer rules in, and start it again:

```bash
cd <repository root>
cp tools/geoserver-2.26.2/data_dir/security/rest.properties data/geoserver_data/security/
grep -v '^#' webapp/geoserver/security/layers.properties | grep -v '^$' > data/geoserver_data/security/layers.properties
```

**4. Replace the default admin password (once).** A fresh install signs in as `admin` / `geoserver`. Pick a strong password, put it in `.env` as `GEOSERVER_ADMIN_PASSWORD`, and set it:

```bash
curl -u admin:geoserver -X PUT -H 'Content-Type: application/json' \
  -d '{"newPassword":"<new admin password>"}' \
  http://127.0.0.1:8080/geoserver/rest/security/self/password
```

GeoServer also writes a generated **master password** in plain text to `data/geoserver_data/security/masterpw.info` (it signs in the emergency `root` account). Copy it into a password manager, then delete that file.

**5. Gateway account (once).** Django signs in to GeoServer as `gateway` with role `ROLE_GATEWAY`. Put a strong password in `.env` as `GEOSERVER_GATEWAY_PASSWORD` (and `GEOSERVER_GATEWAY_USER=gateway`), then:

```bash
A="admin:<admin password>"; GS=http://127.0.0.1:8080/geoserver/rest
curl -u "$A" -X POST $GS/security/roles/role/ROLE_GATEWAY
curl -u "$A" -X POST -H 'Content-Type: application/json' \
  -d '{"user":{"userName":"gateway","password":"<gateway password>","enabled":true}}' $GS/security/usergroup/users
curl -u "$A" -X POST $GS/security/roles/role/ROLE_GATEWAY/user/gateway
```

The same can be done in the web admin under *Security → Users, Groups, Roles*.

**6. Publish the layers.** Run from `webapp/` with the `.env` values loaded. Without Docker, GeoServer reaches PostgreSQL on `localhost` and reads the rasters from their real paths:

```bash
cd webapp
set -a; . ./.env; set +a
GEOSERVER_URL=http://127.0.0.1:8080/geoserver \
GEOSERVER_DB_HOST=localhost \
GEOSERVER_RESULTS_DIR="$(realpath ../data/outputs)" \
GEOSERVER_RAW_DIR="$(realpath ../data/raw)" \
RESULTS_DIR=../data/outputs \
.venv/bin/python geoserver/setup_geoserver.py
```

It creates the `lahore` workspace, the PostGIS store (signs in as `geoserver_ro`), the `change_patches` and `hotspot_cells` layers, the styles, and one raster layer per GeoTIFF it finds (`class_2020`, `class_2021`, `class_2024`, `entropy_2024`, `change_2020_2024`, `worldcover_2021`). Run it again after the pipeline writes new rasters.

**7. Restart Django** (`runserver`) so it reads the gateway account from `.env`, then check:

| Check | Expected |
| --- | --- |
| <http://127.0.0.1:8000/ogc/wms?service=WMS&request=GetCapabilities> | XML listing the layers |
| A protected layer (e.g. `class_2020`) via `/ogc/wms` while signed out | 403 "Not allowed for your role" |
| The same signed in as a viewer | a PNG image |
| `lahore:class_2020` straight from GeoServer, no login | "Could not find layer" (the layer rules hide it) |
| `admin` / `geoserver` on the GeoServer sign-in page | rejected |

The REST API may still accept the old admin password for up to about 10 minutes after the change: GeoServer caches logins.

## Architecture

```text
Browser (Leaflet, HTML/CSS/JS) ── session cookie ──┐
QGIS / Python scripts ─────────── Bearer token ────┤
                                                    ▼
                         Django  (auth, roles, REST API, processes, OGC gateway, audit)
                           │  sets app.user_id / app.role on each DB session
                           ▼
            PostgreSQL + PostGIS  (geometry columns, GiST indexes, row-level security)
                           ▲
                           │  read-only role, two tables only
                        GeoServer  (WMS / WFS for vector layers, WMS for class rasters)
```

## Where each lecture topic lives

### Web services and standards

| Topic | Where |
| --- | --- |
| Web service vs web page | `/api/v1/…` returns data for programs; `templates/` are pages for people |
| Provider, consumer, registry | Provider: Django + GeoServer. Consumers: Leaflet map, QGIS, scripts. Registry: `/api/v1/` catalogue and `/services/` page |
| Lab 5: DRF + GIS extension | `geodata/serializers.py` (`GeoFeatureModelSerializer`), `geodata/viewsets.py` (`InBBoxFilter`, `DistanceToPointFilter`, django-filter) |
| Lab 5: load only what is in view | `static/js/map.js`, `static/js/explore.js`: `moveend`, `?in_bbox=`, `AbortController`, KB shown in the status line |
| Lab 3: rate vs count | Explore page: choropleth of the share changed; square-root circles for hectares, in their own pane; legend circles drawn with the same scale |
| Lab 3: point on surface | `ST_PointOnSurface` places each unit's circle inside it (`geodata/spatial.py`) |
| REST: resources by URI, hierarchy | `geodata/urls.py`, e.g. `/zones/<id>/change-patches/`, `/reference-points/<id>/interpretations/` |
| REST: several representations | Same resource as JSON attributes, GeoJSON features (`?format=geojson` or `Accept: application/geo+json`), or HTML (browsable API). `geodata/renderers.py` |
| REST: HTTP methods carry the operation | GET/POST/PUT/DELETE on reference points and labels; wrong method → 405 |
| REST: self-descriptive, stateless messages | Every request repeats bbox, filters, format and credentials; tokens carry their own claims |
| SOAP vs REST | REST throughout; SOAP not used (no cross-organisation contract needed) |
| WMS | Class rasters, uncertainty and change patches rendered by GeoServer, requested by Leaflet `L.tileLayer.wms` through `/ogc/wms` |
| WFS | Change patches and hotspot grid as features through `/ogc/wfs`; the same data also through REST GeoJSON for comparison |
| WFS-T | Deliberately refused by the gateway: edits go through the REST API, where each edit is checked and audited |
| WPS | `/api/v1/processes/` (list), `/processes/change-area/` (DescribeProcess), `/processes/change-area/execution/` (Execute), in the style of the newer OGC API – Processes; the analysis runs in PostGIS |
| GeoServer between database and map | `geoserver/setup_geoserver.py`, `geoserver/styles/*.sld`, `geodata/ogc.py` |

### Spatial databases

| Topic | Where |
| --- | --- |
| Geometry as a column with its SRID | `geom = MultiPolygonField(srid=4326)` etc. in `accounts/models.py`, `geodata/models.py` |
| Spatial predicates | `ST_Within` (point in work zone, also inside the RLS policy), `ST_Intersects` (bbox filter, joins) |
| Spatial join | `geodata/spatial.py: zone_stats()` — patches per zone with no shared key |
| Measuring in the right system | Every area uses `ST_Transform(geom, 32643)`; `spatial_lessons` prints the wrong square-degree answer beside the right one |
| GiST index and `EXPLAIN ANALYZE` | GeoDjango creates GiST indexes; `spatial_lessons` shows the index scan |
| Grid aggregation in the database | `build_hotspots()` uses `ST_SquareGrid` and a spatial join, all in SQL |
| Loading data | `load_results` (GDAL `DataSource`); `ogr2ogr` also works into the same tables |
| Sending to the browser | `AsGeoJSON` (= `ST_AsGeoJSON`) in every GeoJSON endpoint |
| Concurrency and integrity | Unique constraint: one label per interpreter, point and year; one transaction per request (`ATOMIC_REQUESTS`) |

### Identity, access and trust

| Topic | Where |
| --- | --- |
| Authentication, authorization, accountability | `accounts/` (who), `geodata/policies.py` + RLS (what), `audit/` (what was done) |
| Password storage | Django PBKDF2-SHA256, random salt, high iteration count (`tests/test_auth.py` checks it) |
| NIST SP 800-63B password policy | 12-character minimum, common-password check, no composition rules, no forced rotation (`config/settings.py`) |
| MFA | TOTP authenticator apps, replay-protected (`accounts/mfa.py`); required for reviewer and admin roles (`MfaEnforcementMiddleware`) |
| Sessions vs tokens | Browser: server-side sessions, logout ends access at once. Programs: signed, expiring tokens (`accounts/tokens.py`), revocable via `token_version`. Tokens are signed, not encrypted: anyone can read the claims, nobody can change them |
| RBAC | Groups Viewer → Interpreter → Reviewer → Administrator (`accounts/roles.py`) |
| Ownership | Interpreters change only their own labels |
| ABAC / attribute rules | Blind labelling: the map's class is hidden until the interpreter has submitted a label |
| Spatial access rule | Interpreters label only inside their work zone; reassigning the zone moves the rights |
| Deny by default, least privilege | DRF default `IsAuthenticated`; new accounts get no role; unknown OGC layers refused; GeoServer DB role reads two tables only |
| Location privacy | Public: aggregated 1 km grid. Viewers: point coordinates rounded to 3 decimals (~110 m). Interpreters/reviewers: exact. Audit log: admins only |
| Broken access control (IDOR) | Every object endpoint checks *this user, this record*; changing the id returns 404 (`tests/test_access_control.py`) |
| Browser is not a trust boundary | Nav links are hidden by role for usability only; the server refuses the URL anyway (tested) |
| Defence in depth | Interface → HTTPS settings → authentication → per-object checks → PostgreSQL row-level security |
| Row-level security | `geodata/migrations/0002_row_level_security.py`; the app connects as a non-superuser and sets `app.user_id` / `app.role` per request |
| Accountability | `audit/`: who, when, what (before/after attributes **and geometry**), why (required for edits to others' records); append-only, enforced by RLS |
| OAuth 2.0 / OpenID Connect | **Not implemented.** To add "Sign in with Google/NUST", install `django-allauth` and register an OIDC client; local accounts and roles stay as they are |

## API examples

```bash
# Get a token (add -d otp=123456 if the account uses two-factor authentication)
curl -X POST http://127.0.0.1:8000/api/v1/auth/token/ -d username=viewer_demo -d password='…'

# Features in a bounding box, as GeoJSON
curl -H "Authorization: Bearer $TOKEN" \
  "http://127.0.0.1:8000/api/v1/change-patches/?format=geojson&in_bbox=74.25,31.38,74.35,31.45&from_class=crop&to_class=built"

# Run the change-area process on a polygon
curl -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"geometry":{"type":"Polygon","coordinates":[[[74.3,31.4],[74.4,31.4],[74.4,31.5],[74.3,31.5],[74.3,31.4]]]}}' \
  http://127.0.0.1:8000/api/v1/processes/change-area/execution/
```

In QGIS: *Layer → Add WMS/WMTS Layer*, URL `http://127.0.0.1:8000/ogc/wms` (public layers), or with GeoServer directly for admin work.

## Tests

```bash
python manage.py test
```

119 tests cover password hashing, the password policy, MFA (including code replay), session logout, token issue/expiry/tampering/revocation, the role matrix, IDOR, ownership, the spatial zone rule, blind labelling, coordinate coarsening, the OGC gateway, row-level security with raw SQL (the database refuses even when Django is bypassed), the append-only audit log, metric areas, the spatial join, the hotspot grid, bbox filtering, the process, representations, the pixel reader, the Lab 5 filters (`in_bbox`, distance, attributes, limits, Accept/format agreement), transitions, admin-unit rates in metres and their loader, validation blocks and their loader, and every page.

The app database role needs `CREATEDB` for the test database, and PostGIS must exist in `template1` (the roles script does both).

## Known limits

- **Synthetic demo data** until the pipeline's outputs are loaded.
- **Docker set-up is untested** here (see above); GeoServer was set up and checked without Docker. Expect to fix small details on first run.
- **No federated sign-in** (OAuth/OIDC) yet.
- **Web login has no lockout or rate limit**; the API token endpoint is rate limited (10/min). Add `django-axes` before any public deployment.
- **Edits made in Django admin** are recorded in Django's own admin log, not in the project audit table with a reason; day-to-day edits go through the app pages and API, which are audited.
- **Coordinate rounding is a demonstration** of precision tiers: land-cover points are not personal data. The sensitive part here is the audit log (who worked where, when), which only admins can read.
- GDAL 3.8 triggers a GeoDjango warning (gis.W001); use GDAL 3.9 or newer where you can.

## metrics.json format (read by the Validation and Results pages)

```json
{
  "demo": false,
  "final_model": "XGBoost (Optuna)",
  "classes": ["built", "crop", "veg", "bare", "water"],
  "validation_schemes": [{"scheme": "Random k-fold", "macro_f1_mean": 0.95, "macro_f1_std": 0.004}, {"scheme": "Spatial block k-fold", "macro_f1_mean": 0.84, "macro_f1_std": 0.03}],
  "confusion_matrix": [[0, 0, 0, 0, 0]],
  "per_class": [{"class": "built", "precision": 0.83, "recall": 0.85, "f1": 0.84, "support": 9540}],
  "models": [{"name": "XGBoost (Optuna)", "cv_macro_f1_mean": 0.84, "cv_macro_f1_std": 0.03, "test_macro_f1": 0.80, "test_overall_accuracy": 0.84}]
}
```

`confusion_matrix` rows are the reference class and columns the predicted class, in the order of `classes`, counted on the locked test blocks. Scheme names containing "random k-fold" and "spatial block" drive the chart's headline. Every key is optional; missing parts are simply not drawn.
