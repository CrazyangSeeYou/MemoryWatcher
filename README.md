# Memory Watcher · 内存监控仪

一个基于 `tkinter` + `matplotlib` 的桌面应用，用于实时跟踪 Windows 进程内存占用，并支持把历史数据导出 / 导入为 Excel 进行后续分析。

![Theme](https://img.shields.io/badge/Theme-GitHub%20Dark-0d1117) ![Stack](https://img.shields.io/badge/Stack-Tk%20%2B%20Matplotlib-58a6ff)

---

## 截图

实时监控主界面：

![实时监控](image/Example.png)

导入 Excel 后的独立标签页与悬浮提示：

![导入数据](image/Example2.png)

滚轮缩放与横向滚动条：

![缩放与滚动](image/Example3.png)

---

## 功能概览

- **实时监控**：从系统进程列表中选择一个或多个进程，按秒采样 RSS 内存
- **多曲线绘图**：每个被监控进程一条曲线，颜色与侧边栏行高亮一致
- **悬浮提示**：鼠标移到曲线上显示「时间 / 进程 / 内存」，自动避开图表边缘
- **进程列表交互**：搜索、按列排序、双击添加、监控中的进程自动置顶并按曲线颜色高亮
- **暂停 / 恢复**：一键切换采样
- **自动持久化**：
  - 每 N 分钟（可选 1/3/5）写一份 `autosave_*.xlsx` 到该进程 EXE 同目录的 `memoryrecode/` 下
  - 进程崩溃或程序退出时自动落盘 `crashsave_*.xlsx`
  - `memoryrecode/` 总大小超过 2 GB 时自动按时间清理最旧文件
- **导入导出 Excel**：
  - 一键导出当前所有监控数据
  - 导入历史 Excel：可选「加入当前标签」或「新建标签」，**新标签**互不影响实时监控
  - 同名进程跨标签自动复用同一颜色
- **标签页 (Notebook)**：
  - 第 0 个标签固定为「实时监控」
  - 每次导入新建一个独立标签，带「✕ 关闭此标签」按钮
  - 切换到导入标签时，左侧实时监控操作区会被遮罩遮挡，避免误操作
- **滚轮缩放与横向滚动条**：仅导入标签生效，以鼠标位置为中心缩放 X 轴
- **系统托盘**：启动即驻留托盘，关闭窗口隐藏不退出，托盘菜单可显示窗口或退出

## 项目结构

```
MemoryWatcher/
├── main.py                  # 入口，调用 MemoryMonitorApp
├── MemoryWatcher.spec       # PyInstaller 打包配置
├── README.md
└── memory_watcher/          # 包
    ├── __init__.py          # 导入时修复中文字体
    ├── constants.py         # 路径、颜色、采样、时间范围等常量
    ├── fonts.py             # matplotlib 中文字体修复
    ├── models.py            # ProcessRow 数据模型
    ├── persistence.py       # JSON / Excel 读写、自动备份、清理
    ├── chart_tab.py         # ChartTab：单个标签页的图表组件
    ├── tray.py              # pystray 托盘封装
    └── app.py               # MemoryMonitorApp：主窗口与控制器
```

### 模块职责速查

| 模块 | 职责 |
| --- | --- |
| `constants` | 所有不需要在运行时改变的字面量 |
| `fonts` | 修复 Windows 上 matplotlib 中文乱码 |
| `models` | `ProcessRow`：单个进程的采样数据 |
| `persistence` | 历史 JSON、自动备份、崩溃落盘、导入/导出 Excel、按容量清理 |
| `chart_tab` | `ChartTab`：图表 + 时间范围按钮 + hover + 滚动条；与业务解耦 |
| `tray` | 系统托盘图标（pystray + PIL） |
| `app` | `MemoryMonitorApp`：装配 UI、调度采样与刷新、处理用户交互 |

## 运行

环境依赖：

```bash
pip install psutil matplotlib pystray pillow openpyxl
```

启动：

```bash
python main.py
```

## 打包为单文件 EXE

```bash
pyinstaller MemoryWatcher.spec --noconfirm
```

产物：`dist/MemoryWatcher.exe`。

## 数据存放位置

- 程序临时缓存：`%USERPROFILE%\.memory_watcher\history.json`
- 自动备份与崩溃数据：被监控进程 EXE 同目录下的 `memoryrecode\YYYY-MM-DD\*.xlsx`

## 二次开发提示

- 想修改主题：改 `constants.py` 里的颜色与 `LINE_COLORS`
- 想换持久化方式（如 SQLite）：替换 `persistence.py`，`app.py` 不需要动
- 想新增标签类型：扩展 `ChartTab.kind` 与 `get_rows()`
- 想接其他指标（CPU / 句柄）：在 `app._sample_loop` 写入新 `ProcessRow.history`，或新增并行模型
