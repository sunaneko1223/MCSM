"""統合版公式(BDS)のアドオン: リソースパックとビヘイビアーパック。

- パックは サーバーのフォルダ/resource_packs・behavior_packs に置く(1パック1フォルダ、manifest.json がある)
- ワールドで使うものは worlds/<ワールド>/world_resource_packs.json・world_behavior_packs.json に
  [{"pack_id": uuid, "version": [x, y, z]}] で書く(ここにあるものが「有効」)
- .mcpack は1つのパック、.mcaddon は複数のパック(中に .mcpack が入っていることもある)。どちらも zip
- BDS に最初から入っているパック(vanilla・chemistry など)は一覧に出さない
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import zipfile
from pathlib import Path

TYPES = {"resource": "resource_packs", "behavior": "behavior_packs"}
WORLD_FILE = {"resource": "world_resource_packs.json", "behavior": "world_behavior_packs.json"}
EXTS = (".mcpack", ".mcaddon", ".zip")
MAX_FILES = 20000
MAX_BYTES = 2 * 1024**3  # 展開して 2GB まで(壊れた・悪意のある zip 対策)


class PackError(Exception):
    pass


def _builtin(folder: str) -> bool:
    """BDS に最初から入っているパック。"""
    f = folder.lower()
    return f.startswith(("vanilla", "experimental", "chemistry", "editor", "server_editor", "server_library"))


def _loads(text: str):
    """manifest.json は // や /* */ のコメント・最後のカンマがあることがある。"""
    try:
        return json.loads(text)
    except ValueError:
        pass
    out, i, n, in_str = [], 0, len(text), False
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 1
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
            out.append(c)
        elif text.startswith("//", i):
            while i < n and text[i] != "\n":
                i += 1
            continue
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        else:
            out.append(c)
        i += 1
    cleaned = re.sub(r",(\s*[}\]])", r"\1", "".join(out))
    return json.loads(cleaned)


def _ver(v) -> list[int]:
    if isinstance(v, list):
        try:
            return [int(x) for x in v[:3]] + [0] * (3 - len(v[:3]))
        except (TypeError, ValueError):
            return [0, 0, 0]
    if isinstance(v, str):
        nums = re.findall(r"\d+", v.split("-")[0])
        return ([int(x) for x in nums[:3]] + [0, 0, 0])[:3]
    return [0, 0, 0]


def _lang(pack: Path) -> dict[str, str]:
    """「pack.name」のような訳のキーを読むための texts/*.lang(日本語があれば日本語)。"""
    for name in ("ja_JP.lang", "en_US.lang"):
        p = pack / "texts" / name
        try:
            out = {}
            for line in p.read_text(encoding="utf-8-sig", errors="replace").splitlines():
                k, sep, v = line.partition("=")
                if sep and not k.startswith("#"):
                    out[k.strip()] = v.split("\t#")[0].strip()
            return out
        except OSError:
            continue
    return {}


