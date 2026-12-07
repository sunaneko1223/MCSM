"""Let's Encrypt(ACME, RFC 8555)の小さなクライアント。HTTP-01 だけ。

- IP アドレスの証明書は Let's Encrypt の「shortlived」プロファイル(約6日)でだけ出る。ドメインはふつうの(90日)。
- 確認(HTTP-01)は、ポート 80 の /.well-known/acme-challenge/<token> に答える。答えるのは呼び出し側(respond)。
- アカウントの鍵・証明書の鍵は ECDSA P-256。
"""

from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import os
import time
from collections.abc import Callable
from dataclasses import dataclass

import httpx
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.x509.oid import NameOID

LE_DIRECTORY = "https://acme-v02.api.letsencrypt.org/directory"
LE_STAGING = "https://acme-staging-v02.api.letsencrypt.org/directory"
TERMS_URL = "https://letsencrypt.org/repository/"
USER_AGENT = "MCSM (Minecraft Server Manager)"


class AcmeError(Exception):
    def __init__(self, message: str, detail: dict | None = None) -> None:
        super().__init__(message)
        self.detail = detail or {}


def directory_url() -> str:
    return os.environ.get("MCSM_ACME_DIRECTORY") or LE_DIRECTORY


def b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _int_bytes(n: int) -> bytes:
    return n.to_bytes(32, "big")


def new_key() -> ec.EllipticCurvePrivateKey:
    return ec.generate_private_key(ec.SECP256R1())


def key_pem(key) -> bytes:
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())


def load_key(pem: bytes):
    return serialization.load_pem_private_key(pem, password=None)


def jwk(key: ec.EllipticCurvePrivateKey) -> dict:
    return jwk_pub(key.public_key())


def jwk_pub(pub: ec.EllipticCurvePublicKey) -> dict:
    n = pub.public_numbers()
    return {"crv": "P-256", "kty": "EC", "x": b64(_int_bytes(n.x)), "y": b64(_int_bytes(n.y))}


def thumbprint(key) -> str:
    return thumbprint_pub(key.public_key())


def thumbprint_pub(pub) -> str:
    j = jwk_pub(pub)
    raw = json.dumps({"crv": j["crv"], "kty": j["kty"], "x": j["x"], "y": j["y"]}, separators=(",", ":"), sort_keys=True)
    return b64(hashlib.sha256(raw.encode()).digest())


def identifier(name: str) -> dict:
    """IP なら {"type":"ip"}(IPv6 は短い書き方にそろえる)、それ以外は {"type":"dns"}。"""
    try:
        return {"type": "ip", "value": str(ipaddress.ip_address(name.strip("[]")))}
    except ValueError:
        return {"type": "dns", "value": name.strip().lower().rstrip(".")}


def make_csr(key, names: list[str]) -> bytes:
    sans: list[x509.GeneralName] = []
    for n in names:
        i = identifier(n)
        sans.append(x509.IPAddress(ipaddress.ip_address(i["value"])) if i["type"] == "ip" else x509.DNSName(i["value"]))
    b = x509.CertificateSigningRequestBuilder().add_extension(x509.SubjectAlternativeName(sans), critical=False)
    dns = [i for i in map(identifier, names) if i["type"] == "dns"]
    b = b.subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, dns[0]["value"])] if dns else []))
    return b.sign(key, hashes.SHA256()).public_bytes(serialization.Encoding.DER)


@dataclass
class Issued:
    cert_pem: bytes
    key_pem: bytes
    not_after: float
    names: list[str]


