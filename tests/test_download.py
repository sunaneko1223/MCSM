import pytest

from mcsm.core import download


def test_rejects_http_url(tmp_path) -> None:
    with pytest.raises(download.DownloadError):
        download.download("http://example.com/a.jar", tmp_path / "a.jar", allow_unverified=True, retries=1)
    assert not (tmp_path / "a.jar").exists()
