import base64

from mcsm.core import firewall, fwhelper


def test_rule_name_is_exact() -> None:
    assert firewall.rule_name("A", "TCP") == "MCSM - A (TCP)"


def test_remove_script_matches_exact_names_only() -> None:
    s = firewall.remove_script("A")
    assert "StartsWith" not in s
    assert "'MCSM - A (TCP)'" in s and "'MCSM - A (UDP)'" in s


def test_status_and_helper_do_not_use_prefix_match() -> None:
    assert "StartsWith" not in firewall.status_script("A", "C:/java/bin/java.exe")
    assert "StartsWith" not in fwhelper.HELPER_PS1


def test_helper_requires_signed_java() -> None:
    assert "Get-AuthenticodeSignature" in fwhelper.HELPER_PS1


def test_install_script_secures_parent_and_rejects_links(tmp_path) -> None:
    s = fwhelper.install_script(tmp_path, "PC\\me", [])
    assert "ReparsePoint" in s
    assert "/setowner" in s


def test_encoded_command_fits_and_roundtrips(tmp_path) -> None:
    script = fwhelper.install_script(tmp_path, "PC\\me", [fwhelper.disable_op(["x"])])
    arg = firewall.encoded_args(script)
    enc = arg.split()[-1]
    assert base64.b64decode(enc).decode("utf-16-le") == script
    assert len(arg) < 32000


def test_fake_apply_keeps_similar_names(tmp_path, monkeypatch) -> None:
    import json

    monkeypatch.setattr(firewall, "FAKE", str(tmp_path))
    (tmp_path / "helper").write_text("installed")
    fwhelper.run(tmp_path, [fwhelper.set_op("A (2)", "C:/j/java.exe", [{"proto": "TCP", "port": 1}])])
    fwhelper.run(tmp_path, [fwhelper.remove_op("A")])
    names = [m["name"] for m in json.loads((tmp_path / "status.json").read_text())["mine"]]
    assert names == ["MCSM - A (2) (TCP)"]