class Client:
    """1回の発行に使う。account_key はアカウントの鍵(同じものを使い続ける)。"""

    def __init__(self, account_key, directory: str | None = None, http: httpx.Client | None = None, sleep=time.sleep) -> None:
        self.key = account_key
        self.dir_url = directory or directory_url()
        self.http = http or httpx.Client(timeout=30, headers={"User-Agent": USER_AGENT}, follow_redirects=True)
        self.sleep = sleep
        self.dir: dict = {}
        self.kid = ""
        self.nonce = ""

    # ---- 通信 ----
    def _directory(self) -> dict:
        if not self.dir:
            r = self.http.get(self.dir_url)
            if r.status_code != 200:
                raise AcmeError(f"Let's Encrypt につながりませんでした(HTTP {r.status_code})")
            self.dir = r.json()
        return self.dir

    def _nonce(self) -> str:
        if self.nonce:
            n, self.nonce = self.nonce, ""
            return n
        r = self.http.head(self._directory()["newNonce"])
        return r.headers["Replay-Nonce"]

    def _sign(self, url: str, payload) -> dict:
        prot: dict = {"alg": "ES256", "nonce": self._nonce(), "url": url}
        if self.kid:
            prot["kid"] = self.kid
        else:
            prot["jwk"] = jwk(self.key)
        p64 = b64(json.dumps(prot).encode())
        pl64 = "" if payload is None else b64(json.dumps(payload).encode())
        der = self.key.sign(f"{p64}.{pl64}".encode(), ec.ECDSA(hashes.SHA256()))
        r, s = decode_dss_signature(der)
        return {"protected": p64, "payload": pl64, "signature": b64(_int_bytes(r) + _int_bytes(s))}

    def post(self, url: str, payload=None) -> httpx.Response:
        """payload=None は POST-as-GET。badNonce は1回だけやり直す。"""
        for attempt in range(3):
            r = self.http.post(url, json=self._sign(url, payload), headers={"Content-Type": "application/jose+json"})
            if "Replay-Nonce" in r.headers:
                self.nonce = r.headers["Replay-Nonce"]
            if r.status_code < 400:
                return r
            try:
                d = r.json()
            except ValueError:
                d = {}
            if d.get("type", "").endswith(":badNonce") and attempt < 2:
                continue
            raise AcmeError(_problem(d, r.status_code), d)
        raise AcmeError("Let's Encrypt とのやりとりに失敗しました")

    # ---- 手順 ----
    def account(self) -> str:
        r = self.post(self._directory()["newAccount"], {"termsOfServiceAgreed": True})
        self.kid = r.headers["Location"]
        return self.kid

    def issue(self, names: list[str], respond: Callable[[str, str], None], profile: str = "", timeout: float = 120) -> Issued:
        """names の証明書をもらう。respond(token, 答え) を呼んだら、その答えをポート 80 で返せるようにしておくこと。"""
        if not self.kid:
            self.account()
        order_req: dict = {"identifiers": [identifier(n) for n in names]}
        if profile:
            order_req["profile"] = profile
        r = self.post(self._directory()["newOrder"], order_req)
        order_url, order = r.headers["Location"], r.json()
        tp = thumbprint(self.key)
        failures: dict[str, str] = {}
        for az_url in order["authorizations"]:
            az = self.post(az_url).json()
            ident = az["identifier"]["value"]
            if az["status"] == "valid":
                continue
            ch = next((c for c in az.get("challenges", []) if c["type"] == "http-01"), None)
            if ch is None:
                raise AcmeError(f"{ident}: HTTP-01 の確認が使えません")
            respond(ch["token"], f"{ch['token']}.{tp}")
            self.post(ch["url"], {})
            st = self._wait(az_url, ("valid", "invalid"), timeout)
            if st["status"] != "valid":
                c = next((c for c in st.get("challenges", []) if c["type"] == "http-01"), {})
                failures[ident] = _problem(c.get("error", {}), 0)
        if failures:
            raise AcmeError("外から確かめられませんでした", {"failures": failures})
        ckey = new_key()
        self.post(order["finalize"], {"csr": b64(make_csr(ckey, names))})
        order = self._wait(order_url, ("valid", "invalid"), timeout)
        if order["status"] != "valid":
            raise AcmeError("証明書を発行してもらえませんでした", order.get("error") or {})
        pem = self.post(order["certificate"]).content
        cert = x509.load_pem_x509_certificate(pem)
        return Issued(pem, key_pem(ckey), cert.not_valid_after_utc.timestamp(), names)

    def _wait(self, url: str, done: tuple[str, ...], timeout: float) -> dict:
        end = time.time() + timeout
        while True:
            d = self.post(url).json()
            if d.get("status") in done:
                return d
            if time.time() > end:
                raise AcmeError("Let's Encrypt の確認が時間内に終わりませんでした")
            self.sleep(1.5)


