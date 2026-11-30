"""Thin client for the Orthanc REST API (the DICOM archive)."""
from __future__ import annotations

from typing import Any

import logging

import httpx
from fastapi import HTTPException

from .config import settings

_client: httpx.Client | None = None
log = logging.getLogger("pacs.orthanc")


def client() -> httpx.Client:
    global _client
    if _client is None:
        _client = httpx.Client(
            base_url=settings.orthanc_url,
            auth=(settings.orthanc_user, settings.orthanc_password),
            timeout=httpx.Timeout(60.0, connect=5.0),
        )
    return _client


_SEGMENT_OK = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_./")


def safe_path(path: str) -> str:
    """Reject path traversal / odd characters in resource ids taken from URLs."""
    if ".." in path or "//" in path or not set(path) <= _SEGMENT_OK:
        raise HTTPException(400, "Invalid resource id")
    return path


def _check(resp: httpx.Response) -> httpx.Response:
    if resp.status_code == 404:
        raise HTTPException(404, "Not found in archive")
    if resp.status_code >= 400:
        # Details stay in the server log; clients get a generic message (no internals)
        log.warning("Archive error %s on %s: %s", resp.status_code, resp.request.url.path, resp.text[:300])
        raise HTTPException(502, f"Archive error {resp.status_code}")
    return resp


def get(path: str, **params: Any) -> Any:
    return _check(client().get(safe_path(path), params=params or None)).json()


def get_bytes(path: str, **params: Any) -> tuple[bytes, str]:
    resp = _check(client().get(safe_path(path), params=params or None))
    return resp.content, resp.headers.get("content-type", "application/octet-stream")


def post(path: str, json: Any = None, content: bytes | None = None,
         headers: dict | None = None, timeout: float | None = None) -> Any:
    resp = _check(client().post(safe_path(path), json=json, content=content, headers=headers,
                                timeout=timeout if timeout else httpx.USE_CLIENT_DEFAULT))
    try:
        return resp.json()
    except ValueError:
        return resp.text


def put(path: str, json: Any) -> Any:
    resp = _check(client().put(safe_path(path), json=json))
    try:
        return resp.json()
    except ValueError:
        return resp.text


def delete(path: str) -> None:
    _check(client().delete(safe_path(path)))


def store_instance(data: bytes) -> dict:
    """Store one DICOM file. Returns Orthanc's answer (ID, Status, ParentStudy...)."""
    resp = client().post("/instances", content=data,
                         headers={"Content-Type": "application/dicom"})
    if resp.status_code >= 400:
        log.warning("Archive rejected an instance: %s %s", resp.status_code, resp.text[:300])
        return {"Status": "Failure", "Error": "rejected by archive", "HttpStatus": resp.status_code}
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
