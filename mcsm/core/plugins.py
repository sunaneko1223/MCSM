"""入っているプラグイン/Modの管理(設計書 15-3)。plugins(Modのサーバーは mods)フォルダの jar を扱う。"""

from __future__ import annotations

import os
import re
import shutil
import zipfile
from pathlib import Path

DISABLED = ".jar.disabled"
_SAFE_FILE = re.compile(r"^[^\\/:*?\"<>|\x00-\x1f]{1,200}$")


class PluginError(Exception):
    pass


def plugins_dir(server_dir: Path, which: str | None = None) -> Path:
    """プラグイン/Modの置き場所。Fabric などは mods、それ以外は plugins。ハイブリッドの Mod 側は which="mods"。"""
    from .servertypes import kind_of

    if which == "mods":
        return Path(server_dir) / "mods"
    return Path(server_dir) / (kind_of(Path(server_dir)).addon_dir or "plugins")


def _phar_info(p: Path) -> dict:
    """phar は中身を読まず、ファイル名(Poggit の「名前_1.2.3.phar」)から名前とバージョンを取る。"""
    stem = p.name
    for suf in (".disabled", ".phar"):
        if stem.lower().endswith(suf):
            stem = stem[: -len(suf)]
    m = re.match(r"^(.+?)[_\-]v?(\d[\w.\-]*)$", stem)
    name, ver = (m.group(1), m.group(2)) if m else (stem, None)
    return {"name": name, "version": ver, "description": None, "authors": [], "readable": True}


def addon_ext(server_dir: Path, which: str | None = None) -> str:
    """プラグインのファイルの拡張子(ふつうは .jar、PocketMine は .phar)。"""
    from .servertypes import kind_of

    if which == "mods":
        return ".jar"

    return kind_of(Path(server_dir)).addon_ext


def _parse_yml(text: str) -> dict:
    """plugin.yml の最上位の「key: 値」だけを読む簡易パーサ(PyYAML不要)。"""
    out: dict = {}
    lines = text.replace("\r\n", "\n").split("\n")
    i = 0
    while i < len(lines):
        ln = lines[i]
        i += 1
        if not ln or ln[0] in " \t#-":
            continue
        m = re.match(r"^([A-Za-z0-9_-]+):\s*(.*)$", ln)
        if not m:
            continue
        key, val = m.group(1), m.group(2).strip()
        if val.startswith("[") and val.endswith("]"):
            out[key] = [v.strip().strip("'\"") for v in val[1:-1].split(",") if v.strip()]
        elif val == "":
            items = []
            while i < len(lines) and re.match(r"^\s+-\s*", lines[i]):
                items.append(re.sub(r"^\s+-\s*", "", lines[i]).strip().strip("'\""))
                i += 1
            if items:
                out[key] = items
        else:
            if "#" in val and not val.startswith(("'", '"')):
                val = val.split(" #", 1)[0].strip()
            out[key] = val.strip("'\"")
    return out


def read_info(jar: Path) -> dict:
    """jar の中の plugin.yml / paper-plugin.yml を読む。読めなければ空の情報(P1)。"""
    info = {"name": None, "version": None, "description": None, "authors": [], "readable": False}
    try:
        with zipfile.ZipFile(jar) as zf:
            names = set(zf.namelist())
            for js in ("fabric.mod.json", "velocity-plugin.json"):  # Fabric の Mod / Velocity のプラグイン
                if js in names and not info["readable"]:
                    import json

                    try:
                        data = json.loads(zf.read(js).decode("utf-8", errors="replace"))
                    except ValueError:
                        continue
                    authors = data.get("authors") or []
                    authors = [a.get("name", "") if isinstance(a, dict) else str(a) for a in authors] if isinstance(authors, list) else []
                    info.update(
                        name=data.get("name") or data.get("id"),
                        version=str(data["version"]) if data.get("version") is not None else None,
                        description=data.get("description"),
                        authors=[a for a in authors if a],
                        readable=bool(data.get("name") or data.get("id")),
                    )
            if not info["readable"] and "quilt.mod.json" in names:  # Quilt の Mod
                import json

                try:
                    q = json.loads(zf.read("quilt.mod.json").decode("utf-8", errors="replace")).get("quilt_loader") or {}
                except ValueError:
                    q = {}
                meta = q.get("metadata") or {}
                contrib = meta.get("contributors") or {}
                info.update(
                    name=meta.get("name") or q.get("id"),
                    version=str(q["version"]) if q.get("version") is not None else None,
                    description=meta.get("description"),
                    authors=list(contrib) if isinstance(contrib, dict) else [],
                    readable=bool(meta.get("name") or q.get("id")),
                )
            for toml_name in ("META-INF/neoforge.mods.toml", "META-INF/mods.toml"):  # NeoForge・Forge の Mod
                if info["readable"] or toml_name not in names:
                    continue
                import tomllib

                try:
                    t = tomllib.loads(zf.read(toml_name).decode("utf-8", errors="replace"))
                except (tomllib.TOMLDecodeError, ValueError):
                    continue
                mod = (t.get("mods") or [{}])[0] if isinstance(t.get("mods"), list) else {}
                ver = str(mod.get("version") or "")
                if ver.startswith("${"):  # ビルド時に埋める印のまま(MANIFEST にある)
                    ver = ""
                authors = mod.get("authors") or t.get("authors") or ""
                info.update(
                    name=mod.get("displayName") or mod.get("modId"),
                    version=ver or None,
                    description=str(mod.get("description") or "").strip() or None,
                    authors=[a.strip() for a in str(authors).split(",") if a.strip()],
                    readable=bool(mod.get("displayName") or mod.get("modId")),
                )
            for yml in ("paper-plugin.yml", "plugin.yml", "bungee.yml"):
                if info["readable"]:
                    break
                if yml in names:
                    data = _parse_yml(zf.read(yml).decode("utf-8", errors="replace"))
                    authors = data.get("authors") or ([data["author"]] if data.get("author") else [])
                    info.update(
                        name=data.get("name"),
                        version=str(data.get("version")) if data.get("version") is not None else None,
                        description=data.get("description"),
                        authors=authors if isinstance(authors, list) else [str(authors)],
                        readable=bool(data.get("name")),
                    )
                    break
    except (zipfile.BadZipFile, OSError, KeyError):
        pass
    return info


