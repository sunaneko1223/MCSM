"""サーバーjarの取得元(Mojang / PaperMC Fill v3)。設計書 13-3。

URLは自分で組み立てず、各サービスの応答に含まれるものを使う。
テスト用に、取得元のURLは環境変数で差し替えられる。
"""

from __future__ import annotations

import os
import re
import threading
from dataclasses import dataclass
from pathlib import Path

import httpx

from ..version import __version__

MOJANG_MANIFEST = os.environ.get("MCSM_MOJANG_MANIFEST", "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json")
PAPER_API = os.environ.get("MCSM_PAPER_API", "https://fill.papermc.io/v3")
# PaperMCは「ソフト名/版 (連絡先)」形式のUser-Agentを求めている
USER_AGENT = f"MCSM/{__version__} (+https://github.com/sunaneko1223/MCSM)"
TIMEOUT = 30.0

PURPUR_API = os.environ.get("MCSM_PURPUR_API", "https://api.purpurmc.org/v2/purpur")
FABRIC_META = os.environ.get("MCSM_FABRIC_META", "https://meta.fabricmc.net/v2")
LEGACY_FABRIC_META = os.environ.get("MCSM_LEGACY_FABRIC_META", "https://meta.legacyfabric.net/v2")
SPIGOT_HUB = os.environ.get("MCSM_SPIGOT_HUB", "https://hub.spigotmc.org")
GETBUKKIT = os.environ.get("MCSM_GETBUKKIT", "https://download.getbukkit.org")
SERVER_TYPES = (
    "paper",
    "vanilla",
    "purpur",
    "spigot",
    "craftbukkit",
    "fabric",
    "legacy_fabric",
    "forge",
    "neoforge",
    "quilt",
    "mohist",
    "arclight",
    "velocity",
    "bungeecord",
    "bds",
    "pocketmine",
    "powernukkitx",
    "waterdogpe",
)
# ---- 統合版 ----
# 統合版公式(BDS)のダウンロード先の一覧(minecraft.net のダウンロードページが使っているもの)
BDS_LINKS = os.environ.get("MCSM_BDS_LINKS", "https://net-secondary.web.minecraft-services.net/api/v1.0/download/links")
# 古いバージョンは、番号入りの決まったアドレスに残っている
BDS_BIN = os.environ.get("MCSM_BDS_BIN", "https://www.minecraft.net/bedrockdedicatedserver")
GITHUB_API = os.environ.get("MCSM_GITHUB_API", "https://api.github.com")
PMMP_REPO = "pmmp/PocketMine-MP"
PHP_REPO = "pmmp/PHP-Binaries"
PNX_REPO = "PowerNukkitX/PowerNukkitX"
WATERDOG_REPO = "WaterdogPE/WaterdogPE"
BDS_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(?:\.\d+)?$")
FORGE_MAVEN = os.environ.get("MCSM_FORGE_MAVEN", "https://maven.minecraftforge.net")
FORGE_PROMOS = os.environ.get("MCSM_FORGE_PROMOS", "https://files.minecraftforge.net/net/minecraftforge/forge/promotions_slim.json")
NEOFORGE_MAVEN = os.environ.get("MCSM_NEOFORGE_MAVEN", "https://maven.neoforged.net/releases")
QUILT_META = os.environ.get("MCSM_QUILT_META", "https://meta.quiltmc.org/v3")
MOHIST_API = os.environ.get("MCSM_MOHIST_API", "https://api.mohistmc.com/project/mohist")
ARCLIGHT_API = os.environ.get("MCSM_ARCLIGHT_API", "https://files.hypoglycemia.icu/v1/files/arclight")
ARCLIGHT_LOADERS = ("neoforge", "forge", "fabric")  # 選ぶ順(はじめに選ばれるもの)


class SourceError(Exception):
    """取得元から情報を得られなかった(日本語のメッセージ付き)。"""


@dataclass(frozen=True)
class VersionEntry:
    id: str
    stable: bool  # 正式版ならTrue(スナップショット・プレリリースはFalse)


@dataclass(frozen=True)
class JarInfo:
    url: str
    file_name: str
    sha1: str | None = None
    sha256: str | None = None
    size: int | None = None
    build: int | None = None
    md5: str | None = None
    # download: そのまま server.jar に / installer: ダウンロードしたインストーラーを動かす
    # buildtools: BuildTools でビルドする / mirror: ミラーサイト(チェックサムなし。利用者が選んだときだけ)
    method: str = "download"
    jar_name: str = "server.jar"  # 起動に使う jar
    extra: dict | None = None
    # 公式サーバー(https)から取るが、公式がチェックサムを出していないもの(SpigotMC の Jenkins)。
    # jar として正しいか(MANIFEST に Main-Class があるか)を確かめてから使う
    official_unhashed: bool = False


# minecraft.net はブラウザ以外の User-Agent を断ることがあるので、統合版公式のときだけブラウザと同じ形にする
BROWSER_UA = f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) MCSM/{__version__}"


def _client(user_agent: str = USER_AGENT) -> httpx.Client:
    return httpx.Client(headers={"User-Agent": user_agent}, timeout=TIMEOUT, follow_redirects=True)


