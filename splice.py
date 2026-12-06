#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把主题、QSS 与 part_ui.py 拼回 modobjects_studio.py。

`modobjects_studio.py` 是可直接运行的完整主程序；`part_ui.py` 是便于维护的
界面层源码。修改界面后运行本脚本，把界面层重新写回主程序。
"""
import io
import os

BASE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(BASE, "modobjects_studio.py")

src = io.open(MAIN, encoding="utf-8").read()
theme = io.open(os.path.join(BASE, "part_theme.py"), encoding="utf-8").read().rstrip() + "\n"
qss = io.open(os.path.join(BASE, "part_qss.txt"), encoding="utf-8").read().strip("\n")
ui = io.open(os.path.join(BASE, "part_ui.py"), encoding="utf-8").read()

# 1) 主题
i = src.index("THEMES: dict[str, dict[str, str]] = {")
j = src.index("# 类型 / 游戏类型的徽标配色", i)
src = src[:i] + theme + "\n" + src[j:]

# 2) QSS
i = src.index('QSS_TEMPLATE = Template("""')
j = src.index("def build_qss(theme", i)
src = src[:i] + 'QSS_TEMPLATE = Template("""\n' + qss + '\n""")\n\n\n' + src[j:]

# 3) UI 层
markers = [
    "\n# =====================================================================\n#  界面层",
    "\n# =====================================================================\n#  图标\n# =====================================================================\n\n"
    "from PySide6.QtCore import (QAbstractTableModel",
]
k = -1
for marker in markers:
    if marker in src:
        k = src.index(marker)
        break
if k < 0:
    raise SystemExit("UI marker not found")
src = src[:k + 1] + ui

io.open(MAIN, "w", encoding="utf-8", newline="\n").write(src)
print("lines:", src.count("\n") + 1, "bytes:", len(src.encode("utf-8")))
