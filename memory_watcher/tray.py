"""系统托盘图标。

封装 pystray 与 PIL 操作，单独成模块的好处是：
- 主窗口逻辑不再直接依赖 PIL 与 pystray 的 API。
- 后续如果换成 Win32 NotifyIcon 或其他实现，影响面只在这一文件。
"""

import threading

import pystray
from PIL import Image, ImageDraw


def create_tray_image():
    """生成 64x64 蓝色圆形带 M 字的托盘图标。"""
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.ellipse([4, 4, 60, 60], fill="#58a6ff")
    draw.text((20, 14), "M", fill="white")
    return img


def start_tray(on_show, on_quit):
    """创建并启动托盘图标，返回 ``pystray.Icon`` 实例。"""
    icon_image = create_tray_image()
    menu = pystray.Menu(
        pystray.MenuItem("显示窗口", lambda icon, item: on_show(), default=True),
        pystray.MenuItem("退出程序", lambda icon, item: on_quit()),
    )
    icon = pystray.Icon("memory_watcher", icon_image, "内存监控仪", menu)
    threading.Thread(target=icon.run, daemon=True).start()
    return icon
