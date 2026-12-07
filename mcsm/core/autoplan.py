"""おまかせ作成のルール(U12)。設計書 13-6。純粋な計算だけ(I/Oなし)。"""

from __future__ import annotations

from dataclasses import asdict, dataclass

PLAY_STYLES = ("vanilla", "plugins")  # バニラのまま / プラグインも入れたい
PLAYER_BUCKETS = ("5", "10", "20", "more")  # 〜5人 / 〜10人 / 〜20人 / それ以上

_MEM_MB = {"5": 2048, "10": 4096, "20": 6144, "more": 8192}
_MAX_PLAYERS = {"5": 5, "10": 10, "20": 20, "more": 50}
_VIEW = {"5": 10, "10": 10, "20": 8, "more": 7}
MIN_MEM_MB = 1024


@dataclass(frozen=True)
class Plan:
    server_type: str
    xmx_mb: int
    xms_mb: int
    max_players: int
    view_distance: int
    reasons: list[str]

    def to_dict(self) -> dict:
        return asdict(self)


def suggest(play_style: str, players: str, total_ram_mb: int) -> Plan:
    if play_style not in PLAY_STYLES:
        raise ValueError("play_style")
    if players not in PLAYER_BUCKETS:
        raise ValueError("players")
    reasons = []
    if play_style == "vanilla":
        stype = "vanilla"
        reasons.append("「バニラのまま」なので、公式のサーバー(Vanilla)にしました。")
    else:
        stype = "paper"
        reasons.append("プラグインが使えて動作も軽い Paper にしました。")

    want = _MEM_MB[players]
    cap = max(MIN_MEM_MB, (total_ram_mb // 2) // 512 * 512)  # PCの半分を上限に、512MB単位
    xmx = min(want, cap)
    label = {"5": "5人まで", "10": "10人まで", "20": "20人まで", "more": "20人より多い"}[players]
    if xmx < want:
        reasons.append(
            f"{label}なら {want // 1024}GB が目安ですが、PCのメモリ({total_ram_mb / 1024:.0f}GB)の半分までにして"
            f" {xmx / 1024:g}GB にしました。"
        )
    else:
        reasons.append(f"{label}の目安として、メモリを {xmx / 1024:g}GB にしました。")
    view = _VIEW[players]
    if view < 10:
        reasons.append(f"人数が多いので、重くならないよう表示距離を {view} にしました。")
    return Plan(
        server_type=stype,
        xmx_mb=xmx,
        xms_mb=min(1024, xmx),
        max_players=_MAX_PLAYERS[players],
        view_distance=view,
        reasons=reasons,
    )
