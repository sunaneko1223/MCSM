import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QPushButton

from mcsm.ui.widgets import Fold


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_fold_remembers_state(qapp) -> None:
    QSettings("MCSM", "MCSM").remove("fold/test/x")
    f = Fold("設定", "test/x", default_open=False)
    assert not f.is_open()
    seen = []
    f.opened.connect(seen.append)
    f.set_open(True)
    assert seen == [True]
    assert Fold("設定", "test/x").is_open()
    QSettings("MCSM", "MCSM").remove("fold/test/x")


def test_fold_right_widget_and_body(qapp) -> None:
    QSettings("MCSM", "MCSM").remove("fold/test/y")
    btn = QPushButton("+ 追加")
    f = Fold("一覧", "test/y", default_open=True, right=btn)
    assert btn.parent() is not None and f.body is not None
    QSettings("MCSM", "MCSM").remove("fold/test/y")