def list_plugins(server_dir: Path, which: str | None = None) -> list[dict]:
    d = plugins_dir(server_dir, which)
    if not d.is_dir():
        return []
    ext = addon_ext(server_dir, which)
    out = []
    for p in sorted(d.iterdir(), key=lambda x: x.name.lower()):
        if not p.is_file():
            continue
        if p.name.lower().endswith(ext):
            enabled = True
        elif p.name.lower().endswith(ext + ".disabled"):
            enabled = False
        else:
            continue
        info = read_info(p) if ext == ".jar" else _phar_info(p)
        out.append({"file": p.name, "enabled": enabled, "size": p.stat().st_size, **info})
    return out


def _file(server_dir: Path, file: str, which: str | None = None) -> Path:
    if not _SAFE_FILE.match(file or "") or file in (".", ".."):
        raise PluginError("ファイル名が正しくありません")
    p = plugins_dir(server_dir, which) / file
    if not p.is_file():
        raise PluginError("そのプラグインは見つかりません")
    return p


def set_enabled(server_dir: Path, file: str, enabled: bool, which: str | None = None) -> str:
    p = _file(server_dir, file, which)
    ext = addon_ext(server_dir, which)
    if enabled and p.name.lower().endswith(ext + ".disabled"):
        new = p.with_name(p.name[: -len(".disabled")])
    elif not enabled and p.name.lower().endswith(ext):
        new = p.with_name(p.name + ".disabled")
    else:
        return p.name
    if new.exists():
        raise PluginError(f"{new.name} がすでにあります")
    os.replace(p, new)
    return new.name


def installed_names(server_dir: Path, which: str | None = None) -> set[str]:
    return {(i["name"] or "").lower() for i in list_plugins(server_dir, which) if i["name"]}


def add_from_file(server_dir: Path, src: Path, which: str | None = None) -> dict:
    src = Path(src)
    ext = addon_ext(server_dir, which)
    if src.suffix.lower() != ext or not src.is_file():
        raise PluginError(f"{ext[1:]}ファイルを選んでください")
    if ext == ".phar":
        info = {"name": None, "readable": True}  # phar は形式がいくつかあるので、中身は見ない
    else:
        try:
            with zipfile.ZipFile(src) as zf:
                zf.namelist()
        except zipfile.BadZipFile as e:
            raise PluginError("jarファイルが壊れています") from e
        info = read_info(src)
    if info["name"] and info["name"].lower() in installed_names(server_dir, which):
        raise PluginError(f"「{info['name']}」はすでに入っています。古い方を削除してから追加してください")
    d = plugins_dir(server_dir, which)
    d.mkdir(parents=True, exist_ok=True)
    dest = d / src.name
    if dest.exists() or (d / (src.name + ".disabled")).exists():
        raise PluginError(f"{src.name} がすでにあります")
    tmp = dest.with_name(dest.name + ".part")
    shutil.copy2(src, tmp)
    os.replace(tmp, dest)
    return {"file": dest.name, "warning": None if info["readable"] else "plugin.yml が見つかりません。プラグインではないかもしれません"}
