import os
import socket
import subprocess
import sys

import psutil
import pytest

from mcsm.core import pidfile
from mcsm.core.command import InvalidConfig, LaunchConfig, build_command
from mcsm.core.console import LineSplitter, RingBuffer, decode_line
from mcsm.core.logparse import Level, parse_line
from mcsm.core.precheck import port_in_use, read_eula, read_port, run_prechecks


# ---- logparse ----
def test_parse_vanilla():
    p = parse_line("[12:34:56] [Server thread/INFO]: こんにちは")
    assert p.level is Level.INFO and p.message == "こんにちは"


def test_parse_paper():
    p = parse_line("[12:34:56 WARN]: Can't keep up!")
    assert p.level is Level.WARN and p.message == "Can't keep up!"


def test_parse_unknown_kept():
    p = parse_line("\tat java.base/java.lang.Thread.run(Thread.java:1)")
    assert p.level is Level.UNKNOWN and "Thread.run" in p.message


@pytest.mark.parametrize("sec", ["1.234", "1,234", "12"])
def test_done_line_dot_or_comma(sec):
    line = f'[12:00:00 INFO]: Done ({sec}s)! For help, type "help"'
    assert parse_line(line).is_done


def test_bind_failure():
    assert parse_line("[12:00:00 ERROR]: **** FAILED TO BIND TO PORT!").is_bind_failure
    assert parse_line("java.net.BindException: Address already in use").is_bind_failure


# ---- console ----
def test_decode_utf8_cp932_fallback_and_replace():
    assert decode_line("日本語".encode()) == "日本語"
    assert decode_line("日本語".encode("cp932")) == "日本語"
    assert isinstance(decode_line(b"\xff\xfe\xfd"), str)


def test_splitter_lf_crlf_and_chunk_boundary():
    s = LineSplitter()
    data = "あいう\r\nえお\nか".encode()
    out = []
    for i in range(len(data)):  # 1バイトずつ(マルチバイト境界を割る)
        out += s.feed(data[i : i + 1])
    assert out == ["あいう", "えお"]
    assert s.flush() == ["か"]


def test_splitter_long_line_is_split():
    s = LineSplitter(max_chars=100)
    out = s.feed(("あ" * 1000).encode() + b"\n")
    assert all(len(x) <= 100 for x in out) and "".join(out) == "あ" * 1000


def test_splitter_long_without_newline_does_not_grow_forever():
    s = LineSplitter(max_chars=100)
    out = s.feed(("あ" * 5000).encode())
    assert out  # 改行なしでも吐き出す
    assert len(s._buf) <= 100 * 4


def test_ring_buffer_limit():
    r = RingBuffer(5)
    r.extend([str(i) for i in range(10)])
    assert r.tail() == ["5", "6", "7", "8", "9"] and r.tail(2) == ["8", "9"]


# ---- command ----
def test_command_list_no_shell_and_paths_with_space_jp():
    cmd = build_command(LaunchConfig(java_path=r"C:\Program Files\Java\bin\java.exe", jar_name="server.jar"))
    assert cmd[0] == r"C:\Program Files\Java\bin\java.exe"
    assert "-Dfile.encoding=UTF-8" in cmd and cmd[-3:] == ["-jar", "server.jar", "nogui"]
    assert "-Xms1024M" in cmd and "-Xmx2048M" in cmd


@pytest.mark.parametrize(
    "kw",
    [
        dict(java_path=""),
        dict(java_path="j", xms_mb=4096, xmx_mb=1024),
        dict(java_path="j", xmx_mb=0),
        dict(java_path="j", jvm_args=["-Xa\n-jar evil.jar"]),
        dict(java_path="j", jar_name=" server.jar"),
    ],
)
def test_command_invalid(kw):
    with pytest.raises(InvalidConfig):
        build_command(LaunchConfig(**kw))


# ---- pidfile ----
def test_pid_roundtrip_and_alive_is_orphan(tmp_path):
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        pidfile.write_pid(tmp_path, p.pid)
        assert pidfile.find_orphan(tmp_path).pid == p.pid
    finally:
        p.kill()
        p.wait()


