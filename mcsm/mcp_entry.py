"""インストーラー版の mcsm-mcp.exe の入口(PyInstaller)。"""

import sys

from mcsm.mcp_server import main

if __name__ == "__main__":
    sys.exit(main())
