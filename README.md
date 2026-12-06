# Monsoon Property Intelligence

**Should I pay for this plot?** A screening tool that answers that question for land buyers
in Varanasi. It joins flood models, satellite history, building footprints, the state
real-estate regulator's registry and the government's own valuation lists. The result is a
verdict (**stop**, **check** or **clear**), the real cash needed to register, and what to
verify before paying.

<p>
  <img src="docs/images/plot-report.jpg" alt="Plot report for a pin near the Varuna river" width="100%">
</p>

## Why this exists

Buying land is the biggest financial decision most families in Varanasi make, and most make
it blind. The facts that matter are public but unusable. Flood depth is in a 90 m global
raster. A builder's standing is in the UP-RERA portal. The official minimum value, which sets
stamp duty, is in scanned Hindi PDFs behind a captcha. A buyer sees a broker and a price.

A map alone did not help: the first version plotted all of it, and nobody could act on it.
The tool became useful once it was built around the decision itself.

## What it does

<table>
<tr>
<td width="44%" valign="top">
<img src="docs/images/check-a-deal.png" alt="Check a deal result: verdict, costs, issues and checklist">
</td>
<td valign="top">

**Check a deal.** Pick a plot, enter the locality named in the deed, the area and the asking
price ("20 lakh", "1.2 crore").

In the example, a 1,500 sq ft plot in Pandeypur offered at ₹20 lakh gets:

- **Do not pay yet.** 65% of the plot is under water in the modelled 1-in-10-year flood.
- **Price 22% below the official minimum.** Stamp duty is charged on ₹25.78 lakh whatever
  the deed says. The tool explains why such a low price is a warning sign.
- **₹22.06 lakh cash to register**, including 7% duty and the 1% fee.
- **What is in its favour**: road access, an established neighbourhood, nearby projects.
- **A checklist** with where to do each step: khatauni, encumbrance search, VDA layout
  approval, a level survey (flagged *for this plot*), mutation.

**Plot report.** Flooded share and depth for seven modelled river floods; open water seen on
the land since 1984; monsoon radar history; land cover and built-up growth; access; nearby
infrastructure and registered projects. Every line names its dataset, resolution and
confidence, and the report lists what it could not determine.

**Area map and batch screening.** 10 ha hexagons across the city classed by flood exposure
and development; a CSV of coordinates in, a ranked list out.

</td>
</tr>
</table>

<img src="docs/images/area-map.jpg" alt="Area screening map of Varanasi in 10 ha hexagons" width="100%">

## The hard parts

- **Valuation data with no coordinates.** Circle rates are listed by locality name and V-code,
  per sub-registrar office, in scanned PDFs. The same name appears in several offices with
  different codes and rates, and later orders amend them. Gemini reads each page once
  (cached). Conflicting readings are kept as issues, not averaged. Localities are never given
  a guessed map position: the buyer picks the one named in the deed.
- **Honest uncertainty.** Every source is dated. Rules that may have changed (such as the
  ceiling on the women's stamp-duty concession) are marked to confirm. Missing layers show as
  "pending" instead of as a pass. Report sentences come from fixed rules, not a language model.
- **Many sources, one plot.** JRC flood rasters (seven return periods), Copernicus DEM and
  Sentinel-1 radar through Earth Engine, JRC surface water since 1984, Overture buildings,
  OpenStreetMap, the UP-RERA registry and IGRS valuation lists, all clipped and joined around
  a pin, a drawn boundary or a batch of points.
- **Data rights.** RERA personal data (phones, e-mails, addresses) is never stored. UP-RERA
  and IGRS terms allow personal use only, so the data is not in this repository and the app is
  not public.

## Stack

Python 3.12 (FastAPI, Shapely, Rasterio, DuckDB, Typer, Pydantic) with strict mypy, ruff and
114 tests. React, TypeScript, Vite and Leaflet. Optional PostGIS. The data pipeline is a set of
`mpi data …` commands that download, clip and write files with manifests.

## Status

Personal project; Varanasi pilot. Circle rates cover Sadar I–IV. The data (about 850 MB) is
not in git, so the app needs the download steps below to run. Not legal or valuation advice.

## Site screening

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

### Earth Engine exports

These need an Earth Engine login. The app shows each layer as "pending" until its file exists.

```powershell
uv sync --extra data --extra dev

# 1. Elevation and slope.
uv run mpi data ee-export --only copernicus_dem_glo30.tif --only copernicus_dem_slope.tif

# 2. Radar flood history and built-up growth, 2016-2025.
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
