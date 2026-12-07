"""「インターネットから使う」の既定の設定(cryptography なしでも読める)。"""

import os


def default_cfg() -> dict:
    return {"enabled": False, "port": 8791, "v4": True, "v6": True, "domain": "", "mode": "auto", "agreed": False}


def challenge_port() -> int:
    return int(os.environ.get("MCSM_ACME_HTTP_PORT", "80"))
