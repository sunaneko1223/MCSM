"""AIアプリ(Claude Desktop / Claude Code / Codex・ChatGPTデスクトップ)の設定ファイルに、MCSMのMCPサーバーを書き足す・外す。

- 書き足す前に、今のファイルを .bak として残せる
- ほかのMCPサーバーの設定には触らない(MCSMの "mcsm" の分だけ書き換える)
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

NAME = "mcsm"  # AIアプリの設定に書く名前


@dataclass(frozen=True)
class Client:
    key: str
    title: str
    sub: str


CLIENTS = (
    Client("claude-desktop", "Claude Desktop", "Claudeのデスクトップアプリ"),
    Client("claude-code", "Claude Code", "ターミナル・VS Code で使う Claude"),
    Client("codex", "Codex / ChatGPT デスクトップ", "Codex CLI・IDE拡張・ChatGPTデスクトップアプリ(設定は共通)"),
)
BY_KEY = {c.key: c for c in CLIENTS}


class ClientError(Exception):
    pass


def server_command(client: str) -> tuple[str, list[str]]:
    """AIアプリが起動するコマンド。標準入出力を使うので、pythonw ではなく python を使う。"""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        py = exe.with_name("python.exe")
        if py.exists():
            exe = py
    return str(exe), ["-m", "mcsm.mcp_server", "--client", client]


# ================= 場所 =================
def _home() -> Path:
    return Path(os.environ.get("MCSM_FAKE_HOME") or Path.home())


def _msix_claude_dirs() -> list[Path]:
    r"""Microsoft Store / 公式インストーラー(MSIX)版の Claude Desktop が実際に読む場所。

    MSIX版は %APPDATA%\Claude ではなく、%LOCALAPPDATA%\Packages\Claude_xxxx\LocalCache\Roaming\Claude を読む。
    """
    if os.environ.get("MCSM_FAKE_HOME"):
        base = _home() / "Packages"
    elif os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", _home() / "AppData" / "Local")) / "Packages"
    else:
        return []
    try:
        return sorted(p / "LocalCache" / "Roaming" / "Claude" for p in base.glob("Claude_*") if p.is_dir())
    except OSError:
        return []


def claude_desktop_paths() -> list[Path]:
    """書く場所(MSIX版の場所があればそちらを先に。普通の場所にも書いておく)。"""
    return [d / "claude_desktop_config.json" for d in _msix_claude_dirs()] + [claude_desktop_path()]


def claude_desktop_path() -> Path:
    if os.environ.get("MCSM_FAKE_HOME"):
        return _home() / "Claude" / "claude_desktop_config.json"
    if os.name == "nt":
        return Path(os.environ.get("APPDATA", _home() / "AppData" / "Roaming")) / "Claude" / "claude_desktop_config.json"
    if sys.platform == "darwin":
        return _home() / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    return _home() / ".config" / "Claude" / "claude_desktop_config.json"


def claude_code_path() -> Path:
    return _home() / ".claude.json"


def codex_path() -> Path:
    if os.environ.get("CODEX_HOME") and not os.environ.get("MCSM_FAKE_HOME"):
        return Path(os.environ["CODEX_HOME"]) / "config.toml"
    return _home() / ".codex" / "config.toml"


def config_path(key: str) -> Path:
    """表示・確認に使う場所(Claude Desktop は実際に読まれる方)。"""
    if key == "claude-desktop":
        return claude_desktop_paths()[0]
    return {"claude-code": claude_code_path, "codex": codex_path}[key]()


def where_text(key: str) -> str:
    if key == "claude-code":
        return "claude mcp add(ユーザー全体) / " + str(claude_code_path())
    return str(config_path(key))


# ================= 共通 =================
def _backup(p: Path) -> None:
    if p.is_file():
        shutil.copy2(p, p.with_name(p.name + ".bak"))


def _read_json(p: Path) -> dict:
    if not p.is_file():
        return {}
    try:
        d = json.loads(p.read_text(encoding="utf-8") or "{}")
    except ValueError:
        raise ClientError(f"設定ファイルが読めません(書き方が壊れています): {p}") from None
    if not isinstance(d, dict):
        raise ClientError(f"設定ファイルの形が想定と違います: {p}")
    return d


def _write_text(p: Path, text: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".mcsm-tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, p)


# ================= JSON(Claude Desktop / Claude Code) =================
def _json_has(p: Path) -> bool:
    try:
        return NAME in (_read_json(p).get("mcpServers") or {})
    except ClientError:
        return False


def _json_add(p: Path, client: str, backup: bool) -> None:
    d = _read_json(p)
    if backup:
        _backup(p)
    cmd, args = server_command(client)
    servers = d.get("mcpServers")
    if not isinstance(servers, dict):
        servers = {}
    servers[NAME] = {"command": cmd, "args": args} | ({"type": "stdio"} if client == "claude-code" else {})
    d["mcpServers"] = servers
    _write_text(p, json.dumps(d, ensure_ascii=False, indent=2) + "\n")


def _json_remove(p: Path, backup: bool) -> None:
    d = _read_json(p)
    servers = d.get("mcpServers")
    if isinstance(servers, dict) and NAME in servers:
        if backup:
            _backup(p)
        del servers[NAME]
        _write_text(p, json.dumps(d, ensure_ascii=False, indent=2) + "\n")


# ================= Claude Code(できれば claude コマンドで) =================
def _claude_cli() -> str | None:
    if os.environ.get("MCSM_FAKE_HOME"):
        return None
    return shutil.which("claude")


def _run(args: list[str]) -> bool:
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        return False
    return r.returncode == 0


# ================= TOML(Codex) =================
_HEAD = re.compile(r"^\s*\[\[?\s*([^\]]+?)\s*\]\]?\s*(#.*)?$")


def _toml_str(s: str) -> str:
    if "'" not in s and "\n" not in s:
        return f"'{s}'"  # リテラル文字列(\ をそのまま書ける)
    return json.dumps(s, ensure_ascii=False)


def _codex_block(client: str) -> list[str]:
    cmd, args = server_command(client)
    return [
        f"[mcp_servers.{NAME}]",
        f"command = {_toml_str(cmd)}",
        "args = [" + ", ".join(_toml_str(a) for a in args) + "]",
        "startup_timeout_sec = 30",
    ]


def _toml_split(lines: list[str]) -> tuple[int, int] | None:
    """[mcp_servers.mcsm] とその下の表([mcp_servers.mcsm.env] など)の範囲。なければ None。"""
    start = None
    for i, ln in enumerate(lines):
        m = _HEAD.match(ln)
        if not m:
            continue
        name = m.group(1).replace('"', "").replace(" ", "")
        mine = name == f"mcp_servers.{NAME}" or name.startswith(f"mcp_servers.{NAME}.")
        if start is None and mine:
            start = i
        elif start is not None and not mine:
            end = i
            while end > start and not lines[end - 1].strip():
                end -= 1
            return start, end
    if start is None:
        return None
    end = len(lines)
    while end > start and not lines[end - 1].strip():
        end -= 1
    return start, end


def _codex_has(p: Path) -> bool:
    try:
        return _toml_split(p.read_text(encoding="utf-8").splitlines()) is not None
    except OSError:
        return False


def _codex_check(text: str, p: Path) -> None:
    import tomllib

    try:
        tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise ClientError(f"書き換えたあとの設定ファイルが正しくならないため、書き込みをやめました({e}): {p}") from None


def _codex_add(p: Path, client: str, backup: bool) -> None:
    text = p.read_text(encoding="utf-8") if p.is_file() else ""
    lines = text.splitlines()
    rng = _toml_split(lines)
    block = _codex_block(client)
    if rng:
        lines[rng[0] : rng[1]] = block
    else:
        while lines and not lines[-1].strip():
            lines.pop()
        lines += ([""] if lines else []) + block
    new = "\n".join(lines) + "\n"
    _codex_check(new, p)
    if backup:
        _backup(p)
    _write_text(p, new)


def _codex_remove(p: Path, backup: bool) -> None:
    if not p.is_file():
        return
    lines = p.read_text(encoding="utf-8").splitlines()
    rng = _toml_split(lines)
    if not rng:
        return
    del lines[rng[0] : rng[1]]
    while rng[0] < len(lines) and rng[0] > 0 and not lines[rng[0]].strip() and not lines[rng[0] - 1].strip():
        del lines[rng[0]]
    new = "\n".join(lines).rstrip() + "\n" if any(ln.strip() for ln in lines) else ""
    _codex_check(new, p)
    if backup:
        _backup(p)
    _write_text(p, new)


# ================= 外から使う =================
def is_added(key: str) -> bool:
    p = config_path(key)
    return _codex_has(p) if key == "codex" else _json_has(p)


def add(key: str, backup: bool = True) -> str:
    """書き足す。どこに書いたかを返す。"""
    if key not in BY_KEY:
        raise ClientError(f"知らないアプリです: {key}")
    p = config_path(key)
    if key == "codex":
        _codex_add(p, key, backup)
        return str(p)
    if key == "claude-code":
        cli = _claude_cli()
        if cli:
            if backup:
                _backup(p)
            cmd, args = server_command(key)
            _run([cli, "mcp", "remove", "--scope", "user", NAME])
            if _run([cli, "mcp", "add", "--scope", "user", NAME, "--", cmd, *args]):
                return "claude mcp add(ユーザー全体)"
        _json_add(p, key, backup and not cli)
        return str(p)
    paths = claude_desktop_paths()
    for q in paths:
        _json_add(q, key, backup)
    return str(paths[0])


def remove(key: str, backup: bool = True) -> None:
    if key not in BY_KEY:
        raise ClientError(f"知らないアプリです: {key}")
    p = config_path(key)
    if key == "codex":
        _codex_remove(p, backup)
        return
    if key == "claude-code":
        cli = _claude_cli()
        if cli and _run([cli, "mcp", "remove", "--scope", "user", NAME]) and not _json_has(p):
            return
        _json_remove(p, backup)
        return
    for q in claude_desktop_paths():
        _json_remove(q, backup)


# ================= Claude Desktop の拡張機能ファイル(.mcpb) =================
def make_mcpb(dest: Path) -> Path:
    """Claude Desktop の「拡張機能 → 詳細設定 → Install Extension…」で入れるファイルを作る。

    中身は manifest.json(このPCの .venv の python で mcsm.mcp_server を起動する)とアイコン。
    ${__dirname} はMSIX版で正しく解決されないことがあるので使わず、python -m で起動する。
    """
    import zipfile

    from .mcp_server import TOOLS
    from .version import __version__

    cmd, args = server_command("claude-desktop")
    manifest = {
        "manifest_version": "0.3",
        "name": "mcsm",
        "display_name": "MCSM(Minecraftサーバー管理)",
        "version": __version__,
        "description": "MCSMで管理しているMinecraftサーバーを、Claudeから操作します(このPCの中だけで動きます)。",
        "author": {"name": "MCSM"},
        "icon": "icon.png",
        "server": {
            "type": "python",
            "entry_point": "server/main.py",
            "mcp_config": {"command": cmd, "args": args, "env": {}},
        },
        "tools": [{"name": t.name, "description": t.description} for t in TOOLS],
        "compatibility": {"platforms": ["win32", "darwin", "linux"]},
    }
    # entry_point は形式上必要。実際の起動は mcp_config の python -m で行う
    main_py = "import runpy\n\nrunpy.run_module('mcsm.mcp_server', run_name='__main__')\n"
    icon = Path(__file__).parent / "ui" / "assets" / "icon.png"
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        z.writestr("server/main.py", main_py)
        if icon.is_file():
            z.write(icon, "icon.png")
    os.replace(tmp, dest)
    return dest
