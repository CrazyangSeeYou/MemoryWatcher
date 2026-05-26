"""项目级常量。

集中管理路径、配色、采样间隔、时间范围等不需要修改的字面量，
方便后续主题或参数调整时只动这一个文件。
"""

import os


# ── 持久化路径 ──────────────────────────────────────────────
DATA_DIR = os.path.join(os.path.expanduser("~"), ".memory_watcher")
os.makedirs(DATA_DIR, exist_ok=True)
DATA_FILE = os.path.join(DATA_DIR, "history.json")

# ── 自动保存间隔选项（label, seconds） ─────────────────────
AUTOSAVE_OPTIONS = [
    ("1分钟", 60),
    ("3分钟", 180),
    ("5分钟", 300),
]

# ── 配色（GitHub Dark 风格） ───────────────────────────────
BG_DARK      = "#0d1117"
BG_PANEL     = "#161b22"
BG_CARD      = "#21262d"
ACCENT_BLUE  = "#58a6ff"
ACCENT_GREEN = "#3fb950"
ACCENT_RED   = "#f85149"
ACCENT_GOLD  = "#e3b341"
TEXT_PRIMARY = "#e6edf3"
TEXT_MUTED   = "#8b949e"
BORDER       = "#30363d"
CHART_BG     = "#0d1117"

# ── 采样与历史 ──────────────────────────────────────────────
MAX_HISTORY_DAYS = 30
INTERVAL_MS      = 1000

# ── 曲线颜色循环 ────────────────────────────────────────────
LINE_COLORS = [
    ACCENT_BLUE, ACCENT_GREEN, ACCENT_GOLD, "#ff7b72",
    "#d2a8ff", "#79c0ff", "#56d364", "#ffa657", "#f0883e", "#bc8cff",
]

# ── 时间范围按钮（label, seconds） ─────────────────────────
TIME_RANGES = [
    ("5分钟",   5   * 60),
    ("30分钟",  30  * 60),
    ("1小时",   1   * 3600),
    ("6小时",   6   * 3600),
    ("12小时",  12  * 3600),
    ("24小时",  24  * 3600),
    ("3天",     3   * 86400),
    ("7天",     7   * 86400),
    ("30天",    30  * 86400),
]
