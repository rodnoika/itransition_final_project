# Deploy the public demo

* **API** (FastAPI): Azure Container Apps, one container with a read-only copy of the Gold warehouse.
* **Web app** (Next.js): Vercel, calls the API through its `/backend` proxy.

The public API runs with `READ_ONLY=true`: dashboards, forecast and assistant work, refresh jobs are
off. In the project itself the data refreshes daily in Microsoft Fabric.

## 1. API on Azure Container Apps

You need an Azure subscription (Azure for Students gives $100 of credit without a card) and the
[Azure CLI](https://learn.microsoft.com/cli/azure/install-azure-cli). Run from the repository root,
on the machine that holds `backend/data/warehouse.duckdb` (it is not in git, and the image includes it).

```powershell
az login
az extension add --name containerapp --upgrade
az containerapp up `
  --name nyc-analytics-api `
  --resource-group rg-nyc-analytics `
  --location westeurope `
  --source . `
  --ingress external `
  --target-port 8000 `
  --env-vars READ_ONLY=true ASSISTANT_REQUESTS_PER_HOUR=20 ASSISTANT_GLOBAL_REQUESTS_PER_HOUR=200
```

`az containerapp up` builds the `Dockerfile` in Azure Container Registry and starts the app. The
registry (Basic tier) costs about $5 a month; the app itself scales to zero when idle.

Add the OpenAI key as a secret so the assistant works:

```powershell
az containerapp secret set -n nyc-analytics-api -g rg-nyc-analytics --secrets openai-key=<OPENAI_API_KEY>
az containerapp update -n nyc-analytics-api -g rg-nyc-analytics `
  --set-env-vars OPENAI_API_KEY=secretref:openai-key `
  --cpu 1 --memory 2Gi --min-replicas 0 --max-replicas 1
```

Get the address and check it:

```powershell
az containerapp show -n nyc-analytics-api -g rg-nyc-analytics --query properties.configuration.ingress.fqdn -o tsv
```

Open `https://<that address>/api/health`; it should return `"status": "ok"`.

With `--min-replicas 0` the first request after a quiet period takes 10-20 s while the container
starts. On the day of a demo, set `--min-replicas 1`.

## 2. Web app on Vercel

1. Push the repository to GitHub.
2. On vercel.com: **Add New → Project**, import the repository.
3. **Root Directory**: `frontend`.
4. **Environment Variables**: `API_URL` = `https://<API address from step 1>` (no trailing slash).
5. **Deploy**.

`API_URL` is read at build time (for the `/backend` proxy) and at run time, so after changing it,
redeploy from the Deployments tab.

## Updating the data

The container holds a snapshot. To publish newer data, run the refresh locally
(`python -m ingest.cli` in `backend/src`) and repeat the `az containerapp up` command.

To read the live Fabric Warehouse instead, build with `--build-arg WITH_FABRIC=1` and set
`DATA_BACKEND=fabric`, `FABRIC_SQL_SERVER`, `FABRIC_WORKSPACE_ID` and a service principal
(`AZURE_TENANT_ID`, `AZURE_CLIENT_ID`, `AZURE_CLIENT_SECRET`) as described in
[fabric/README.md](../fabric/README.md). This needs the tenant setting "Service principals can use
Fabric APIs", which trial tenants often do not allow.

## Remove everything

```powershell
az group delete --name rg-nyc-analytics
```

Then delete the project in Vercel (Settings → Delete Project).
