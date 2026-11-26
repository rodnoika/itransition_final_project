# Microsoft Fabric setup

This folder holds everything that runs inside Fabric. The FastAPI backend reads the Gold
tables these items produce and triggers `pl_daily_refresh` through the Fabric REST API.

```
fabric/
  notebooks/            percent-format sources (diff-friendly)
    nb_01_bronze_taxi.py    TLC Parquet -> Files/bronze/taxi
    nb_02_bronze_openaq.py  OpenAQ v3 API -> Files/bronze/openaq
    nb_03_silver.py         Bronze -> silver_* Delta tables (PySpark)
    dist/*.ipynb            import these (python fabric/build_notebooks.py)
  dataflows/
    df_worldbank_gdp.pq     Dataflow Gen2 -> bronze_worldbank_gdp
    df_ecb_fx.pq            Dataflow Gen2 -> bronze_ecb_fx
  warehouse/
    01_create_gold.sql      star schema
    02_usp_load_gold.sql    gold.usp_load_gold (Silver -> Gold)
  pipelines/
    pl_daily_refresh.json   orchestration template
```

## What was tested and what was not

| Item | Status |
|---|---|
| `nb_03_silver` | Ran under Apache Spark 4.3 (local) on two real TLC months, the real taxi-zone shapefile and an OpenAQ fixture, with Parquet in place of Delta. Trip counts and revenue matched the local DuckDB Silver exactly (4,036,632 and 3,506,133 trips). |
| `nb_01`, `nb_02` | Same download and pagination logic as `backend/src/ingest/sources.py`. The taxi part ran against TLC. The OpenAQ part has not run against the live API (no key yet). |
| Warehouse SQL, Dataflows, pipeline JSON | Written against the Fabric docs. Not run in a workspace. Expect to adjust details on first deployment. |

## 1. Workspace items

Create in one workspace (Fabric capacity or trial):

1. Lakehouse **lh_mobility**
2. Warehouse **wh_analytics**
3. Azure Key Vault secret **openaq-api-key** (or pass the key as a secure pipeline parameter)

## 2. Environment

None needed. `nb_03_silver` places air stations in taxi zones with a standard-library shapefile
reader and point-in-polygon test, so the default Spark runtime is enough.

## 3. Notebooks

```powershell
python fabric/build_notebooks.py
```

Workspace > Import > Notebook > From this computer, then pick the three files in
`fabric/notebooks/dist/`. In each notebook, attach **lh_mobility** as the default lakehouse.
The first code cell of each notebook is a parameter cell. The pipeline overrides it.

## 4. Dataflows Gen2 (World Bank, ECB)

For each `.pq` file: New > Dataflow Gen2 > Get data > Blank query, then paste the file into the
Advanced editor. Connection: Web, anonymous. Data destination: Lakehouse `lh_mobility`, new table
`bronze_worldbank_gdp` / `bronze_ecb_fx`, update method **Replace**.

### Why OpenAQ uses a notebook, not Dataflow Gen2

The brief suggests Dataflow Gen2 for OpenAQ. `nb_02_bronze_openaq` loads it instead because:

* **Rate limit.** The free OpenAQ key allows 60 requests a minute and 2,000 an hour. Two years of
  hourly data for 75 sensors took about 1,000 requests, so the loader has to pace itself,
  wait out `429` responses and resume. Power Query has no reliable way to throttle or resume.
* **One request per sensor and month.** `/v3/sensors/{id}/hours` returns at most 1,000 rows, so
  the loader walks sensors × months. Months already in Bronze are skipped, so a daily run only
  fetches new hours.
* **Raw landing.** The notebook stores the API responses as JSON in Bronze unchanged; Silver
  parses them. A dataflow would flatten them on the way in.

World Bank and ECB are small, single-request sources, so they use Dataflow Gen2 as the brief
describes.

## 5. Warehouse

Open `wh_analytics` > New SQL query, run `01_create_gold.sql`, then `02_usp_load_gold.sql`.
The procedure reads `lh_mobility.dbo.silver_*` through a cross-database query, so the
lakehouse must be in the same workspace.

## 6. Pipeline

Create **pl_daily_refresh** with this activity graph (or paste `pipelines/pl_daily_refresh.json`
into the JSON view after replacing the `<...>` IDs):

```
Bronze taxi (nb_01) ──> Bronze OpenAQ (nb_02) ──┐
Refresh World Bank GDP (dataflow) ──────────────┼──> Silver (nb_03) ──> Load Gold (usp_load_gold)
Refresh ECB FX (dataflow) ──────────────────────┘
```

* `end_month` empty means nb_01 detects the latest published TLC month. Later activities read
  it from `@json(activity('Bronze taxi').output.result.exitValue).end_month`.
* Put a **Wait** activity (120 s) between Silver and Load Gold, and give Load Gold 3 retries
  120 s apart: tables written by Spark appear in the lakehouse SQL endpoint after a short
  delay, and the procedure fails with "Invalid object name" until they do.
* Schedule: daily at 06:00 UTC. TLC publishes monthly, so most runs only refresh OpenAQ hours,
  FX and GDP. Completed months are skipped.

### Copy-activity variant for taxi files

The project brief names a Data Pipeline Copy activity for the TLC files. That variant needs an
HTTP connection object in the workspace: ForEach over `@pipeline().parameters.months` >
Copy data, source **HTTP** (base URL `https://d37ci6vzurychx.cloudfront.net/trip-data/`,
relative URL `yellow_tripdata_@{item()}.parquet`, binary), sink **Lakehouse files**
`bronze/taxi/`. nb_01 does the same with idempotent skipping and latest-month detection, so
the template uses the notebook.

## 7. Connect the backend

In `backend/.env`:

```
DATA_BACKEND=fabric
FABRIC_SQL_SERVER=<from Warehouse > Settings > SQL connection string>
FABRIC_WAREHOUSE=wh_analytics
FABRIC_WORKSPACE_ID=<GUID from the workspace URL>
FABRIC_JOBS={"daily_refresh": {"item_id": "<pl_daily_refresh GUID>", "job_type": "Pipeline", "label": "Daily refresh", "description": "Bronze -> Silver -> Gold in Fabric"}}
AZURE_TENANT_ID=...
AZURE_CLIENT_ID=...
AZURE_CLIENT_SECRET=...
```

Without the three `AZURE_*` values, the backend uses `DefaultAzureCredential` (for example `az login`).

Permissions for the service principal:

* Workspace role **Contributor** (runs pipelines and reads job instances).
* Tenant setting *Service principals can use Fabric APIs* enabled for its security group.
* Port 1433 open outbound to the Fabric SQL endpoint. Fabric does not support SQL authentication.

## 8. Governance (optional phase 5)

* **Lineage**: the workspace lineage view shows Dataflows > Lakehouse > Warehouse. Enable
  Microsoft Purview to catalogue it.
* **Row-level security**: create a security policy on `gold.FactTaxiDaily` filtered through
  `DimZone.Borough` if borough teams should see only their data. The API then needs a per-user
  token in place of the service principal.
* **Refresh**: the pipeline schedule covers daily refresh. Fabric monitoring hub keeps run
  history, and `GET /api/jobs` shows the latest runs in the web app.
