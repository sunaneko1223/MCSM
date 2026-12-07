"""プラグインの検索と、バージョンに合う版の選択(設計書 15-3)。Modrinth API v2 / Hangar API v1。

応答の形が想定と違っても落ちないよう、読み取りはすべて防御的に行う。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path
from urllib.parse import quote

import httpx

from .sources import TIMEOUT, USER_AGENT

MODRINTH_API = os.environ.get("MCSM_MODRINTH_API", "https://api.modrinth.com/v2")
HANGAR_API = os.environ.get("MCSM_HANGAR_API", "https://hangar.papermc.io/api/v1")
# Poggit(PocketMine のプラグイン)は今は GitHub の保管庫だけ。ファイルの一覧(Git のツリー)に各ファイルのハッシュがある
POGGIT_TREE = os.environ.get("MCSM_POGGIT_TREE", "https://api.github.com/repos/poggit/release-archive/git/trees/master?recursive=1")
POGGIT_RAW = os.environ.get("MCSM_POGGIT_RAW", "https://raw.githubusercontent.com/poggit/release-archive/master")
POGGIT_PAGE = "https://github.com/poggit/release-archive/tree/master"
MODRINTH_LOADERS = ["paper", "spigot", "bukkit"]  # Paper で動くもの
PAGE = 20
_SAFE_ID = re.compile(r"^[A-Za-z0-9_.\-]{1,100}$")


class MarketError(Exception):
    pass


@dataclass
class Project:
    source: str
    id: str
    slug: str
    title: str
    description: str
    author: str
    downloads: int
    icon_url: str | None
    page_url: str

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Release:
    """入れられる1つの版。"""

    source: str
    project_id: str
    version: str
    stable: bool
    file_url: str | None
    filename: str | None
    sha1: str | None = None
    sha256: str | None = None
    sha512: str | None = None
    external_url: str | None = None  # ハッシュで確認できない外部ファイル(自動では入れない)
    dependencies: list[dict] = field(default_factory=list)  # [{source, id, title, required}]
    git_sha1: str | None = None  # Git のハッシュ(Poggit の保管庫)。sha1("blob <大きさ>\0" + 中身)

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def installable(self) -> bool:
        return bool(self.file_url and self.filename and (self.sha1 or self.sha256 or self.sha512 or self.git_sha1))


def _get(url: str, params: dict | None = None):
    try:
        with httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT, follow_redirects=True) as c:
            r = c.get(url, params=params)
    except httpx.HTTPError as e:
        raise MarketError("検索先に接続できませんでした。ネット接続を確認してください。") from e
    if r.status_code == 429:
        raise MarketError("検索の回数が多すぎます。少し時間をおいて試してください。")
    if r.status_code == 404:
        raise MarketError("見つかりませんでした。")
    if r.status_code >= 400:
        raise MarketError(f"検索先がエラーを返しました(HTTP {r.status_code})。時間をおいて試してください。")
    try:
        return r.json()
    except ValueError as e:
        raise MarketError("検索先の応答を読めませんでした。") from e


def _check_id(pid: str) -> str:
    if not _SAFE_ID.match(pid or ""):
        raise MarketError("プラグインの指定が正しくありません")
    return pid


def _safe_filename(name: str | None) -> str | None:
    if not name or "/" in name or "\\" in name:
        return None  # パスを含む名前は怪しいので使わない
    if not name.lower().endswith(".jar") or any(c in name for c in ':*?"<>|') or name.startswith("."):
        return None
    return name


# ---------------- Modrinth ----------------
def _loaders(kind) -> list[str]:
    return list(kind.modrinth_loaders) if kind is not None and kind.modrinth_loaders else MODRINTH_LOADERS


def _ptype(kind) -> str:
    return kind.modrinth_type if kind is not None else "plugin"


def modrinth_search(query: str, mc_version: str, sort: str = "downloads", offset: int = 0, kind=None) -> list[Project]:
    facets = [[f"project_type:{_ptype(kind)}"], [f"categories:{x}" for x in _loaders(kind)]]
    if mc_version:
        facets.append([f"versions:{mc_version}"])
    params = {
        "query": query,
        "facets": json.dumps(facets),
        "index": "newest" if sort == "newest" else "downloads",
        "limit": PAGE,
        "offset": offset,
    }
    data = _get(f"{MODRINTH_API}/search", params)
    out = []
    for h in data.get("hits", []) if isinstance(data, dict) else []:
        try:
            out.append(
                Project(
                    "modrinth",
                    str(h["project_id"]),
                    str(h.get("slug") or h["project_id"]),
                    str(h.get("title") or h.get("slug")),
                    str(h.get("description") or ""),
                    str(h.get("author") or ""),
                    int(h.get("downloads") or 0),
                    h.get("icon_url") or None,
                    f"https://modrinth.com/{_ptype(kind)}/{h.get('slug') or h['project_id']}",
                )
            )
        except (KeyError, TypeError, ValueError):
            continue
    return out


def modrinth_releases(project_id: str, mc_version: str, kind=None) -> list[Release]:
    pid = _check_id(project_id)
    params = {"loaders": json.dumps(_loaders(kind))}
    if mc_version:
        params["game_versions"] = json.dumps([mc_version])
    data = _get(f"{MODRINTH_API}/project/{pid}/version", params)
    out = []
    for v in data if isinstance(data, list) else []:
        try:
            files = v.get("files") or []
            f = next((x for x in files if x.get("primary")), files[0] if files else None)
            if not f:
                continue
            deps = [
                {"source": "modrinth", "id": d.get("project_id"), "title": None, "required": d.get("dependency_type") == "required"}
                for d in v.get("dependencies") or []
                if d.get("project_id") and d.get("dependency_type") in ("required", "optional")
            ]
            hashes = f.get("hashes") or {}
            out.append(
                Release(
                    "modrinth",
                    pid,
                    str(v.get("version_number") or v.get("name") or "?"),
                    v.get("version_type") == "release",
                    f.get("url"),
                    _safe_filename(f.get("filename")),
                    sha1=hashes.get("sha1"),
                    sha512=hashes.get("sha512"),
                    dependencies=deps,
                )
            )
        except (AttributeError, TypeError):
            continue
    return out


def modrinth_titles(ids: list[str]) -> dict[str, str]:
    ids = [i for i in ids if _SAFE_ID.match(i or "")]
    if not ids:
        return {}
    data = _get(f"{MODRINTH_API}/projects", {"ids": json.dumps(ids)})
    return {p["id"]: p.get("title") or p["id"] for p in data if isinstance(p, dict) and "id" in p} if isinstance(data, list) else {}


# ---------------- Hangar ----------------
def _platform(kind) -> str:
    if kind is None:
        return "PAPER"
    if not kind.hangar_platform:
        raise MarketError(f"{kind.label} のサーバーでは Hangar を使えません。Modrinth で探してください。")
    return kind.hangar_platform


def hangar_search(query: str, mc_version: str, sort: str = "downloads", offset: int = 0, kind=None) -> list[Project]:
    order = "-newest" if sort == "newest" else "-downloads"
    params = {"q": query, "platform": _platform(kind), "limit": PAGE, "offset": offset, "sort": order}
    if mc_version:
        params["version"] = mc_version
    data = _get(f"{HANGAR_API}/projects", params)
    out = []
    for p in data.get("result", []) if isinstance(data, dict) else []:
        try:
            ns = p.get("namespace") or {}
            slug = str(ns.get("slug") or p["name"])
            owner = str(ns.get("owner") or "")
            out.append(
                Project(
                    "hangar",
                    slug,
                    slug,
                    str(p.get("name") or slug),
                    str(p.get("description") or ""),
                    owner,
                    int((p.get("stats") or {}).get("downloads") or 0),
                    p.get("avatarUrl") or None,
                    f"https://hangar.papermc.io/{owner}/{slug}" if owner else f"https://hangar.papermc.io/search?query={slug}",
                )
            )
        except (KeyError, TypeError, ValueError):
            continue
    return out


def hangar_releases(slug: str, mc_version: str, kind=None) -> list[Release]:
    sid = _check_id(slug)
    plat = _platform(kind)
    params = {"platform": plat, "limit": 25, "offset": 0}
    if mc_version:
        params["platformVersion"] = mc_version
    data = _get(f"{HANGAR_API}/projects/{sid}/versions", params)
    out = []
    for v in data.get("result", []) if isinstance(data, dict) else []:
        try:
            dl = (v.get("downloads") or {}).get(plat) or {}
            fi = dl.get("fileInfo") or {}
            deps = [
                {"source": "hangar", "id": d.get("name"), "title": d.get("name"), "required": bool(d.get("required"))}
                for d in ((v.get("pluginDependencies") or {}).get(plat) or [])
                if d.get("name")
            ]
            channel = str(((v.get("channel") or {}).get("name")) or "")
            out.append(
                Release(
                    "hangar",
                    sid,
                    str(v.get("name") or "?"),
                    channel.lower() == "release",
                    dl.get("downloadUrl"),
                    _safe_filename(fi.get("name")),
                    sha256=fi.get("sha256Hash"),
                    external_url=dl.get("externalUrl"),
                    dependencies=deps,
                )
            )
        except (AttributeError, TypeError):
            continue
    return out


# ---------------- まとめ ----------------
# ---------------- Poggit(保管庫) ----------------
_POGGIT: dict = {"at": 0.0, "plugins": {}}
_POGGIT_INFO: dict[str, dict] = {}
_POGGIT_LOCK = threading.Lock()
_POGGIT_TTL = 12 * 3600
_POGGIT_SAFE = re.compile(r"^[A-Za-z0-9_.\-]{1,100}/[A-Za-z0-9_.\-]{1,100}$")


def _vkey(v: str) -> list:
    return [(0, int(x)) if x.isdigit() else (1, x) for x in re.split(r"[.\-]", v)]


def poggit_index() -> dict[str, dict]:
    """{"作者/名前": {"author", "name", "versions": {版: {"path", "sha", "size"}}}}。12時間はメモリに置いて使い回す。"""
    with _POGGIT_LOCK:
        if _POGGIT["plugins"] and time.time() - _POGGIT["at"] < _POGGIT_TTL:
            return _POGGIT["plugins"]
        d = _get(POGGIT_TREE)
        tree = d.get("tree") if isinstance(d, dict) else None
        if not isinstance(tree, list):
            raise MarketError("Poggit の保管庫の一覧を読めませんでした。")
        plugins: dict[str, dict] = {}
        for e in tree:
            if not isinstance(e, dict) or e.get("type") != "blob":
                continue
            parts = str(e.get("path", "")).split("/")
            if len(parts) != 4 or not parts[3].lower().endswith(".phar"):
                continue
            author, name, ver, fname = parts
            pid = f"{author}/{name}"
            if not _POGGIT_SAFE.match(pid):
                continue
            pl = plugins.setdefault(pid, {"author": author, "name": name, "versions": {}})
            pl["versions"][ver] = {"path": "/".join(parts), "sha": str(e.get("sha", "")), "size": e.get("size"), "file": fname}
        if not plugins:
            raise MarketError("Poggit の保管庫にプラグインが見つかりませんでした。")
        _POGGIT.update(at=time.time(), plugins=plugins)
        return plugins


def _poggit_info(pid: str, ver: str) -> dict:
    key = f"{pid}/{ver}"
    if key not in _POGGIT_INFO:
        try:
            d = _get(f"{POGGIT_RAW}/{quote(pid)}/{quote(ver)}/info.json")
            _POGGIT_INFO[key] = d if isinstance(d, dict) else {}
        except MarketError:
            return {}
    return _POGGIT_INFO[key]


def _latest(pl: dict) -> str:
    return max(pl["versions"], key=_vkey)


def _compatible(info: dict, server_ver: str) -> bool:
    """PocketMine は同じ大きい番号(5.x)なら動く。API の範囲の始まりの番号で見る。"""
    major = server_ver.split(".")[0] if server_ver else ""
    if not major:
        return True
    apis = info.get("api") if isinstance(info.get("api"), list) else []
    if not apis:
        return True
    return any(isinstance(a, dict) and str(a.get("from", "")).split(".")[0] == major for a in apis)


def poggit_search(query: str, server_ver: str, sort: str = "downloads", offset: int = 0, kind=None) -> list[Project]:
    plugins = poggit_index()
    q = query.strip().lower()
    hits = [(pid, pl) for pid, pl in plugins.items() if not q or q in pl["name"].lower() or q in pl["author"].lower()]
    # 名前がぴったり → 前が合う → 含む の順。人気順は、上位60件の情報を読んでダウンロード数で並べる
    hits.sort(key=lambda x: (x[1]["name"].lower() != q, not x[1]["name"].lower().startswith(q), x[1]["name"].lower()))
    hits = hits[:60] if sort == "downloads" else hits
    page = hits if sort == "downloads" else hits[offset : offset + PAGE]
    with ThreadPoolExecutor(8) as ex:
        infos = list(ex.map(lambda h: _poggit_info(h[0], _latest(h[1])), page))
    rows = []
    for (pid, pl), info in zip(page, infos, strict=True):
        rows.append(
            Project(
                "poggit",
                pid,
                pl["name"],
                pl["name"],
                str(info.get("tagline") or ""),
                pl["author"],
                int(info.get("downloads") or 0),
                info.get("icon_url") if isinstance(info.get("icon_url"), str) else None,
                f"{POGGIT_PAGE}/{quote(pid)}",
            )
        )
    if sort == "downloads":
        rows.sort(key=lambda p: -p.downloads)
        rows = rows[offset : offset + PAGE]
    return rows


def poggit_releases(pid: str, server_ver: str, kind=None) -> list[Release]:
    if not _POGGIT_SAFE.match(pid or ""):
        raise MarketError("プラグインの指定が正しくありません")
    pl = poggit_index().get(pid)
    if not pl:
        raise MarketError("見つかりませんでした。")
    vers = sorted(pl["versions"], key=_vkey, reverse=True)[:30]
    with ThreadPoolExecutor(8) as ex:
        infos = list(ex.map(lambda v: _poggit_info(pid, v), vers))
    out = []
    for v, info in zip(vers, infos, strict=True):
        if info.get("is_obsolete") or not _compatible(info, server_ver):
            continue
        f = pl["versions"][v]
        deps = [
            {"source": "poggit", "id": str(dd.get("name", "")), "title": str(dd.get("name", "")), "required": bool(dd.get("isHard", True))}
            for dd in info.get("deps") or []
            if isinstance(dd, dict) and dd.get("name")
        ]
        out.append(
            Release(
                "poggit",
                pid,
                v,
                not info.get("is_pre_release"),
                f"{POGGIT_RAW}/{quote(f['path'])}",
                f["file"] if re.fullmatch(r"[A-Za-z0-9_.\-]{1,150}\.phar", f["file"]) else None,
                dependencies=deps,
                git_sha1=f["sha"] if re.fullmatch(r"[0-9a-f]{40}", f["sha"]) else None,
            )
        )
    return out


def git_blob_sha1(path: Path) -> str:
    h = hashlib.sha1()
    h.update(f"blob {Path(path).stat().st_size}\0".encode())
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def search(source: str, query: str, mc_version: str, sort: str = "downloads", offset: int = 0, kind=None) -> list[Project]:
    if source == "poggit":
        return poggit_search(query, mc_version, sort, offset, kind)
    if source == "modrinth":
        return modrinth_search(query, mc_version, sort, offset, kind)
    if source == "hangar":
        return hangar_search(query, mc_version, sort, offset, kind)
    raise MarketError("対応していない検索先です")


def releases(source: str, project_id: str, mc_version: str, kind=None) -> list[Release]:
    if source == "poggit":
        return poggit_releases(project_id, mc_version, kind)
    if source == "modrinth":
        return modrinth_releases(project_id, mc_version, kind)
    if source == "hangar":
        return hangar_releases(project_id, mc_version, kind)
    raise MarketError("対応していない検索先です")


def pick_best(rels: list[Release]) -> Release | None:
    """おまかせ導入:安定版を優先し、その中でいちばん新しいもの(一覧は新しい順で届く)。"""
    if not rels:
        return None
    stable = [r for r in rels if r.stable]
    return (stable or rels)[0]