def read_manifest(pack: Path) -> dict | None:
    """{uuid, version, name, description, kind(resource/behavior), warn} か None。"""
    try:
        m = _loads((pack / "manifest.json").read_text(encoding="utf-8-sig", errors="replace"))
    except (OSError, ValueError):
        return None
    if not isinstance(m, dict) or not isinstance(m.get("header"), dict):
        return None
    h = m["header"]
    uuid = str(h.get("uuid") or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", uuid):
        return None
    types = {str(x.get("type", "")).lower() for x in m.get("modules") or [] if isinstance(x, dict)}
    if "resources" in types:
        kind = "resource"
    elif types & {"data", "script", "client_data", "javascript"}:
        kind = "behavior"
    else:
        return None
    lang = _lang(pack)
    name = str(h.get("name") or pack.name)
    desc = str(h.get("description") or "")
    name, desc = lang.get(name, name), lang.get(desc, desc)
    # スクリプトがベータ版の API(@minecraft/server の …-beta)を使うものは、ワールドの実験的機能がいる
    warn = ""
    for d in m.get("dependencies") or []:
        if isinstance(d, dict) and str(d.get("module_name", "")).startswith("@minecraft/") and "beta" in str(d.get("version", "")):
            warn = "実験的機能(ベータ API)が必要"
    if isinstance(m.get("capabilities"), list) and "experimental_custom_ui" in m["capabilities"]:
        warn = warn or "実験的機能が必要"
    return {
        "uuid": uuid,
        "version": _ver(h.get("version")),
        "name": re.sub(r"§.", "", name).strip() or pack.name,  # §a などの色の記号は消す
        "description": re.sub(r"§.", "", desc).strip(),
        "kind": kind,
        "warn": warn,
    }


def _dir_size(p: Path) -> int:
    total = 0
    for root, _dirs, files in os.walk(p):
        for f in files:
            try:
                total += (Path(root) / f).stat().st_size
            except OSError:
                pass
    return total


def _world_entries(world: Path | None, kind: str) -> list[dict]:
    if world is None:
        return []
    try:
        data = json.loads((world / WORLD_FILE[kind]).read_text(encoding="utf-8-sig"))
        return [d for d in data if isinstance(d, dict)] if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _write_world(world: Path, kind: str, entries: list[dict]) -> None:
    world.mkdir(parents=True, exist_ok=True)
    path = world / WORLD_FILE[kind]
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(entries, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def list_packs(server_dir: Path, world: Path | None) -> dict[str, list[dict]]:
    """{"resource": [...], "behavior": [...]}。各項目は プラグインの一覧と同じ形(file・enabled・name…)+ uuid・warn。"""
    out: dict[str, list[dict]] = {"resource": [], "behavior": []}
    for kind, folder in TYPES.items():
        enabled = {str(e.get("pack_id", "")).lower() for e in _world_entries(world, kind)}
        base = Path(server_dir) / folder
        if not base.is_dir():
            continue
        for p in sorted(base.iterdir(), key=lambda x: x.name.lower()):
            if not p.is_dir() or _builtin(p.name):
                continue
            info = read_manifest(p)
            if info is None:
                continue
            out[kind].append(
                {
                    "file": p.name,
                    "enabled": info["uuid"] in enabled,
                    "size": _dir_size(p),
                    "name": info["name"],
                    "version": ".".join(map(str, info["version"])),
                    "description": info["description"] + (f" ・ ⚠ {info['warn']}" if info["warn"] else ""),
                    "authors": [],
                    "readable": True,
                    "uuid": info["uuid"],
                    "warn": info["warn"],
                }
            )
    return out


def _pack_dir(server_dir: Path, kind: str, folder: str) -> Path:
    if kind not in TYPES:
        raise PackError("パックの種類が正しくありません")
    if not folder or folder in (".", "..") or "/" in folder or "\\" in folder or _builtin(folder):
        raise PackError("パックが見つかりません")
    p = Path(server_dir) / TYPES[kind] / folder
    if not p.is_dir():
        raise PackError("パックが見つかりません")
    return p


def set_enabled(server_dir: Path, world: Path, kind: str, folder: str, enabled: bool) -> None:
    info = read_manifest(_pack_dir(server_dir, kind, folder))
    if info is None:
        raise PackError("manifest.json を読めませんでした")
    entries = [e for e in _world_entries(world, kind) if str(e.get("pack_id", "")).lower() != info["uuid"]]
    if enabled:
        entries.append({"pack_id": info["uuid"], "version": info["version"]})
    _write_world(world, kind, entries)


def remove(server_dir: Path, world: Path | None, kind: str, folder: str) -> Path:
    """ワールドからも外す。消すフォルダを返す(ごみ箱に送るのは呼ぶ側)。"""
    p = _pack_dir(server_dir, kind, folder)
    info = read_manifest(p)
    if world is not None and info is not None:
        entries = _world_entries(world, kind)
        keep = [e for e in entries if str(e.get("pack_id", "")).lower() != info["uuid"]]
        if len(keep) != len(entries):
            _write_world(world, kind, keep)
    return p


def _extract(zpath: Path, dest: Path) -> None:
    try:
        with zipfile.ZipFile(zpath) as z:
            infos = z.infolist()
            if len(infos) > MAX_FILES or sum(i.file_size for i in infos) > MAX_BYTES:
                raise PackError("ファイルが大きすぎます")
            root = dest.resolve()
            for i in infos:
                name = i.filename.replace("\\", "/")
                target = (dest / name).resolve()
                if not str(target).startswith(str(root) + os.sep) and target != root:
                    raise PackError("ファイルの中身が正しくありません(フォルダの外を指しています)")
                if i.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with z.open(i) as src, open(target, "wb") as out:
                    shutil.copyfileobj(src, out)
    except zipfile.BadZipFile as e:
        raise PackError(f"{zpath.name} が壊れています(zip として読めません)") from e


def _find_packs(root: Path, depth: int = 0) -> list[Path]:
    """manifest.json のあるフォルダ。中に .mcpack があれば、それも開く(1段まで)。"""
    found: list[Path] = []
    for dirpath, dirs, files in os.walk(root):
        d = Path(dirpath)
        if "manifest.json" in files and read_manifest(d):
            found.append(d)
            dirs[:] = []  # パックの中のサブフォルダは見ない
            continue
        if depth == 0:
            for f in files:
                if f.lower().endswith((".mcpack", ".zip")):
                    sub = d / (f + ".dir")
                    sub.mkdir()
                    _extract(d / f, sub)
                    found += _find_packs(sub, 1)
    return found


def _folder_name(info: dict) -> str:
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", info["name"]).strip(" .") or "pack"
    return f"{base[:40]} ({info['uuid'][:8]})"


def install(server_dir: Path, world: Path, src: Path) -> list[dict]:
    """.mcpack / .mcaddon / .zip を入れて、ワールドで有効にする。同じ uuid のパックは入れ替える(更新)。

    入れたものの一覧 [{name, kind, folder, updated}] を返す。
    """
    src = Path(src)
    if src.suffix.lower() not in EXTS or not src.is_file():
        raise PackError(".mcpack・.mcaddon・.zip のファイルを選んでください")
    with tempfile.TemporaryDirectory(
        prefix="mcsm-pack-", dir=Path(server_dir) / ".manager" if (Path(server_dir) / ".manager").is_dir() else None
    ) as tmp:
        t = Path(tmp) / "x"
        t.mkdir()
        _extract(src, t)
        packs = _find_packs(t)
        if not packs:
            raise PackError("リソースパック・ビヘイビアーパックが見つかりませんでした(manifest.json がありません)")
        done = []
        for p in packs:
            info = read_manifest(p)
            assert info is not None
            base = Path(server_dir) / TYPES[info["kind"]]
            base.mkdir(parents=True, exist_ok=True)
            updated = False
            for old in base.iterdir() if base.is_dir() else []:  # 同じ uuid の古い版を消す
                if old.is_dir() and not _builtin(old.name):
                    oi = read_manifest(old)
                    if oi and oi["uuid"] == info["uuid"]:
                        shutil.rmtree(old)
                        updated = True
            dest = base / _folder_name(info)
            if dest.exists():
                shutil.rmtree(dest)
            shutil.move(str(p), str(dest))
            set_enabled(server_dir, world, info["kind"], dest.name, True)
            done.append({"name": info["name"], "kind": info["kind"], "folder": dest.name, "updated": updated})
    return done
