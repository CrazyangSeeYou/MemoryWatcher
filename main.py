"""程序入口。

运行方式：
    python main.py
打包：
    pyinstaller MemoryWatcher.spec --noconfirm
"""

import tkinter as tk

import matplotlib
matplotlib.use("TkAgg")  # 必须在导入 matplotlib.pyplot 之前

from memory_watcher import MemoryMonitorApp  # noqa: E402


def main():
    root = tk.Tk()
    MemoryMonitorApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
