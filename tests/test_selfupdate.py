from mcsm.core import selfupdate


def _rel(tag: str, url: str, digest: str = "sha256:" + "ab" * 32) -> dict:
    return {"tag_name": tag, "assets": [{"name": "MCSM-Setup-1.0.0.exe", "browser_download_url": url, "size": 1, "digest": digest}]}


GOOD = "https://github.com/sunaneko1223/MCSM/releases/download/v1.0.0/MCSM-Setup-1.0.0.exe"


def test_accepts_own_release() -> None:
    d = selfupdate.latest(force=True, fetch=lambda _u: _rel("v1.0.0", GOOD))
    assert d["url"] == GOOD and d["sha256"] == "ab" * 32


def test_rejects_foreign_url() -> None:
    d = selfupdate.latest(force=True, fetch=lambda _u: _rel("v1.0.0", "https://evil.example/MCSM-Setup.exe"))
    assert d["url"] == ""


def test_rejects_odd_tag() -> None:
    d = selfupdate.latest(force=True, fetch=lambda _u: _rel("v../../x", GOOD))
    assert d["url"] == "" and d["version"] == ""