def _get_json(url: str, user_agent: str = USER_AGENT):
    try:
        with _client() if user_agent == USER_AGENT else _client(user_agent) as c:
            r = c.get(url)
    except httpx.HTTPError as e:
        raise SourceError("ダウンロード元に接続できませんでした。ネット接続を確認してください。") from e
    if r.status_code == 404:
        raise SourceError("ダウンロード元に情報が見つかりませんでした(404)。")
    if r.status_code >= 400:
        raise SourceError(f"ダウンロード元がエラーを返しました(HTTP {r.status_code})。時間をおいて試してください。")
    try:
        data = r.json()
    except ValueError as e:
        raise SourceError("ダウンロード元の応答を読めませんでした。") from e
    if isinstance(data, dict) and data.get("ok") is False:
        raise SourceError(f"ダウンロード元のエラー: {data.get('message', '不明')}")
    return data


# ---------------- Mojang(Vanilla) ----------------
def _mojang_manifest() -> dict:
    data = _get_json(MOJANG_MANIFEST)
    if not isinstance(data, dict) or not isinstance(data.get("versions"), list):
        raise SourceError("Mojangのバージョン一覧の形式が想定と違います。")
    return data


def vanilla_versions(include_snapshots: bool) -> list[VersionEntry]:
    out = []
    for v in _mojang_manifest()["versions"]:
        t = v.get("type")
        if t == "release":
            out.append(VersionEntry(v["id"], True))
        elif t == "snapshot" and include_snapshots:
            out.append(VersionEntry(v["id"], False))
    return out  # 新しい順(Mojangの一覧の順)


def _mojang_version_json(version: str) -> dict:
    for v in _mojang_manifest()["versions"]:
        if v.get("id") == version:
            return _get_json(v["url"])
    raise SourceError(f"Minecraft {version} が見つかりませんでした。")


def required_java(version: str) -> int | None:
    """このMinecraftバージョンに必要なJavaの版(Mojangの情報から)。分からなければNone。"""
    try:
        data = _mojang_version_json(version)
    except SourceError:
        return None
    try:
        return int(data["javaVersion"]["majorVersion"])
    except (KeyError, TypeError, ValueError):
        return None


def vanilla_jar(version: str) -> JarInfo:
    data = _mojang_version_json(version)
    try:
        s = data["downloads"]["server"]
        return JarInfo(url=s["url"], file_name="server.jar", sha1=s["sha1"], size=int(s.get("size") or 0) or None)
    except (KeyError, TypeError) as e:
        raise SourceError(f"Minecraft {version} にはサーバー用のファイルがありません。") from e


# ---------------- PaperMC ----------------
_PRE = re.compile(r"(pre|rc|snapshot|beta|alpha)", re.IGNORECASE)


def _version_key(v: str) -> tuple:
    nums = [int(x) for x in re.findall(r"\d+", v.split("-")[0])]
    return (*nums, 0 if "-" in v else 1)  # プレリリースは同じ番号の正式版より前


def paper_versions(include_snapshots: bool, project: str = "paper") -> list[VersionEntry]:
    label = "Paper" if project == "paper" else "Velocity"
    data = _get_json(f"{PAPER_API}/projects/{project}")
    groups = data.get("versions") if isinstance(data, dict) else None
    if not isinstance(groups, dict):
        raise SourceError(f"{label}のバージョン一覧の形式が想定と違います。")
    ids = {v for vs in groups.values() if isinstance(vs, list) for v in vs if isinstance(v, str)}
    out = []
    for v in sorted(ids, key=_version_key, reverse=True):
        # Velocity は正式版も「3.4.0-SNAPSHOT」のような名前なので、SNAPSHOT だけでは開発版としない
        stable = not _PRE.search(v) if project == "paper" else not re.search(r"(pre|rc|beta|alpha)", v, re.IGNORECASE)
        if stable or include_snapshots:
            out.append(VersionEntry(v, stable))
    return out


def paper_jar(version: str, project: str = "paper") -> JarInfo:
    label = "Paper" if project == "paper" else "Velocity"
    builds = _get_json(f"{PAPER_API}/projects/{project}/versions/{version}/builds")
    if not isinstance(builds, list):
        raise SourceError(f"{label}のビルド一覧の形式が想定と違います。")
    stable = [b for b in builds if isinstance(b, dict) and b.get("channel") == "STABLE"]
    if not stable and project != "paper":
        stable = [b for b in builds if isinstance(b, dict)]  # Velocity は開発中の版にも安定版の印がないことがある
    if not stable:
        raise SourceError(f"{label} {version} には安定版のビルドがありません。別のバージョンを選んでください。")
    b = max(stable, key=lambda x: int(x.get("id", 0)))
    try:
        d = b["downloads"]["server:default"]
        return JarInfo(
            url=d["url"],
            file_name="server.jar",
            sha256=d["checksums"]["sha256"],
            size=int(d.get("size") or 0) or None,
            build=int(b["id"]),
        )
    except (KeyError, TypeError, ValueError) as e:
        raise SourceError(f"{label}のダウンロード情報が読めませんでした。") from e


