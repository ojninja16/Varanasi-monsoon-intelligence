# Monsoon Property Intelligence

Local-first, evidence-backed river flood exposure reports for a Varanasi pilot.

## Current status

M0 foundation is under implementation. Source datasets are configured but have not yet been
acquired or validated. The configured city boundary is a provisional extraction bounding box,
not an authoritative municipal boundary.

## Site screening (new)

The app now screens a drawn plot, not just a point. Draw a boundary or drop a pin and the
report gives: the share of the plot flooded and the deepest point for each of the seven
modelled river floods; the chance of a flood over a holding period; open water observed on
the land since 1984; land cover and built-up intensity around the plot; road, rail and
amenity access; and nearby infrastructure projects with their status, date and source.
Every row names its dataset, resolution and confidence, and the report lists what it could
not determine. There is also an area screening map (10 ha hexagons), map overlays, PDF
export through the browser print dialog, and batch screening from a CSV of coordinates.

This path reads local files only. It does not need Docker or PostGIS:

```powershell
uv sync --extra dev
uv run uvicorn monsoon_property_intelligence.api.app:app --reload
cd frontend; npm install; npm run dev
```

The derived layers are built on the first request (a few seconds) and cached in
`data/derived/`. `uv run mpi site build` rebuilds them explicitly.

### Layers that still need an export from your machine

These need your Earth Engine login, so they could not be produced or verified elsewhere.
The app shows each as "pending" until its file exists.

```powershell
uv sync --extra data --extra dev

# 1. Fix the elevation data. The stored DEM is a featureless plane (an export bug, now
#    fixed in the exporter), so terrain facts are switched off until it is re-exported.
uv run mpi data ee-export --only copernicus_dem_glo30.tif --only copernicus_dem_slope.tif

# 2. Radar flood history and built-up growth, 2016-2025. Written but not yet run against
#    live Earth Engine; expect to adjust thresholds after looking at the first result.
uv run mpi data ee-export --history

# 3. Re-extract roads, localities and amenities after an OSM update.
uv run mpi data osm-context
```

### Registered private projects (UP-RERA)

```powershell
uv sync --extra data --extra dev
uv run mpi data rera-download            # about 10 minutes the first time
uv run mpi data rera-download            # later runs re-read only new projects and statuses
```

This writes `data/raw/up_rera/up_rera_varanasi.json` with a manifest. It reads the public
UP-RERA pages a visitor sees, slowly (1.5 s between requests), and keeps project facts
only: name, promoter company, type, dates, progress-report warning, complaint counts and
the coordinates the promoter entered. Phone numbers, e-mails and home addresses shown on
the portal are not stored. Plot reports then get a "Registered private projects" section
and the map a "Private projects (UP-RERA)" layer.

Known limits:

- Coordinates are promoter-entered. Points outside the district envelope in
  `config/varanasi.yaml` are dropped; swapped latitude and longitude are corrected.
- The portal's completed-projects list errors after its first page, so "past declared
  date" does not mean late: many of those projects are finished. Only de-registration and
  UP-RERA's "Default on QPR" mark count as regulator warnings.
- UP-RERA's copyright policy allows downloading; any other use, including republishing
  in a product, needs UP-RERA's approval (contactuprera@up-rera.in), as does linking to
  their site.

### Official circle rates (IGRS UP)

IGRS UP publishes one valuation list (मूल्यांकन सूची) per sub-registrar office, as a scanned
PDF behind a captcha. Varanasi has seven offices: Sadar I to IV, Pindra, Ramnagar and
Gangapur. To add one:

1. Open https://igrsup.gov.in/igrsup/getUploadedRateList, choose वाराणसी and the office,
   fill in the captcha, and save the current list ("प्रति देखें") into `data/raw/igrs/`
   under the name the site gives it, for example `RateList_349_01-08-2019.pdf`.
2. Read it:

```powershell
uv sync --extra data --extra dev
uv run mpi data circle-rates                # Gemini reads each page once; results are cached
uv run mpi data circle-rates --geocode      # also look up unmatched names on Nominatim
```

This writes `data/raw/igrs/circle_rates_varanasi.json`. Page readings are cached in
`data/processed/igrs/`, so re-runs and new lists only read new pages. If the model in
`GEMINI_MODEL` is overloaded, a lighter Gemini model is tried; `--model` picks one.
Plot reports then get an "Official circle rate" section, and the map gets a "Circle rates
(IGRS)" layer.