def test_pid_dead_is_cleared(tmp_path):
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    pidfile.write_pid(tmp_path, p.pid)
    assert pidfile.find_orphan(tmp_path) is None
    assert not pidfile.pidfile_path(tmp_path).exists()


def test_pid_reused_pid_not_orphan(tmp_path):
    # 自分自身のPIDだが作成時刻が違う記録 → 別プロセスとみなす(E7)
    d = tmp_path / ".manager"
    d.mkdir()
    (d / "server.pid").write_text(f'{{"pid": {os.getpid()}, "create_time": 1.0}}')
    assert pidfile.find_orphan(tmp_path) is None


@pytest.mark.parametrize("content", ["", "xxx", "{}", '{"pid": "a", "create_time": 1}', '{"pid": -1, "create_time": 1}'])
def test_pid_corrupt_discarded(tmp_path, content):
    d = tmp_path / ".manager"
    d.mkdir()
    (d / "server.pid").write_text(content)
    assert pidfile.read_pid(tmp_path) is None
    assert pidfile.find_orphan(tmp_path) is None


def test_kill_pid_does_not_kill_reused(tmp_path):
    me = pidfile.PidRecord(os.getpid(), 1.0)  # 作成時刻不一致
    assert pidfile.kill_pid(me) is True
    assert psutil.pid_exists(os.getpid())  # 自分は生きている


# ---- precheck ----
def test_eula_and_port_parsing(tmp_path):
    assert read_eula(tmp_path) is False
    (tmp_path / "eula.txt").write_text("#x\neula=true\n")
    assert read_eula(tmp_path) is True
    (tmp_path / "eula.txt").write_text("eula = FALSE\n")
    assert read_eula(tmp_path) is False
    assert read_port(tmp_path) == 25565
    (tmp_path / "server.properties").write_text("#c\nserver-port=25570\n")
    assert read_port(tmp_path) == 25570
    (tmp_path / "server.properties").write_text("server-port=abc\n")
    assert read_port(tmp_path) == 25565


def test_port_in_use():
    s = socket.socket()
    s.bind(("0.0.0.0", 0))
    port = s.getsockname()[1]
    s.listen()
    try:
        assert port_in_use(port)
    finally:
        s.close()
    assert not port_in_use(port)


def test_prechecks_order(tmp_path):
    codes = lambda ps: [p.code for p in ps]
    assert codes(run_prechecks(tmp_path / "none", sys.executable)) == ["no_dir"]
    assert codes(run_prechecks(tmp_path, sys.executable)) == ["no_jar"]
    (tmp_path / "server.jar").write_bytes(b"x")
    assert codes(run_prechecks(tmp_path, "/nonexistent/java")) == ["no_java"]
    java = tmp_path / "fakejava"
    java.write_text("#!/bin/sh\nexit 0\n")
    java.chmod(0o755)
    assert "eula" in codes(run_prechecks(tmp_path, str(java)))
    (tmp_path / "eula.txt").write_text("eula=true")
    assert codes(run_prechecks(tmp_path, str(java))) == []


def test_strip_ansi_real_paper_output():
    from mcsm.core.console import strip_ansi

    raw = "\x1b[33;1m[\x1b[32;22mSkinsRestorer\x1b[33;1m] \x1b[0;39m\x1b[32;1m   |  Standalone  |\x1b[0;39m"
    assert strip_ansi(raw) == "[SkinsRestorer]    |  Standalone  |"
    assert strip_ansi("\x1b[34;1m\x1b[4mhttps://x.net/a\x1b[21m\x1b[0;39m") == "https://x.net/a"
    assert strip_ansi("普通の行") == "普通の行"
    assert strip_ansi("\x1b]0;title\x07abc") == "abc"


@pytest.mark.parametrize(
    "line,stopping",
    [
        ("[22:30:55 INFO]: Stopping server", True),
        ("[22:30:55] [Server thread/INFO]: Stopping the server", True),
        ("[22:30:55 INFO]: [Server] Stopping server", False),
        ("[22:30:55 INFO]: <Steve> Stopping server", False),
        ("Stopping server", False),
    ],
)
def test_parse_stopping(line, stopping):
    assert parse_line(line).is_stopping is stopping
