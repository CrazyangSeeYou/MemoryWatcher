"""Memory Watcher 包入口。"""

from .fonts import fix_chinese_font

# 导入即修复字体，确保上层任何模块创建的图表都能正确显示中文
FONT_USED = fix_chinese_font()

from .app import MemoryMonitorApp  # noqa: E402

__all__ = ["MemoryMonitorApp", "FONT_USED"]
