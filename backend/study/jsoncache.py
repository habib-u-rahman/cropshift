"""Simple, permanent, file-based JSON cache for the study pipeline.

Separate from app.core.cache (which has a 7-day TTL and lives in
backend/cache) -- this one never expires, so a multi-hour pull across
24 sites x several slow upstreams (MODIS ORNL in particular) can be
killed and resumed without re-fetching anything already on disk.
"""

from __future__ import annotations

import json
from pathlib import Path

from study.config import CACHE_DIR


def _safe_key(key: str) -> str:
    return key.replace("/", "_").replace("\\", "_").replace(":", "__")


def path_for(namespace: str, key: str) -> Path:
    d = CACHE_DIR / namespace
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{_safe_key(key)}.json"


def load(namespace: str, key: str):
    p = path_for(namespace, key)
    if not p.exists():
        return None
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return None


def save(namespace: str, key: str, value) -> None:
    p = path_for(namespace, key)
    tmp = p.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(value, f)
    tmp.replace(p)


def exists(namespace: str, key: str) -> bool:
    return path_for(namespace, key).exists()
