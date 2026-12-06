#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从主源码生成 Windows 7 / Qt5（PySide2）兼容副本。

主源码保持 PySide6；Win7 版只做最小机械替换：
  · PySide6 -> PySide2
  · QAction 从 QtWidgets 导入（Qt5）
  · exec() -> exec_()
其余保持一致，便于两边同步。
"""
import os
import re

ROOT = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(ROOT, "modobjects_studio.py")
OUT_DIR = os.path.join(ROOT, "win7")
OUT = os.path.join(OUT_DIR, "modobjects_studio_win7.py")

text = open(SRC, "r", encoding="utf-8").read()

# 1) Qt 绑定
text = text.replace("PySide6", "PySide2")

# 2) QAction：Qt5 在 QtWidgets 中
text = re.sub(r"from PySide2\.QtGui import \(QAction,\s*",
              "from PySide2.QtGui import (", text, count=1)
text = re.sub(r"from PySide2\.QtWidgets import \(QAbstractItemView, QApplication,",
               "from PySide2.QtWidgets import (QAbstractItemView, QAction, QApplication,",
               text, count=1)

# 3) Qt5 的 exec 是 exec_
text = re.sub(r"\.exec\(", ".exec_(", text)

# 4) Qt5 的鼠标/拖放事件坐标是 event.pos()，Qt6 才是 event.position()
text = text.replace(".position().toPoint()", ".pos()")

os.makedirs(OUT_DIR, exist_ok=True)
open(OUT, "w", encoding="utf-8", newline="\n").write(text)
print("written", OUT, len(text), "bytes")
