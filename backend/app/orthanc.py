"""Thin client for the Orthanc REST API (the DICOM archive)."""
from __future__ import annotations

from typing import Any

import httpx
from fastapi import HTTPException

from .config import settings

_client: httpx.Client | None = None


def client() -> httpx.Client:
    global _client
    if _client is None:
        _client = httpx.Client(
            base_url=settings.orthanc_url,
            auth=(settings.orthanc_user, settings.orthanc_password),
            timeout=httpx.Timeout(60.0, connect=5.0),
        )
    return _client


def _check(resp: httpx.Response) -> httpx.Response:
    if resp.status_code == 404:
        raise HTTPException(404, "Not found in archive")
    if resp.status_code >= 400:
        raise HTTPException(502, f"Archive error {resp.status_code}: {resp.text[:300]}")
    return resp


def get(path: str, **params: Any) -> Any:
    return _check(client().get(path, params=params or None)).json()


def get_bytes(path: str, **params: Any) -> tuple[bytes, str]:
    resp = _check(client().get(path, params=params or None))
    return resp.content, resp.headers.get("content-type", "application/octet-stream")


def post(path: str, json: Any = None, content: bytes | None = None,
         headers: dict | None = None, timeout: float | None = None) -> Any:
    resp = _check(client().post(path, json=json, content=content, headers=headers,
                                timeout=timeout if timeout else httpx.USE_CLIENT_DEFAULT))
    try:
        return resp.json()
    except ValueError:
        return resp.text


def put(path: str, json: Any) -> Any:
    resp = _check(client().put(path, json=json))
    try:
        return resp.json()
    except ValueError:
        return resp.text


def delete(path: str) -> None:
    _check(client().delete(path))


def store_instance(data: bytes) -> dict:
    """Store one DICOM file. Returns Orthanc's answer (ID, Status, ParentStudy...)."""
    resp = client().post("/instances", content=data,
                         headers={"Content-Type": "application/dicom"})
    if resp.status_code >= 400:
        return {"Status": "Failure", "Error": resp.text[:300], "HttpStatus": resp.status_code}
    return resp.json()


def find_studies(query: dict[str, str], limit: int = 50, since: int = 0) -> list[dict]:
    body = {
        "Level": "Study",
        "Query": query,
        "Expand": True,
        "Limit": limit,
        "Since": since,
        "CaseSensitive": False,
        "RequestedTags": ["ModalitiesInStudy", "NumberOfStudyRelatedSeries",
                          "NumberOfStudyRelatedInstances"],
    }
    return post("/tools/find", json=body)


def study(study_id: str) -> dict:
    return get(f"/studies/{study_id}",
               requestedTags="ModalitiesInStudy;NumberOfStudyRelatedInstances")


def study_series(study_id: str) -> list[dict]:
    return get(f"/studies/{study_id}/series", expand="")


def series_instances(series_id: str) -> list[dict]:
    """Instances of a series, ordered by InstanceNumber."""
    instances = get(f"/series/{series_id}/instances", expand="")

    def key(inst: dict) -> tuple[int, str]:
        try:
            return int(inst.get("MainDicomTags", {}).get("InstanceNumber", "0")), inst["ID"]
        except ValueError:
            return 0, inst["ID"]

    return sorted(instances, key=key)


def instance_tags(instance_id: str) -> dict:
    return get(f"/instances/{instance_id}/simplified-tags")


def system() -> dict:
    return get("/system")


def statistics() -> dict:
    return get("/statistics")
