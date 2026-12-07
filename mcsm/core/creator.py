"""サーバー作成(コアで動く「ジョブ」)。設計書 13-5・13-7。

作業用フォルダ(.<名前>.creating)に作り、全部そろってから正式な名前に変える。
失敗・取り消し時は作業用フォルダを消し、壊れたファイルを残さない。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .download import Cancelled, DownloadError, download
from .sources import JarInfo, SourceError, jar_for

RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
_BAD = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
EXTRA_SPACE_MB = 100


def default_servers_root() -> Path:
    override = os.environ.get("MCSM_SERVERS_ROOT")
    if override:
        return Path(override)
    if os.name == "nt":
        return Path(r"C:\MCSM\servers")
    return Path.home() / "MCSM" / "servers"


def folder_name_problem(name: str) -> str | None:
    """フォルダ名として使えない理由。問題なければNone。"""
    if not name.strip():
        return "名前を入力してください"
    if _BAD.search(name):
        return '名前に \\ / : * ? " < > | は使えません'
    if name != name.strip() or name.endswith("."):
        return "名前の最初と最後に空白や「.」は使えません"
    if name.split(".")[0].upper() in RESERVED:
        return "この名前はWindowsで使えません"
    if len(name) > 64:
        return "名前は64文字以内にしてください"
    return None


def staging_dir(target: Path) -> Path:
    return target.parent / f".{target.name}.creating"


def escape_properties(value: str) -> str:
    """server.properties の値。日本語などは \\uXXXX にして、どの版のサーバーでも読めるようにする。"""
    out = []
    for ch in value:
        if ch in "\\":
            out.append("\\\\")
        elif ch == "\n":
            out.append("\\n")
        elif ord(ch) < 0x20:
            continue
        elif ord(ch) > 0x7E:
            out.append(f"\\u{ord(ch):04x}" if ord(ch) <= 0xFFFF else "".join(f"\\u{ord(c):04x}" for c in _utf16(ch)))
        else:
            out.append(ch)
    return "".join(out)


def _utf16(ch: str) -> str:
    b = ch.encode("utf-16-be")
    return "".join(chr(int.from_bytes(b[i : i + 2], "big")) for i in range(0, len(b), 2))


@dataclass
class CreateRequest:
    name: str
    server_type: str
    version: str
    target_dir: Path
    port: int
    xms_mb: int
    xmx_mb: int
    max_players: int
    view_distance: int
    java_path: str
    java_major: int | None
    eula: bool
    motd: str = ""
    whitelist: bool = False  # 26.3からサーバーの初期値がtrueになったため、必ず明示して書く
    jvm_args: tuple[str, ...] = ()  # 上級者向けの作成で指定できる
    prepare: str = ""  # Spigot・CraftBukkit: "build"(BuildTools)/ "mirror"(ミラーサイト)
    tools_dir: Path | None = None  # BuildTools を置いて使い回す場所(2回目からのビルドが速くなる)
    port_v6: int = 19133  # 統合版公式・PocketMine の IPv6 のポート


@dataclass
class Job:
    id: str
    name: str
    state: str = "running"  # running / done / error / cancelled
    stage: str = "準備中"
    percent: int = 0
    message: str = ""
    kind: str = "create"  # create = サーバー作成 / task = ワールド・バックアップ・プラグインなど
    cancel: threading.Event = field(default_factory=threading.Event)
    code: str = ""  # 失敗の種類(mirror_missing = ミラーサイトにない)
    build: bool = False  # BuildTools でビルドしている(画面をコンソール風にする)
    step: int = -1  # ビルドの段階(0=BuildTools を取得 … 4=仕上げ)
    log: list = field(default_factory=list)  # インストーラー・BuildTools の出力
    sent: int = 0  # 画面に送った行数
    jar_name: str = "server.jar"
    result: dict | None = None  # 終わったときの結果(Java のダウンロードなら置いた場所など)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "state": self.state,
            "stage": self.stage,
            "percent": self.percent,
            "message": self.message,
            "kind": self.kind,
            "code": self.code,
            "build": self.build,
            "step": self.step,
            "result": self.result,
        }

    def event_dict(self) -> dict:
        """画面に送る分。前回から増えた出力の行も付ける。"""
        d = self.to_dict()
        d["lines"] = self.log[self.sent :]
        self.sent = len(self.log)
        return d


def new_job(name: str) -> Job:
    return Job(id=uuid.uuid4().hex[:12], name=name)


def run_create(
    req: CreateRequest,
    job: Job,
    report: Callable[[Job], None],
    jar_lookup: Callable[[str, str], JarInfo] = jar_for,
) -> None:
    """別スレッドで呼ぶ。成功したら job.state='done'。例外は外に出さず job に記録する。"""
    stage_dir = staging_dir(req.target_dir)

    def step(stage: str, percent: int) -> None:
        if job.cancel.is_set():
            raise Cancelled()
        job.stage, job.percent = stage, percent
        report(job)

    try:
        step("ダウンロード情報を取得しています", 2)
        info = jar_lookup(req.server_type, req.version, req.prepare) if req.prepare else jar_lookup(req.server_type, req.version)
        if info.method == "buildtools":
            job.build, job.step = True, 0

        step("空き容量を確認しています", 5)
        req.target_dir.parent.mkdir(parents=True, exist_ok=True)
        need = (info.size or 60 * 1024**2) + EXTRA_SPACE_MB * 1024**2
        if shutil.disk_usage(req.target_dir.parent).free < need:
            raise DownloadError(f"空き容量が足りません(約{need // 1024**2}MB必要です)。")

        if stage_dir.exists():
            shutil.rmtree(stage_dir, ignore_errors=True)
        stage_dir.mkdir(parents=True)

        last = [0.0]

        def progress(done: int, total: int | None) -> None:
            now = time.monotonic()
            if now - last[0] < 0.2 and (total is None or done < total):
                return  # 報告しすぎない(0.2秒ごと)
            last[0] = now
            pct = 8 + int(85 * done / total) if total else 50
            job.stage = f"ダウンロード中 {done / 1024**2:.1f}" + (f" / {total / 1024**2:.1f} MB" if total else " MB")
            job.percent = min(pct, 93)
            report(job)

        if info.method == "buildtools":
            _build_with_buildtools(req, job, report, info, stage_dir, progress)
        elif info.method == "installer":
            step("インストーラーをダウンロードしています", 8)
            inst = stage_dir / ".manager" / "installer.jar"
            download(info.url, inst, sha1=info.sha1, progress=progress, cancel=job.cancel)
            ex = info.extra or {}
            tool = ex.get("tool", "fabric")
            step("インストーラーを動かしています(Minecraft本体もダウンロードします)", 40)
            if tool in ("forge", "neoforge"):
                cmd = [req.java_path, "-jar", str(inst), "--installServer", str(stage_dir)]
            elif tool == "quilt":
                cmd = [req.java_path, "-jar", str(inst), "install", "server", ex["mc"], ex["loader"], "--download-server"]
                cmd.append(f"--install-dir={stage_dir}")
            else:
                cmd = [req.java_path, "-jar", str(inst), "server", "-mcversion", ex["mc"], "-loader", ex["loader"], "-downloadMinecraft"]
            _run_tool(cmd, stage_dir, job, report)
            inst.unlink(missing_ok=True)
            launch_jar = forge_launch(stage_dir, ex) if tool in ("forge", "neoforge") else info.jar_name
            if not launch_jar or not launch_exists(stage_dir, launch_jar):
                raise DownloadError("インストーラーは終わりましたが、起動用のファイルができていませんでした。")
            for junk in ("installer.jar.log", "run.bat", "run.sh"):  # 起動は MCSM がするので、インストーラーの作ったものは片付ける
                (stage_dir / junk).unlink(missing_ok=True)
        elif info.method == "bds":
            _create_bds(info, stage_dir, job, step, progress)
        elif info.method == "pocketmine":
            _create_pocketmine(info, stage_dir, job, step, progress)
        elif info.method == "mirror":
            step("ミラーサイトからダウンロードしています", 8)
            try:
                download(info.url, stage_dir / "server.jar", allow_unverified=True, progress=progress, cancel=job.cancel, retries=1)
            except DownloadError as e:
                job.code = "mirror_missing"
                raise DownloadError(f"ミラーサイトから {req.server_type} {req.version} を取得できませんでした({e})。") from e
            if not zipfile.is_zipfile(stage_dir / "server.jar"):
                job.code = "mirror_missing"
                raise DownloadError("ミラーサイトから受け取ったものが jar ではありませんでした(このバージョンがない可能性があります)。")
        else:
            step("サーバーをダウンロードしています", 8)
            download(
                info.url,
                stage_dir / "server.jar",
                sha1=info.sha1,
                sha256=info.sha256,
                md5=info.md5,
                allow_unverified=info.official_unhashed,
                progress=progress,
                cancel=job.cancel,
            )
            if info.official_unhashed:
                check_jar(stage_dir / "server.jar", "サーバー")
        job.jar_name = launch_jar if info.method == "installer" else info.jar_name
        from .servertypes import get as get_kind

        kind = get_kind(req.server_type)
        step("設定ファイルを書いています", 95)
        if req.eula and kind.needs_eula:
            (stage_dir / "eula.txt").write_text("# MCSMでEULAに同意しました https://aka.ms/MinecraftEULA\neula=true\n", encoding="utf-8")
        props = {
            "server-port": str(req.port),
            "max-players": str(req.max_players),
            "view-distance": str(req.view_distance),
            "motd": escape_properties(req.motd or f"{req.name} (MCSM)"),
            "white-list": "true" if req.whitelist else "false",
            "enforce-whitelist": "true" if req.whitelist else "false",
        }
        if kind.props in ("bds", "pmmp"):
            _write_be_properties(req, kind.props, stage_dir)
        elif kind.props == "je":
            (stage_dir / "server.properties").write_text(
                "#Minecraft server properties (created by MCSM)\n" + "".join(f"{k}={v}\n" for k, v in props.items()),
                encoding="utf-8",
            )
        # プロキシは自分の設定ファイル(velocity.toml / config.yml)を、PowerNukkitX は pnx.yml を最初の起動で作る
        meta = stage_dir / ".manager"
        meta.mkdir(exist_ok=True)
        (meta / "instance.json").write_text(
            json.dumps(
                {
                    "type": kind.key,
                    "version": req.version,
                    "build": info.build,
                    "loader": (info.extra or {}).get("loader"),
                    "prepare": req.prepare or None,
                    "java_major": req.java_major,
                    "edition": kind.edition,
                    "port": req.port,
                    "created_at": time.time(),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

        step("仕上げています", 98)
        if req.target_dir.exists():
            if any(req.target_dir.iterdir()):
                raise DownloadError("保存先のフォルダに、別のファイルができていました。作成を中止しました。")
            req.target_dir.rmdir()
        os.replace(stage_dir, req.target_dir)
        job.state, job.stage, job.percent = "done", "完了", 100
    except Cancelled:
        job.state, job.stage, job.message = "cancelled", "取り消しました", ""
    except (SourceError, DownloadError) as e:
        job.state, job.stage, job.message = "error", "失敗しました", str(e)
    except OSError as e:
        job.state, job.stage, job.message = "error", "失敗しました", f"ファイル操作に失敗しました({e})。"
    except Exception as e:
        job.state, job.stage, job.message = "error", "失敗しました", f"想定外のエラー: {e}"
    finally:
        if job.state != "done" and stage_dir.exists():
            shutil.rmtree(stage_dir, ignore_errors=True)
        report(job)


MAX_LOG_LINES = 5000
_BUILD_LOCK = threading.Lock()  # BuildTools は同じ場所を使い回すので、同時に1つだけ
_BUILD_STEPS = (
    (4, ("Success! Everything compiled", "Copying final")),
    (3, ("Compiling", "[INFO] Building", "Applying patches", "Rebuilding")),
    (2, ("Pulling updates", "Cloning", "Checked out", "Fetching")),
    (1, ("PortableGit", "git version", "Git name", "Git email", "Found version", "Attempting to build")),
)
STEP_NAMES = ("BuildTools を取得", "Git を用意", "ソースを取得", "ビルド", "仕上げ")


def _kill_tree(proc: subprocess.Popen) -> None:
    try:
        import psutil

        parent = psutil.Process(proc.pid)
        for c in parent.children(recursive=True):
            c.kill()
        parent.kill()
    except Exception:
        proc.kill()


def _run_tool(cmd: list[str], cwd: Path, job: Job, report: Callable[[Job], None], on_line=None) -> None:
    """インストーラー・BuildTools を動かし、出力を1行ずつ job.log に流す。失敗・取り消しは例外。"""
    from .precheck import no_window_flags

    job.log.append("[MCSM] " + " ".join(f'"{c}"' if " " in c else c for c in cmd))
    try:
        proc = subprocess.Popen(
            cmd,
            cwd=str(cwd),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=no_window_flags(),
        )
    except OSError as e:
        raise DownloadError(f"Javaを起動できませんでした({e})。Javaのパスを確認してください。") from e

    def stopper() -> None:
        job.cancel.wait()
        if proc.poll() is None:
            _kill_tree(proc)

    threading.Thread(target=stopper, daemon=True).start()
    last = 0.0
    assert proc.stdout is not None
    for raw in proc.stdout:
        line = raw.rstrip("\r\n")
        job.log.append(line)
        if len(job.log) > MAX_LOG_LINES:
            cut = len(job.log) - MAX_LOG_LINES
            del job.log[:cut]
            job.sent = max(0, job.sent - cut)
        if on_line:
            on_line(line)
        now = time.monotonic()
        if now - last > 0.25:
            last = now
            report(job)
    code = proc.wait()
    if job.cancel.is_set():
        raise Cancelled()
    report(job)
    if code != 0:
        tail = next((ln for ln in reversed(job.log) if ln.strip()), "")
        raise DownloadError(f"失敗しました(終了コード {code})。最後の出力: {tail[:200]}")


def forge_launch(stage_dir: Path, ex: dict) -> str:
    """Forge・NeoForge の起動のしかた。1.17 以降は引数ファイル(@libraries/…/win_args.txt)、それより前は forge-*.jar。"""
    lib = ex.get("lib", "")
    if lib and ((stage_dir / lib / "win_args.txt").is_file() or (stage_dir / lib / "unix_args.txt").is_file()):
        return f"@{lib}/win_args.txt"
    jars = sorted(p.name for p in stage_dir.glob("forge-*.jar") if "installer" not in p.name)
    return jars[0] if jars else ""


def launch_exists(server_dir: Path, jar_name: str) -> bool:
    from .command import resolve_launch

    return (Path(server_dir) / resolve_launch(jar_name).lstrip("@")).is_file()


def check_jar(path: Path, what: str) -> None:
    """チェックサムのない公式 jar: 壊れていないか・実行できる jar かを確かめる(違えば消す)。"""
    ok = False
    try:
        with zipfile.ZipFile(path) as z:
            ok = z.testzip() is None and b"Main-Class:" in z.read("META-INF/MANIFEST.MF")
    except (OSError, KeyError, zipfile.BadZipFile):
        ok = False
    if not ok:
        Path(path).unlink(missing_ok=True)
        raise DownloadError(f"{what} の jar が壊れているか、jar ではありませんでした。時間をおいて試してください。")


def _build_with_buildtools(req, job: Job, report, info: JarInfo, stage_dir: Path, progress) -> None:
    """SpigotMC 公式の BuildTools で Spigot / CraftBukkit をビルドする。"""
    tools = Path(req.tools_dir or stage_dir / ".manager" / "buildtools")
    tools.mkdir(parents=True, exist_ok=True)
    if not _BUILD_LOCK.acquire(blocking=False):
        raise DownloadError("ほかのサーバーをビルドしています。終わってから作成してください。")
    try:
        job.stage, job.percent, job.step = "BuildTools を取得しています", 5, 0
        report(job)
        bt = tools / "BuildTools.jar"
        download(info.url, bt, md5=info.md5, allow_unverified=info.official_unhashed, cancel=job.cancel)
        check_jar(bt, "BuildTools.jar")
        job.log.append(f"[MCSM] BuildTools.jar を公式(hub.spigotmc.org)から取得しました (#{info.build or '?'})")
        what = "spigot" if req.server_type == "spigot" else "craftbukkit"

        def on_line(line: str) -> None:
            for n, keys in _BUILD_STEPS:
                if n > job.step and any(k in line for k in keys):
                    job.step = n
                    job.stage = STEP_NAMES[n] + "しています"
                    job.percent = (5, 15, 30, 50, 95)[n]
                    break

        job.step, job.stage, job.percent = 1, "Git を用意しています", 10
        report(job)
        cmd = [req.java_path, "-jar", str(bt), "--rev", req.version, "--compile", what, "--output-dir", str(stage_dir)]
        _run_tool(cmd, tools, job, report, on_line)
        out = sorted(p for p in stage_dir.glob(f"{what}-*.jar") if "sources" not in p.name and "api" not in p.name)
        if not out:
            raise DownloadError("ビルドは終わりましたが、jar が見つかりませんでした。")
        os.replace(out[-1], stage_dir / "server.jar")
        job.step = 4
    finally:
        _BUILD_LOCK.release()


# ================= 統合版 =================
def _create_bds(info: JarInfo, stage_dir: Path, job: Job, step, progress) -> None:
    """公式の ZIP をダウンロードして展開する。公式のチェックサムはないので、壊れていないか・中身が正しいかを確かめる。"""
    from .sources import BROWSER_UA

    step("統合版公式サーバーをダウンロードしています", 8)
    zpath = stage_dir / ".manager" / info.file_name
    urls = [info.url] + ([info.extra["alt"]] if (info.extra or {}).get("alt") else [])
    for n, url in enumerate(urls):
        try:
            download(url, zpath, allow_unverified=True, progress=progress, cancel=job.cancel, retries=2, user_agent=BROWSER_UA)
            break
        except DownloadError:
            if n == len(urls) - 1:
                raise DownloadError(
                    "統合版公式サーバーをダウンロードできませんでした。バージョン番号が正しいか確かめてください"
                    "(ない番号を入れると、このエラーになります)。"
                ) from None
    step("中身を確かめています", 90)
    ok = False
    try:
        with zipfile.ZipFile(zpath) as z:
            names = {n.replace("\\", "/") for n in z.namelist()}
            ok = z.testzip() is None and info.jar_name in names and "server.properties" in names
    except (OSError, zipfile.BadZipFile):
        ok = False
    if not ok:
        zpath.unlink(missing_ok=True)
        raise DownloadError(f"ダウンロードした ZIP が壊れているか、{info.jar_name} が入っていませんでした。時間をおいて試してください。")
    from .ziputil import extract

    step("展開しています", 92)
    extract(zpath, stage_dir, cancel=job.cancel)
    zpath.unlink(missing_ok=True)
    exe = stage_dir / info.jar_name
    if os.name != "nt":
        exe.chmod(exe.stat().st_mode | 0o111)


def _create_pocketmine(info: JarInfo, stage_dir: Path, job: Job, step, progress) -> None:
    """PocketMine-MP.phar と、PocketMine 公式の PHP(サーバーのフォルダの bin/php に置く)。"""
    from .javadl import _extract

    ex = info.extra or {}
    step("PocketMine-MP をダウンロードしています", 8)
    download(info.url, stage_dir / info.jar_name, sha256=info.sha256, progress=progress, cancel=job.cancel)
    step(f"PHP {ex.get('php', '')} をダウンロードしています", 50)
    arc = stage_dir / ".manager" / ex["php_name"]
    download(ex["php_url"], arc, sha256=ex["php_sha256"], progress=progress, cancel=job.cancel)
    step("PHP を展開しています", 92)
    tmp = stage_dir / ".manager" / "php"
    _extract(arc, tmp)
    arc.unlink(missing_ok=True)
    # 中身は bin/php/php.exe(Linux は bin/php7/bin/php)。どちらでも bin の下をそのまま使う
    src = tmp / "bin" if (tmp / "bin").is_dir() else tmp
    shutil.move(str(src), str(stage_dir / "bin"))
    shutil.rmtree(tmp, ignore_errors=True)
    if not php_path(stage_dir):
        raise DownloadError("PHP を展開しましたが、php が見つかりませんでした。")


def php_path(server_dir: Path) -> str:
    """サーバーのフォルダの中の PHP(サーバーのフォルダからの相対パス)。なければ ""。"""
    for rel in ("bin/php/php.exe", "bin/php7/bin/php", "bin/php/bin/php", "bin/php/php"):
        if (Path(server_dir) / rel).is_file():
            return rel
    return ""


def _write_be_properties(req: CreateRequest, schema: str, stage_dir: Path) -> None:
    """統合版公式は ZIP に入っている server.properties を書き換える。PocketMine は新しく作る。日本語はそのまま UTF-8 で。"""
    from .properties import PropertiesFile

    name = (req.motd or f"{req.name} (MCSM)").replace("\n", " ").replace("\r", " ").replace(";", " ")
    pf = PropertiesFile.load(stage_dir / "server.properties", raw_utf8=True)
    values = {
        "server-port": str(req.port),
        "server-portv6": str(req.port_v6),
        "max-players": str(req.max_players),
    }
    if schema == "bds":
        values.update({"server-name": name, "allow-list": "true" if req.whitelist else "false"})
    else:
        values.update({"motd": name, "white-list": "true" if req.whitelist else "false", "language": "eng"})
    for k, v in values.items():
        pf.set(k, v)
    pf.save(check_conflict=False)


def read_instance(server_dir: Path) -> dict:
    try:
        return json.loads((Path(server_dir) / ".manager" / "instance.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
