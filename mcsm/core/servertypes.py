"""サーバーの種類ごとの違いを1か所にまとめる(起動・停止・ポート・プラグインの置き場所など)。

種類は .manager/instance.json の "type" に書かれている。分からない・古いサーバーは Paper 相当として扱う。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Kind:
    key: str
    label: str
    proxy: bool = False  # プロキシ(ワールド・プレイヤー管理・server.properties がない)
    addon_dir: str | None = "plugins"  # プラグイン/Modの置き場所(None = 入れられない)
    addon_label: str = "プラグイン"
    modrinth_loaders: tuple[str, ...] = ()
    modrinth_type: str = "plugin"  # Modrinth の project_type(plugin / mod)
    hangar_platform: str | None = None  # Hangar の platform(PAPER / VELOCITY / WATERFALL)
    hybrid: bool = False  # プラグインと Mod の両方(Mohist・Arclight)。タブの中で プラグイン / Mod を切り替える
    stop_command: str = "stop"
    stop_commands: tuple[str, ...] = ("stop",)  # コンソールで打たれたら「停止」とみなすもの
    nogui: bool = True  # 起動コマンドの最後に nogui を付けるか
    save_hold: bool = True  # バックアップ中に save-off / save-all が使えるか
    default_port: int = 25565
    needs_eula: bool = True
    uses_mc_version: bool = True  # バージョン = Minecraftのバージョン(Javaの必要バージョンをMojangから調べる)
    edition: str = "je"  # je = Java版 / be = 統合版
    runtime: str = "java"  # java / native(bedrock_server.exe をそのまま) / php(PocketMine)
    protocol: str = "TCP"  # 統合版は UDP
    props: str | None = "je"  # 設定ファイルの種類(propschema): je / bds / pmmp / pnx / None(画面で編集しない)
    players: str | None = "je"  # プレイヤーのリスト: je(JSON) / bds(allowlist・permissions) / txt(ops.txt など) / None
    addon_ext: str = ".jar"  # プラグインのファイル(PocketMine は .phar)
    world_dir: str = ""  # ワールドの置き場所(統合版は worlds フォルダの中)
    app_args: tuple[str, ...] = ()  # 起動コマンドの最後に付けるもの(初回の設定画面を出さないなど)
    java_min: int | None = None  # 必要な Java(Minecraft のバージョンで決まらないもの)


KINDS: dict[str, Kind] = {
    k.key: k
    for k in (
        Kind("vanilla", "Vanilla", addon_dir=None),
        Kind("paper", "Paper", modrinth_loaders=("paper", "spigot", "bukkit"), hangar_platform="PAPER"),
        Kind("purpur", "Purpur", modrinth_loaders=("purpur", "paper", "spigot", "bukkit"), hangar_platform="PAPER"),
        Kind("spigot", "Spigot", modrinth_loaders=("spigot", "bukkit")),
        Kind("craftbukkit", "CraftBukkit", modrinth_loaders=("bukkit",)),
        Kind("fabric", "Fabric", addon_dir="mods", addon_label="Mod", modrinth_loaders=("fabric",), modrinth_type="mod"),
        Kind(
            "legacy_fabric",
            "Legacy Fabric",
            addon_dir="mods",
            addon_label="Mod",
            modrinth_loaders=("legacy-fabric",),
            modrinth_type="mod",
        ),
        Kind("forge", "Forge", addon_dir="mods", addon_label="Mod", modrinth_loaders=("forge",), modrinth_type="mod"),
        Kind("neoforge", "NeoForge", addon_dir="mods", addon_label="Mod", modrinth_loaders=("neoforge",), modrinth_type="mod"),
        Kind("quilt", "Quilt", addon_dir="mods", addon_label="Mod", modrinth_loaders=("quilt", "fabric"), modrinth_type="mod"),
        # Mod とプラグインの両方(ハイブリッド)。タブの中で プラグイン(plugins)/ Mod(mods)を切り替える
        Kind("mohist", "Mohist", modrinth_loaders=("spigot", "bukkit", "paper"), hybrid=True),
        Kind("arclight", "Arclight", modrinth_loaders=("spigot", "bukkit", "paper"), hybrid=True),
        Kind(
            "velocity",
            "Velocity",
            proxy=True,
            modrinth_loaders=("velocity",),
            hangar_platform="VELOCITY",
            stop_command="shutdown",
            stop_commands=("shutdown", "end", "stop"),
            nogui=False,
            save_hold=False,
            default_port=25577,
            needs_eula=False,
            uses_mc_version=False,
        ),
        Kind(
            "bungeecord",
            "BungeeCord",
            proxy=True,
            modrinth_loaders=("bungeecord", "waterfall"),
            hangar_platform="WATERFALL",
            stop_command="end",
            stop_commands=("end",),
            nogui=False,
            save_hold=False,
            default_port=25577,
            needs_eula=False,
            uses_mc_version=False,
        ),
        # ---------------- 統合版 ----------------
        Kind(
            "bds",
            "Bedrock",
            addon_dir=None,
            nogui=False,
            save_hold=False,
            default_port=19132,
            needs_eula=False,  # 利用規約への同意はダウンロードのとき(作成画面)に取る
            uses_mc_version=False,
            edition="be",
            runtime="native",
            protocol="UDP",
            props="bds",
            players="bds",
            world_dir="worlds",
        ),
        Kind(
            "pocketmine",
            "PocketMine-MP",
            nogui=False,
            save_hold=False,
            default_port=19132,
            needs_eula=False,
            uses_mc_version=False,
            edition="be",
            runtime="php",
            protocol="UDP",
            props="pmmp",
            players="txt",
            addon_ext=".phar",
            world_dir="worlds",
            app_args=("--no-wizard",),
        ),
        Kind(
            "powernukkitx",
            "PowerNukkitX",
            nogui=False,
            save_hold=False,
            default_port=19132,
            needs_eula=False,
            uses_mc_version=False,
            edition="be",
            protocol="UDP",
            props="pnx",
            players="txt",
            world_dir="worlds",
            app_args=("--skip-setup", "--accept-license", "--language", "eng"),
            java_min=21,
        ),
        Kind(
            "waterdogpe",
            "WaterdogPE",
            proxy=True,
            stop_command="end",
            stop_commands=("end",),
            nogui=False,
            save_hold=False,
            default_port=19132,
            needs_eula=False,
            uses_mc_version=False,
            edition="be",
            protocol="UDP",
            props=None,
            players=None,
            java_min=17,
        ),
    )
}
for _k in ("velocity", "bungeecord"):  # プロキシは server.properties もプレイヤーのリストも持たない
    KINDS[_k] = __import__("dataclasses").replace(KINDS[_k], props=None, players=None)
ALIASES = {"bukkit": "craftbukkit"}  # Bukkit を選んだら CraftBukkit を作る
SUPPORTED = tuple(KINDS)


def get(key: str | None) -> Kind:
    key = ALIASES.get(key or "", key or "")
    return KINDS.get(key, KINDS["paper"])


def kind_of(server_dir: Path) -> Kind:
    from .creator import read_instance

    return get(read_instance(server_dir).get("type"))


# ================= プロキシのポート =================
_VELOCITY_BIND = re.compile(r'^\s*bind\s*=\s*"[^"]*:(\d+)"', re.MULTILINE)
_WATERDOG_HOST = re.compile(r"^\s*host:\s*['\"]?[^'\"\s]*:(\d+)", re.MULTILINE)
_BUNGEE_HOST = re.compile(r"^\s*-?\s*host:\s*['\"]?[^'\"\s]*:(\d+)", re.MULTILINE)


def proxy_port(server_dir: Path, kind: Kind) -> int:
    """velocity.toml の bind / BungeeCord の config.yml の host からポートを読む。まだなければ初期値。"""
    try:
        if kind.key == "velocity":
            m = _VELOCITY_BIND.search((Path(server_dir) / "velocity.toml").read_text(encoding="utf-8"))
        elif kind.key == "waterdogpe":
            m = _WATERDOG_HOST.search((Path(server_dir) / "config.yml").read_text(encoding="utf-8"))
        else:
            m = _BUNGEE_HOST.search((Path(server_dir) / "config.yml").read_text(encoding="utf-8"))
        if m:
            return int(m.group(1))
    except (OSError, ValueError):
        pass
    return kind.default_port


def program_path(server_dir: Path, kind: Kind, java_path: str, jar_name: str) -> str:
    """動くプログラム(ファイアウォールで許可するもの)。Java なら java、統合版公式なら bedrock_server.exe。"""
    if kind.runtime == "native":
        return str(Path(server_dir) / jar_name)
    return java_path


def mod_kind(kind: Kind, loader: str | None) -> Kind:
    """ハイブリッドの Mod 側(mods フォルダ・Modrinth の Mod)。Arclight は作るときに選んだローダー、Mohist は Forge。"""
    from dataclasses import replace

    ld = loader if kind.key == "arclight" and loader in ("forge", "neoforge", "fabric") else "forge"
    return replace(kind, addon_dir="mods", addon_label="Mod", modrinth_loaders=(ld,), modrinth_type="mod", hangar_platform=None)
