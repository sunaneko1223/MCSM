"""Web版 > インターネットから使う(PC側)の画面試験。偽の Let's Encrypt で、IP の証明書 → HTTPS の入口 → 自分で用意した証明書。"""

import datetime as dt
import os
import ssl
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
sys.path.insert(0, str(Path(__file__).parent))
os.environ["QT_QPA_PLATFORM"] = "offscreen"
home = Path(tempfile.mkdtemp())
os.environ["MCSM_HOME"] = str(home / "app")
os.environ["MCSM_SERVERS_ROOT"] = str(home / "servers")
os.environ["MCSM_BACKUPS_ROOT"] = str(home / "backups")
os.environ["MCSM_IPV6"] = "2001:4860:4860::8844"
fw = home / "fw"
fw.mkdir()
(fw / "status.json").write_text('{"mine": [], "other": []}')
os.environ["MCSM_FIREWALL_FAKE"] = str(fw)

from fake_acme import FakeAcme, free_port  # noqa: E402

cport = free_port()
os.environ["MCSM_ACME_HTTP_PORT"] = str(cport)
fake = FakeAcme(cport)
os.environ["MCSM_ACME_DIRECTORY"] = f"{fake.base}/dir"

import httpx  # noqa: E402
from cryptography import x509  # noqa: E402
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402
from cryptography.x509.oid import NameOID  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox  # noqa: E402

from mcsm.ui import theme  # noqa: E402
from mcsm.ui import web_external_ui as wx  # noqa: E402
from mcsm.ui.client import CoreClient, ensure_core  # noqa: E402
from mcsm.ui.main_window import PAGE_REMOTE, MainWindow  # noqa: E402

app = QApplication([])
app.setStyle("Fusion")
app.setStyleSheet(theme.QSS)
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
warned: list[str] = []
QMessageBox.warning = staticmethod(lambda _p, t, m, *a, **k: warned.append(m))


def pump(sec):
    end = time.time() + sec
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)


def until(cond, sec=30, what=""):
    end = time.time() + sec
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)
        if cond():
            return
    raise SystemExit(f"timeout: {what}")


info = ensure_core()
H = {"Authorization": f"Bearer {info.token}"}
base = f"http://127.0.0.1:{info.port}/api/v1"
lan_port, ext_port = free_port(), free_port()
httpx.put(f"{base}/web/config", json={"enabled": True, "port": lan_port}, headers=H)
httpx.put(f"{base}/web/external", json={"port": ext_port}, headers=H)
w = MainWindow(CoreClient(info))
w.resize(1280, 1000)
w.show()
until(lambda: w.rail["remote"].isVisible(), what="rail")
w.go_page(PAGE_REMOTE)
rp = w.remote_page
rp.show_tab(1)
ex = rp.web_tab.external
until(lambda: ex.info.get("port") == ext_port, what="external loaded")
assert not ex.body.isVisible()

# ---- オンにする → 規約に同意 → 証明書 → 外向けのアドレス ----
wx.TermsDialog.exec = lambda self: (self.agree.setChecked(True), QDialog.DialogCode.Accepted)[1]
ex.enabled.setChecked(True)
try:
    until(lambda: ex.info.get("urls"), 60, "external url")
except SystemExit:
    print("INFO", httpx.get(f"{base}/web/external", headers=H).json(), warned)
    raise
d = ex.info
assert d["agreed"] and d["cert_ok"] and d["cert"]["names"] == ["2001:4860:4860::8844"], d
assert ex.fam["v6"][2].text() == "✓ 外から入れる", ex.fam["v6"][2].text()
assert ex.fam["v4"][2].text().startswith("⚠"), ex.fam["v4"][2].text()  # この試験環境では IPv4 のグローバルアドレスがない
assert "有効" in ex.cert_title.text()
assert (fw / "scripts.log").exists() and "Web版(インターネット)" in (fw / "scripts.log").read_text()  # ファイアウォールも聞いた
log = (fw / "scripts.log").read_text()
assert f"-LocalPort {ext_port} " in log and f"http://+:{cport}/.well-known/acme-challenge/" in log and "MCSM - Web版の証明書" in log, log
assert "-RemoteAddress" not in log.split("Web版(インターネット)")[1].split("\n")[0], log  # 相手は限らない
# 外向けの入口(HTTPS)に本当につながる
ctx = ssl.create_default_context(cadata=fake.ca_pem.decode())
ctx.check_hostname = False
ctx.verify_flags &= ~ssl.VERIFY_X509_STRICT
r = httpx.get(f"https://127.0.0.1:{ext_port}/", verify=ctx)
assert r.status_code == 200
# 招待リンクはインターネットのアドレスが先
inv = httpx.post(f"{base}/web/invites", json={}, headers=H).json()
assert inv["internet"] == 1 and inv["urls"][0].startswith("https://[2001:4860:4860::8844]"), inv
pump(0.4)
rp.web_tab.ensureWidgetVisible(ex)
w.grab().save("/tmp/x_auto.png")
ex.grab().save("/tmp/x_section.png")

# ---- 自分で用意する: .pem と .key をドロップ ----
key = ec.generate_private_key(ec.SECP256R1())
now = dt.datetime.now(dt.UTC)
name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "mc.example.com")])
cert = (
    x509.CertificateBuilder()
    .subject_name(name)
    .issuer_name(name)
    .public_key(key.public_key())
    .serial_number(1)
    .not_valid_before(now)
    .not_valid_after(now + dt.timedelta(days=60))
    .add_extension(x509.SubjectAlternativeName([x509.DNSName("mc.example.com")]), critical=False)
    .sign(key, hashes.SHA256())
)
(home / "c.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
(home / "c.key").write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
ex.domain.setText("mc.example.com")
ex.domain.editingFinished.emit()
until(lambda: ex.info.get("domain") == "mc.example.com", what="domain")
ex.mode_btn["manual"].click()
until(lambda: ex.info.get("mode") == "manual" and not ex.info.get("busy"), 30, "manual")
ex._upload([str(home / "c.pem"), str(home / "c.key")])
until(lambda: (ex.info.get("cert") or {}).get("source") == "manual", 20, "manual cert")
until(lambda: ex.info.get("urls") == [f"https://mc.example.com:{ext_port}"], 20, "manual url")
assert "アドレスと一致" in ex.manual_info.text() and not ex.error.isVisible(), (ex.manual_info.text(), ex.error.text())
assert ex.manual_box.isVisible() and not ex.auto_box.isVisible()
pump(0.4)
ex.grab().save("/tmp/x_manual.png")
# ドメインの確認(この試験環境では見つからない)
ex._check_domain()
until(lambda: "確かめています" not in ex.domain_msg.text(), 20, "domain check")
assert ex.domain_msg.text().startswith("⚠"), ex.domain_msg.text()

# ---- オフ → 入口が閉じる ----
ex.enabled.setChecked(False)
until(lambda: not ex.info.get("enabled") and not ex.info.get("running"), 20, "off")
try:
    httpx.get(f"https://127.0.0.1:{ext_port}/", verify=ctx, timeout=2)
    raise SystemExit("still open")
except httpx.HTTPError:
    pass
assert not warned, warned
w.close()
httpx.post(f"{base}/core/shutdown", headers=H)
fake.close()
print("GUI WEB EXTERNAL SMOKE OK")
