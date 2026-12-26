"""Forge (sp-mod.com) 公开只读 API 客户端。

API 文档：https://sp-mod.com/developers
Base URL：https://sp-mod.com/api/v0（无需认证，约 300 req/min）
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from eft_mod_manager.constants import API_CACHE_TTL, API_USER_AGENT, FORGE_API_BASE


class ForgeApiError(RuntimeError):
    """Forge API 请求失败。"""


@dataclass
class ForgeMod:
    id: int
    name: str
    slug: str = ""
    guid: str | None = None
    teaser: str = ""
    detail_url: str = ""
    category: str = ""
    downloads: int = 0
    fika_compatibility: bool = False
    owner: str = ""

    @classmethod
    def from_dict(cls, data: dict) -> ForgeMod:
        category = data.get("category")
        cat_title = category.get("title", "") if isinstance(category, dict) else ""
        owner = data.get("owner")
        owner_name = owner.get("name", "") if isinstance(owner, dict) else ""
        return cls(
            id=int(data.get("id", 0)),
            name=str(data.get("name") or ""),
            slug=str(data.get("slug") or ""),
            guid=data.get("guid"),
            teaser=str(data.get("teaser") or ""),
            detail_url=str(data.get("detail_url") or ""),
            category=cat_title,
            downloads=int(data.get("downloads") or 0),
            fika_compatibility=bool(data.get("fika_compatibility")),
            owner=owner_name,
        )


@dataclass
class ForgeVersion:
    id: int
    mod_id: int
    version: str
    link: str
    spt_version_constraint: str = ""
    content_length: int | None = None
    published_at: str = ""
    fika_compatibility: str = ""
    builds: list[dict] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict, mod_id: int) -> ForgeVersion:
        return cls(
            id=int(data.get("id", 0)),
            mod_id=mod_id,
            version=str(data.get("version") or ""),
            link=str(data.get("link") or ""),
            spt_version_constraint=str(data.get("spt_version_constraint") or ""),
            content_length=data.get("content_length"),
            published_at=str(data.get("published_at") or ""),
            fika_compatibility=str(data.get("fika_compatibility") or ""),
            builds=[b for b in data.get("builds", []) if isinstance(b, dict)],
        )


@dataclass
class ForgeVersionCompat:
    version: ForgeVersion
    compatible: bool
    reason: str = ""
    sides: tuple[str, ...] = ()  # client / server / both


_CACHE: dict[str, tuple[float, object]] = {}


def _clear_cache() -> None:
    _CACHE.clear()


def _http_get_json(path: str, *, use_cache: bool = True) -> object:
    url = path if path.startswith("http") else f"{FORGE_API_BASE}{path}"
    now = time.monotonic()
    if use_cache and url in _CACHE:
        expires, payload = _CACHE[url]
        if now < expires:
            return payload
    request = urllib.request.Request(
        url,
        headers={"User-Agent": API_USER_AGENT, "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=25) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        raise ForgeApiError(f"Forge API 返回 HTTP {exc.code}：{url}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ForgeApiError(f"无法连接 Forge API：{exc}") from exc
    try:
        payload = json.loads(raw)
    except ValueError as exc:
        raise ForgeApiError(f"Forge API 返回非 JSON 内容：{url}") from exc
    if isinstance(payload, dict) and payload.get("success") is False:
        raise ForgeApiError(f"Forge API 请求失败：{payload.get('message') or url}")
    if use_cache:
        _CACHE[url] = (now + API_CACHE_TTL, payload)
    return payload


def _unwrap_list(payload: object) -> list[dict]:
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if isinstance(payload, dict):
        data = payload.get("data")
        if isinstance(data, list):
            return [x for x in data if isinstance(x, dict)]
    return []


def search_mods(query: str = "", *, per_page: int = 50, page: int = 1, use_cache: bool = True) -> tuple[list[ForgeMod], int]:
    params = {"per_page": max(1, min(100, per_page)), "page": max(1, page)}
    if query.strip():
        params["query"] = query.strip()
    payload = _http_get_json(f"/mods?{urllib.parse.urlencode(params)}", use_cache=use_cache)
    items = _unwrap_list(payload)
    total = 0
    if isinstance(payload, dict) and isinstance(payload.get("meta"), dict):
        total = int(payload["meta"].get("total") or 0)
    return [ForgeMod.from_dict(x) for x in items], total


def get_mod(mod_id: int, *, use_cache: bool = True) -> ForgeMod:
    payload = _http_get_json(f"/mod/{int(mod_id)}", use_cache=use_cache)
    data = payload.get("data", payload) if isinstance(payload, dict) else {}
    if not isinstance(data, dict):
        raise ForgeApiError(f"Forge 未找到 Mod {mod_id}")
    return ForgeMod.from_dict(data)


def get_mod_versions(mod_id: int, *, use_cache: bool = True) -> list[ForgeVersion]:
    payload = _http_get_json(f"/mod/{int(mod_id)}/versions", use_cache=use_cache)
    versions = [ForgeVersion.from_dict(x, int(mod_id)) for x in _unwrap_list(payload)]
    return sorted(versions, key=lambda v: v.published_at, reverse=True)


def get_version_file_tree(mod_id: int, version_id: int, *, use_cache: bool = True) -> list[str]:
    """返回该版本压缩包内的文件清单（用于判断客户端/服务端归属与安装路径）。"""
    payload = _http_get_json(
        f"/mod/{int(mod_id)}/versions/{int(version_id)}/file-tree", use_cache=use_cache
    )
    data = payload.get("data", payload) if isinstance(payload, dict) else {}
    if not isinstance(data, dict):
        return []
    return [str(f) for f in data.get("files", []) if isinstance(f, str)]
