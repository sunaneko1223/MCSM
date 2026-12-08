"""イベントバス(状態変化・ログ行・警告)。購読側の例外はコアを止めない。"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .logparse import Level
from .state import State

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class StateChanged:
    server: str
    old: State
    new: State
    info: dict[str, Any] = field(default_factory=dict)  # exit_code, tail など


@dataclass(frozen=True)
class LogLine:
    server: str
    text: str
    level: Level


@dataclass(frozen=True)
class Warn:
    server: str
    code: str
    message: str


@dataclass(frozen=True)
class ServersChanged:
    """サーバーの登録が増えた/減った(一覧の再取得を促す)。"""


@dataclass(frozen=True)
class JobProgress:
    """作成などのジョブの進み具合。"""

    job: dict


@dataclass(frozen=True)
class PlayersChanged:
    """オンラインのプレイヤーが変わった。"""

    server: str
    online: list[str]


@dataclass(frozen=True)
class AiConfirm:
    """AIが消す操作をしようとしている。GUIで「はい/いいえ」を聞く。"""

    id: str
    client: str
    title: str
    text: str


@dataclass(frozen=True)
class AiActivity:
    """AIの操作の記録が1件増えた。"""

    entry: dict


@dataclass(frozen=True)
class SchedulesChanged:
    """スケジュール・自動バックアップの予定や結果が変わった。"""

    server: str


@dataclass(frozen=True)
class PortsChanged:
    """ポートの開放の状態が変わった(UPnP で開けた・閉じた・失敗した)。"""

    server: str


Event = (
    StateChanged | LogLine | Warn | ServersChanged | JobProgress | PlayersChanged | AiConfirm | AiActivity | SchedulesChanged | PortsChanged
)
Subscriber = Callable[[Event], None]


@dataclass(frozen=True)
class WebPending:
    """Web版: 新しいアカウント・端末の許可待ちができた(PCの画面で許可を聞く)。"""

    pending: dict


@dataclass(frozen=True)
class BdsUpdate:
    """統合版公式の新しいバージョン。state: available(出た)/ done(入れた)/ failed(入れられなかった)。"""

    server: str
    current: str
    latest: str
    state: str
    message: str = ""


class EventBus:
    def __init__(self) -> None:
        self._subs: list[Subscriber] = []

    def subscribe(self, fn: Subscriber) -> Callable[[], None]:
        self._subs.append(fn)

        def unsubscribe() -> None:
            if fn in self._subs:
                self._subs.remove(fn)

        return unsubscribe

    def publish(self, event: Event) -> None:
        for fn in list(self._subs):
            try:
                fn(event)
            except Exception:
                log.exception("イベント購読側で例外が発生しました")