# ---------------- Purpur ----------------
def purpur_versions(include_snapshots: bool) -> list[VersionEntry]:
    data = _get_json(PURPUR_API)
    vs = data.get("versions") if isinstance(data, dict) else None
    if not isinstance(vs, list):
        raise SourceError("Purpurのバージョン一覧の形式が想定と違います。")
    out = []
    for v in sorted((x for x in vs if isinstance(x, str)), key=_version_key, reverse=True):
        stable = not _PRE.search(v)
        if stable or include_snapshots:
            out.append(VersionEntry(v, stable))
    return out


def purpur_jar(version: str) -> JarInfo:
    d = _get_json(f"{PURPUR_API}/{version}/latest")
    try:
        md5 = str(d["md5"])
        build = int(d.get("build") or 0) or None
    except (KeyError, TypeError, ValueError) as e:
        raise SourceError("Purpurのダウンロード情報が読めませんでした。") from e
    return JarInfo(url=f"{PURPUR_API}/{version}/latest/download", file_name="server.jar", md5=md5, build=build)


# ---------------- Fabric / Legacy Fabric ----------------
def _fabric_meta(legacy: bool) -> str:
    return LEGACY_FABRIC_META if legacy else FABRIC_META


def fabric_versions(include_snapshots: bool, legacy: bool = False) -> list[VersionEntry]:
    data = _get_json(f"{_fabric_meta(legacy)}/versions/game")
    if not isinstance(data, list):
        raise SourceError("Fabricのバージョン一覧の形式が想定と違います。")
    out = []
    for g in data:
        if not isinstance(g, dict) or not isinstance(g.get("version"), str):
            continue
        stable = bool(g.get("stable"))
        if stable or include_snapshots:
            out.append(VersionEntry(g["version"], stable))
    return out  # 新しい順(Fabric Meta の順)


def _first_stable(items: list, key=lambda x: x) -> dict | None:
    rows = [key(i) for i in items if isinstance(i, dict)]
    rows = [r for r in rows if isinstance(r, dict) and r.get("version")]
    return next((r for r in rows if r.get("stable")), rows[0] if rows else None)


def _get_text(url: str) -> str:
    try:
        with _client() as c:
            r = c.get(url)
    except httpx.HTTPError as e:
        raise SourceError("ダウンロード元に接続できませんでした。ネット接続を確認してください。") from e
    if r.status_code >= 400:
        raise SourceError(f"ダウンロード元がエラーを返しました(HTTP {r.status_code})。")
    return r.text


def fabric_jar(version: str, legacy: bool = False) -> JarInfo:
    """公式のインストーラー(Maven・SHA-1付き)をダウンロードし、MCSMの中で「server」として動かす。"""
    name = "Legacy Fabric" if legacy else "Fabric"
    meta = _fabric_meta(legacy)
    loader = _first_stable(_get_json(f"{meta}/versions/loader/{version}") or [], key=lambda x: x.get("loader"))
    if loader is None:
        raise SourceError(f"{name} は Minecraft {version} に対応していません。別のバージョンを選んでください。")
    inst = _first_stable(_get_json(f"{meta}/versions/installer") or [])
    if inst is None or not inst.get("url"):
        raise SourceError(f"{name}のインストーラーが見つかりませんでした。")
    url = str(inst["url"])
    sha1 = _get_text(url + ".sha1").strip().split()[0]
    if not re.fullmatch(r"[0-9a-fA-F]{40}", sha1):
        raise SourceError(f"{name}のインストーラーのチェックサムが読めませんでした。")
    return JarInfo(
        url=url,
        file_name="installer.jar",
        sha1=sha1,
        method="installer",
        jar_name="fabric-server-launch.jar",
        extra={"loader": loader["version"], "installer": inst["version"], "mc": version},
    )


def _sha1_of(url: str, name: str) -> str:
    text = _get_text(url + ".sha1").strip()
    sha1 = text.split()[0] if text else ""
    if not re.fullmatch(r"[0-9a-fA-F]{40}", sha1):
        raise SourceError(f"{name}のインストーラーのチェックサムが読めませんでした。")
    return sha1


# ---------------- Forge / NeoForge(公式インストーラーで作る) ----------------
FORGE_MIN = "1.12.2"  # これより古い Forge はファイルの名前の付け方が違うので扱わない


def _forge_promos() -> dict:
    d = _get_json(FORGE_PROMOS)
    promos = d.get("promos") if isinstance(d, dict) else None
    if not isinstance(promos, dict):
        raise SourceError("Forgeのバージョン一覧の形式が想定と違います。")
    return promos


def forge_versions(include_snapshots: bool) -> list[VersionEntry]:
    """Minecraft のバージョンごと。「おすすめ(recommended)」があるものを安定版とする。"""
    promos = _forge_promos()
    mcs = {k.rsplit("-", 1)[0] for k in promos if k.endswith(("-latest", "-recommended"))}
    out = []
    for mc in sorted(mcs, key=_version_key, reverse=True):
        if _version_key(mc) < _version_key(FORGE_MIN):
            continue
        stable = f"{mc}-recommended" in promos
        if stable or include_snapshots:
            out.append(VersionEntry(mc, stable))
    return out


