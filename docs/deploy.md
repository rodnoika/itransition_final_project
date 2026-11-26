# Deploy the public demo

* **API** (FastAPI): Azure App Service (Linux, Python 3.12) with a read-only copy of the Gold warehouse.
* **Web app** (Next.js): Vercel, calls the API through its `/backend` proxy.

The public API runs with `READ_ONLY=true`: dashboards, forecast and assistant work, refresh jobs are
off. In the project itself the data refreshes daily in Microsoft Fabric.

## 1. API on Azure App Service

You need an Azure subscription (Azure for Students gives $100 of credit without a card) and the
[Azure CLI](https://learn.microsoft.com/cli/azure/install-azure-cli). Run from the repository root,
on the machine that holds `backend/data/warehouse.duckdb` (it is not in git).

```powershell
az login
az group create --name rg-nyc-analytics --location swedencentral
az appservice plan create -n plan-nyc-analytics -g rg-nyc-analytics --location swedencentral --sku F1 --is-linux
az webapp create -n <app-name> -g rg-nyc-analytics --plan plan-nyc-analytics --runtime "PYTHON:3.12"
az webapp config appsettings set -n <app-name> -g rg-nyc-analytics -o none --settings `
  SCM_DO_BUILD_DURING_DEPLOYMENT=true READ_ONLY=true DATA_BACKEND=local `
  ASSISTANT_REQUESTS_PER_HOUR=20 ASSISTANT_GLOBAL_REQUESTS_PER_HOUR=200 OPENAI_API_KEY=<key>
az webapp config set -n <app-name> -g rg-nyc-analytics -o none --startup-file `
  "python -m uvicorn app:app --app-dir backend/src --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips=*"
python backend/make_api_zip.py api.zip
az webapp deploy -n <app-name> -g rg-nyc-analytics --src-path api.zip --type zip
```

`<app-name>` must be unique across Azure (it becomes `<app-name>.azurewebsites.net`). Student
subscriptions allow only some regions (check with `az policy assignment list`); Sweden Central,
Germany West Central and Poland Central work. If `az` asks for multi-factor sign-in, run the
`az login --tenant ... --claims-challenge ...` command it prints.

Check: `https://<app-name>.azurewebsites.net/api/health` returns `"status": "ok"`.

The F1 plan is free: it sleeps after about 20 minutes without requests (the next request takes
30-60 s) and allows 60 CPU minutes a day. For a demo day, switch to B1 (about $13 a month) and back:
`az appservice plan update -n plan-nyc-analytics -g rg-nyc-analytics --sku B1`.

### Container alternative

The `Dockerfile` in the repository root builds the same API as a container (for Azure Container
Apps or any container host). Azure for Students does not allow image builds in Azure Container
Registry (`TasksOperationsNotAllowed`), so build the image elsewhere (Docker, GitHub Actions) and push
it to a registry first.

## 2. Web app on Vercel

1. Push the repository to GitHub.
2. On vercel.com: **Add New → Project**, import the repository.
3. **Root Directory**: `frontend`.
4. **Environment Variables**: `API_URL` = `https://<app-name>.azurewebsites.net` (no trailing slash).
5. **Deploy**.

`API_URL` is read at build time (for the `/backend` proxy) and at run time, so after changing it,
redeploy from the Deployments tab.

## Updating the data

The API holds a snapshot. To publish newer data, run the refresh locally (`python -m ingest.cli` in
`backend/src`), then rebuild the zip and run `az webapp deploy` again.

To read the live Fabric Warehouse instead, add `mssql-python` and `azure-identity` to the deployed
requirements and set `DATA_BACKEND=fabric`, `FABRIC_SQL_SERVER`, `FABRIC_WORKSPACE_ID` and a
service principal (`AZURE_TENANT_ID`, `AZURE_CLIENT_ID`, `AZURE_CLIENT_SECRET`) as described in
[fabric/README.md](../fabric/README.md). This needs the tenant setting "Service principals can use
Fabric APIs", which trial and student tenants often do not allow.

## Remove everything

```powershell
az group delete --name rg-nyc-analytics
```

Then delete the project in Vercel (Settings → Delete Project).
