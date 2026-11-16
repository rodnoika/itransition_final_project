"""Pipeline orchestration: trigger and monitor refresh jobs.

Fabric mode: Fabric Job Scheduler REST API (run on demand, list/get job instances).
Local mode:  runs the local ETL steps in a background thread and reports the same
             JobInstance shape (status: NotStarted | InProgress | Completed | Failed).
"""

from __future__ import annotations

import json
import logging
import threading
import time
import traceback
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Protocol

import httpx

from settings import Settings

log = logging.getLogger(__name__)

FABRIC_API = "https://api.fabric.microsoft.com/v1"
FABRIC_SCOPE = "https://api.fabric.microsoft.com/.default"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


@dataclass
class JobDef:
    key: str
    label: str
    description: str
    kind: str  # Pipeline | RunNotebook | local


@dataclass
class JobInstance:
    id: str
    job: str
    status: str
    invoke_type: str = "Manual"
    start_time_utc: str | None = None
    end_time_utc: str | None = None
    failure_reason: str | None = None
    log: list[str] = field(default_factory=list)


class JobRunner(Protocol):
    def definitions(self) -> list[JobDef]: ...
    def run(self, key: str) -> JobInstance: ...
    def instances(self, key: str, limit: int = 20) -> list[JobInstance]: ...
    def instance(self, key: str, instance_id: str) -> JobInstance: ...


class UnknownJobError(KeyError):
    pass


class JobAlreadyRunningError(RuntimeError):
    pass


# =========================================================================== local


LOCAL_JOBS: dict[str, tuple[JobDef, list[str]]] = {
    "local_refresh": (
        JobDef("local_refresh", "Full refresh",
               "Bronze (TLC taxi, OpenAQ, World Bank, ECB) -> Silver -> Gold", "local"),
        ["bronze_taxi", "bronze_reference", "bronze_openaq", "silver", "gold"],
    ),
    "local_air_quality": (
        JobDef("local_air_quality", "Air quality refresh",
               "Fetch new OpenAQ hours, then rebuild Silver and Gold", "local"),
        ["bronze_openaq", "silver", "gold"],
    ),
    "local_reference": (
        JobDef("local_reference", "Economy refresh",
               "Fetch World Bank GDP and ECB FX, then rebuild Silver and Gold", "local"),
        ["bronze_reference", "silver", "gold"],
    ),
    "local_transform": (
        JobDef("local_transform", "Rebuild Silver + Gold",
               "Re-run transformations on data already landed in Bronze", "local"),
        ["silver", "gold"],
    ),
}


class LocalJobRunner:
    def __init__(self, s: Settings, on_gold_built: Callable[[Any], None]):
        self.s = s
        self.on_gold_built = on_gold_built
        self._history_path = s.local_data_dir / "job_history.json"
        self._lock = threading.Lock()
        self._running: str | None = None
        self._history: list[JobInstance] = self._load()

    def _load(self) -> list[JobInstance]:
        try:
            items = [JobInstance(**x) for x in json.loads(self._history_path.read_text("utf-8"))]
        except (OSError, ValueError, TypeError):
            return []
        for it in items:  # a restart interrupted these
            if it.status in ("NotStarted", "InProgress"):
                it.status, it.failure_reason, it.end_time_utc = "Failed", "API restarted during the run", it.end_time_utc or _now()
        return items

    def _save(self) -> None:
        self._history_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._history_path.with_suffix(".tmp")
        tmp.write_text(json.dumps([asdict(x) for x in self._history[-200:]]), "utf-8")
        tmp.replace(self._history_path)

    def definitions(self) -> list[JobDef]:
        return [d for d, _ in LOCAL_JOBS.values()]

    def run(self, key: str) -> JobInstance:
        if key not in LOCAL_JOBS:
            raise UnknownJobError(key)
        with self._lock:
            if self._running:
                raise JobAlreadyRunningError(f"Job {self._running} is still running")
            inst = JobInstance(id=str(uuid.uuid4()), job=key, status="NotStarted")
            self._running = inst.id
            self._history.append(inst)
            self._save()
        threading.Thread(target=self._execute, args=(inst, LOCAL_JOBS[key][1]), daemon=True).start()
        return inst

    def _execute(self, inst: JobInstance, steps: list[str]) -> None:
        from ingest.local_etl import STEPS

        def progress(msg: str) -> None:
            log.info("[%s] %s", inst.job, msg)
            with self._lock:
                inst.log.append(f"{datetime.now().strftime('%H:%M:%S')} {msg}")
                self._save()

        inst.status, inst.start_time_utc = "InProgress", _now()
        try:
            for step in steps:
                t0 = time.time()
                progress(f"step {step} started")
                result = STEPS[step](self.s, progress)
                if step == "gold":
                    self.on_gold_built(result)
                    progress("gold swapped in; API cache cleared")
                progress(f"step {step} finished in {time.time() - t0:.0f}s")
            inst.status = "Completed"
        except Exception as exc:  # noqa: BLE001 - surface any failure on the job
            log.exception("job %s failed", inst.job)
            inst.status, inst.failure_reason = "Failed", f"{type(exc).__name__}: {exc}"
            progress(traceback.format_exc(limit=3).strip().splitlines()[-1])
        finally:
            inst.end_time_utc = _now()
            with self._lock:
                self._running = None
                self._save()

    def instances(self, key: str, limit: int = 20) -> list[JobInstance]:
        if key not in LOCAL_JOBS:
            raise UnknownJobError(key)
        return [x for x in reversed(self._history) if x.job == key][:limit]

    def instance(self, key: str, instance_id: str) -> JobInstance:
        for x in self._history:
            if x.job == key and x.id == instance_id:
                return x
        raise UnknownJobError(instance_id)