def forge_jar(version: str) -> JarInfo:
    promos = _forge_promos()
    forge = promos.get(f"{version}-recommended") or promos.get(f"{version}-latest")
    if not forge:
        raise SourceError(f"Forge は Minecraft {version} に対応していません。別のバージョンを選んでください。")
    full = f"{version}-{forge}"
    url = f"{FORGE_MAVEN}/net/minecraftforge/forge/{full}/forge-{full}-installer.jar"
    return JarInfo(
        url=url,
        file_name="installer.jar",
        sha1=_sha1_of(url, "Forge"),
        method="installer",
        jar_name="",  # インストール後に決まる(1.17 以降は引数ファイル)
        extra={"tool": "forge", "loader": str(forge), "mc": version, "lib": f"libraries/net/minecraftforge/forge/{full}"},
    )


def _neoforge_all() -> list[str]:
    xml = _get_text(f"{NEOFORGE_MAVEN}/net/neoforged/neoforge/maven-metadata.xml")
    return re.findall(r"<version>([^<]+)</version>", xml)


def neoforge_mc(v: str) -> str:
    """NeoForge のバージョン → Minecraft のバージョン。21.1.77 → 1.21.1、21.0.x → 1.21、26.1.2.130 → 26.1.2、26.3.0.119 → 26.3。"""
    parts = v.split("-")[0].split(".")
    if len(parts) < 3 or not all(p.isdigit() for p in parts[:3]):
        return ""
    if int(parts[0]) >= 26:  # 2026年からの Minecraft の番号(年.回)
        return ".".join(parts[:2]) + ("" if parts[2] == "0" else f".{parts[2]}")
    return f"1.{parts[0]}" + ("" if parts[1] == "0" else f".{parts[1]}")


def neoforge_versions(include_snapshots: bool) -> list[VersionEntry]:
    best: dict[str, bool] = {}
    for v in _neoforge_all():
        mc = neoforge_mc(v)
        if not mc:
            continue
        stable = "-" not in v
        best[mc] = best.get(mc, False) or stable
    out = []
    for mc in sorted(best, key=_version_key, reverse=True):
        if best[mc] or include_snapshots:
            out.append(VersionEntry(mc, best[mc]))
    if not out:
        raise SourceError("NeoForgeのバージョン一覧を読めませんでした。")
    return out


def neoforge_jar(version: str) -> JarInfo:
    cands = [v for v in _neoforge_all() if neoforge_mc(v) == version]
    if not cands:
        raise SourceError(f"NeoForge は Minecraft {version} に対応していません。別のバージョンを選んでください。")
    stable = [v for v in cands if "-" not in v]
    v = max(stable or cands, key=_version_key)
    url = f"{NEOFORGE_MAVEN}/net/neoforged/neoforge/{v}/neoforge-{v}-installer.jar"
    return JarInfo(
        url=url,
        file_name="installer.jar",
        sha1=_sha1_of(url, "NeoForge"),
        method="installer",
        jar_name="",
        extra={"tool": "neoforge", "loader": v, "mc": version, "lib": f"libraries/net/neoforged/neoforge/{v}"},
    )


# ---------------- Quilt ----------------
def quilt_versions(include_snapshots: bool) -> list[VersionEntry]:
    data = _get_json(f"{QUILT_META}/versions/game")
    if not isinstance(data, list):
        raise SourceError("Quiltのバージョン一覧の形式が想定と違います。")
    return [
        VersionEntry(g["version"], bool(g.get("stable")))
        for g in data
        if isinstance(g, dict) and isinstance(g.get("version"), str) and (g.get("stable") or include_snapshots)
    ]


def quilt_jar(version: str) -> JarInfo:
    loaders = _get_json(f"{QUILT_META}/versions/loader/{version}") or []
    rows = [x.get("loader") for x in loaders if isinstance(x, dict) and isinstance(x.get("loader"), dict)]
    rows = [r for r in rows if r.get("version")]
    if not rows:
        raise SourceError(f"Quilt は Minecraft {version} に対応していません。別のバージョンを選んでください。")
    loader = next((r for r in rows if "-" not in str(r["version"])), rows[0])  # beta でないもの
    inst = next((i for i in (_get_json(f"{QUILT_META}/versions/installer") or []) if isinstance(i, dict) and i.get("url")), None)
    if inst is None:
        raise SourceError("Quiltのインストーラーが見つかりませんでした。")
    url = str(inst["url"])
    return JarInfo(
        url=url,
        file_name="installer.jar",
        sha1=_sha1_of(url, "Quilt"),
        method="installer",
        jar_name="quilt-server-launch.jar",
        extra={"tool": "quilt", "loader": str(loader["version"]), "installer": str(inst.get("version", "")), "mc": version},
    )


# ---------------- Mohist(Forge+プラグイン。更新は止まっている) ----------------
def mohist_versions(include_snapshots: bool) -> list[VersionEntry]:
    data = _get_json(f"{MOHIST_API}/versions")
    names = [str(x.get("name")) for x in data if isinstance(x, dict) and x.get("name")] if isinstance(data, list) else []
    if not names:
        raise SourceError("Mohistのバージョン一覧を読めませんでした。")
    return [VersionEntry(v, True) for v in sorted(set(names), key=_version_key, reverse=True)]


