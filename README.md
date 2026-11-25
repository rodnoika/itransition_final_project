# NYC mobility, air quality and economy analytics

Web app for the *Microsoft Fabric – Learning project*: NYC trips (yellow and green cabs, Uber and Lyft), OpenAQ air
quality, ECB USD/EUR rates and World Bank GDP in a Bronze → Silver → Gold medallion, with four
dashboards that answer the project's analytical questions.

* **Fabric** (`fabric/`): notebooks, Dataflows Gen2, Warehouse star schema and the daily pipeline.
* **Backend** (`backend/`): FastAPI. Serves the Gold star schema and triggers refresh jobs.
* **Frontend** (`frontend/`): Next.js 16 dashboards.

```
Sources ──> Bronze ──> Silver ──> Gold (star schema) ──> FastAPI ──> Next.js
            Fabric Lakehouse      Fabric Warehouse        DATA_BACKEND=fabric
            backend/data (local)  DuckDB                  DATA_BACKEND=local
```

The backend runs in two modes with the same Gold schema and the same SQL:

| Mode | Gold lives in | Refresh jobs run as | Use it for |
|---|---|---|---|
| `fabric` | Fabric Warehouse `wh_analytics` | Fabric pipeline via the Job Scheduler REST API | Production |
| `local` (default) | `backend/data/warehouse.duckdb` | Python ETL on this machine | Development and demos without Azure |

## Dashboards

| Page | Question from the brief |
|---|---|
| Taxi demand | Peak times and zones, revenue and duration trends, seasonality |
| Air quality | Pollution hotspots by station and time, seasonal variation |
| Trips vs. air | How traffic relates to PM2.5/NO₂, and which boroughs and hours show the strongest link |
| Dollars and euros | Revenue per trip in USD vs EUR, FX effect, yearly growth vs GDP and air |
| Ask the data | Questions in plain language, answered from the Gold tables and the project docs |
| Data refresh | Run and monitor the Bronze → Silver → Gold jobs |

## Data assistant

The **Ask the data** page answers questions in any language with GPT-6 Luna (OpenAI Responses
API, `gpt-6-luna`, $0.10 / $0.50 per million input / output tokens). Set
`ASSISTANT_MODEL=gpt-6.1-terra` for the larger model at $1 / $5. It is retrieval-augmented in two ways:

* **Numbers** come from 12 read-only tools that run the same `Analytics` queries as the
  dashboards (trip totals, zones, hours, services, air by month and station, trips vs. air
  correlation, USD/EUR, yearly view). The model never sees SQL or the database.
* **Definitions** (cleaning rules, units, lineage, table columns, Fabric setup) come from
  `search_docs`: a BM25 index over `README.md`, `docs/data-dictionary.md`, `fabric/README.md` and
  the Gold DDL, built in memory at startup. No embedding model or extra API cost.

Every answer lists the tools and doc sections it used. A typical question takes 2–4 tool calls and
5–10k tokens, roughly $0.001 on Luna (an estimate from list prices). Set `OPENAI_API_KEY` in `backend/.env` (an API key from
platform.openai.com; a ChatGPT subscription does not include API access). `ASSISTANT_MODEL` and
`ASSISTANT_EFFORT` change the model and its reasoning effort. Code: `backend/src/assistant.py`,
`backend/src/rag.py`.

## Run locally

Requirements: Python 3.12+, Node 20.9+.

```powershell
cd backend
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env      # then set OPENAQ_API_KEY
.venv\Scripts\python -m uvicorn app:app --app-dir src --port 8000
```

```powershell
cd frontend
npm install
npm run dev
```

Open http://localhost:3000, go to **Data refresh** and run **Full refresh**. The first run
downloads 24 months of trip data (~13 GB, mostly Uber/Lyft; about 10 minutes), two years of
hourly OpenAQ data (about 20 minutes because of the 60 requests/minute limit), and builds
Silver and Gold (about 20 minutes; ~25 GB on disk in total). Later runs only fetch and rebuild
new months. Set `TRIP_SERVICES=["yellow","green"]` to leave out Uber/Lyft.

The same steps from the command line:

```powershell
cd backend\src
..\.venv\Scripts\python -m ingest.cli                    # all steps
..\.venv\Scripts\python -m ingest.cli silver gold        # rebuild from Bronze
```

Settings live in `backend/.env` (see `.env.example`). Set `API_URL` for the frontend if the API is
not on `http://127.0.0.1:8000`.

## Tests

```powershell
cd backend
.venv\Scripts\python -m pytest -q
```

The suite builds a small synthetic Silver layer with known answers (exact totals, a perfectly
linear trips-vs-PM2.5 relationship, weekend FX carry-forward), runs the Gold build and the API
against it, and parses an OpenAQ response fixture. The assistant tests replay scripted Responses
API turns through a fake client, so they need no OpenAI key.

## API

Interactive docs at http://127.0.0.1:8000/docs. All analytics endpoints take
`?start=YYYY-MM-DD&end=YYYY-MM-DD` (default: all loaded data) and, for air quality,
`parameter=pm25|no2|o3`. Trip endpoints, `/api/correlation` and `/api/economy/*` take
`service=all|yellow|green|rideshare` (default `all`).

| Endpoint | Returns |
|---|---|
| `GET /api/meta/coverage` | Date ranges loaded per source |
| `GET /api/mobility/{summary,daily,hourly,zones,boroughs,monthly}` | Trip KPIs and series |
| `GET /api/mobility/services` | Trips, share and average paid per service, totals and monthly |
| `GET /api/air/{daily,hourly,locations,monthly}` | Pollutant series and station ranking |
| `GET /api/correlation` | Daily overlay, Pearson r overall, by borough, by hour, spike days |
| `GET /api/economy/fx`, `GET /api/economy/yearly` | USD vs EUR revenue, FX effect, yearly view with GDP |
| `GET /api/assistant/status`, `POST /api/assistant/chat` | Data assistant: `{"messages": [{"role": "user", "content": "..."}]}` → answer, tools used, doc sources, tokens |
| `GET /api/jobs`, `POST /api/jobs/{key}/run`, `GET /api/jobs/{key}/instances[/{id}]` | Refresh jobs |

## Deploy to Fabric

See [fabric/README.md](fabric/README.md). Data model, cleaning rules and lineage:
[docs/data-dictionary.md](docs/data-dictionary.md).
