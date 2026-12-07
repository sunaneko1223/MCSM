"""本物のMinecraftサーバーを模したテスト用プログラム。

使い方: python fake_server.py <mode> [<delay秒>]
  normal      起動後にDone行を出し、stdinのstopで終了(コード0)
  crash_start 起動直後に終了コード1で落ちる
  crash_run   Done後、"crash" を受け取ると終了コード3で落ちる
  ignore_stop stopを無視する(停止が終わらない)
  slow_stop   stopを受けてから<delay>秒後に終了
  exit2       stopで終了コード2(停止要求後の終了は正常扱い)
  spam        Done後に大量のログを出す
  jp932       cp932で日本語を出す
  hugeline    改行なしの巨大行を出す
  bindfail    ポート競合メッセージを出して落ちる
"""

import sys
import time

mode = sys.argv[1] if len(sys.argv) > 1 else "normal"
delay = float(sys.argv[2]) if len(sys.argv) > 2 else 0.0


def raw(b: bytes) -> None:
    # 本物のJavaと同様、標準出力が壊れても(コアが落ちても)例外で落ちない
    try:
        sys.stdout.buffer.write(b)
        sys.stdout.buffer.flush()
    except (BrokenPipeError, OSError, ValueError):
        pass


def out(s: str) -> None:
    raw(s.encode("utf-8") + b"\n")


out("[12:00:00] [main/INFO]: Starting minecraft server version fake")
if mode == "crash_start":
    out("[12:00:00] [main/ERROR]: fatal problem")
    sys.exit(1)
if mode == "bindfail":
    out("[12:00:00] [main/ERROR]: **** FAILED TO BIND TO PORT!")
    sys.exit(1)

time.sleep(0.05)
out('[12:00:01 INFO]: Done (0.123s)! For help, type "help"')

if mode == "spam":
    for i in range(20000):
        out(f"[12:00:02] [Server thread/INFO]: line {i}")
if mode == "jp932":
    raw("[12:00:02] [Server thread/INFO]: 日本語メッセージ\n".encode("cp932"))
if mode == "hugeline":
    raw(b"x" * 50000 + b"\n")

online: list[str] = []
for line in sys.stdin.buffer:
    cmd = line.decode("utf-8", "replace").strip()
    if cmd.lstrip("/") == "stop":
        if mode == "ignore_stop":
            continue
        if mode == "nolog_stop":
            sys.exit(0)  # 停止のログを出さずに終わる
        out("[12:00:05 INFO]: Stopping server")
        if mode == "slow_stop":
            time.sleep(delay)
        sys.exit(2 if mode == "exit2" else 0)
    elif cmd == "crash" and mode == "crash_run":
        sys.exit(3)
    elif cmd == "selfstop":
        # ゲーム内のOPが /stop を打った場合をまねる(stdinのstopは来ない)
        out("[12:00:06] [Server thread/INFO]: Stopping the server")
        sys.exit(0)
    elif cmd == "say Stopping server":
        out("[12:00:06 INFO]: [Server] Stopping server")  # チャットの文面は停止扱いにしない
    elif cmd == "tps":
        out("[12:00:07 INFO]: TPS from last 1m, 5m, 15m: *19.5, 20.0, 20.0")
    elif cmd == "tick query":
        out("[12:00:07] [Server thread/INFO]: The game is running normally")
        out("[12:00:07] [Server thread/INFO]: Target tick rate: 20.0 per second.")
        out("[12:00:07] [Server thread/INFO]: Average time per tick: 62.5ms (Target: 50.0ms)")
        out("[12:00:07] [Server thread/INFO]: Percentiles: P50: 60.0ms P95: 70.0ms P99: 80.0ms, sample: 100")
    elif cmd == "save-off":
        out("[12:00:04 INFO]: Automatic saving is now disabled")
    elif cmd == "save-on":
        out("[12:00:04 INFO]: Automatic saving is now enabled")
    elif cmd == "save-all flush":
        out("[12:00:04 INFO]: Saving the game (this may take a moment!)")
        if mode != "nosave":
            out("[12:00:04 INFO]: Saved the game")
    elif cmd.startswith("join "):
        online.append(cmd[5:])
        out(f"[12:00:04 INFO]: {cmd[5:]} joined the game")
    elif cmd.startswith("leave "):
        if cmd[6:] in online:
            online.remove(cmd[6:])
        out(f"[12:00:04 INFO]: {cmd[6:]} left the game")
    elif cmd == "list":
        out(f"[12:00:04 INFO]: There are {len(online)} of a max of 20 players online: {', '.join(online)}")
    elif cmd == "STOP":
        out("[12:00:03 INFO]: Unknown or incomplete command, see below for error")
    else:
        out(f"[12:00:03 INFO]: echo {cmd}")

# 標準入力が閉じられても(コアが落ちても)本物のサーバーと同様に動き続ける。stopは受け付けられない
while True:
    time.sleep(1)
