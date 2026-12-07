"""サーバーの状態と遷移表(純粋なロジック。I/Oを持たない)。

設計書 12-1 / 12-5 に対応。許可された遷移以外はすべて拒否する。
"""

from __future__ import annotations

from enum import StrEnum


class State(StrEnum):
    STOPPED = "STOPPED"  # 停止中
    STARTING = "STARTING"  # 起動中
    RUNNING = "RUNNING"  # 稼働中
    STOPPING = "STOPPING"  # 停止処理中
    CRASHED = "CRASHED"  # 異常終了
    ORPHAN = "ORPHAN"  # 管理外で稼働中

    @property
    def label(self) -> str:
        return _LABELS[self]


_LABELS = {
    State.STOPPED: "停止中",
    State.STARTING: "起動中",
    State.RUNNING: "稼働中",
    State.STOPPING: "停止処理中",
    State.CRASHED: "異常終了",
    State.ORPHAN: "管理外で稼働中",
}


class Action(StrEnum):
    START = "start"
    STOP = "stop"
    RESTART = "restart"
    KILL = "kill"
    SEND_COMMAND = "send_command"


# 許可する遷移(図の8遷移 + 管理外の初期状態)
ALLOWED_TRANSITIONS: dict[State, frozenset[State]] = {
    State.STOPPED: frozenset({State.STARTING}),
    State.STARTING: frozenset({State.RUNNING, State.CRASHED, State.STOPPED}),
    State.RUNNING: frozenset({State.STOPPING, State.CRASHED, State.STOPPED}),
    State.STOPPING: frozenset({State.STOPPED}),
    State.CRASHED: frozenset({State.STARTING}),
    State.ORPHAN: frozenset({State.STOPPED}),
}
# 備考: STARTING/RUNNING -> STOPPED は「強制終了を確認して停止中へ」の経路。
# STOPPING -> STOPPED は「終了を確認」。STOPPED/ORPHAN は起動時の初期状態にもなる。

# 状態ごとに使える操作(12-5 の表。画面とサービス層が共有する)
ALLOWED_ACTIONS: dict[State, frozenset[Action]] = {
    State.STOPPED: frozenset({Action.START}),
    State.STARTING: frozenset({Action.KILL}),
    State.RUNNING: frozenset({Action.STOP, Action.RESTART, Action.KILL, Action.SEND_COMMAND}),
    State.STOPPING: frozenset(),  # 停止処理中は強制終了を含め何も受け付けない
    State.CRASHED: frozenset({Action.START}),
    State.ORPHAN: frozenset({Action.KILL}),
}


class InvalidTransition(Exception):
    def __init__(self, current: State, target: State) -> None:
        super().__init__(f"{current.label}から{target.label}へは移れません")
        self.current = current
        self.target = target


class ActionNotAllowed(Exception):
    def __init__(self, current: State, action: Action) -> None:
        super().__init__(f"{current.label}のときは「{action.value}」を実行できません")
        self.current = current
        self.action = action


def can_transition(current: State, target: State) -> bool:
    return target in ALLOWED_TRANSITIONS[current]


def check_transition(current: State, target: State) -> None:
    if not can_transition(current, target):
        raise InvalidTransition(current, target)


def can_do(current: State, action: Action) -> bool:
    return action in ALLOWED_ACTIONS[current]


def check_action(current: State, action: Action) -> None:
    if not can_do(current, action):
        raise ActionNotAllowed(current, action)
