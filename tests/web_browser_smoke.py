"""Web版をブラウザ(Playwright + Chrome)で通しで動かす。pytest では走らない(手で: python tests/web_browser_smoke.py)。

コアを uvicorn で本当に起動 → Web版の入口(WebHost)が自分で立ち上がる → 招待 → Webでアカウント作成 →
PC側で許可 → 一覧・各タブ・コンソールのライブ表示・権限での見え方・新しい端末の許可。
"""

import asyncio
import sys
import tempfile
import threading
import time
from pathlib import Path

import httpx
import uvicorn

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from playwright.sync_api import sync_playwright

from mcsm.api.local_api import create_app
from mcsm.core.command import LaunchConfig
from mcsm.services.server_service import ServerService

FAKE = str(Path(__file__).parent / "fake_server.py")
OUT = Path("/tmp/web_shots")
OUT.mkdir(exist_ok=True)
CORE, WEB = 18791, 18792
H = {"Authorization": "Bearer tok"}


def main() -> None:
    tmp = Path(tempfile.mkdtemp())
    svc = ServerService(tmp / "servers.json", cmd_factory=lambda: [sys.executable, FAKE, "normal", "0"], precheck_fn=lambda: [])
    for n in ("survival", "creative"):
        d = tmp / n
        d.mkdir()
        (d / "server.properties").write_text("server-port=25565\nmax-players=20\nmotd=テスト\n")
        svc.add_server(n, d, LaunchConfig(java_path=sys.executable))
    from mcsm.core.webauth import WebAuth

    WebAuth(tmp / "web").set_config(True, WEB)
    app = create_app(svc, "tok")
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=CORE, log_level="warning"))
    threading.Thread(target=lambda: asyncio.run(srv.serve()), daemon=True).start()
    pc = httpx.Client(base_url=f"http://127.0.0.1:{CORE}/api/v1", headers=H, timeout=10)
    for _ in range(50):
        try:
            if pc.get("/web/config").json().get("running"):
                break
        except Exception:
            pass
        time.sleep(0.2)
    cfg = pc.get("/web/config").json()
    assert cfg["running"], cfg
    print("web host:", cfg["addresses"])
    base = f"http://127.0.0.1:{WEB}"

    def approve(role="operator", servers=("survival",)):
        for _ in range(30):
            p = pc.get("/web/overview").json()["pending"]
            if p:
                pid = p[0]["id"]
                r = pc.post(f"/web/pending/{pid}", json={"approve": True, "role": role, "servers": list(servers)})
                assert r.status_code == 200, r.text
                return p[0]
            time.sleep(0.2)
        raise AssertionError("pending が来ない")

    errors: list[str] = []
    with sync_playwright() as pw:
        b = pw.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
        # ---- スマホでアカウント作成(オペレーター・survival だけ)----
        ctx = b.new_context(
            bypass_csp=True,
            viewport={"width": 390, "height": 800},
            user_agent="Mozilla/5.0 (Linux; Android 14; Pixel 8) Chrome/131.0 Mobile",
        )
        page = ctx.new_page()
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: m.type == "error" and errors.append(m.text))
        page.on("dialog", lambda d: (errors.append("dialog: " + d.message), d.dismiss()))
        page.on("response", lambda r: "/command" in r.url and print("command ->", r.status, r.text()))
        page.goto(base + "/")
        page.wait_for_selector("text=PC の MCSM にログイン")
        page.screenshot(path=str(OUT / "01_login.png"))
        inv = pc.post("/web/invites", json={}).json()
        page.goto(base + "/invite/" + inv["token"])
        page.wait_for_selector("text=アカウントを作る")
        ins = page.locator("input")
        ins.nth(0).fill("isikazu")
        ins.nth(1).fill("password123")
        ins.nth(2).fill("password123")
        page.screenshot(path=str(OUT / "02_signup.png"))
        page.click("text=作って PC の許可を待つ")
        page.wait_for_selector("text=PC で許可してください")
        code = page.locator(".code").inner_text().replace(" ", "")
        page.screenshot(path=str(OUT / "03_wait.png"))
        p = approve()
        assert p["code"] == code, (p["code"], code)
        page.wait_for_selector(".card.srv", timeout=8000)
        assert page.locator(".card.srv").count() == 1, "オペレーターには survival だけ見える"
        assert page.locator("text=creative").count() == 0
        assert page.locator("text=+ 新しいサーバー").count() == 0
        page.screenshot(path=str(OUT / "04_list_mobile.png"))
        # 起動 → コンソールにライブで出る
        page.click(".card.srv button:has-text('起動')")
        page.goto(base + "/#/s/survival/console")
        page.wait_for_selector(".console div", timeout=10000)
        page.wait_for_function(
            "document.querySelector('.head .pill') && document.querySelector('.head .pill').className.includes('RUNNING')", timeout=15000
        )
        page.fill("input[placeholder^='コマンド']", "say hello")
        page.keyboard.press("Enter")
        try:
            page.wait_for_function(
                "[...document.querySelectorAll('.console div')].some(d => d.textContent.includes('hello'))", timeout=8000
            )
        except Exception:
            print("CONSOLE:", page.locator(".console").inner_text(), "INPUT:", page.locator("input").first.input_value())
            page.screenshot(path=str(OUT / "fail.png"))
            raise
        page.screenshot(path=str(OUT / "05_console_mobile.png"))
        for tab in ("dash", "players", "worlds", "backups", "schedules", "monitor", "settings", "ports", "more"):
            page.goto(base + f"/#/s/survival/{tab}")
            page.wait_for_timeout(700)
            assert not page.locator(".err").count() or not page.locator(".err").first.inner_text(), (
                tab,
                page.locator(".err").first.inner_text(),
            )
            page.screenshot(path=str(OUT / f"06_{tab}_mobile.png"), full_page=True)
        # オペレーターは設定を変えられない
        page.goto(base + "/#/s/survival/settings")
        page.wait_for_timeout(600)
        assert page.locator("button:has-text('保存')").count() == 0
        # 見えないサーバーは API で 403/404
        r = page.evaluate("fetch('/web/api/v1/servers/creative',{headers:{'X-MCSM':'1'}}).then(r=>r.status)")
        assert r in (403, 404), r
        # PC 側で役割を管理者に
        acc = pc.get("/web/overview").json()["accounts"][0]
        pc.put(f"/web/accounts/{acc['id']}", json={"role": "admin", "servers": "*"})
        # ---- PC のブラウザ(新しい端末 → 許可)----
        ctx2 = b.new_context(bypass_csp=True, viewport={"width": 1366, "height": 860})
        p2 = ctx2.new_page()
        p2.on("pageerror", lambda e: errors.append(str(e)))
        p2.goto(base + "/")
        p2.wait_for_selector("text=PC の MCSM にログイン")
        ins = p2.locator("input")
        ins.nth(0).fill("isikazu")
        ins.nth(1).fill("password123")
        p2.click("button:has-text('ログイン')")
        p2.wait_for_selector("text=新しい端末からのログイン")
        approve()
        p2.wait_for_selector(".card.srv", timeout=8000)
        assert p2.locator(".card.srv").count() == 2
        p2.screenshot(path=str(OUT / "07_list_pc.png"))
        p2.goto(base + "/#/s/survival/settings")
        p2.wait_for_selector("button:has-text('保存')")
        p2.screenshot(path=str(OUT / "08_settings_pc.png"), full_page=True)
        p2.goto(base + "/#/s/survival/dash")
        p2.wait_for_timeout(600)
        p2.screenshot(path=str(OUT / "09_dash_pc.png"))
        p2.goto(base + "/#/create")
        p2.wait_for_selector(".typecard")
        p2.wait_for_timeout(1500)
        p2.screenshot(path=str(OUT / "10_create_pc.png"), full_page=True)
        p2.click("text=統合版")
        p2.wait_for_timeout(500)
        p2.screenshot(path=str(OUT / "11_create_be.png"), full_page=True)
        # 停止
        p2.goto(base + "/#/s/survival/console")
        p2.click(".head button:has-text('停止')")
        p2.wait_for_function("document.querySelector('.head .pill').className.includes('STOPPED')", timeout=20000)
        # ログアウト
        p2.goto(base + "/")
        p2.click("text=ログアウト")
        p2.wait_for_selector("text=PC の MCSM にログイン")
        b.close()
    ext = [e for e in errors if "catalog" not in e and "Failed to load resource" not in e]
    print("errors:", ext)
    assert not ext
    srv.should_exit = True
    print("OK")


if __name__ == "__main__":
    main()