def mohist_jar(version: str) -> JarInfo:
    builds = _get_json(f"{MOHIST_API}/{version}/builds")
    rows = [b for b in builds if isinstance(b, dict) and b.get("id") is not None] if isinstance(builds, list) else []
    if not rows:
        raise SourceError(f"Mohist {version} のビルドが見つかりませんでした。")
    b = max(rows, key=lambda x: int(x["id"]))
    sha = str(b.get("file_sha256") or "")
    if not re.fullmatch(r"[0-9a-fA-F]{64}", sha):
        raise SourceError("Mohistのチェックサムが読めませんでした。")
    return JarInfo(
        url=f"{MOHIST_API}/{version}/builds/{b['id']}/download",
        file_name="server.jar",
        sha256=sha,
        build=int(b["id"]),
        extra={"loader": str((b.get("loader") or {}).get("forge_version") or "")},
    )


# ---------------- Arclight(Forge / NeoForge / Fabric+プラグイン) ----------------
def _arclight_names(path: str) -> list[str]:
    d = _get_json(f"{ARCLIGHT_API}/{path}")
    files = d.get("files") if isinstance(d, dict) else None
    return [str(f.get("name")) for f in files or [] if isinstance(f, dict) and f.get("name")]


def arclight_versions(include_snapshots: bool) -> list[VersionEntry]:
    names = _arclight_names("minecraft")
    if not names:
        raise SourceError("Arclightのバージョン一覧を読めませんでした。")
    return [VersionEntry(v, True) for v in sorted(set(names), key=_version_key, reverse=True)]


def arclight_loaders(version: str) -> list[str]:
    """そのバージョンで使えるローダー(neoforge / forge / fabric)。安定版のあるものだけ。"""
    out = []
    for ld in _arclight_names(f"minecraft/{version}/loaders"):
        if ld in ARCLIGHT_LOADERS and "latest-stable" in _arclight_names(f"minecraft/{version}/loaders/{ld}"):
            out.append(ld)
    return sorted(out, key=ARCLIGHT_LOADERS.index)


def arclight_jar(version: str, loader: str = "") -> JarInfo:
    loaders = arclight_loaders(version)
    if not loaders:
        raise SourceError(f"Arclight は Minecraft {version} の安定版がありません。別のバージョンを選んでください。")
    ld = loader if loader in loaders else loaders[0]
    # 配布元はチェックサムを出していないので、公式(https)から取り、jar として正しいかを確かめて使う
    return JarInfo(
        url=f"{ARCLIGHT_API}/minecraft/{version}/loaders/{ld}/latest-stable",
        file_name="server.jar",
        official_unhashed=True,
        extra={"loader": ld},
    )


# ---------------- Velocity / BungeeCord ----------------
def velocity_java(version: str) -> int:
    """Velocity に必要なJava。Fill の情報を見て、なければバージョンから決める。"""
    try:
        d = _get_json(f"{PAPER_API}/projects/velocity/versions/{version}")
        j = (d.get("version") or d).get("java") or {}
        return int(j["version"]["minimum"])
    except (SourceError, KeyError, TypeError, ValueError, AttributeError):
        nums = [int(x) for x in re.findall(r"\d+", version)[:2]] + [0, 0]
        return 25 if nums[0] >= 4 else 21 if (nums[0], nums[1]) >= (3, 5) else 17


def _jenkins_artifact(job: str, path: str) -> tuple[str, str, int | None]:
    """Jenkins の最後に成功したビルドの成果物(URL・MD5・ビルド番号)。
    MD5 は Jenkins が記録しているときだけ(SpigotMC の Jenkins は記録していないことがある → "")。"""
    base = f"{SPIGOT_HUB}/jenkins/job/{job}/lastSuccessfulBuild"
    d = _get_json(f"{base}/api/json?tree=number,fingerprint[fileName,hash]")
    name = path.rsplit("/", 1)[-1]
    fp = next((f for f in (d.get("fingerprint") or []) if isinstance(f, dict) and f.get("fileName") == name), None)
    md5 = str(fp["hash"]) if fp and fp.get("hash") else ""
    return f"{base}/artifact/{path}", md5, int(d.get("number") or 0) or None


def bungeecord_jar() -> JarInfo:
    url, md5, build = _jenkins_artifact("BungeeCord", "bootstrap/target/BungeeCord.jar")
    return JarInfo(url=url, file_name="server.jar", md5=md5 or None, build=build, official_unhashed=not md5)


# ---------------- Spigot / CraftBukkit ----------------
def spigot_versions(include_snapshots: bool) -> list[VersionEntry]:
    """BuildTools で作れるバージョン(hub.spigotmc.org/versions の一覧)。"""
    html = _get_text(f"{SPIGOT_HUB}/versions/")
    ids = set(re.findall(r'href="(\d+\.\d+(?:\.\d+)?(?:-(?:pre|rc)\d+)?)\.json"', html))
    out = []
    for v in sorted(ids, key=_version_key, reverse=True):
        stable = not _PRE.search(v)
        if stable or include_snapshots:
            out.append(VersionEntry(v, stable))
    if not out:
        raise SourceError("Spigotのバージョン一覧を読めませんでした。")
    return out


def buildtools_jar() -> JarInfo:
    url, md5, build = _jenkins_artifact("BuildTools", "target/BuildTools.jar")
    return JarInfo(url=url, file_name="BuildTools.jar", md5=md5 or None, build=build, method="buildtools", official_unhashed=not md5)


