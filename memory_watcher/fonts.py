"""matplotlib 中文字体修复。

Windows 默认无中文 sans-serif，会导致图表标签和提示框出现 □□。
本模块在系统字体目录里查找中文字体，找到则注册到 matplotlib，
确保中英文混排时不出现豆腐块。
"""

import os
import matplotlib
import matplotlib.font_manager as fm


def fix_chinese_font():
    """优先使用系统已安装的中文字体；否则手动从 Windows/Fonts 注册。"""
    candidates = [
        "Microsoft YaHei", "微软雅黑", "SimHei", "黑体",
        "SimSun", "宋体", "KaiTi", "楷体", "Arial Unicode MS",
    ]
    available = {f.name for f in fm.fontManager.ttflist}
    for font in candidates:
        if font in available:
            matplotlib.rcParams["font.family"] = "sans-serif"
            matplotlib.rcParams["font.sans-serif"] = [font, "DejaVu Sans"]
            matplotlib.rcParams["axes.unicode_minus"] = False
            return font

    win_fonts = r"C:\Windows\Fonts"
    for fn in ["msyh.ttc", "msyhbd.ttc", "simhei.ttf", "simsun.ttc"]:
        path = os.path.join(win_fonts, fn)
        if os.path.exists(path):
            fe = fm.FontEntry(fname=path, name="CustomCN")
            fm.fontManager.ttflist.insert(0, fe)
            matplotlib.rcParams["font.sans-serif"] = ["CustomCN", "DejaVu Sans"]
            matplotlib.rcParams["axes.unicode_minus"] = False
            return "CustomCN"

    matplotlib.rcParams["axes.unicode_minus"] = False
    return "DejaVu"
