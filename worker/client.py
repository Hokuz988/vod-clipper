"""Cliente HTTP do worker -> server. O worker só conecta PARA FORA (sem porta aberta)."""
from __future__ import annotations

from typing import Any

import httpx


class ServerUnavailable(Exception):
    pass


class ServerClient:
    def __init__(self, base_url: str, token: str, worker_id: str = "worker", timeout: float = 30):
        self.base = base_url.rstrip("/")
        self.worker_id = worker_id
        self.http = httpx.Client(timeout=timeout, headers={"Authorization": f"Bearer {token}"})

    def _req(self, method: str, path: str, json: Any = None) -> Any:
        try:
            r = self.http.request(method, f"{self.base}{path}", json=json)
        except httpx.HTTPError as e:
            raise ServerUnavailable(f"server inacessível ({self.base}): {e}") from e
        if r.status_code >= 500 or r.status_code == 429:
            raise ServerUnavailable(f"server respondeu {r.status_code}")
        if r.status_code == 401:
            raise PermissionError("token recusado pelo server (confira WORKER_TOKEN/CLIENT_TOKEN no .env)")
        if r.status_code >= 400:
            raise RuntimeError(f"{method} {path}: {r.status_code} {r.text[:300]}")
        return r.json()

    # --- worker -----------------------------------------------------------
    def heartbeat(self, info: dict) -> dict:
        return self._req("POST", "/api/worker/heartbeat", {"worker_id": self.worker_id, "info": info})

    def claim(self) -> dict | None:
        return self._req("POST", "/api/worker/claim", {"worker_id": self.worker_id})["job"]

    def progress(self, job_id: str, body: dict) -> dict:
        return self._req("POST", f"/api/worker/jobs/{job_id}/progress", {"worker_id": self.worker_id, **body})

    def put_candidates(self, job_id: str, doc: dict) -> None:
        self._req("POST", f"/api/worker/jobs/{job_id}/candidates", doc)

    def put_clips(self, job_id: str, doc: dict) -> None:
        self._req("POST", f"/api/worker/jobs/{job_id}/clips", doc)

    # --- cliente (CLI do usuário) -------------------------------------------
    def get(self, path: str) -> Any:
        return self._req("GET", path)

    def post(self, path: str, body: Any = None) -> Any:
        return self._req("POST", path, body or {})

    def delete(self, path: str) -> Any:
        return self._req("DELETE", path)
