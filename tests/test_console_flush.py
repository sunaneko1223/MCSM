"""別の画面を見ている間に届いたログが、ダッシュボードに戻ったときコンソールに出るか。"""

import os
from collections import deque

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from mcsm.ui.main_window import PAGE_DETAIL, PAGE_REMOTE, MainWindow


class _Stack:
    def __init__(self, i: int) -> None:
        self.i = i

    def currentIndex(self) -> int:
        return self.i

    def setCurrentIndex(self, i: int) -> None:
        self.i = i


class _Check:
    def setChecked(self, _on: bool) -> None:
        pass


class _Console:
    def __init__(self) -> None:
        self.rendered: list[tuple[str, str]] = []

    def set_lines(self, lines) -> None:
        self.rendered = list(lines)


class _Detail:
    def __init__(self) -> None:
        self.name = "Bedrock"
        self.console = _Console()
        self.appended: list[tuple[str, str]] = []

    def append_logs(self, batch) -> None:
        self.appended.extend(batch)

    def confirm_leave(self) -> bool:
        return True


class _Win:
    _flush_logs = MainWindow._flush_logs
    go_page = MainWindow.go_page

    def __init__(self, page: int) -> None:
        self.stack = _Stack(page)
        self.rail = {k: _Check() for k in ("list", "detail", "settings", "remote")}
        self.detail_page = _Detail()
        self._logs: dict[str, deque] = {}
        self._log_buf: dict[str, list] = {}
        self._console_stale = False

    def logs_for(self, name: str) -> deque:
        return self._logs.setdefault(name, deque())


def test_logs_from_another_page_show_when_back_on_dashboard() -> None:
    w = _Win(PAGE_REMOTE)  # Web版の設定を見ている間に、Web から起動された
    w._log_buf = {"Bedrock": [("Server started.", "INFO")]}
    w._flush_logs()
    assert w.detail_page.appended == []  # 見えていない画面には描かない
    w.go_page(PAGE_DETAIL)
    assert ("Server started.", "INFO") in w.detail_page.console.rendered


def test_on_dashboard_logs_are_appended_without_full_redraw() -> None:
    w = _Win(PAGE_DETAIL)
    w._log_buf = {"Bedrock": [("Server started.", "INFO")]}
    w._flush_logs()
    assert w.detail_page.appended == [("Server started.", "INFO")]
    w.go_page(PAGE_DETAIL)
    assert w.detail_page.console.rendered == []  # 取りこぼしがなければ描き直さない


def test_logs_of_another_server_do_not_trigger_redraw() -> None:
    w = _Win(PAGE_REMOTE)
    w._log_buf = {"SunanekoSMP": [("Done", "INFO")]}
    w._flush_logs()
    assert w._console_stale is False
    assert list(w.logs_for("SunanekoSMP")) == [("Done", "INFO")]