# =========================================================================== Fabric


class FabricJobRunner:
    """Triggers Fabric items (Data Pipelines, Notebooks) configured in FABRIC_JOBS."""

    def __init__(self, s: Settings):
        if not s.fabric_workspace_id:
            raise RuntimeError("FABRIC_WORKSPACE_ID is required when DATA_BACKEND=fabric")
        self.s = s
        self._credential = None
        self._token: tuple[str, float] | None = None
        self._lock = threading.Lock()

    def _headers(self) -> dict[str, str]:
        with self._lock:
            if not self._token or self._token[1] - time.time() < 300:
                if self._credential is None:
                    from azure.identity import ClientSecretCredential, DefaultAzureCredential

                    s = self.s
                    self._credential = (
                        ClientSecretCredential(s.azure_tenant_id, s.azure_client_id, s.azure_client_secret)
                        if s.azure_client_id and s.azure_client_secret and s.azure_tenant_id
                        else DefaultAzureCredential()
                    )
                tok = self._credential.get_token(FABRIC_SCOPE)
                self._token = (tok.token, float(tok.expires_on))
            return {"Authorization": f"Bearer {self._token[0]}"}

    def _item(self, key: str) -> dict[str, str]:
        try:
            return self.s.fabric_jobs[key]
        except KeyError as exc:
            raise UnknownJobError(key) from exc

    def _base(self, key: str) -> str:
        return f"{FABRIC_API}/workspaces/{self.s.fabric_workspace_id}/items/{self._item(key)['item_id']}/jobs/instances"

    def definitions(self) -> list[JobDef]:
        return [
            JobDef(k, v.get("label", k), v.get("description", ""), v.get("job_type", "Pipeline"))
            for k, v in self.s.fabric_jobs.items()
        ]

    @staticmethod
    def _convert(key: str, j: dict[str, Any]) -> JobInstance:
        fr = j.get("failureReason")
        return JobInstance(
            id=j["id"], job=key, status=j.get("status", "Unknown"), invoke_type=j.get("invokeType", "Manual"),
            start_time_utc=j.get("startTimeUtc"), end_time_utc=j.get("endTimeUtc"),
            failure_reason=(fr.get("message") or fr.get("errorCode")) if isinstance(fr, dict) else fr,
        )

    def run(self, key: str) -> JobInstance:
        job_type = self._item(key).get("job_type", "Pipeline")
        r = httpx.post(self._base(key), params={"jobType": job_type}, headers=self._headers(), timeout=60)
        if r.status_code == 429:
            raise JobAlreadyRunningError("Fabric throttled the request (429); retry later")
        r.raise_for_status()
        instance_id = r.headers.get("Location", "").rstrip("/").rsplit("/", 1)[-1] or str(uuid.uuid4())
        return JobInstance(id=instance_id, job=key, status="NotStarted", start_time_utc=_now())

    def instances(self, key: str, limit: int = 20) -> list[JobInstance]:
        r = httpx.get(self._base(key), headers=self._headers(), timeout=60)
        r.raise_for_status()
        items = [self._convert(key, j) for j in r.json().get("value", [])]
        items.sort(key=lambda x: x.start_time_utc or "", reverse=True)
        return items[:limit]

    def instance(self, key: str, instance_id: str) -> JobInstance:
        r = httpx.get(f"{self._base(key)}/{instance_id}", headers=self._headers(), timeout=60)
        if r.status_code == 404:
            raise UnknownJobError(instance_id)
        r.raise_for_status()
        return self._convert(key, r.json())
