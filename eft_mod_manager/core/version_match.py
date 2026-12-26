"""Forge Mod 版本兼容校验与客户端/服务端归属识别。

Forge API 的 spt_version_constraint 使用 Composer/SemVer 风格约束，实测包含：
  ~5.0.0          → >=5.0.0 且 <5.1.0
  ~4.0.12         → >=4.0.12 且 <4.1.0
  ^5.0.0          → >=5.0.0 且 <6.0.0
  4.1.* || 5.0.*  → 4.1.x 或 5.0.x（Forge 常见写法）
  5.0.x / 4.0.*   → 主版本.次版本通配
  4.1.7           → 精确版本
  >=5.0.0 <5.1.0  → 空格分隔 AND
  * / 空          → 不限制
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from eft_mod_manager.core.forge_api import ForgeVersion, ForgeVersionCompat

_VER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")


def parse_spt_version(text: str) -> tuple[int, int, int] | None:
    m = _VER_RE.search((text or "").strip())
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def matches_constraint(constraint: str, spt_version: str) -> tuple[bool, str]:
    """判断给定 SPT 版本是否满足 Forge 的版本约束，返回 (是否兼容, 说明)。"""
    target = parse_spt_version(spt_version)
    if target is None:
        return False, f"无法识别当前 SPT 版本：{spt_version or '(空)'}"
    expr = (constraint or "").strip()
    if not expr or expr == "*":
        return True, "无版本限制"
    # || 或 | 或逗号分隔 OR；每个分支内部用空格分隔 AND
    or_parts = re.split(r"\s*\|\|?\s*|,\s*", expr)
    for part in or_parts:
        if not part:
            continue
        and_parts = [p for p in part.split() if p]
        if not and_parts:
            continue
        results = [_match_single(p, target) for p in and_parts]
        if all(ok for ok, _ in results):
            return True, f"满足 SPT {expr}（当前 {'.'.join(map(str, target))}）"
    return False, f"要求 SPT {expr}，当前 {spt_version}"


def _match_single(expr: str, target: tuple[int, int, int]) -> tuple[bool, str]:
    # 通配符：* / x / X（如 5.0.*、5.*、4.1.x）
    m = re.fullmatch(r"(?:v)?(\d+)(?:\.(\d+))?(?:\.(\*|x|X))?", expr)
    if m and m.group(3) is not None:
        major = int(m.group(1))
        minor = int(m.group(2)) if m.group(2) is not None else None
        if minor is None:
            return target[0] == major, f"要求 SPT {expr}"
        return target[:2] == (major, minor), f"要求 SPT {expr}"
    m = re.fullmatch(r"(?:\*|x|X)", expr)
    if m:
        return True, "无版本限制"

    m = re.fullmatch(r"(~|\^|>=|<=|>|<|=)?\s*(?:v)?(\d+)\.(\d+)(?:\.(\d+))?", expr)
    if not m:
        return False, f"无法解析版本约束 {expr}"
    op = m.group(1) or "="
    major, minor, patch = int(m.group(2)), int(m.group(3)), int(m.group(4) or 0)
    base = (major, minor, patch)
    if op == "~":
        upper = (major, minor + 1, 0)
        ok = base <= target < upper
    elif op == "^":
        upper = (major + 1, 0, 0)
        ok = base <= target < upper
    elif op == ">=":
        ok = target >= base
    elif op == "<=":
        ok = target <= base
    elif op == ">":
        ok = target > base
    elif op == "<":
        ok = target < base
    else:
        ok = target[:2] == base[:2]
        if m.group(4) is not None:
            ok = target == base
    return ok, f"要求 SPT {expr}，当前 {'.'.join(map(str, target))}"


def sides_from_file_tree(files: Iterable[str]) -> tuple[str, ...]:
    """根据压缩包文件树判断属于客户端、服务端还是双端。"""
    client = server = False
    for raw in files:
        path = raw.replace("\\", "/").lower()
        if "bepinex/plugins" in path or "bepinex/patchers" in path or "bepinex/core" in path:
            client = True
        if "user/mods" in path or "spt_data/server" in path:
            server = True
    if client and server:
        return ("both",)
    if client:
        return ("client",)
    if server:
        return ("server",)
    return ()


def classify_versions(
    versions: Iterable[ForgeVersion],
    spt_version: str,
    *,
    file_trees: dict[int, list[str]] | None = None,
) -> list[ForgeVersionCompat]:
    """为每个版本标记是否与当前 SPT 版本兼容，以及安装端（客户端/服务端/双端）。"""
    out: list[ForgeVersionCompat] = []
    for ver in versions:
        ok, reason = matches_constraint(ver.spt_version_constraint, spt_version)
        sides = sides_from_file_tree((file_trees or {}).get(ver.id, []))
        out.append(ForgeVersionCompat(ver, ok, reason, sides))
    return out


def best_compatible_version(
    versions: Iterable[ForgeVersion], spt_version: str
) -> ForgeVersion | None:
    """返回最新一个兼容当前 SPT 版本的版本（按发布时间倒序）。"""
    for ver in sorted(versions, key=lambda v: v.published_at, reverse=True):
        ok, _ = matches_constraint(ver.spt_version_constraint, spt_version)
        if ok:
            return ver
    return None