def mirror_jar(server_type: str, version: str) -> JarInfo:
    """getbukkit.org(公式ではないミラー)。チェックサムはない(利用者が選んだときだけ使う)。"""
    name = "spigot" if server_type == "spigot" else "craftbukkit"
    return JarInfo(url=f"{GETBUKKIT}/{name}/{name}-{version}.jar", file_name="server.jar", method="mirror")


# ---------------- 統合版公式(Bedrock Dedicated Server) ----------------
def bds_exe() -> str:
    return "bedrock_server.exe" if os.name == "nt" else "bedrock_server"


def _bds_links() -> dict[str, str]:
    """{"serverBedrockWindows": URL, "serverBedrockPreviewWindows": URL, ...}"""
    d = _get_json(BDS_LINKS, BROWSER_UA)
    links = ((d or {}).get("result") or {}).get("links") if isinstance(d, dict) else None
    if not isinstance(links, list):
        raise SourceError("統合版公式サーバーのダウンロード情報の形式が想定と違います。")
    return {str(i.get("downloadType")): str(i.get("downloadUrl")) for i in links if isinstance(i, dict) and i.get("downloadUrl")}


def _bds_os() -> str:
    return "Windows" if os.name == "nt" else "Linux"


def _bds_ver(url: str) -> str:
    m = re.search(r"bedrock-server-([\d.]+)\.zip", url)
    return m.group(1) if m else ""


BDS_WIKI_API = os.environ.get(
    "MCSM_BDS_WIKI",
    "https://minecraft.wiki/api.php?action=parse&page=Bedrock_Dedicated_Server_version_history&prop=wikitext&format=json",
)
_bds_hist_cache: dict = {"at": 0.0, "list": None, "busy": False}
_bds_hist_lock = threading.Lock()


def _bds_hist_file() -> Path:
    from .paths import app_data_dir

    return app_data_dir() / "cache" / "bds_versions.txt"


def _bds_hist_fetch() -> None:
    """Wiki から読み直して、覚えておく(裏で動かす。失敗しても何もしない)。"""
    import time as _time

    from . import bds_history as h

    try:
        d = _get_json(BDS_WIKI_API, f"MCSM (+https://github.com/sunaneko1223/MCSM) {USER_AGENT}")
        text = ((d or {}).get("parse") or {}).get("wikitext", {}).get("*", "") if isinstance(d, dict) else ""
        got = h.parse_wikitext(text) if isinstance(text, str) else []
        if len(got) >= len(h.BUNDLED) // 2:  # 形が変わっていたら使わない
            have = {x.version for x in got}
            got += [x for x in h.BUNDLED if x.version not in have]  # Wiki から消えた古いものも残す
            _bds_hist_cache.update(list=got)
            try:
                f = _bds_hist_file()
                f.parent.mkdir(parents=True, exist_ok=True)
                lines = [
                    f"{x.version} {'p' if x.preview else 'r'} {x.date or '-'} {'w' if x.windows else ''}{'l' if x.linux else ''}"
                    for x in got
                ]
                f.write_text("\n".join(lines) + "\n", encoding="utf-8")
            except OSError:
                pass
    except Exception:
        pass
    finally:
        _bds_hist_cache.update(at=_time.time(), busy=False)


def bds_history(wait: bool = False) -> list:
    """過去のバージョンの一覧。待たせないよう、すぐに答える(前に読んだもの → なければ同梱の一覧)。

    Wiki(Minecraft Wiki)は1日に1回、裏で読み直す。次に一覧を開いたときから新しいものが出る。
    """
    import time as _time

    from . import bds_history as h

    with _bds_hist_lock:
        if _bds_hist_cache["list"] is None:  # 起動して最初: 前に保存した一覧(新しければ)か、同梱の一覧
            lst = list(h.BUNDLED)
            try:
                f = _bds_hist_file()
                if f.is_file():
                    saved = h.parse_data(f.read_text(encoding="utf-8"))
                    if len(saved) >= len(lst):
                        lst = saved
                        _bds_hist_cache["at"] = f.stat().st_mtime
            except OSError:
                pass
            _bds_hist_cache["list"] = lst
        stale = _time.time() - _bds_hist_cache["at"] > 86400
        start = stale and not _bds_hist_cache["busy"]
        if start:
            _bds_hist_cache["busy"] = True
    if start:
        if wait:
            _bds_hist_fetch()
        else:
            threading.Thread(target=_bds_hist_fetch, name="bds-history", daemon=True).start()
    return _bds_hist_cache["list"]


def bds_versions(include_preview: bool) -> list[VersionEntry]:
    """公式のダウンロード情報(最新・プレビュー版)と、過去のバージョンの一覧を合わせる。新しい順。"""
    from .bds_history import vkey

    out: dict[str, bool] = {}  # バージョン → 正式版か
    try:
        links = _bds_links()
        for key, stable in ((f"serverBedrock{_bds_os()}", True), (f"serverBedrockPreview{_bds_os()}", False)):
            v = _bds_ver(links.get(key, ""))
            if v:
                out[v] = stable
    except SourceError:
        links = None
    win = os.name == "nt"
    for x in bds_history():
        if (x.windows if win else x.linux) and x.version not in out:
            out[x.version] = not x.preview
    if links is None and not out:
        raise SourceError("統合版公式サーバーのバージョンを読めませんでした。")
    items = [VersionEntry(v, st) for v, st in out.items() if st or include_preview]
    items.sort(key=lambda e: vkey(e.id), reverse=True)
    return items