Known limits:

- The list gives rates by named locality (V-code), not by map position. Names are matched
  to OpenStreetMap places, or with `--geocode` to a name search limited to the district,
  so the report shows the nearest listed locality as a guide. The rate that applies is the
  one for the mohalla or village named in the deed.
- Only the land rate, road-stretch rates, commercial rates and farmland rates are read.
  The list's rules for corner plots, floors, building age and so on are not applied.
- Rates are copied as printed. A locality read with two different land rates keeps
  neither, and the conflict is listed in the file's `issues`.
- Sadar I's current list dates from 1 August 2019. Circle rates are a stamp-duty floor,
  not a market price.

Notes:

- `config/projects-varanasi.yaml` is the infrastructure register. Each entry has a source
  link, the date its status was last confirmed and how precisely it is located. Statuses
  go stale; re-check them.
- The area classes and the report sentences are fixed rules in `site/grid.py` and
  `site/analysis.py`, not model output.
- The satellite base map uses Esri World Imagery tiles and the street map uses
  OpenStreetMap tiles. Check both providers' terms before commercial use.
- The original PostGIS point endpoint (`/analysis/point`) is unchanged.

### Check a deal

The plot report opens with **Check a deal**. The buyer enters the locality named in the sale
deed (searched in the circle-rate lists), the deed area (m², sq ft or gaj), the asking price
("45 lakh", "1.2 crore"), who is buying, and optionally the UP-RERA project they are buying
into. `POST /site/deal` returns:

- the circle value, stamp duty and registration fee, charged on the higher of price and
  circle value, and the total cash needed to register;
- a verdict (`stop`, `check`, `clear`) and ranked issues. Issues include: a price below the
  official minimum, a de-registered or defaulting project, a drawn boundary that does not
  match the deed area, flood flags from the site report, and amended or outdated rate lists;
- a "before you pay" checklist (khatauni, encumbrance search, VDA land use and layout
  approval, Section 80 for rural land, a level survey where there is flood exposure, mutation);
- what is in the plot's favour (growth, access, nearby projects).

Stamp duty and fee rates live in `config/deal-rules.yaml` with their sources and check date;
edit that file when UP changes them. The calculation is in
`src/monsoon_property_intelligence/site/deal.py`.

## Local development

Prerequisites: Python 3.12+, `uv`, Node.js 22+, and Docker with Compose for PostGIS.

```powershell
uv sync --extra dev
uv run pytest
uv run mpi data status
uv run mpi data ee-plan
uv run mpi data jrc-plan
uv run mpi data overture-plan
uv run mpi data osm-download
uv run mpi data osm-process
uv run uvicorn monsoon_property_intelligence.api.app:app --reload
```

Start PostGIS when Docker is available:

```powershell
docker compose up -d postgis
uv run alembic upgrade head
uv run mpi db sync-sources
uv run mpi db ingest-jrc
uv run mpi db ingest-buildings
uv run mpi db ingest-hydrology
uv run mpi db ingest-ee
uv run mpi db status
```

When running the API with Docker, start the API service as well. The Compose file mounts
the local `data/` directory into the container so site-screening endpoints can read the
downloaded raster artifacts:

```powershell
docker compose up --build -d postgis api
```

The interactive report path will query only local PostGIS. Earth Engine and source APIs are used
during explicit acquisition/export commands, never during report generation.

Gemini is reserved for final report narrative generation after deterministic facts and ratings are
complete. Keep `GEMINI_API_KEY` in the server-side `.env`; never expose it through Vite or commit it.

To perform Earth Engine exports, authenticate the Earth Engine CLI, set `EE_PROJECT` in `.env`,
install data dependencies with `uv sync --extra data --extra dev`, inspect `mpi data ee-plan`, and
then run `mpi data ee-export`. Exported GeoTIFFs receive SHA-256 sidecar manifests automatically.

Inspect `mpi data jrc-plan` before running `mpi data jrc-download`. The JRC acquisition adapter
downloads the official `ID192_N30_E80` raw-depth tile for all seven return periods plus permanent
water and spurious-depth masks; these large source tiles are clipped during processing, not during
download.

Inspect `mpi data overture-plan` before running `mpi data overture-export`. The DuckDB query reads
the pinned Overture release from public S3, prunes files with the buffered bbox, applies an exact
intersection predicate, and writes a compressed GeoParquet artifact plus manifest.
