# NYC mobility, air quality and economy analytics

Microsoft Fabric learning project: NYC taxi and Uber/Lyft trips, OpenAQ air quality, ECB USD/EUR
rates and World Bank GDP in a Bronze → Silver → Gold medallion, with dashboards on top.

```
Sources -> Bronze -> Silver -> Gold (star schema) -> FastAPI -> Next.js
```

* `fabric/`: notebooks, Dataflows Gen2, Warehouse SQL and the daily pipeline. Setup in
  [fabric/README.md](fabric/README.md).
* `backend/`: FastAPI. Reads Gold from the Fabric Warehouse (`DATA_BACKEND=fabric`) or from a
  local DuckDB file built by the same ETL in Python (`DATA_BACKEND=local`, default).
* `frontend/`: Next.js dashboards.
* `docs/data-dictionary.md`: tables, cleaning rules and lineage.
* `docs/governance.md`: classification, access, secrets, data quality, refresh and retention.

## Pages

* **Trip demand**: peak hours and zones, revenue, services.
* **Air quality**: PM2.5, NO₂ and O₃ by station and month.
* **Trips vs. air**: correlation of traffic and pollution by day, hour and borough.
* **Dollars and euros**: revenue in USD and EUR, exchange-rate effect, GDP.
* **Forecast**: trips and revenue for the next quarter (scikit-learn, see below).
* **Ask the data**: chat assistant over the Gold tables and the docs (needs `OPENAI_API_KEY`).
* **Data refresh**: run and monitor the refresh jobs.

## Run locally

Python 3.12+ and Node 20.9+.

```powershell
cd backend
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env
.venv\Scripts\python -m uvicorn app:app --app-dir src --port 8000
```

```powershell
cd frontend
npm install
npm run dev
```

Open http://localhost:3000 and run **Full refresh** on the Data refresh page. The first run downloads
about 13 GB of trip data and two years of OpenAQ data (needs `OPENAQ_API_KEY`) and takes about an
hour. Command line: `python -m ingest.cli` from `backend/src`.

## Forecast

Eight models are compared on every series with a rolling backtest (four 92-day test windows): two
naive baselines, linear and ridge regression, decision tree, random forest, gradient boosting, and
ridge with gradient-boosted residuals. The one with the lowest MAPE makes the forecast.

| Series | Best model | MAPE | Best baseline |
|---|---|---|---|
| Trips, all | Ridge + boosted residuals | 5.7% | 7.1% |
| Trips, yellow cabs | Same weekday last year | 8.9% | 8.9% |
| Revenue, all | Random forest | 8.5% | 9.2% |

Most of the error comes from a few snowstorm days in early 2026; weather is not in the data.

## Deploy

Public demo: API on Azure App Service (read-only data snapshot), web app on Vercel. Steps in
[docs/deploy.md](docs/deploy.md).

## Tests

```powershell
cd backend
.venv\Scripts\python -m pytest -q
```

API docs: http://127.0.0.1:8000/docs
