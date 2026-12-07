"""Web版をインターネットから(HTTPS)。外部サービスのアカウントはいらない。

- 外向けの入口: TLS(HTTPS)で、IPv6(::)と IPv4(0.0.0.0)の両方で待つ。ポートは LAN 用とは別(既定 8791)。
- 証明書: 自動(Let's Encrypt。IP アドレスなら約6日・ドメインなら90日。残りが1/3になったら取り直す)か、自分で用意したもの。
- 取るとき: ポート 80 で Let's Encrypt の確認に答える(その間だけ待つ)。ルーターは UPnP(IPv4 は転送・IPv6 は穴あけ)。
- IP が変わったら取り直す。失敗したら1時間は待つ(Let's Encrypt の回数制限のため)。
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import json
import logging
import os
import socket
import ssl
import time
from pathlib import Path

import uvicorn

from ..core import acme
from ..core.webauth import WebAuth
from .web_api import create_web_app
from .web_external_cfg import challenge_port, default_cfg

log = logging.getLogger("mcsm.web")
FWD_KEY = "_web"  # ルーターの開放を覚えておく名前(サーバー名とぶつからない)
RETRY_AFTER = 3600  # 失敗したらこの秒数は自動で取り直さない
CHECK_EVERY = 600


class _TlsServer(uvicorn.Server):
    @contextlib.contextmanager
    def capture_signals(self):
        yield

    async def serve(self, sockets=None) -> None:
        try:
            await super().serve(sockets)
        except SystemExit:
            log.warning("インターネット用の入口を開けませんでした")


def _listen(host: str, port: int) -> socket.socket:
    fam = socket.AF_INET6 if ":" in host else socket.AF_INET
    s = socket.socket(fam, socket.SOCK_STREAM)
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    else:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if fam == socket.AF_INET6:
        s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)  # IPv4 は別のソケット
    s.bind((host, port))
    s.listen(128)
    s.setblocking(False)
    return s


def port_owner(port: int) -> str:
    """そのポートで待っているプログラム(わかれば)。PID 4 は Windows の HTTP サービス(HTTP.sys)。"""
    try:
        import psutil

        pids = {c.pid for c in psutil.net_connections("tcp") if c.laddr and c.laddr.port == port and c.status == psutil.CONN_LISTEN}
    except Exception:
        return ""
    names = []
    for pid in sorted(p for p in pids if p is not None):
        if pid == 4:
            names.append("Windows の HTTP サービス(HTTP.sys。IIS・一部のアプリが使います)")
            continue
        try:
            names.append(f"{psutil.Process(pid).name()}(PID {pid})")
        except Exception:
            names.append(f"PID {pid}")
    return f"使っているプログラム: {'、'.join(names)}" if names else ""


def can_share_httpsys() -> bool:
    return os.name == "nt"


class Responder:
    """ポート 80 で Let's Encrypt の確認(/.well-known/acme-challenge/<token>)にだけ答える小さなサーバー。"""

    def __init__(self, folder: Path | None = None) -> None:
        self.answers: dict[str, str] = {}
        self.servers: list[asyncio.base_events.Server] = []
        self.error = ""
        self.folder = folder
        self.httpsys = None  # Windows で 80 番を HTTP.sys と共有しているとき

    def put(self, token: str, answer: str) -> None:
        self.answers[token] = answer
        if self.httpsys is not None:
            self.httpsys.put(token, answer)

    async def start(self, v4: bool, v6: bool) -> None:
        port = challenge_port()
        hosts = (["::"] if v6 else []) + (["0.0.0.0"] if v4 else [])
        errs = []
        for h in hosts:
            try:
                self.servers.append(await asyncio.start_server(self._handle, sock=_listen(h, port)))
            except OSError as e:
                errs.append(f"{'IPv6' if ':' in h else 'IPv4'}: {e}")
        if errs and not self.servers and can_share_httpsys() and self.folder is not None:
            # IIS など(HTTP.sys)が 80 番を使っている: HTTP.sys と共有して、確認の URL だけ受け持つ
            from ..core import httpsys

            lst = httpsys.Listener(self.folder, port)
            why = await asyncio.to_thread(lst.start)
            if not why:
                self.httpsys = lst
                log.info("ポート %s を Windows の HTTP の仕組みと共有して答えます", port)
                return
            if why == "need_urlacl":
                self.error = (
                    f"ポート {port} は Windows の HTTP の仕組み(HTTP.sys)が使っています。共有して使うための準備がまだです。"
                    "「Windows ファイアウォール(インターネット)」の「許可する」を押してください(Windows の確認が1回出ます)"
                )
                raise acme.AcmeError(self.error)
            errs.append(f"HTTP.sys: {why}")
        if errs and not self.servers:
            who = port_owner(port)
            self.error = (
                f"ポート {port} を使えませんでした。" + (who or "ほかのソフトが使っている可能性があります") + "(" + " / ".join(errs) + ")"
            )
            raise acme.AcmeError(self.error)

    async def _handle(self, r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        try:
            line = (await asyncio.wait_for(r.readline(), 10)).decode("latin-1")
            while (await asyncio.wait_for(r.readline(), 10)) not in (b"\r\n", b"\n", b""):
                pass
            parts = line.split()
            path = parts[1] if len(parts) >= 2 else ""
            prefix = "/.well-known/acme-challenge/"
            ans = self.answers.get(path[len(prefix) :]) if path.startswith(prefix) else None
            if ans is None:
                body, status = b"not found", "404 Not Found"
            else:
                body, status = ans.encode(), "200 OK"
            w.write(
                f"HTTP/1.1 {status}\r\nContent-Type: text/plain\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode() + body
            )
            await w.drain()
        except (TimeoutError, OSError, UnicodeError):
            pass
        finally:
            with contextlib.suppress(Exception):
                w.close()

    async def stop(self) -> None:
        if self.httpsys is not None:
            await asyncio.to_thread(self.httpsys.stop)
            self.httpsys = None
        for s in self.servers:
            s.close()
            with contextlib.suppress(Exception):
                await s.wait_closed()
        self.servers = []


class ExternalWeb:
    def __init__(self, local_app, token: str, auth: WebAuth, service, upload_dir: Path, folder: Path) -> None:
        self.local_app, self.token, self.auth, self.service, self.upload_dir = local_app, token, auth, service, upload_dir
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.cfg_path = self.folder / "external.json"
        self.cert_path, self.key_path = self.folder / "ext_cert.pem", self.folder / "ext_key.pem"
        self.manual_cert, self.manual_key = self.folder / "ext_cert_manual.pem", self.folder / "ext_key_manual.pem"
        self.account_path = self.folder / "acme_account.pem"
        self.state_path = self.folder / "external_state.json"
        self.server: _TlsServer | None = None
        self.task: asyncio.Task | None = None
        self.loop_task: asyncio.Task | None = None
        self.busy = ""  # 今していること(画面に出す)
        self.error = ""
        self.ips: dict = {"v4": "", "v6": "", "v4_error": "", "v6_error": ""}
        self.state = self._load(self.state_path, {"last_try": 0, "last_ok": 0, "failures": {}, "reached": {}})
        self._lock = asyncio.Lock()

    # ---------------- 設定 ----------------
    @staticmethod
    def _load(p: Path, default: dict) -> dict:
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            return {**default, **d} if isinstance(d, dict) else dict(default)
        except (OSError, ValueError):
            return dict(default)

    def _save(self, p: Path, d: dict) -> None:
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, p)

    def config(self) -> dict:
        return self._load(self.cfg_path, default_cfg())

    def set_config(self, **kw) -> dict:
        c = self.config()
        for k, v in kw.items():
            if v is None or k not in c:
                continue
            if k == "port":
                v = int(v)
                if not 1024 <= v <= 65535:
                    raise ValueError("ポートは 1024〜65535 にしてください")
                if v == self.auth.config()["port"]:
                    raise ValueError("LAN 用のポートとは別の番号にしてください")
            if k == "domain":
                v = str(v).strip().lower().rstrip(".")
                if v and (acme.identifier(v)["type"] != "dns" or "." not in v or len(v) > 253):
                    raise ValueError("ドメインの形が正しくありません(例: mc.example.com)")
            if k == "mode" and v not in ("auto", "manual"):
                raise ValueError("取り方が正しくありません")
            c[k] = v
        self._save(self.cfg_path, c)
        return c

    # ---------------- 状態 ----------------
    def active_cert(self) -> tuple[Path, Path] | None:
        c = self.config()
        cp, kp = (self.manual_cert, self.manual_key) if c["mode"] == "manual" else (self.cert_path, self.key_path)
        return (cp, kp) if cp.is_file() and kp.is_file() else None

    def cert_info(self) -> dict | None:
        a = self.active_cert()
        if a is None:
            return None
        try:
            info = acme.cert_info(a[0].read_bytes())
        except (OSError, ValueError):
            return None
        return {**info, "source": self.config()["mode"]}

    def hosts(self) -> list[str]:
        """外向けに使う名前(ドメインがあればそれだけ)。"""
        c = self.config()
        if c["domain"]:
            return [c["domain"]]
        out = []
        if c["v6"] and self.ips["v6"]:
            out.append(self.ips["v6"])
        if c["v4"] and self.ips["v4"]:
            out.append(self.ips["v4"])
        return out

    def urls(self) -> list[str]:
        if not self.running:
            return []
        port = self.config()["port"]
        info = self.cert_info()
        out = []
        for h in self.hosts():
            if info and not acme.covers(info["names"], h):
                continue
            host = f"[{h}]" if ":" in h else h
            out.append(f"https://{host}:{port}")
        return out

    @property
    def running(self) -> bool:
        return self.server is not None and self.server.started and self.task is not None and not self.task.done()

    def info(self) -> dict:
        c = self.config()
        cert = self.cert_info()
        now = time.time()
        renew_at = None
        if cert and c["mode"] == "auto":
            life = cert["not_after"] - cert["not_before"]
            renew_at = max(cert["not_after"] - life / 3, self.state["last_try"] + RETRY_AFTER if self.state.get("last_error") else 0)
        fw = getattr(self.service, "ports", None)
        router = {}
        if fw is not None:
            router = {
                "v4": fw.status_of(FWD_KEY, c["port"], "TCP")["v4"] if FWD_KEY in fw.renewed else "closed",
                "v6": fw.status_of(FWD_KEY, c["port"], "TCP")["v6"] if FWD_KEY in fw.renewed else "closed",
                "v4_error": fw.errors.get(FWD_KEY, ""),
                "v6_error": fw.errors6.get(FWD_KEY, ""),
            }
        return {
            **c,
            "running": self.running,
            "busy": self.busy,
            "error": self.error,
            "ips": dict(self.ips),
            "router": router,
            "cert": cert,
            "cert_ok": bool(cert and cert["not_after"] > now and all(acme.covers(cert["names"], h) for h in self.hosts())),
            "renew_at": renew_at,
            "last_try": self.state.get("last_try", 0),
            "last_ok": self.state.get("last_ok", 0),
            "last_error": self.state.get("last_error", ""),
            "reached": self.state.get("reached", {}),
            "failures": self.state.get("failures", {}),
            "urls": self.urls(),
            "terms_url": acme.TERMS_URL,
            "challenge_port": challenge_port(),
        }

    # ---------------- 起動・停止 ----------------
    async def start(self) -> None:
        """設定どおりに動かす(オンなら: アドレスを調べる → ポートを開ける → 証明書 → 入口)。"""
        async with self._lock:
            self.error = ""
            c = self.config()
            if not c["enabled"]:
                await self._stop_listener()
                await self._close_ports()
                return
            await self._detect()
            await self._open_ports()
            if c["mode"] == "auto" and self._needs_cert():
                await self._issue()
            await self._start_listener()
        if self.loop_task is None or self.loop_task.done():
            self.loop_task = asyncio.get_running_loop().create_task(self._loop())

    async def stop(self) -> None:
        if self.loop_task is not None:
            self.loop_task.cancel()
            with contextlib.suppress(BaseException):
                await self.loop_task
            self.loop_task = None
        async with self._lock:
            await self._stop_listener()
            await self._close_ports()

    async def renew_now(self) -> dict:
        """「今すぐ更新」「外から入れるかテスト」: アドレスを調べ直して、自動なら取り直す。"""
        async with self._lock:
            self.error = ""
            await self._detect()
            await self._open_ports()
            if self.config()["mode"] == "auto":
                await self._issue(force=True)
            await self._start_listener()
        return self.info()

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(CHECK_EVERY)
            try:
                async with self._lock:
                    c = self.config()
                    if not c["enabled"]:
                        continue
                    before = dict(self.ips)
                    await self._detect()
                    fw = getattr(self.service, "ports", None)
                    if before != self.ips:
                        await self._open_ports()
                    elif fw is not None and FWD_KEY in fw.due(time.time()):
                        await asyncio.to_thread(fw.renew, FWD_KEY, self._port_list())
                    if c["mode"] == "auto" and self._needs_cert():
                        await self._issue()
                    if not self.running or before != self.ips:
                        await self._start_listener()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # 次の回にまた試す
                log.warning("インターネット用の入口の見回りに失敗しました: %s", e)

    # ---------------- 中身 ----------------
    async def _detect(self) -> None:
        from ..core import portfwd
        from ..core.ipv6 import global_ipv6

        c = self.config()
        self.busy = "この PC のアドレスを調べています…"
        try:
            v6 = await asyncio.to_thread(global_ipv6) if c["v6"] else ""
            self.ips["v6"], self.ips["v6_error"] = v6 or "", ("" if v6 or not c["v6"] else "この PC に IPv6 のアドレスがありません")
            self.ips["v4"], self.ips["v4_error"] = "", ""
            if c["v4"]:
                fw = getattr(self.service, "ports", None)
                gw = await asyncio.to_thread(fw.gateway) if fw is not None else None
                try:
                    ip = await asyncio.to_thread(portfwd.global_ip, gw)
                    if _public(ip):
                        self.ips["v4"] = ip
                    else:
                        self.ips["v4_error"] = "IPv4 はほかの人と共有の回線のため、外から入れません"
                except portfwd.PortError as e:
                    self.ips["v4_error"] = str(e)
        finally:
            self.busy = ""

    def _port_list(self) -> list[dict]:
        c = self.config()
        ports = [{"port": c["port"], "proto": "TCP"}]
        if c["mode"] == "auto":
            ports.append({"port": challenge_port(), "proto": "TCP"})
        return ports

    async def _open_ports(self) -> None:
        fw = getattr(self.service, "ports", None)
        if fw is None:
            return
        c = self.config()
        fams = tuple(f for f in ("v4", "v6") if c[f] and self.ips[f])
        self.busy = "ルーターのポートを開けています…"
        try:
            await asyncio.to_thread(fw.open, FWD_KEY, self._port_list(), fams)
        finally:
            self.busy = ""

    async def _close_ports(self) -> None:
        fw = getattr(self.service, "ports", None)
        if fw is not None and (FWD_KEY in fw.opened or FWD_KEY in fw.opened6):
            await asyncio.to_thread(fw.close, FWD_KEY)

    def _needs_cert(self) -> bool:
        info = self.cert_info()
        hosts = self.hosts()
        if not hosts:
            return False
        now = time.time()
        if info is None or not all(acme.covers(info["names"], h) for h in hosts):
            # アドレスが変わった・まだない: 失敗したばかりでも、アドレスが前と違えば試す
            return not (self.state.get("last_error") and now - self.state["last_try"] < RETRY_AFTER and self.state.get("hosts") == hosts)
        life = info["not_after"] - info["not_before"]
        if info["not_after"] - now > life / 3:
            return False
        return not (self.state.get("last_error") and now - self.state["last_try"] < RETRY_AFTER)

    def _account_key(self):
        if self.account_path.is_file():
            return acme.load_key(self.account_path.read_bytes())
        k = acme.new_key()
        self.account_path.write_bytes(acme.key_pem(k))
        return k

    async def _issue(self, force: bool = False) -> None:
        c = self.config()
        hosts = self.hosts()
        if not c["agreed"]:
            self.error = "Let's Encrypt の利用規約への同意が必要です"
            return
        if not hosts:
            self.error = "外から使えるアドレスがありません(IPv4・IPv6 の両方とも使えません)"
            return
        if (
            not force
            and self.state.get("last_error")
            and time.time() - self.state["last_try"] < RETRY_AFTER
            and self.state.get("hosts") == hosts
        ):
            return
        self.state.update(last_try=time.time(), hosts=hosts)
        resp = Responder(self.folder / "acme-challenge")
        self.busy = "Let's Encrypt から証明書をもらっています…"
        try:
            await resp.start(True, True)  # 両方で待つ(片方が使えなくても、もう片方で答えられれば続ける)
            key = self._account_key()
            profile = "" if c["domain"] else "shortlived"
            names = list(hosts)
            issued = None
            for _ in range(2):  # IP が複数で一部だけ届かなかったら、届いたものだけでもう一度
                try:
                    issued = await asyncio.to_thread(lambda n=names: acme.Client(key).issue(n, resp.put, profile=profile))
                    break
                except acme.AcmeError as e:
                    fails = e.detail.get("failures") or {}
                    self.state["failures"] = fails
                    ok = [n for n in names if acme.identifier(n)["value"] not in fails]
                    if fails and ok and len(ok) < len(names):
                        names = ok
                        continue
                    raise
            assert issued is not None
            self.cert_path.write_bytes(issued.cert_pem)
            self.key_path.write_bytes(issued.key_pem)
            self.state["reached"] = {("v6" if ":" in h else "v4"): True for h in names if acme.identifier(h)["type"] == "ip"}
            for h in hosts:
                if h not in names:
                    self.state["reached"]["v6" if ":" in h else "v4"] = False
            if c["domain"]:
                self.state["reached"] = {"domain": True}
            self.state.update(last_ok=time.time(), last_error="")
            if len(names) == len(hosts):
                self.state["failures"] = {}
            log.info("証明書をもらいました: %s", ", ".join(names))
        except acme.AcmeError as e:
            fails = e.detail.get("failures") or {}
            msg = str(e)
            if fails:
                msg += ": " + " / ".join(f"{k} — {v}" for k, v in fails.items())
                for k in fails:
                    self.state.setdefault("reached", {})["v6" if ":" in k else ("domain" if c["domain"] else "v4")] = False
            self.state["last_error"] = msg
            self.error = msg
            log.warning("証明書をもらえませんでした: %s", msg)
        except Exception as e:  # ネットにつながらないなど
            self.state["last_error"] = self.error = f"Let's Encrypt につながりませんでした({e})"
        finally:
            self.busy = ""
            await resp.stop()
            self._save(self.state_path, self.state)

    async def _start_listener(self) -> None:
        await self._stop_listener()
        c = self.config()
        a = self.active_cert()
        if a is None:
            if not self.error:
                self.error = "証明書がまだありません"
            return
        try:
            ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
            ctx.load_cert_chain(str(a[0]), str(a[1]))
        except (OSError, ssl.SSLError) as e:
            self.error = f"証明書を読み込めませんでした({e})"
            return
        socks = []
        errs = []
        hosts = (["::"] if c["v6"] or c["domain"] else []) + (["0.0.0.0"] if c["v4"] or c["domain"] else [])
        for h in hosts:
            try:
                socks.append(_listen(h, c["port"]))
            except OSError as e:
                errs.append(str(e))
        if not socks:
            self.error = f"ポート {c['port']} を使えませんでした(ほかのソフトが使っている可能性)"
            return
        app = create_web_app(self.local_app, self.token, self.auth, self.service, self.upload_dir, remote=True)
        cfg = uvicorn.Config(
            app,
            ssl_certfile=str(a[0]),
            ssl_keyfile=str(a[1]),
            log_level="warning",
            log_config=None,
            timeout_graceful_shutdown=2,
        )
        self.server = _TlsServer(cfg)
        self.task = asyncio.get_running_loop().create_task(self.server.serve(sockets=socks))
        for _ in range(100):
            if self.server.started or self.task.done():
                break
            await asyncio.sleep(0.05)
        if not self.server.started:
            self.error = "インターネット用の入口を開けませんでした"
            await self._stop_listener()

    async def _stop_listener(self) -> None:
        if self.server is not None:
            self.server.should_exit = True
            if self.task is not None:
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(self.task, 5)
        self.server, self.task = None, None

    # ---------------- 自分で用意した証明書 ----------------
    async def set_manual(self, cert: bytes, key: bytes) -> dict:
        async with self._lock:
            self.manual_cert.write_bytes(cert)
            self.manual_key.write_bytes(key)
            self.error = ""
            if self.config()["enabled"] and self.config()["mode"] == "manual":
                await self._start_listener()
        return self.info()

    async def remove_manual(self) -> dict:
        async with self._lock:
            for p in (self.manual_cert, self.manual_key):
                with contextlib.suppress(OSError):
                    p.unlink()
            if self.config()["mode"] == "manual":
                await self._stop_listener()
        return self.info()

    async def check_domain(self, domain: str) -> dict:
        """ドメインがこの PC(今の IPv4・IPv6)を指しているか。"""
        domain = domain.strip().lower().rstrip(".")
        await self._detect()
        found: dict[str, list[str]] = {"v4": [], "v6": []}
        for fam, key in ((socket.AF_INET, "v4"), (socket.AF_INET6, "v6")):
            try:
                infos = await asyncio.to_thread(socket.getaddrinfo, domain, None, fam, socket.SOCK_STREAM)
                found[key] = sorted({i[4][0] for i in infos})
            except OSError:
                pass
        res = {"domain": domain, "found": found, "ips": dict(self.ips)}
        res["v6_ok"] = bool(self.ips["v6"]) and any(_same(a, self.ips["v6"]) for a in found["v6"])
        res["v4_ok"] = bool(self.ips["v4"]) and any(_same(a, self.ips["v4"]) for a in found["v4"])
        res["ok"] = res["v6_ok"] or res["v4_ok"]
        return res


def _public(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return a.is_global


def _same(a: str, b: str) -> bool:
    try:
        return ipaddress.ip_address(a) == ipaddress.ip_address(b)
    except ValueError:
        return False
