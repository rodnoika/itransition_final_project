# Data governance

How the data in this project is classified, who can see and change it, where secrets live, how
quality is checked and how refreshes are run and monitored.

## 1. Data classification

| Source | Content | Personal data | Class |
|---|---|---|---|
| NYC TLC trip records | Pickup and drop-off time, taxi zone, distance, fares | None: TLC publishes zones, not addresses, and no driver or rider identity | Public |
| OpenAQ v3 | Hourly pollutant readings per station | None | Public |
| World Bank | Yearly GDP per country | None | Public |
| ECB | Daily USD/EUR reference rate | None | Public |

All four are open data under their providers' terms. Derived tables (Silver, Gold) stay Public. If
Microsoft Purview is enabled, label the workspace items **Public**.

## 2. Ownership and access

The project owner is the data owner for every item in the `itransition` workspace.

| Role | Who | Can do |
|---|---|---|
| Workspace Admin | Project owner | Everything, including access and capacity settings |
| Workspace Contributor | Data engineers | Edit notebooks, dataflows and the pipeline; run refreshes |
| Warehouse read (item permission) | Analysts, the web API | `SELECT` on schema `gold` only |
| Workspace Viewer | Nobody | Not used: Viewer opens every item, including Bronze files |

Consumers read Gold only. Grant it per item instead of through a workspace role:

```sql
-- in wh_analytics, for an Entra ID security group of analysts
GRANT SELECT ON SCHEMA::gold TO [nyc-analytics-readers];
```

Bronze and Silver (`lh_mobility`) stay with the Contributors.

## 3. Row-level security (optional)

Not enabled, because all data is public. If borough teams should see only their borough, add a
security policy in `wh_analytics`:

```sql
CREATE TABLE gold.UserBorough (UserPrincipal VARCHAR(256) NOT NULL, Borough VARCHAR(32) NOT NULL);

CREATE FUNCTION gold.fn_borough_filter(@Borough AS VARCHAR(32))
RETURNS TABLE WITH SCHEMABINDING AS
RETURN SELECT 1 AS allowed FROM gold.UserBorough u
       WHERE u.UserPrincipal = USER_NAME() AND u.Borough = @Borough;

CREATE SECURITY POLICY gold.BoroughPolicy
ADD FILTER PREDICATE gold.fn_borough_filter(PickupBorough) ON gold.FactTaxiHourly
WITH (STATE = ON);
```

`FactTaxiDaily` filters the same way through a predicate on `DimZone.Borough`. With RLS on, the web
API must query with each user's own token instead of one service identity.

## 4. Secrets

| Secret | Where it lives | Never in |
|---|---|---|
| OpenAQ API key (Fabric) | Azure Key Vault secret `openaq-api-key`, read by `nb_02` (`key_vault_url`). In the trial workspace it is a notebook parameter visible to workspace members only | git |
| OpenAQ and OpenAI keys (local) | `backend/.env`, excluded by `.gitignore` | git |
| OpenAI key (public demo) | App Service application setting (encrypted at rest) | git, the web app |

`backend/.env.example` lists the variables with empty values. Rotate a key at its provider if it
ever reaches a commit, a screenshot or a chat.

## 5. Lineage

* **In Fabric:** the workspace lineage view shows Dataflows → `lh_mobility` → `wh_analytics`, and
  the pipeline `pl_daily_refresh` links the notebooks to the Gold procedure.
* **In the docs:** [data-dictionary.md](data-dictionary.md) has the full diagram from source files
  to each Gold table, the cleaning rules and every column.

Every Gold table is rebuilt from Silver tables by `gold.usp_load_gold`, and every Silver table from
Bronze files with known paths, so any dashboard number can be traced back to the source file.

## 6. Data quality

* **Cleaning rules** between Bronze and Silver are listed with their reasons in
  [data-dictionary.md](data-dictionary.md#cleaning-rules-bronze--silver): impossible distances,
  durations and amounts, duplicates, sentinel values, unit conversion, time zones.
* **Atomic Gold load:** `usp_load_gold` rebuilds Gold in one transaction and rolls back on any
  error, so readers see the previous complete load, never a half-built one.
* **Reconciliation:** the Fabric Gold tables and the local DuckDB build of the same Silver data
  agree exactly (for example July 2026: 24,287,616 trips and $820,932,240 in both).
* **Automated tests:** `pytest` builds a small Silver layer with known answers and checks the Gold
  build, the API, the forecast and the assistant tools against it.

## 7. Refresh and monitoring

| Source | Published | Refreshed |
|---|---|---|
| TLC trips | Monthly, about 2 months behind | Daily run picks up a new month when it appears |
| OpenAQ | Hourly | Daily |
| ECB | Business days | Daily (weekends carry the last rate) |
| World Bank | Yearly | Daily (no change most days) |

* `pl_daily_refresh` runs every day at 06:00 (UTC+6). Months already in Bronze are skipped.
* Retries: notebooks and dataflows retry on failure; a 120 s wait lets new Silver tables reach the
  SQL endpoint; the Gold load retries 3 times, 120 s apart.
* Run history and step errors are in the Fabric **Monitor** hub. Add an address under **Schedule →
  Failure notifications** so a failed night run sends an email.

## 8. Retention

* **Bronze:** raw files are kept for the analysis window (24 months), so Silver and Gold can be
  rebuilt without downloading again. Months that leave the window can be deleted.
* **Silver:** trip partitions are overwritten per service and month; other tables are replaced on
  each run.
* **Gold:** fully rebuilt on each run; it holds no history of its own.

## 9. Change management

* Notebook sources (`fabric/notebooks/*.py`), Dataflow queries, Warehouse SQL and the pipeline
  template are versioned in git; the `.ipynb` files are generated from them.
* Changes are tested locally (same rules in DuckDB, `pytest`) before they are copied to Fabric.
* The public demo API is read-only (`READ_ONLY=true`) and limits assistant questions per hour, so
  visitors cannot start refreshes or run up model costs.
