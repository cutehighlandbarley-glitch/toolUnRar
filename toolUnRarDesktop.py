#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""独立桌面窗口入口，可直接运行或打包为无控制台 EXE。"""

import sys

from tool_unrar.desktop import main


if __name__ == "__main__":
    # 入口由构建时的脚本确定，用户重命名独立 EXE 仍能选中桌面版更新。
    sys._toolunrar_desktop = True
    raise SystemExit(main())
