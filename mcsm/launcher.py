"""インストーラー版の MCSM.exe の入口(PyInstaller)。引数でコアか画面かを分ける。"""

from __future__ import annotations

import sys


def main() -> int:
    if "--core" in sys.argv[1:]:
        import traceback

        from mcsm import crashlog

        sys.argv = [sys.argv[0], "core"]
        try:  # 読み込みの失敗も logs/core-error.log に残す(python -m mcsm.crashlog と同じ)
            from mcsm.core_main import main as core_main

            return core_main()
        except SystemExit:
            raise
        except BaseException:
            crashlog.write("core", traceback.format_exc())
            raise
    from mcsm.app import main as gui_main

    return gui_main()


if __name__ == "__main__":
    sys.exit(main())