def bds_zip(version: str) -> JarInfo:
    """公式のチェックサムはないので、受け取った ZIP の中身(bedrock_server.exe があるか)を確かめて使う。"""
    if not BDS_VERSION_RE.match(version or ""):
        raise SourceError("バージョンは「1.21.50.07」のような数字と点で指定してください。")
    url = ""
    try:
        links = _bds_links()
        for key in (f"serverBedrock{_bds_os()}", f"serverBedrockPreview{_bds_os()}"):
            if _bds_ver(links.get(key, "")) == version:
                url = links[key]
    except SourceError:
        url = ""
    if not url:  # 公式の情報にない(古い)バージョンは決まった形のアドレス(プレビュー版は別の場所)
        from .bds_history import BUNDLED

        cached = _bds_hist_cache["list"] or BUNDLED
        preview = any(x.version == version and x.preview for x in cached)
        folder = ("bin-win" if os.name == "nt" else "bin-linux") + ("-preview" if preview else "")
        url = f"{BDS_BIN}/{folder}/bedrock-server-{version}.zip"
    folder = "bin-win-preview" if os.name == "nt" else "bin-linux-preview"
    if "-preview/" in url:
        folder = "bin-win" if os.name == "nt" else "bin-linux"
    alt = f"{BDS_BIN}/{folder}/bedrock-server-{version}.zip"  # 一覧にない番号は、プレビュー版の場所にもあるかもしれない
    return JarInfo(
        url=url,
        file_name="bedrock-server.zip",
        method="bds",
        jar_name=bds_exe(),
        official_unhashed=True,
        extra={"alt": alt if alt != url else ""},
    )


# ---------------- GitHub のリリース(PocketMine-MP・PowerNukkitX・WaterdogPE) ----------------
def _gh(path: str):
    return _get_json(f"{GITHUB_API}/repos/{path}")


def _gh_asset(rel: dict, name: str) -> tuple[str, str, int | None]:
    """リリースの中のファイル(URL・SHA-256・大きさ)。GitHub が記録している SHA-256 で確かめる。"""
    for a in rel.get("assets") or []:
        if isinstance(a, dict) and a.get("name") == name:
            dig = str(a.get("digest") or "")
            if not dig.startswith("sha256:"):
                raise SourceError(f"{name} のチェックサムが GitHub にありません。時間をおいて試してください。")
            return str(a["browser_download_url"]), dig.split(":", 1)[1], a.get("size")
    raise SourceError(f"リリース {rel.get('tag_name', '?')} に {name} が見つかりませんでした。")


def _gh_releases(repo: str) -> list[dict]:
    d = _gh(f"{repo}/releases?per_page=40")
    if not isinstance(d, list):
        raise SourceError("GitHub のリリース一覧を読めませんでした。")
    return [r for r in d if isinstance(r, dict) and not r.get("draft")]


def _gh_release(repo: str, tag: str) -> dict:
    d = _gh(f"{repo}/releases/tags/{tag}")
    if not isinstance(d, dict):
        raise SourceError("GitHub のリリースを読めませんでした。")
    return d


def pocketmine_versions(include_snapshots: bool) -> list[VersionEntry]:
    out = []
    for r in _gh_releases(PMMP_REPO):
        pre = bool(r.get("prerelease"))
        if (include_snapshots or not pre) and any(a.get("name") == "PocketMine-MP.phar" for a in r.get("assets") or []):
            out.append(VersionEntry(str(r["tag_name"]), not pre))
    if not out:
        raise SourceError("PocketMine-MP のバージョン一覧を読めませんでした。")
    return out


def php_asset_name(php: str) -> str:
    return f"PHP-{php}-Windows-x64-PM5.zip" if os.name == "nt" else f"PHP-{php}-Linux-x86_64-PM5.tar.gz"


def pocketmine_jar(version: str) -> JarInfo:
    """PocketMine-MP.phar と、そのバージョンに合う公式の PHP(build_info.json の php_version)。"""
    rel = _gh_release(PMMP_REPO, version)
    url, sha, size = _gh_asset(rel, "PocketMine-MP.phar")
    php = "8.2"
    try:
        burl, _bsha, _ = _gh_asset(rel, "build_info.json")
        info = _get_json(burl)
        php = str(info.get("php_version") or php) if isinstance(info, dict) else php
    except SourceError:
        pass
    m = re.match(r"^(\d+\.\d+)", php)
    php = m.group(1) if m else "8.2"
    prel = _gh_release(PHP_REPO, f"pm{version.split('.')[0]}-php-{php}-latest")
    purl, psha, psize = _gh_asset(prel, php_asset_name(php))
    return JarInfo(
        url=url,
        file_name="PocketMine-MP.phar",
        sha256=sha,
        size=(size or 0) + (psize or 0) or None,
        method="pocketmine",
        jar_name="PocketMine-MP.phar",
        extra={"php": php, "php_url": purl, "php_sha256": psha, "php_name": php_asset_name(php)},
    )


