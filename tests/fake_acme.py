"""試験用の偽 Let's Encrypt(ACME)。署名(ES256)を本当に確かめ、ポート 80 の答えを本当に取りに行く。

fail: この名前(IP・ドメイン)は「届かない」ことにする。
"""

from __future__ import annotations

import base64
import datetime as dt
import ipaddress
import json
import socket
import threading
import time
import uuid

import httpx
import uvicorn
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.x509.oid import NameOID
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from mcsm.core import acme


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class FakeAcme:
    def __init__(self, challenge_port: int) -> None:
        self.challenge_port = challenge_port
        self.fail: set[str] = set()
        self.profiles: list[str] = []
        self.orders: dict[str, dict] = {}
        self.authz: dict[str, dict] = {}
        self.accounts: dict[str, ec.EllipticCurvePublicKey] = {}
        self.nonces: set[str] = set()
        self.certs: dict[str, bytes] = {}
        self.lifetime = 160 * 3600
        self.ca_key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name(
            [x509.NameAttribute(NameOID.COMMON_NAME, "Fake LE"), x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Fake Encrypt")]
        )
        now = dt.datetime.now(dt.UTC)
        self.ca = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(self.ca_key.public_key())
            .serial_number(1)
            .not_valid_before(now - dt.timedelta(days=1))
            .not_valid_after(now + dt.timedelta(days=30))
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .sign(self.ca_key, hashes.SHA256())
        )
        self.ca_pem = self.ca.public_bytes(serialization.Encoding.PEM)
        self.port = free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.app = self._make()
        self.server = uvicorn.Server(uvicorn.Config(self.app, host="127.0.0.1", port=self.port, log_level="warning"))
        threading.Thread(target=self.server.run, daemon=True).start()
        for _ in range(100):
            if self.server.started:
                break
            time.sleep(0.05)

    def close(self) -> None:
        self.server.should_exit = True

    def _nonce(self) -> str:
        n = uuid.uuid4().hex
        self.nonces.add(n)
        return n

    def _verify(self, body: dict, url: str) -> tuple[dict, dict | None, str]:
        prot = json.loads(_unb64(body["protected"]))
        assert prot["alg"] == "ES256" and prot["url"] == url, prot
        assert prot["nonce"] in self.nonces, "bad nonce"
        self.nonces.discard(prot["nonce"])
        if "jwk" in prot:
            j = prot["jwk"]
            pub = ec.EllipticCurvePublicNumbers(
                int.from_bytes(_unb64(j["x"]), "big"), int.from_bytes(_unb64(j["y"]), "big"), ec.SECP256R1()
            ).public_key()
            kid = ""
        else:
            kid = prot["kid"]
            pub = self.accounts[kid]
        sig = _unb64(body["signature"])
        der = encode_dss_signature(int.from_bytes(sig[:32], "big"), int.from_bytes(sig[32:], "big"))
        pub.verify(der, f"{body['protected']}.{body['payload']}".encode(), ec.ECDSA(hashes.SHA256()))
        payload = json.loads(_unb64(body["payload"])) if body["payload"] else None
        return prot, payload, kid or "", pub  # type: ignore[return-value]

    def _make(self) -> FastAPI:
        app = FastAPI()
        b = lambda p: f"{self.base}{p}"

        def ok(d, status=200, headers=None) -> Response:
            h = {"Replay-Nonce": self._nonce(), **(headers or {})}
            return JSONResponse(d, status_code=status, headers=h)

        @app.get("/dir")
        async def directory():
            return {"newNonce": b("/nonce"), "newAccount": b("/acct"), "newOrder": b("/order")}

        @app.head("/nonce")
        async def nonce():
            return Response(headers={"Replay-Nonce": self._nonce()})

        @app.post("/acct")
        async def acct(req: Request):
            _p, payload, _k, pub = self._verify(await req.json(), b("/acct"))
            assert payload["termsOfServiceAgreed"] is True
            kid = b(f"/acct/{uuid.uuid4().hex[:8]}")
            self.accounts[kid] = pub
            return ok({"status": "valid"}, 201, {"Location": kid})

        @app.post("/order")
        async def order(req: Request):
            _p, payload, kid, _ = self._verify(await req.json(), b("/order"))
            assert kid
            self.profiles.append(payload.get("profile", ""))
            oid = uuid.uuid4().hex[:8]
            azs = []
            for ident in payload["identifiers"]:
                aid = uuid.uuid4().hex[:8]
                tok = uuid.uuid4().hex
                self.authz[aid] = {
                    "identifier": ident,
                    "status": "pending",
                    "challenges": [{"type": "http-01", "url": b(f"/chal/{aid}"), "token": tok, "status": "pending"}],
                    "kid": kid,
                }
                azs.append(b(f"/authz/{aid}"))
            self.orders[oid] = {
                "status": "pending",
                "identifiers": payload["identifiers"],
                "authorizations": azs,
                "finalize": b(f"/fin/{oid}"),
            }
            return ok(self.orders[oid], 201, {"Location": b(f"/ord/{oid}")})

        @app.post("/authz/{aid}")
        async def authz(aid: str, req: Request):
            self._verify(await req.json(), b(f"/authz/{aid}"))
            a = self.authz[aid]
            return ok({k: v for k, v in a.items() if k != "kid"})

        @app.post("/chal/{aid}")
        async def chal(aid: str, req: Request):
            _p, _pl, kid, _ = self._verify(await req.json(), b(f"/chal/{aid}"))
            a = self.authz[aid]
            c = a["challenges"][0]
            value = a["identifier"]["value"]
            want = f"{c['token']}.{acme.thumbprint_pub(self.accounts[kid])}"
            got = ""
            if value not in self.fail:
                try:
                    async with httpx.AsyncClient(timeout=5) as h:
                        r = await h.get(f"http://127.0.0.1:{self.challenge_port}/.well-known/acme-challenge/{c['token']}")
                    got = r.text if r.status_code == 200 else ""
                except httpx.HTTPError:
                    got = ""
            if got == want:
                a["status"] = c["status"] = "valid"
            else:
                a["status"] = c["status"] = "invalid"
                c["error"] = {"type": "urn:ietf:params:acme:error:connection", "detail": f"{value}: Timeout during connect"}
            return ok(c)

        @app.post("/ord/{oid}")
        async def get_order(oid: str, req: Request):
            self._verify(await req.json(), b(f"/ord/{oid}"))
            return ok(self.orders[oid])

        @app.post("/fin/{oid}")
        async def fin(oid: str, req: Request):
            _p, payload, _k, _ = self._verify(await req.json(), b(f"/fin/{oid}"))
            o = self.orders[oid]
            azs = [self.authz[u.rsplit("/", 1)[1]] for u in o["authorizations"]]
            if not all(a["status"] == "valid" for a in azs):
                return ok({"type": "urn:ietf:params:acme:error:orderNotReady", "detail": "not ready"}, 403)
            csr = x509.load_der_x509_csr(_unb64(payload["csr"]))
            san = csr.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
            names = {str(n) for n in san.get_values_for_type(x509.DNSName)} | {str(n) for n in san.get_values_for_type(x509.IPAddress)}
            assert names == {str(ipaddress.ip_address(i["value"])) if i["type"] == "ip" else i["value"] for i in o["identifiers"]}, names
            now = dt.datetime.now(dt.UTC)
            cert = (
                x509.CertificateBuilder()
                .subject_name(x509.Name([]))
                .issuer_name(self.ca.subject)
                .public_key(csr.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - dt.timedelta(minutes=1))
                .not_valid_after(now + dt.timedelta(seconds=self.lifetime))
                .add_extension(san, critical=True)
                .sign(self.ca_key, hashes.SHA256())
            )
            self.certs[oid] = cert.public_bytes(serialization.Encoding.PEM) + self.ca_pem
            o["status"] = "valid"
            o["certificate"] = b(f"/cert/{oid}")
            return ok(o)

        @app.post("/cert/{oid}")
        async def cert(oid: str, req: Request):
            self._verify(await req.json(), b(f"/cert/{oid}"))
            return Response(self.certs[oid], media_type="application/pem-certificate-chain", headers={"Replay-Nonce": self._nonce()})

        return app
