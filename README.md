# ModObjects Studio

闪电战（Blitzkrieg）`modobjects.xml` 数据库的现代化编辑器。界面按 Windows 资源管理器重做：地址栏面包屑、命令栏、左侧导航、详细列表、右侧详细信息窗格，支持多选、隔行选择、筛选、排序和全局撤销。

当前版本：**2.0.62**。

## 2.0.62 注册表标签标题

mod 注册表标签显示 `Mission Kursk · modobjects.xml`，不再把承载它的 `Kursk-data1.pak` 当成标签标题；基础平台仍显示 `基础平台 · objects.xml`。标签悬停提示保留完整的 `pak :: XML` 来源和 pak 路径。

## 2.0.61 Run 自动识别与多注册表

打开游戏根目录 `Run` 时自动识别 `Run\data\data.pak` 根目录的 `objects.xml` 作为基础平台注册表，并同时打开 `Run\mods\*\Data` 下所有可用的 `modobjects.xml` 标签页。每个标签页有独立的文档、撤销/重做、筛选、排序和保存目标；标签栏右侧 `+` 可继续打开其它注册表。`Objects/modobjects.xml`、`Editor/modobjects.xml` 这类伪注册表不会作为基础平台候选。

## 2.0.60 基础平台兼容

打开 `Run\mods\<Mod>\Data` 时，自动识别同一游戏根目录下的 `Run\data` 作为基础平台并一起索引。基础平台 pak 在数据源列表中带“（基础）”标记，参与路径存在/近似判断、`find_pak` 与“按 pak 内原始顺序”，但不会成为当前 mod 的 `modobjects.xml` 候选；基础平台自己的注册表需直接打开 `Run\data` 或 `Run`，编辑 `data.pak` 根目录的 `objects.xml`。mod 同名资源优先于基础平台，普通 Data 目录行为不变。

## 功能

- 直接读写 Data 目录下的 `*.pak`（ZIP），打开其中的 `modobjects.xml`；保存可写回原 pak，写回前按设置生成备份。
- 保留 XML 注释、根元素前后内容、CRLF 换行和原始编码。
- 资源管理器式多选：`Ctrl` 增减、`Shift` 连续、框选、全选、反选、奇偶行和步长选择。
- 主列表文件夹树、文件夹标签/颜色、数据源备注与颜色。
- 多关键词 / 正则搜索；按 pak、类型、游戏类型筛选。
- 对象默认按 XML 文档顺序显示；支持按 pak、名称、记录数、列排序，以及文件夹内对象排序。
- 文件夹顺序和文件夹内对象顺序完全独立；任何排序都不会自动切到其它顺序。
- 拖动排序只改变显示顺序，不改 XML；保存时可选择把当前显示顺序写回文档。
- 校验路径、重复名称和空字段；校验条可“只看异常”，每一类异常还能单独“独显”。
- 全局撤销 / 重做覆盖编辑、排序、拖动、标签、颜色、备注等操作。
- 内置 pak 压缩包浏览：多标签、导入文件/文件夹、拖入拖出、复制到、解压。
- 亮色 / 深色主题，可收起导航和详细信息窗格。

## 运行

主版本使用 PySide6：

```bash
python -m pip install -r requirements.txt
python modobjects_studio.py
```

## 构建单文件 exe

```bash
python -m pip install pyinstaller
pyinstaller ModObjectsStudio.spec
# 产物：dist/ModObjectsStudio.exe
```

### Windows 7 兼容版

Win7 无法运行 Python 3.9+ / Qt6，需要 Python 3.8 + PySide2 5.15：

```bash
py -3.8 -m venv .venv38
.venv38\Scripts\python -m pip install -r requirements-win7.txt pyinstaller==5.13.2
.venv38\Scripts\python make_win7.py
.venv38\Scripts\pyinstaller ModObjectsStudio-Win7.spec
# 产物：dist/ModObjectsStudio-Win7.exe
```

## 源码结构

```
modobjects_studio.py          完整主程序（可直接运行）
part_ui.py                    界面层源码（维护界面时改这里）
part_theme.py                 主题配色
part_qss.txt                  Qt 样式表
splice.py                     把主题 / QSS / 界面层拼回主程序
make_win7.py                  从主程序生成 PySide2 / Qt5 兼容版
win7/modobjects_studio_win7.py  Win7 生成版（不要手改）
ModObjectsStudio.spec         主版本 PyInstaller 配置
ModObjectsStudio-Win7.spec    Win7 版 PyInstaller 配置
app.ico                       应用图标
```

修改界面后：

```bash
python splice.py
python make_win7.py
```

`modobjects_studio.py` 是可直接运行的完整文件；`part_ui.py` 是它的界面层源文件。`splice.py` 会用 `part_ui.py` 覆盖主程序中的界面段，因此不要只改主程序的界面段而忘了同步 `part_ui.py`。

## 说明

仓库不包含游戏本体、`modobjects.xml`、pak 数据或打包后的 exe；请用自己的《闪电战》安装目录测试。路径校验依赖实际 Data 目录及自动识别的 `Run\data` 基础平台 pak 文件。
