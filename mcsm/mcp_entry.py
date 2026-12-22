"""インストーラー版の mcsm-mcp.exe の入口(PyInstaller)。"""

import sys

from mcsm.frozen import setup_running

if __name__ == "__main__":
    if setup_running():  # 重い import の前に見て、_internal をつかむ時間を短くする
        print("MCSM を更新しています。終わってからもう一度試してください。", file=sys.stderr)
        sys.exit(1)
    from mcsm.mcp_server import main

    sys.exit(main())