def _problem(d: dict, status: int) -> str:
    """Let's Encrypt のエラーを、利用者向けの日本語に。"""
    t = str(d.get("type", ""))
    detail = str(d.get("detail", ""))
    low = detail.lower()
    if t.endswith(":connection") or "timeout" in low or "connection refused" in low or "connect" in low:
        return "外からポート 80 に届きませんでした(ルーター・ファイアウォールで止まっている可能性)"
    if t.endswith(":rateLimited"):
        return "Let's Encrypt の回数制限にかかりました。しばらく(1時間〜)待ってから試してください"
    if t.endswith(":rejectedIdentifier") or t.endswith(":unsupportedIdentifier"):
        return "このアドレスには証明書を出せません(家の中のアドレス・特別なアドレスなど)"
    if t.endswith(":dns"):
        return "ドメインが見つかりません(DNS の設定を確認してください)"
    if t.endswith(":unauthorized"):
        return "確かめの答えが合いませんでした(別の機械がポート 80 で答えている可能性)"
    return detail or (f"Let's Encrypt がエラーを返しました(HTTP {status})" if status else "Let's Encrypt の確認に失敗しました")


def cert_info(cert_pem: bytes) -> dict:
    """証明書の名前・期限・発行元(画面に出す)。"""
    c = x509.load_pem_x509_certificate(cert_pem)
    names: list[str] = []
    try:
        san = c.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        names = [str(n) for n in san.get_values_for_type(x509.DNSName)] + [str(n) for n in san.get_values_for_type(x509.IPAddress)]
    except x509.ExtensionNotFound:
        pass
    issuer = c.issuer.get_attributes_for_oid(NameOID.ORGANIZATION_NAME) or c.issuer.get_attributes_for_oid(NameOID.COMMON_NAME)
    return {
        "names": names,
        "not_before": c.not_valid_before_utc.timestamp(),
        "not_after": c.not_valid_after_utc.timestamp(),
        "issuer": str(issuer[0].value) if issuer else "",
    }


def covers(names: list[str], host: str) -> bool:
    """証明書の名前に host が入っているか(*.example.com も見る)。"""
    i = identifier(host)
    for n in names:
        j = identifier(n)
        if j["type"] != i["type"]:
            continue
        if j["value"] == i["value"]:
            return True
        if i["type"] == "dns" and j["value"].startswith("*.") and i["value"].split(".", 1)[-1] == j["value"][2:]:
            return True
    return False


def load_upload(data: bytes, password: str = "", key_data: bytes | None = None) -> tuple[bytes, bytes]:
    """自分で用意した証明書 → (証明書PEM(チェーン込み), 鍵PEM)。.pfx/.p12 か、.pem/.crt と .key。"""
    from cryptography.hazmat.primitives.serialization import pkcs12

    if key_data is None and b"-----BEGIN" not in data:  # PKCS#12
        try:
            key, cert, extra = pkcs12.load_key_and_certificates(data, password.encode() if password else None)
        except ValueError as e:
            raise AcmeError("証明書のファイルを開けませんでした(パスワードが違うか、形式が違います)") from e
        if key is None or cert is None:
            raise AcmeError("このファイルには鍵か証明書が入っていません")
        chain = b"".join(c.public_bytes(serialization.Encoding.PEM) for c in [cert, *(extra or [])])
        return chain, key_pem(key)
    blob = data + b"\n" + (key_data or b"")
    try:
        certs = x509.load_pem_x509_certificates(blob)
    except ValueError as e:
        raise AcmeError("証明書(PEM)を読めませんでした") from e
    kb = _first_pem_key(blob)
    if kb is None:
        raise AcmeError("鍵(.key)が見つかりません。証明書と鍵の両方を入れてください")
    try:
        key = serialization.load_pem_private_key(kb, password=password.encode() if password else None)
    except (ValueError, TypeError) as e:
        raise AcmeError("鍵を開けませんでした(パスワード付きの鍵ならパスワードを入れてください)") from e
    leaf = next((c for c in certs if c.public_key().public_numbers() == key.public_key().public_numbers()), None)
    if leaf is None:
        raise AcmeError("証明書と鍵が組になっていません")
    others = [c for c in certs if c is not leaf]
    chain = b"".join(c.public_bytes(serialization.Encoding.PEM) for c in [leaf, *others])
    return chain, key_pem(key)


def _first_pem_key(blob: bytes) -> bytes | None:
    import re

    m = re.search(rb"-----BEGIN ((?:EC |RSA |ENCRYPTED )?PRIVATE KEY)-----.+?-----END \1-----", blob, re.S)
    return m.group(0) if m else None
