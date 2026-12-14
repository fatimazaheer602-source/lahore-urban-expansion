# data/

This folder is empty in the repository on purpose. The data is too large for git and comes as a separate zip.

1. Download the data zip from the shared Google Drive folder "Lahore Urban Expansion".
2. Unzip it at the repository root, so that this `data/` folder gets its contents:

```text
data/
├── raw/             study-area outline, WorldCover grid, OSM extracts, Sentinel-2 composites
├── work/            pipeline intermediate files (samples, models, tuning, labelling sheets)
├── outputs/         maps (GeoTIFF), change patches, reference points, metrics.json, figures
├── geoserver_data/  GeoServer data directory (workspace, layers, styles)
└── db/lulc_db.dump  PostGIS database dump for the web app
```

Nothing under `data/` is tracked by git (see `.gitignore`).
