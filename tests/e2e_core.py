"""コアを別プロセスで起動し、サーバー起動→コア強制終了→コア再起動で『管理外』検出→強制終了、まで通す手動E2E。"""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

home = Path(tempfile.mkdtemp())
env = {**os.environ, "MCSM_HOME": str(home)}
fake = Path(__file__).parent / "fake_server.py"
sdir = home / "srv"; sdir.mkdir()
# 偽Java: fake_serverを起動するシェルスクリプト(-version は成功させる)
java = home / "java"
java.write_text(f'#!/bin/sh\nif [ "$1" = "-version" ] || [ "$2" = "-version" ]; then exit 0; fi\nexec {sys.executable} {fake} ignore_stop\n')
java.chmod(0o755)
(sdir / "server.jar").write_bytes(b"x"); (sdir / "eula.txt").write_text("eula=true")
(sdir / "server.properties").write_text("server-port=0\n")

def start_core():
    p = subprocess.Popen([sys.executable, "-m", "mcsm.core_main"], env=env, cwd=Path(__file__).parent.parent)
    for _ in range(100):
        if (home / "core.json").exists():
            info = json.loads((home / "core.json").read_text())
            try:
                httpx.get(f"http://127.0.0.1:{info['port']}/api/v1/health", timeout=1); return p, info
            except Exception: pass
        time.sleep(0.1)
    raise SystemExit("core did not start")

def api(info, method, path, **kw):
    return httpx.request(method, f"http://127.0.0.1:{info['port']}/api/v1{path}", headers={"Authorization": f"Bearer {info['token']}"}, timeout=10, **kw)

core, info = start_core()
# 二重起動は拒否される
dup = subprocess.run([sys.executable, "-m", "mcsm.core_main"], env=env, cwd=Path(__file__).parent.parent, capture_output=True, text=True)
assert dup.returncode == 1 and "すでに起動" in dup.stderr, dup
r = api(info, "POST", "/servers", json={"name": "a", "dir": str(sdir), "java_path": str(java)}); assert r.status_code == 200, r.text
r = api(info, "POST", "/servers/a/start"); assert r.status_code == 200, r.text
for _ in range(50):
    if api(info, "GET", "/servers/a").json()["state"] == "RUNNING": break
    time.sleep(0.1)
assert api(info, "GET", "/servers/a").json()["state"] == "RUNNING"
print("1. サーバー稼働中 OK")

core.kill(); core.wait()          # コアが突然死
os.remove(home / "core.json") if (home / "core.json").exists() else None
pid = int((sdir / ".manager" / "server.pid").read_text().split('"pid":')[1].split(",")[0])
import psutil; assert psutil.pid_exists(pid); print("2. コアが死んでもサーバーは生きている OK")

core, info = start_core()
d = api(info, "GET", "/servers/a").json()
assert d["state"] == "ORPHAN" and d["allowed_actions"] == ["kill"], d
print("3. コア再起動で『管理外で稼働中』を検出、操作は強制終了のみ OK")
assert api(info, "POST", "/servers/a/stop").status_code == 409
assert api(info, "POST", "/servers/a/kill", json={"confirm": True}).status_code == 200
assert api(info, "GET", "/servers/a").json()["state"] == "STOPPED"
for _ in range(50):
    if not psutil.pid_exists(pid) or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE: break
    time.sleep(0.1)
assert not psutil.pid_exists(pid) or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
print("4. 強制終了で停止中に戻る OK")
assert api(info, "POST", "/core/shutdown", json={}).status_code == 200
core.wait(timeout=10); assert core.returncode == 0
print("5. コア正常終了 OK")
