"""JVM引数のプリセット: サーバーの種類・バージョン・メモリで出し分ける。"""

from mcsm.ui.settings_tab import AIKAR, AIKAR_BIG, jvm_presets_for


def names(info, xmx):
    return [(t, rec) for t, _a, _n, rec in jvm_presets_for(info, xmx)]


def test_vanilla_small_recommends_none():
    got = names({"type": "vanilla", "version": "1.21.4", "java_major": 21}, 2048)
    assert got[0] == ("なし", True)
    assert not any(rec for t, rec in got[1:])
    assert any(t == "ZGC" for t, _r in got)  # Java 21 なので ZGC も出る


def test_paper_recommends_aikar():
    p = jvm_presets_for({"type": "paper", "version": "1.21.4", "java_major": 21}, 4096)
    rec = [a for _t, a, _n, r in p if r]
    assert rec == [AIKAR]


def test_paper_big_memory_recommends_big_aikar():
    p = jvm_presets_for({"type": "paper", "version": "1.21.4", "java_major": 21}, 16384)
    assert [a for _t, a, _n, r in p if r] == [AIKAR_BIG]
    assert "G1HeapRegionSize=16M" in AIKAR_BIG and "G1NewSizePercent=40" in AIKAR_BIG


def test_zgc_flags_by_java():
    z21 = dict((t, a) for t, a, _n, _r in jvm_presets_for({"type": "paper", "java_major": 21}, 4096))["ZGC"]
    z25 = dict((t, a) for t, a, _n, _r in jvm_presets_for({"type": "paper", "java_major": 25}, 4096))["ZGC"]
    assert z21 == "-XX:+UseZGC -XX:+ZGenerational" and z25 == "-XX:+UseZGC"  # 24以降は ZGenerational が使えない


def test_old_version_has_no_zgc():
    got = [t for t, _r in names({"type": "paper", "version": "1.16.5"}, 4096)]
    assert "ZGC" not in got
