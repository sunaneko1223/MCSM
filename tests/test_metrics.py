"""モニターの記録(CPU・メモリ・人数・TPS)。"""

import asyncio
import json
import sys
from pathlib import Path

from mcsm.core import metrics as mt
from mcsm.core.command import LaunchConfig
from mcsm.core.events import LogLine


def test_tps_command():
    assert mt.tps_command("paper", "1.21.11") == "tps" and mt.tps_command("spigot", "1.8.8") == "tps"
    assert mt.tps_command("vanilla", "1.21.11") == "tick query" and mt.tps_command("fabric", "26.1.2") == "tick query"
    assert mt.tps_command("vanilla", "1.20.2") is None and mt.tps_command("fabric", "1.16.5") is None
    assert mt.tps_command("velocity", "3.4.0") is None and mt.tps_command("bungeecord", "latest") is None


def test_probe_parses_and_hides():
    p = mt._Probe("tps")
    assert not p("TPS from last 1m, 5m, 15m: 20.0, 20.0, 20.0")  # 送っていないときは隠さない(人が打った tps)
    p.sent()
    assert p("TPS from last 1m, 5m, 15m: *19.5, 20.0, 20.0") and p.value == 19.5
    q = mt._Probe("tick query")
    q.sent()
    assert q("The game is running normally") and q("Target tick rate: 20.0 per second.")
    assert q("Average time per tick: 62.5ms (Target: 50.0ms)") and q.value == 16.0
    assert not q("<Steve> hello")  # ほかの行は出す


def test_bucket_and_summary():
    rows = [(1000 + i * 10, 10.0, 1000 + i, 1, 20.0) for i in range(30)]
    rows += [(1000 + 600 + i * 10, 20.0, 2000, 3, None) for i in range(30)]  # 300秒止まっていた
    pts = mt._bucket(rows, 1000, 1900)
    assert any(p[1] is None for p in pts)  # 止まっていた間で線を切る
    s = mt._summary(rows)
    assert s["cpu"]["max"] == 20.0 and s["players"]["now"] == 3 and s["tps"]["now"] == 20.0 and s["tps"]["avg"] == 20.0
    many = [(i * 10.0, 1.0, 1.0, i % 5, None) for i in range(8640)]
    big = mt._bucket(many, 0, 86400)
    assert len(big) <= mt.POINTS and max(p[3] for p in big) == 4


def test_record_with_fake_server(tmp_path):
    from mcsm.services.server_service import ServerService

    fake = str(Path(__file__).parent / "fake_server.py")
    svc = ServerService(
        tmp_path / "servers.json",
        cmd_factory=lambda: [sys.executable, fake, "normal"],
        precheck_fn=lambda: [],
        backups_root=tmp_path / "bk",
    )
    d = tmp_path / "鯖"
    (d / ".manager").mkdir(parents=True)
    (d / ".manager" / "instance.json").write_text(json.dumps({"type": "paper", "version": "1.21.11"}))
    svc.add_server("鯖", d, LaunchConfig(java_path=sys.executable))
    logs = []
    svc.bus.subscribe(lambda e: isinstance(e, LogLine) and logs.append(e.text))
    clock = [__import__("time").time() + 1]
    m = mt.Metrics(svc, clock=lambda: clock[0])

    async def go():
        await svc.start("鯖")
        mgr = svc._managers["鯖"]
        for _ in range(100):
            await asyncio.sleep(0.05)
            if mgr.state.value == "RUNNING":
                break
        m.tick()  # 記録+tps を送る
        await asyncio.sleep(0.5)
        clock[0] += 10
        m.tick()
        q = m.query("鯖", "600")
        assert q["running"] and q["tps_supported"] and q["xmx_mb"] == mgr.launch.xmx_mb
        assert len(q["points"]) == 2 and q["points"][-1][4] == 19.5 and q["summary"]["tps"]["now"] == 19.5
        assert not any("TPS from last" in t for t in logs)  # 返事はコンソールに出さない
        assert m.query("鯖", "start")["points"]
        await mgr.stop()
        m.tick()
        assert m.query("鯖", "start")["running"] is False and mgr.line_filter is None

    asyncio.run(go())
