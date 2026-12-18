from mcsm.ui.android_tab import apk_name


def test_apk_name_from_release() -> None:
    d = {"assets": [{"name": "notes.txt"}, {"name": "MCSM-v0.3.3.apk"}]}
    assert apk_name(d) == "MCSM-v0.3.3.apk"


def test_apk_name_falls_back() -> None:
    assert apk_name({}) == "最新版"
    assert apk_name({"assets": "x"}) == "最新版"
    assert apk_name({"assets": [{"name": "<b>.apk"}]}) == "最新版"  # 変な名前は出さない
