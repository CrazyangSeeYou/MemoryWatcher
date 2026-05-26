"""单个标签页的图表组件。

封装一个 matplotlib 图表 + 时间范围工具栏 + 鼠标悬浮提示 +
（仅导入页签）滚轮缩放与横向滚动条。

`MemoryMonitorApp` 中 Notebook 的每个 tab 对应一个 `ChartTab` 实例：
- ``kind="live"`` 标签：数据来自 ``app.tracked``，由实时采样写入。
- ``kind="import"`` 标签：数据来自 ``imported_rows``，只读。
"""

import bisect
import datetime
import tkinter as tk

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure
from matplotlib.offsetbox import (TextArea, DrawingArea, HPacker, VPacker,
                                   AnnotationBbox)
from matplotlib.patches import Rectangle
from tkinter import ttk

from .constants import (ACCENT_BLUE, ACCENT_RED, BG_CARD, BG_DARK, BG_PANEL,
                         BORDER, CHART_BG, TEXT_MUTED, TEXT_PRIMARY, TIME_RANGES)


class ChartTab:
    """Notebook 内的一页：自带图表、坐标轴、悬浮 tooltip 与时间范围按钮。"""

    def __init__(self, app, parent, kind="live", title="实时监控"):
        self.app = app
        self.kind = kind  # "live" 或 "import"
        self.title = title
        self.imported_rows = []
        self.cur_range_sec = TIME_RANGES[0][1]
        self.cur_range_label = TIME_RANGES[0][0]

        self._chart_dirty = True
        self._hover_artists = []
        self._chart_lines = []
        self._last_hover_xy = None
        self._hover_active = False
        self._hover_after_id = None
        self._pending_hover_event = None
        self._resize_after_id = None

        # 数据范围与用户当前可见区间，用于滚轮缩放/滚动条联动
        self._data_xlim = None
        self._user_xlim = None
        self._suppress_scroll = False

        self.frame = tk.Frame(parent, bg=BG_DARK)
        self._build_toolbar()
        self._build_canvas()

    # ── UI 构建 ─────────────────────────────────────────────

    def _build_toolbar(self):
        tb = tk.Frame(self.frame, bg=BG_PANEL, pady=5)
        tb.pack(fill=tk.X)
        tk.Label(tb, text="时间范围：", font=("Microsoft YaHei UI", 9),
                 fg=TEXT_MUTED, bg=BG_PANEL).pack(side=tk.LEFT, padx=(12, 4))

        self.range_btns = {}
        for label, sec in TIME_RANGES:
            b = tk.Button(
                tb, text=label, font=("Microsoft YaHei UI", 9),
                fg=TEXT_MUTED, bg=BG_CARD,
                activeforeground=TEXT_PRIMARY, activebackground="#2d333b",
                relief=tk.FLAT, cursor="hand2", padx=8, pady=3,
                highlightthickness=1, highlightbackground=BORDER,
                command=lambda s=sec, l=label: self.set_range(s, l),
            )
            b.pack(side=tk.LEFT, padx=2)
            self.range_btns[label] = b
        self._highlight_range(TIME_RANGES[0][0])

        if self.kind == "import":
            close_btn = tk.Button(
                tb, text="✕ 关闭此标签",
                font=("Microsoft YaHei UI", 9), fg=ACCENT_RED, bg=BG_CARD,
                activeforeground=TEXT_PRIMARY, activebackground="#2d333b",
                relief=tk.FLAT, cursor="hand2", padx=8, pady=3,
                highlightthickness=1, highlightbackground=BORDER,
                command=lambda: self.app._close_import_tab(self),
            )
            close_btn.pack(side=tk.RIGHT, padx=8)

        tk.Frame(self.frame, bg=BORDER, height=1).pack(fill=tk.X)

    def _build_canvas(self):
        self.fig = Figure(figsize=(7, 5), dpi=100, facecolor=CHART_BG)
        self.ax = self.fig.add_subplot(111)
        self._style_axes()
        self.canvas = FigureCanvasTkAgg(self.fig, master=self.frame)
        self.canvas.get_tk_widget().configure(bg=BG_DARK, highlightthickness=0)
        self.canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True, padx=10, pady=(10, 4))

        self.scrollbar = None
        if self.kind == "import":
            self.scrollbar = ttk.Scrollbar(self.frame, orient="horizontal",
                                           command=self._on_scrollbar)
            self.scrollbar.pack(fill=tk.X, padx=10, pady=(0, 6))

        self.canvas.mpl_connect("motion_notify_event", self._on_motion)
        self.canvas.mpl_connect("axes_leave_event", self._on_leave)
        self.canvas.mpl_connect("figure_leave_event", self._on_leave)
        if self.kind == "import":
            self.canvas.mpl_connect("scroll_event", self._on_scroll)
        self.canvas.get_tk_widget().bind("<Configure>", self._on_resize, add="+")

    def _style_axes(self):
        ax = self.ax
        ax.set_facecolor(CHART_BG)
        ax.tick_params(colors=TEXT_MUTED, labelsize=9)
        for sp in ax.spines.values():
            sp.set_color(BORDER)
        ax.grid(True, color=BORDER, linewidth=0.5, linestyle="--", alpha=0.6)
        ax.set_xlabel("时间", color=TEXT_MUTED, fontsize=10)
        ax.set_ylabel("内存占用 (MB)", color=TEXT_MUTED, fontsize=10)
        title = "进程内存走势图" if self.kind == "live" else f"导入数据 · {self.title}"
        ax.set_title(title, color=TEXT_PRIMARY, fontsize=12, pad=10)
        self.fig.tight_layout(pad=1.8)

    # ── 时间范围 ────────────────────────────────────────────

    def set_range(self, sec, label):
        self.cur_range_sec = sec
        self.cur_range_label = label
        self._highlight_range(label)
        self._user_xlim = None
        self._chart_dirty = True
        self.update_chart()

    def _highlight_range(self, active):
        for lbl, btn in self.range_btns.items():
            if lbl == active:
                btn.configure(fg=ACCENT_BLUE, bg="#1c2433", highlightbackground=ACCENT_BLUE)
            else:
                btn.configure(fg=TEXT_MUTED, bg=BG_CARD, highlightbackground=BORDER)

    # ── 数据获取 ────────────────────────────────────────────

    def get_rows(self):
        if self.kind == "live":
            with self.app._lock:
                return list(self.app.tracked.values())
        return list(self.imported_rows)

    def mark_dirty(self):
        self._chart_dirty = True

    # ── 重绘 ────────────────────────────────────────────────

    def update_chart(self, force=False):
        if not force and not self._chart_dirty:
            return
        self._chart_dirty = False

        ax = self.ax
        ax.cla()
        self._style_axes()
        self._hover_artists = []
        self._chart_lines = []

        rows = self.get_rows()
        if not rows:
            ax.text(0.5, 0.5,
                    "请在左侧添加要监控的进程" if self.kind == "live" else "无数据",
                    transform=ax.transAxes, ha="center", va="center",
                    fontsize=12, color=TEXT_MUTED)
            self.canvas.draw_idle()
            return

        sec = self.cur_range_sec
        has_data = False
        for row in rows:
            pts = row.window_from_end(sec) if self.kind == "import" else row.window(sec)
            if not pts:
                continue
            has_data = True
            raw_ts = [t for t, _ in pts]
            display_step = max(1, len(pts) // 1200)
            plot_pts = pts[::display_step]
            if plot_pts[-1] != pts[-1]:
                plot_pts.append(pts[-1])
            xs = [datetime.datetime.fromtimestamp(t) for t, _ in plot_pts]
            ys = [m for _, m in plot_pts]
            raw_ys = [m for _, m in pts]
            label = f"{row.name} ({row.pid})" if row.pid >= 0 else row.name
            line, = ax.plot(xs, ys, color=row.color, linewidth=1.8,
                            label=label, alpha=0.9)
            ax.fill_between(xs, ys, alpha=0.07, color=row.color)
            ax.annotate(f"{raw_ys[-1]:.1f} MB",
                        xy=(datetime.datetime.fromtimestamp(raw_ts[-1]), raw_ys[-1]),
                        xytext=(6, 4), textcoords="offset points",
                        fontsize=8, color=row.color)
            self._chart_lines.append({
                "line": line, "color": row.color, "label": label,
                "ts": raw_ts, "ys": raw_ys,
            })

        if not has_data:
            ax.text(0.5, 0.5, f"此时间范围内暂无数据（{self.cur_range_label}）",
                    transform=ax.transAxes, ha="center", va="center",
                    fontsize=11, color=TEXT_MUTED)

        if   sec <= 600:   fmt = "%H:%M:%S"
        elif sec <= 86400: fmt = "%H:%M"
        else:              fmt = "%m-%d %H:%M"
        ax.xaxis.set_major_formatter(mdates.DateFormatter(fmt))
        plt.setp(ax.xaxis.get_majorticklabels(), rotation=20, ha="right")

        ax.legend(loc="upper left", fontsize=8, facecolor=BG_CARD,
                  edgecolor=BORDER, labelcolor=TEXT_PRIMARY, framealpha=0.85)

        self._data_xlim = ax.get_xlim()
        if self._user_xlim is not None:
            ax.set_xlim(self._user_xlim)
        self._update_scrollbar()

        if self._hover_active and self._last_hover_xy is not None:
            self._draw_hover_at(*self._last_hover_xy)

        self.canvas.draw_idle()

    # ── 悬浮提示 ────────────────────────────────────────────

    def _on_motion(self, event):
        if event.inaxes != self.ax or event.xdata is None or event.ydata is None \
                or not self._chart_lines:
            self.clear_hover()
            return
        self._pending_hover_event = (event.xdata, event.ydata)
        if self._hover_after_id is None:
            self._hover_after_id = self.app.root.after(60, self._process_pending_hover)

    def _process_pending_hover(self):
        self._hover_after_id = None
        if self._pending_hover_event is None:
            return
        xdata, ydata = self._pending_hover_event
        self._pending_hover_event = None
        self._last_hover_xy = (xdata, ydata)
        self._hover_active = True
        self._draw_hover_at(xdata, ydata)
        self.canvas.draw_idle()

    @staticmethod
    def _nearest_index(values, target):
        idx = bisect.bisect_left(values, target)
        if idx <= 0:
            return 0
        if idx >= len(values):
            return len(values) - 1
        return idx if abs(values[idx] - target) < abs(values[idx - 1] - target) else idx - 1

    def _draw_hover_at(self, xdata, ydata):
        if not self._chart_lines:
            return
        for art in self._hover_artists:
            try:
                art.remove()
            except Exception:
                pass
        self._hover_artists = []

        target_ts = mdates.num2date(xdata).replace(tzinfo=None).timestamp()
        hits = []
        for info in self._chart_lines:
            ts_list = info["ts"]
            if not ts_list:
                continue
            idx = self._nearest_index(ts_list, target_ts)
            hits.append((ts_list[idx], info["ys"][idx], info["color"], info["label"]))
        if not hits:
            return

        ref_ts = min((h[0] for h in hits), key=lambda t: abs(t - target_ts))
        ref_dt = datetime.datetime.fromtimestamp(ref_ts)

        vline = self.ax.axvline(ref_dt, color=TEXT_MUTED, linewidth=0.8,
                                 linestyle="--", alpha=0.6)
        self._hover_artists.append(vline)

        for info in self._chart_lines:
            ts_list = info["ts"]
            if not ts_list:
                continue
            idx = self._nearest_index(ts_list, ref_ts)
            ts_v, y_v = ts_list[idx], info["ys"][idx]
            dot = self.ax.scatter([datetime.datetime.fromtimestamp(ts_v)], [y_v],
                                   s=36, color=info["color"],
                                   edgecolors=TEXT_PRIMARY, linewidths=0.8, zorder=5)
            self._hover_artists.append(dot)

        font_kw = dict(color=TEXT_PRIMARY, fontsize=8)
        head = TextArea(f"时间：{ref_dt.strftime('%Y-%m-%d %H:%M:%S')}", textprops=font_kw)
        blocks = [head]
        for info in self._chart_lines:
            ts_list = info["ts"]
            if not ts_list:
                continue
            idx = self._nearest_index(ts_list, ref_ts)
            y_v = info["ys"][idx]
            text_lines = TextArea(f"进程：{info['label']}\n内存：{y_v:.1f} MB",
                                  textprops=font_kw, multilinebaseline=True)
            bar = DrawingArea(4, 26, 0, 0)
            bar.add_artist(Rectangle((0, 0), 4, 26, facecolor=info["color"],
                                      edgecolor="none"))
            row = HPacker(children=[bar, text_lines], align="center", pad=0, sep=6)
            blocks.append(row)

        box = VPacker(children=blocks, align="left", pad=2, sep=4)

        xlim = self.ax.get_xlim()
        ylim = self.ax.get_ylim()
        x_ratio = (xdata - xlim[0]) / (xlim[1] - xlim[0]) if xlim[1] != xlim[0] else 0.5
        y_ratio = (ydata - ylim[0]) / (ylim[1] - ylim[0]) if ylim[1] != ylim[0] else 0.5
        if x_ratio > 0.5:
            box_x, dx = 1.0, -14
        else:
            box_x, dx = 0.0, 14
        if y_ratio > 0.5:
            box_y, dy = 1.0, -14
        else:
            box_y, dy = 0.0, 14

        ann = AnnotationBbox(
            box, (xdata, ydata),
            xycoords="data",
            xybox=(dx, dy), boxcoords="offset points",
            box_alignment=(box_x, box_y),
            frameon=True,
            bboxprops=dict(boxstyle="round,pad=0.4", fc=BG_CARD,
                           ec=BORDER, alpha=0.95),
        )
        self.ax.add_artist(ann)
        self._hover_artists.append(ann)

    def _on_leave(self, event):
        del event
        self.clear_hover()

    def clear_hover(self):
        self._hover_active = False
        self._last_hover_xy = None
        self._pending_hover_event = None
        if self._hover_after_id is not None:
            try:
                self.app.root.after_cancel(self._hover_after_id)
            except Exception:
                pass
            self._hover_after_id = None
        if not self._hover_artists:
            return
        for art in self._hover_artists:
            try:
                art.remove()
            except Exception:
                pass
        self._hover_artists = []
        self.canvas.draw_idle()

    # ── 滚轮缩放 + 横向滚动条（仅 import） ───────────────────

    def _on_scroll(self, event):
        if event.inaxes != self.ax or not self._chart_lines:
            return
        cur_xlim = self.ax.get_xlim()
        x = event.xdata if event.xdata is not None else (cur_xlim[0] + cur_xlim[1]) / 2
        scale = 0.85 if event.button == "up" else 1.18
        new_left = x - (x - cur_xlim[0]) * scale
        new_right = x + (cur_xlim[1] - x) * scale
        if new_right - new_left < 1e-6:
            return
        if self._data_xlim is not None:
            d_left, d_right = self._data_xlim
            if new_right - new_left > d_right - d_left:
                new_left, new_right = d_left, d_right
            else:
                if new_left < d_left:
                    new_right += d_left - new_left
                    new_left = d_left
                if new_right > d_right:
                    new_left -= new_right - d_right
                    new_right = d_right
        self._user_xlim = (new_left, new_right)
        self.ax.set_xlim(new_left, new_right)
        self._update_scrollbar()
        self.canvas.draw_idle()

    def _update_scrollbar(self):
        if self.scrollbar is None or self._data_xlim is None:
            return
        d_left, d_right = self._data_xlim
        total = d_right - d_left
        if total <= 0:
            self._suppress_scroll = True
            try:
                self.scrollbar.set(0.0, 1.0)
            finally:
                self._suppress_scroll = False
            return
        v_left, v_right = self.ax.get_xlim()
        lo = max(0.0, (v_left - d_left) / total)
        hi = min(1.0, (v_right - d_left) / total)
        self._suppress_scroll = True
        try:
            self.scrollbar.set(lo, hi)
        finally:
            self._suppress_scroll = False

    def _on_scrollbar(self, *args):
        if self._suppress_scroll or self._data_xlim is None:
            return
        d_left, d_right = self._data_xlim
        total = d_right - d_left
        v_left, v_right = self.ax.get_xlim()
        view = v_right - v_left
        if total <= 0 or view <= 0:
            return

        cmd = args[0]
        if cmd == "moveto":
            frac = float(args[1])
            new_left = d_left + frac * total
        elif cmd == "scroll":
            n = int(args[1])
            unit = args[2]
            step = view * (0.1 if unit == "units" else 0.9)
            new_left = v_left + n * step
        else:
            return

        new_left = max(d_left, min(d_right - view, new_left))
        new_right = new_left + view
        self._user_xlim = (new_left, new_right)
        self.ax.set_xlim(new_left, new_right)
        self._update_scrollbar()
        self.canvas.draw_idle()

    # ── 容器尺寸变化 ────────────────────────────────────────

    def _on_resize(self, event):
        del event
        if self._resize_after_id is not None:
            try:
                self.app.root.after_cancel(self._resize_after_id)
            except Exception:
                pass
        self._resize_after_id = self.app.root.after(200, self._on_resize_done)

    def _on_resize_done(self):
        self._resize_after_id = None
        widget = self.canvas.get_tk_widget()
        width, height = widget.winfo_width(), widget.winfo_height()
        if width > 1 and height > 1:
            self.fig.set_size_inches(width / self.fig.dpi, height / self.fig.dpi, forward=True)
        self._chart_dirty = True
        self.update_chart()