def pocketmine_php(version: str) -> str:
    """そのバージョンの PocketMine に必要な PHP(画面に出す用)。分からなければ 8.2。"""
    try:
        rel = _gh_release(PMMP_REPO, version)
        burl, _s, _ = _gh_asset(rel, "build_info.json")
        info = _get_json(burl)
        m = re.match(r"^(\d+\.\d+)", str(info.get("php_version") or ""))
        return m.group(1) if m else "8.2"
    except SourceError:
        return "8.2"


def powernukkitx_versions(include_snapshots: bool) -> list[VersionEntry]:
    out = []
    for r in _gh_releases(PNX_REPO):
        pre = bool(r.get("prerelease"))
        if (include_snapshots or not pre) and any(a.get("name") == "powernukkitx.jar" for a in r.get("assets") or []):
            out.append(VersionEntry(str(r["tag_name"]), not pre))
    if not out:
        raise SourceError("PowerNukkitX のバージョン一覧を読めませんでした。")
    return out


def powernukkitx_jar(version: str) -> JarInfo:
    url, sha, size = _gh_asset(_gh_release(PNX_REPO, version), "powernukkitx.jar")
    return JarInfo(url=url, file_name="powernukkitx.jar", sha256=sha, size=size, jar_name="server.jar")


def waterdog_jar() -> JarInfo:
    """WaterdogPE は「latest」のリリースを入れ替えて配っている(常に最新)。"""
    url, sha, size = _gh_asset(_gh_release(WATERDOG_REPO, "latest"), "Waterdog.jar")
    return JarInfo(url=url, file_name="Waterdog.jar", sha256=sha, size=size, jar_name="server.jar")


# ---------------- まとめ ----------------
def list_versions(server_type: str, include_snapshots: bool) -> list[VersionEntry]:
    t = "craftbukkit" if server_type == "bukkit" else server_type
    if t == "vanilla":
        return vanilla_versions(include_snapshots)
    if t == "paper":
        return paper_versions(include_snapshots)
    if t == "velocity":
        return paper_versions(include_snapshots, "velocity")
    if t == "purpur":
        return purpur_versions(include_snapshots)
    if t in ("fabric", "legacy_fabric"):
        return fabric_versions(include_snapshots, legacy=t == "legacy_fabric")
    if t in ("spigot", "craftbukkit"):
        return spigot_versions(include_snapshots)
    if t == "forge":
        return forge_versions(include_snapshots)
    if t == "neoforge":
        return neoforge_versions(include_snapshots)
    if t == "quilt":
        return quilt_versions(include_snapshots)
    if t == "mohist":
        return mohist_versions(include_snapshots)
    if t == "arclight":
        return arclight_versions(include_snapshots)
    if t in ("bungeecord", "waterdogpe"):
        return [VersionEntry("latest", True)]  # 常に最新のビルド
    if t == "bds":
        return bds_versions(include_snapshots)
    if t == "pocketmine":
        return pocketmine_versions(include_snapshots)
    if t == "powernukkitx":
        return powernukkitx_versions(include_snapshots)
    raise SourceError("対応していないサーバーの種類です。")


def required_java_for(server_type: str, version: str | None) -> int | None:
    """その種類・バージョンに必要なJava。"""
    if server_type == "velocity":
        return velocity_java(version or "")
    if server_type == "bungeecord":
        return 17
    if server_type in ("bds", "pocketmine"):
        return None  # Java を使わない
    if server_type == "powernukkitx":
        return 21
    if server_type == "waterdogpe":
        return 17
    return required_java(version) if version else None


def max_java_for(server_type: str, version: str | None) -> int | None:
    """そのバージョンで動く Java の上限(古い Forge は Java 8 でないと動かない)。なければ None。"""
    if server_type in ("forge", "mohist") and version:
        try:
            if _version_key(version) < _version_key("1.17"):
                return 8
        except ValueError:
            return None
    return None


def jar_for(server_type: str, version: str, prepare: str = "") -> JarInfo:
    """prepare: Spigot・CraftBukkit のときだけ "build"(BuildTools)か "mirror"(ミラーサイト)。"""
    t = "craftbukkit" if server_type == "bukkit" else server_type
    if t == "vanilla":
        return vanilla_jar(version)
    if t == "paper":
        return paper_jar(version)
    if t == "velocity":
        return paper_jar(version, "velocity")
    if t == "purpur":
        return purpur_jar(version)
    if t in ("fabric", "legacy_fabric"):
        return fabric_jar(version, legacy=t == "legacy_fabric")
    if t == "bungeecord":
        return bungeecord_jar()
    if t == "waterdogpe":
        return waterdog_jar()
    if t == "bds":
        return bds_zip(version)
    if t == "pocketmine":
        return pocketmine_jar(version)
    if t == "powernukkitx":
        return powernukkitx_jar(version)
    if t == "forge":
        return forge_jar(version)
    if t == "neoforge":
        return neoforge_jar(version)
    if t == "quilt":
        return quilt_jar(version)
    if t == "mohist":
        return mohist_jar(version)
    if t == "arclight":
        return arclight_jar(version, prepare)
    if t in ("spigot", "craftbukkit"):
        if prepare == "mirror":
            return mirror_jar(t, version)
        return buildtools_jar()
    raise SourceError("対応していないサーバーの種類です。")
