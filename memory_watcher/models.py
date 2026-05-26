"""数据模型层。

只放被监控进程的内存数据结构。不依赖 UI、不依赖 psutil，
方便后续单元测试或在不同前端复用。
"""

import time

from .constants import MAX_HISTORY_DAYS


class ProcessRow:
    """对应一个被监控的进程或一列导入的历史数据。

    属性
    ----
    pid : int
        实时监控时为真实 PID；导入数据时为负数 ``fake_pid``。
    name : str
        进程名（导入数据已经过清洗）。
    color : str
        在图表中绘制的曲线颜色，也用于侧边栏行高亮。
    enabled : bool
        实时监控启用标志。导入数据强制为 False，避免被采样线程更新。
    exe_path : str
        进程可执行文件所在目录，用于自动备份 Excel 落地路径。
    history : list[list[float, float]]
        采样数据 ``[[ts, mb], ...]``。
    _segment_start / _segment_history / _last_autosave_path
        2 小时分段自动保存使用的内部状态。
    """

    def __init__(self, pid, name, color, exe_path=""):
        self.pid = pid
        self.name = name
        self.color = color
        self.enabled = True
        self.exe_path = exe_path
        self.history = []
        self._last_autosave_path = ""
        self._segment_start = time.time()
        self._segment_history = []

    def append(self, ts, mb):
        """追加一条采样，并对历史进行长度+时间双重剪裁。"""
        self.history.append([ts, mb])
        cutoff = time.time() - MAX_HISTORY_DAYS * 86400
        if len(self.history) > 5000 and self.history[0][0] < cutoff:
            self.history = [p for p in self.history if p[0] >= cutoff]

    def window(self, seconds):
        """从当前真实时间往前取一段窗口（用于实时监控）。"""
        cutoff = time.time() - seconds
        return [(ts, mb) for ts, mb in self.history if ts >= cutoff]

    def window_from_end(self, seconds):
        """以最后一条采样的时间为锚向前取窗口（用于导入数据）。"""
        if not self.history:
            return []
        end_ts = self.history[-1][0]
        cutoff = end_ts - seconds
        return [(ts, mb) for ts, mb in self.history if ts >= cutoff]
