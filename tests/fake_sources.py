"""テスト用の偽ダウンロード元(Mojang と PaperMC Fill v3 の形をまねる)。"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

VANILLA_JAR = b"VANILLA-SERVER-JAR" * 1000
PAPER_JAR = b"PAPER-SERVER-JAR" * 1000
SLOW_JAR = b"S" * (64 * 1024 * 40)


def sha1(b: bytes) -> str:
    return hashlib.sha1(b).hexdigest()


def sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


class FakeSources:
    def __init__(self) -> None:
        self.hits: dict[str, int] = {}
        self.fail_next: int = 0  # 次のN回の /files/ 要求を途中で切る
        handler = self._handler()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()

    def routes(self) -> dict:
        b = self.base
        return {
            "/mojang/manifest.json": {
                "latest": {"release": "1.21.11", "snapshot": "26.1-snapshot-1"},
                "versions": [
                    {"id": "26.1-snapshot-1", "type": "snapshot", "url": f"{b}/mojang/v/26.1-snapshot-1.json"},
                    {"id": "1.21.11", "type": "release", "url": f"{b}/mojang/v/1.21.11.json"},
                    {"id": "1.0", "type": "release", "url": f"{b}/mojang/v/1.0.json"},
                    {"id": "b1.7.3", "type": "old_beta", "url": f"{b}/mojang/v/b.json"},
                ],
            },
            "/mojang/v/1.21.11.json": {
                "id": "1.21.11",
                "javaVersion": {"component": "java-runtime-delta", "majorVersion": 21},
                "downloads": {"server": {"url": f"{b}/files/vanilla.jar", "sha1": sha1(VANILLA_JAR), "size": len(VANILLA_JAR)}},
            },
            "/mojang/v/26.1-snapshot-1.json": {
                "id": "26.1-snapshot-1",
                "javaVersion": {"majorVersion": 25},
                "downloads": {"server": {"url": f"{b}/files/vanilla.jar", "sha1": sha1(VANILLA_JAR), "size": len(VANILLA_JAR)}},
            },
            "/mojang/v/1.0.json": {"id": "1.0", "downloads": {}},
            "/paper/projects/paper": {
                "project": {"id": "paper", "name": "Paper"},
                "versions": {"1.21": ["1.21.11", "1.21.11-pre3", "1.21.4"], "26.1": ["26.1.2"]},
            },
            "/paper/projects/paper/versions/1.21.11/builds": [
                {
                    "id": 7,
                    "channel": "ALPHA",
                    "downloads": {"server:default": {"name": "x.jar", "url": f"{b}/files/bad.jar", "checksums": {"sha256": "0"}}},
                },
                {
                    "id": 5,
                    "channel": "STABLE",
                    "downloads": {
                        "server:default": {
                            "name": "paper-1.21.11-5.jar",
                            "url": f"{b}/files/paper.jar",
                            "size": len(PAPER_JAR),
                            "checksums": {"sha256": sha256(PAPER_JAR)},
                        }
                    },
                },
                {
                    "id": 3,
                    "channel": "STABLE",
                    "downloads": {"server:default": {"name": "old.jar", "url": f"{b}/files/bad.jar", "checksums": {"sha256": "0"}}},
                },
            ],
            "/paper/projects/paper/versions/26.1.2/builds": [],
            "/paper/projects/paper/versions/1.21.4/builds": [
                {
                    "id": 9,
                    "channel": "STABLE",
                    "downloads": {
                        "server:default": {
                            "name": "bad.jar",
                            "url": f"{b}/files/bad.jar",
                            "checksums": {"sha256": sha256(b"something else")},
                        }
                    },
                }
            ],
        }

    def _handler(self):
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):  # 静かにする
                pass

            def do_GET(self):
                outer.hits[self.path] = outer.hits.get(self.path, 0) + 1
                routes = outer.routes()
                if self.path in routes:
                    body = json.dumps(routes[self.path]).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                files = {
                    "/files/vanilla.jar": VANILLA_JAR,
                    "/files/paper.jar": PAPER_JAR,
                    "/files/bad.jar": b"broken!",
                    "/files/slow.jar": SLOW_JAR,
                }
                if self.path in files:
                    data = files[self.path]
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    if outer.fail_next > 0:
                        outer.fail_next -= 1
                        self.wfile.write(data[: len(data) // 3])
                        self.wfile.flush()
                        return  # 途中で切る(Content-Lengthより短い)
                    step = 65536
                    for i in range(0, len(data), step):
                        self.wfile.write(data[i : i + step])
                        if self.path == "/files/slow.jar":
                            time.sleep(0.02)
                    return
                self.send_response(404)
                self.end_headers()

        return H
