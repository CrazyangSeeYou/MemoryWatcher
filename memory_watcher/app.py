"""主窗口。

`MemoryMonitorApp` 是整个程序的“控制器”：
- 维护被监控的进程字典 ``self.tracked``（pid → ProcessRow）
- 持有所有标签页 ``self.tabs``（第 0 个是实时监控）
- 调度采样线程、图表刷新、自动备份、清理任务
- 统一处理用户在侧边栏与图表区的交互事件

它**不直接**做：
- 字体修复（``fonts.fix_chinese_font``）
- Excel/JSON 读写（``persistence``）
- 图表绘制（``ChartTab``）
- 托盘图标（``tray``）
"""

import datetime
import os
import re
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import psutil

from .chart_tab import ChartTab
from .constants import (ACCENT_BLUE, ACCENT_GOLD, ACCENT_GREEN, ACCENT_RED,
                         AUTOSAVE_OPTIONS, BG_CARD, BG_DARK, BG_PANEL, BORDER,
                         INTERVAL_MS, LINE_COLORS, MAX_HISTORY_DAYS,
                         TEXT_MUTED, TEXT_PRIMARY, TIME_RANGES)
from .models import ProcessRow
from .persistence import (cleanup_memoryrecode, export_excel,
                           parse_import_excel, save_autosave_excel,
                           save_crash_excel, save_history_json)
from . import tray


class MemoryMonitorApp:
    """整个应用的根窗口与控制器。"""

    def __init__(self, root):
        self.root = root
        self.root.title("内存监控仪 · Memory Watcher")
        self.root.geometry("1160x750")
        self.root.minsize(920, 620)
        self.root.configure(bg=BG_DARK)

        # 监控状态
        self.tracked = {}
        self.color_idx = 0
        self._import_seq = 0
        self.running = True
        self.paused = False
        self._lock = threading.Lock()
        self._all_procs = []
        self._tray_icon = None

        # 列表排序状态
        self._sort_col = "mem"
        self._sort_desc = True

        # 自动保存与清理
        self._autosave_sec = AUTOSAVE_OPTIONS[0][1]
        self._last_autosave = time.time()
        self._last_cleanup = time.time()
        self._chart_after_id = None

        # 标签页
        self.tabs = []
        self.live_tab = None

        self._build_ui()
        self._refresh_process_list()

        self.sample_thread = threading.Thread(target=self._sample_loop, daemon=True)
        self.sample_thread.start()

        self._schedule_mem_refresh()
        self._schedule_chart_update()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._create_tray_icon()

    # ── UI 构建 ──────────────────────────────────────────────

    def _build_ui(self):
        hdr = tk.Frame(self.root, bg=BG_DARK, pady=8)
        hdr.pack(fill=tk.X, padx=18)
        tk.Label(hdr, text="⬡  MEMORY WATCHER",
                 font=("Microsoft YaHei UI", 15, "bold"),
                 fg=ACCENT_BLUE, bg=BG_DARK).pack(side=tk.LEFT)
        self.clock_var = tk.StringVar()
        tk.Label(hdr, textvariable=self.clock_var,
                 font=("Consolas", 11), fg=TEXT_MUTED, bg=BG_DARK).pack(side=tk.RIGHT)
        tk.Frame(self.root, bg=BORDER, height=1).pack(fill=tk.X)

        body = tk.Frame(self.root, bg=BG_DARK)
        body.pack(fill=tk.BOTH, expand=True)
        self._build_sidebar(body)
        self._build_chart_area(body)
        self._build_statusbar()

    def _build_sidebar(self, parent):
        sb = tk.Frame(parent, bg=BG_PANEL, width=292)
        sb.pack(side=tk.LEFT, fill=tk.Y)
        sb.pack_propagate(False)
        self._sidebar = sb

        # 顶部全局：导入 Excel
        top = tk.Frame(sb, bg=BG_PANEL, pady=7, padx=10)
        top.pack(fill=tk.X)
        self._btn(top, "⬆ 导入 Excel", "#d2a8ff", self._import_excel).pack(fill=tk.X)
        tk.Frame(sb, bg=BORDER, height=1).pack(fill=tk.X, padx=10)

        # 实时监控专属区（用容器包裹，方便整体禁用/遮罩）
        live_area = tk.Frame(sb, bg=BG_PANEL)
        live_area.pack(fill=tk.BOTH, expand=True)
        self._live_area = live_area

        head = tk.Frame(live_area, bg=BG_PANEL, padx=10, pady=4)
        head.pack(fill=tk.X)
        tk.Label(head, text="● 实时监控操作",
                 font=("Microsoft YaHei UI", 9, "bold"),
                 fg=ACCENT_GREEN, bg=BG_PANEL).pack(anchor=tk.W)

        sf = tk.Frame(live_area, bg=BG_PANEL, pady=4, padx=10)
        sf.pack(fill=tk.X)
        tk.Label(sf, text="搜索进程", font=("Microsoft YaHei UI", 9),
                 fg=TEXT_MUTED, bg=BG_PANEL).pack(anchor=tk.W)
        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *_: self._filter_list())
        tk.Entry(sf, textvariable=self.search_var, font=("Consolas", 10),
                 bg=BG_CARD, fg=TEXT_PRIMARY, insertbackground=ACCENT_BLUE,
                 relief=tk.FLAT, highlightthickness=1,
                 highlightcolor=ACCENT_BLUE, highlightbackground=BORDER
                 ).pack(fill=tk.X, pady=(3, 0))

        lf = tk.Frame(live_area, bg=BG_PANEL, padx=10)
        lf.pack(fill=tk.BOTH, expand=True)
        tk.Label(lf, text="运行中的进程", font=("Microsoft YaHei UI", 9),
                 fg=TEXT_MUTED, bg=BG_PANEL).pack(anchor=tk.W, pady=(4, 3))

        sty = ttk.Style()
        sty.theme_use("clam")
        sty.configure("Treeview", background=BG_CARD, foreground=TEXT_PRIMARY,
                      fieldbackground=BG_CARD, font=("Consolas", 9),
                      rowheight=22, borderwidth=0)
        sty.configure("Treeview.Heading", background=BG_PANEL, foreground=TEXT_MUTED,
                      font=("Microsoft YaHei UI", 9, "bold"), relief="flat")
        sty.map("Treeview", background=[("selected", "#1f6feb")],
                foreground=[("selected", TEXT_PRIMARY)])

        self.proc_tree = ttk.Treeview(lf, columns=("pid", "name", "mem"),
                                      show="headings", selectmode="extended", height=13)
        self.proc_tree.heading("pid", text="PID ↓", command=lambda: self._sort_by("pid"))
        self.proc_tree.heading("name", text="进程名", command=lambda: self._sort_by("name"))
        self.proc_tree.heading("mem", text="内存(MB) ↓", command=lambda: self._sort_by("mem"))
        self.proc_tree.column("pid", width=50, anchor=tk.CENTER)
        self.proc_tree.column("name", width=145, anchor=tk.W)
        self.proc_tree.column("mem", width=75, anchor=tk.CENTER)
        vsb = ttk.Scrollbar(lf, orient="vertical", command=self.proc_tree.yview)
        self.proc_tree.configure(yscrollcommand=vsb.set)
        self.proc_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        self.proc_tree.bind("<Double-1>", self._on_tree_double_click)

        bf = tk.Frame(live_area, bg=BG_PANEL, pady=7, padx=10)
        bf.pack(fill=tk.X)
        self._live_btns = []

        def add_btn(parent, text, color, cmd):
            b = self._btn(parent, text, color, cmd)
            self._live_btns.append(b)
            return b

        add_btn(bf, "＋ 添加监控", ACCENT_GREEN, self._add_selected).pack(fill=tk.X, pady=2)
        add_btn(bf, "－ 移除监控", ACCENT_RED, self._remove_selected).pack(fill=tk.X, pady=2)
        add_btn(bf, "↻  刷新列表", ACCENT_BLUE, self._refresh_process_list).pack(fill=tk.X, pady=2)
        tk.Frame(bf, bg=BORDER, height=1).pack(fill=tk.X, pady=4)
        r2 = tk.Frame(bf, bg=BG_PANEL)
        r2.pack(fill=tk.X)
        self._pause_btn = add_btn(r2, "⏸ 暂停监控", ACCENT_GOLD, self._toggle_pause)
        self._pause_btn.pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(0, 2))
        add_btn(r2, "✕ 清空", TEXT_MUTED, self._clear_all).pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(2, 0))
        add_btn(bf, "⬇ 导出 Excel", "#79c0ff", self._export_excel).pack(fill=tk.X, pady=(6, 0))

        tk.Frame(live_area, bg=BORDER, height=1).pack(fill=tk.X, padx=10)
        wf = tk.Frame(live_area, bg=BG_PANEL, padx=10, pady=6)
        wf.pack(fill=tk.X)
        tk.Label(wf, text="监控中", font=("Microsoft YaHei UI", 9),
                 fg=TEXT_MUTED, bg=BG_PANEL).pack(anchor=tk.W)
        self.legend_frame = tk.Frame(wf, bg=BG_PANEL)
        self.legend_frame.pack(fill=tk.X, pady=(3, 0))

        # 遮罩层（导入 tab 时盖住整个 live_area）
        self._sidebar_mask = tk.Frame(sb, bg=BG_PANEL)
        msg = tk.Frame(self._sidebar_mask, bg=BG_CARD,
                       highlightthickness=1, highlightbackground=BORDER)
        msg.pack(expand=True, padx=20, pady=20)
        tk.Label(msg, text="📂  导入数据视图",
                 font=("Microsoft YaHei UI", 11, "bold"),
                 fg=ACCENT_BLUE, bg=BG_CARD, padx=16, pady=10).pack()
        tk.Label(msg, text="切换到「实时监控」标签\n才能管理被监控的进程",
                 font=("Microsoft YaHei UI", 9), justify=tk.CENTER,
                 fg=TEXT_MUTED, bg=BG_CARD, padx=16, pady=12).pack()

    def _build_chart_area(self, parent):
        right = tk.Frame(parent, bg=BG_DARK)
        right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        top = tk.Frame(right, bg=BG_PANEL, pady=5)
        top.pack(fill=tk.X)
        tk.Label(top, text="自动保存：", font=("Microsoft YaHei UI", 9),
                 fg=TEXT_MUTED, bg=BG_PANEL).pack(side=tk.LEFT, padx=(12, 4))
        self._autosave_btns = {}
        for label, sec in AUTOSAVE_OPTIONS:
            b = tk.Button(
                top, text=label, font=("Microsoft YaHei UI", 9),
                fg=TEXT_MUTED, bg=BG_CARD,
                activeforeground=TEXT_PRIMARY, activebackground="#2d333b",
                relief=tk.FLAT, cursor="hand2", padx=8, pady=3,
                highlightthickness=1, highlightbackground=BORDER,
                command=lambda s=sec, l=label: self._set_autosave(s, l),
            )
            b.pack(side=tk.LEFT, padx=2)
            self._autosave_btns[label] = b
        self._highlight_autosave(AUTOSAVE_OPTIONS[0][0])
        tk.Frame(right, bg=BORDER, height=1).pack(fill=tk.X)

        sty = ttk.Style()
        sty.configure("Chart.TNotebook", background=BG_DARK, borderwidth=0)
        sty.configure("Chart.TNotebook.Tab",
                      background=BG_PANEL, foreground=TEXT_MUTED,
                      padding=(14, 6), font=("Microsoft YaHei UI", 9))
        sty.map("Chart.TNotebook.Tab",
                background=[("selected", BG_CARD)],
                foreground=[("selected", ACCENT_BLUE)])

        self.notebook = ttk.Notebook(right, style="Chart.TNotebook")
        self.notebook.pack(fill=tk.BOTH, expand=True)
        self.notebook.bind("<<NotebookTabChanged>>", self._on_tab_changed)

        self.live_tab = ChartTab(self, self.notebook, kind="live", title="实时监控")
        self.notebook.add(self.live_tab.frame, text="● 实时监控")
        self.tabs.append(self.live_tab)

    def _build_statusbar(self):
        bar = tk.Frame(self.root, bg=BG_PANEL, height=24)
        bar.pack(fill=tk.X, side=tk.BOTTOM)
        bar.pack_propagate(False)
        self.status_var = tk.StringVar(value="就绪")
        tk.Label(bar, textvariable=self.status_var,
                 font=("Microsoft YaHei UI", 8), fg=TEXT_MUTED, bg=BG_PANEL,
                 anchor=tk.W, padx=12).pack(side=tk.LEFT, fill=tk.Y)
        tk.Label(bar, text=f"采样间隔: 1秒  |  最长记录: {MAX_HISTORY_DAYS}天",
                 font=("Microsoft YaHei UI", 8), fg=TEXT_MUTED, bg=BG_PANEL,
                 padx=12).pack(side=tk.RIGHT, fill=tk.Y)

    # ── UI 辅助 ──────────────────────────────────────────────

    def _btn(self, parent, text, color, cmd):
        return tk.Button(parent, text=text, command=cmd,
                         font=("Microsoft YaHei UI", 9), fg=color, bg=BG_CARD,
                         activeforeground=TEXT_PRIMARY, activebackground="#2d333b",
                         relief=tk.FLAT, cursor="hand2", pady=5,
                         highlightthickness=1, highlightbackground=BORDER)

    def _set_autosave(self, sec, label):
        self._autosave_sec = sec
        self._highlight_autosave(label)
        self._set_status(f"自动保存间隔已设置为 {label}")

    def _highlight_autosave(self, active):
        for lbl, btn in self._autosave_btns.items():
            if lbl == active:
                btn.configure(fg=ACCENT_GREEN, bg="#1c2e1c", highlightbackground=ACCENT_GREEN)
            else:
                btn.configure(fg=TEXT_MUTED, bg=BG_CARD, highlightbackground=BORDER)

    def _on_tab_changed(self, event):
        del event
        cur = self._current_tab()
        if cur is not None:
            cur.mark_dirty()
            cur.update_chart()
        self._sync_sidebar_state()

    def _sync_sidebar_state(self):
        cur = self._current_tab()
        is_live = cur is None or cur.kind == "live"
        if not hasattr(self, "_sidebar_mask"):
            return
        if is_live:
            try:
                self._sidebar_mask.place_forget()
            except Exception:
                pass
        else:
            self._sidebar_mask.place(in_=self._live_area, relx=0, rely=0,
                                     relwidth=1, relheight=1)
            self._sidebar_mask.lift()

    def _current_tab(self):
        try:
            idx = self.notebook.index(self.notebook.select())
        except Exception:
            return None
        if 0 <= idx < len(self.tabs):
            return self.tabs[idx]
        return None

    def _close_import_tab(self, tab):
        if tab.kind != "import":
            return
        try:
            self.notebook.forget(tab.frame)
        except Exception:
            pass
        if tab in self.tabs:
            self.tabs.remove(tab)
        self._sync_sidebar_state()

    # ── 进程列表 ─────────────────────────────────────────────

    def _sort_by(self, col):
        if self._sort_col == col:
            self._sort_desc = not self._sort_desc
        else:
            self._sort_col = col
            self._sort_desc = (col == "mem")
        self._apply_sort()
        self._filter_list()

    def _apply_sort(self):
        col = self._sort_col
        desc = self._sort_desc
        if col == "pid":
            self._all_procs.sort(key=lambda x: x[0], reverse=desc)
        elif col == "name":
            self._all_procs.sort(key=lambda x: x[1].lower(), reverse=desc)
        else:
            self._all_procs.sort(key=lambda x: x[2], reverse=desc)
        with self._lock:
            tracked_pids = set(self.tracked.keys())
        if tracked_pids:
            self._all_procs.sort(key=lambda x: 0 if x[0] in tracked_pids else 1)
        arrow = " ↓" if desc else " ↑"
        self.proc_tree.heading("pid", text="PID" + (arrow if col == "pid" else ""))
        self.proc_tree.heading("name", text="进程名" + (arrow if col == "name" else ""))
        self.proc_tree.heading("mem", text="内存(MB)" + (arrow if col == "mem" else ""))

    def _refresh_process_list(self):
        self._all_procs = []
        for p in psutil.process_iter(["pid", "name", "memory_info"]):
            try:
                mi = p.info["memory_info"]
                mb = round(mi.rss / 1024 / 1024, 1) if mi else 0
                self._all_procs.append((p.info["pid"], p.info["name"], mb))
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        self._all_procs.sort(key=lambda x: x[2], reverse=True)
        self._apply_sort()
        self._filter_list()
        self._set_status(f"进程列表已刷新，共 {len(self._all_procs)} 个进程")

    def _schedule_mem_refresh(self):
        self._refresh_mem_values()
        if self.running:
            self.root.after(1000, self._schedule_mem_refresh)

    def _refresh_mem_values(self):
        current_procs = {}
        for p in psutil.process_iter(["pid", "name", "memory_info"]):
            try:
                mi = p.info["memory_info"]
                mb = round(mi.rss / 1024 / 1024, 1) if mi else 0
                current_procs[p.info["pid"]] = (p.info["name"], mb)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass

        existing_pids = {pid for pid, _, _ in self._all_procs}
        self._all_procs = [
            (pid, name, current_procs[pid][1])
            for pid, name, _ in self._all_procs
            if pid in current_procs
        ]
        for pid, (name, mb) in current_procs.items():
            if pid not in existing_pids:
                self._all_procs.append((pid, name, mb))

        self._apply_sort()
        self._filter_list()

    def _filter_list(self):
        kw = self.search_var.get().lower().strip()
        for item in self.proc_tree.get_children():
            self.proc_tree.delete(item)
        with self._lock:
            tracked_colors = {pid: row.color for pid, row in self.tracked.items()}
        for pid, name, mb in self._all_procs:
            if kw and kw not in name.lower() and kw not in str(pid):
                continue
            tags = ()
            if pid in tracked_colors:
                color = tracked_colors[pid]
                tag = f"trk_{color.lstrip('#')}"
                self.proc_tree.tag_configure(tag, foreground=color, background="#1c2433")
                tags = (tag,)
            self.proc_tree.insert("", tk.END, values=(pid, name, mb), tags=tags)

    # ── 监控操作 ─────────────────────────────────────────────

    @staticmethod
    def _get_exe_path(pid):
        try:
            p = psutil.Process(pid)
            exe = p.exe()
            if exe:
                return os.path.dirname(exe)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
        return ""

    def _on_tree_double_click(self, event):
        region = self.proc_tree.identify_region(event.x, event.y)
        if region != "cell":
            return
        item = self.proc_tree.identify_row(event.y)
        if not item:
            return
        vals = self.proc_tree.item(item, "values")
        pid, name = int(vals[0]), vals[1]
        with self._lock:
            if pid in self.tracked:
                self._set_status(f"进程 {name}({pid}) 已在监控中")
                return
            clr = LINE_COLORS[self.color_idx % len(LINE_COLORS)]
            exe_path = self._get_exe_path(pid)
            self.tracked[pid] = ProcessRow(pid, name, clr, exe_path)
            self.color_idx += 1
        self._rebuild_legend()
        self._apply_sort()
        self._filter_list()
        self._mark_live_dirty()
        self._set_status(f"已添加监控：{name}({pid})")

    def _add_selected(self):
        sels = self.proc_tree.selection()
        if not sels:
            messagebox.showinfo("提示", "请先在列表中选择要监控的进程")
            return
        added = 0
        for sel in sels:
            vals = self.proc_tree.item(sel, "values")
            pid, name = int(vals[0]), vals[1]
            with self._lock:
                if pid not in self.tracked:
                    clr = LINE_COLORS[self.color_idx % len(LINE_COLORS)]
                    exe_path = self._get_exe_path(pid)
                    self.tracked[pid] = ProcessRow(pid, name, clr, exe_path)
                    self.color_idx += 1
                    added += 1
        self._rebuild_legend()
        self._apply_sort()
        self._filter_list()
        self._mark_live_dirty()
        self._set_status(f"已添加 {added} 个进程")

    def _remove_selected(self):
        sels = self.proc_tree.selection()
        removed = 0
        for sel in sels:
            vals = self.proc_tree.item(sel, "values")
            pid = int(vals[0])
            with self._lock:
                if pid in self.tracked:
                    del self.tracked[pid]
                    removed += 1
        self._rebuild_legend()
        self._apply_sort()
        self._filter_list()
        self._mark_live_dirty()
        self._set_status(f"已移除 {removed} 个进程")

    def _clear_all(self):
        with self._lock:
            self.tracked.clear()
        self._rebuild_legend()
        self._apply_sort()
        self._filter_list()
        self._mark_live_dirty()
        self._set_status("已清空所有监控")

    def _toggle_pause(self):
        self.paused = not self.paused
        if hasattr(self, "_pause_btn"):
            if self.paused:
                self._pause_btn.configure(text="▶ 恢复监控", fg=ACCENT_GREEN)
            else:
                self._pause_btn.configure(text="⏸ 暂停监控", fg=ACCENT_GOLD)
        self._set_status("已暂停采样" if self.paused else "恢复采样")

    # ── Excel 导出 / 导入 ────────────────────────────────────

    def _export_excel(self):
        with self._lock:
            snap = {pid: list(row.history) for pid, row in self.tracked.items()}
            names = {pid: row.name for pid, row in self.tracked.items()}
        if not snap:
            messagebox.showinfo("提示", "暂无数据")
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".xlsx",
            filetypes=[("Excel 文件", "*.xlsx"), ("所有文件", "*.*")],
            title="导出历史数据")
        if not path:
            return
        try:
            export_excel(snap, names, path)
            messagebox.showinfo("导出成功", f"已保存至：\n{path}")
        except Exception as e:
            messagebox.showerror("导出失败", str(e))

    def _import_excel(self):
        path = filedialog.askopenfilename(
            filetypes=[("Excel 文件", "*.xlsx"), ("所有文件", "*.*")],
            title="导入历史记录")
        if not path:
            return
        cur = self._current_tab()
        mode = self._ask_import_mode(cur)
        if mode is None:
            return
        self._set_status(f"正在导入：{os.path.basename(path)} ...")
        threading.Thread(target=self._import_excel_worker,
                         args=(path, mode), daemon=True).start()

    def _ask_import_mode(self, cur_tab):
        dlg = tk.Toplevel(self.root)
        dlg.title("导入方式")
        dlg.configure(bg=BG_PANEL)
        dlg.transient(self.root)
        dlg.grab_set()
        dlg.resizable(False, False)

        self.root.update_idletasks()
        rx = self.root.winfo_rootx() + self.root.winfo_width() // 2 - 200
        ry = self.root.winfo_rooty() + self.root.winfo_height() // 2 - 90
        dlg.geometry(f"400x180+{max(rx,0)}+{max(ry,0)}")

        result = {"mode": None}
        cur_label = "当前标签"
        if cur_tab is not None:
            cur_label = cur_tab.title if cur_tab.kind == "import" else "实时监控"

        tk.Label(dlg, text="选择导入方式",
                 font=("Microsoft YaHei UI", 11, "bold"),
                 fg=TEXT_PRIMARY, bg=BG_PANEL).pack(pady=(16, 6))
        tk.Label(dlg, text=f"当前标签：{cur_label}",
                 font=("Microsoft YaHei UI", 9),
                 fg=TEXT_MUTED, bg=BG_PANEL).pack(pady=(0, 12))

        bf = tk.Frame(dlg, bg=BG_PANEL)
        bf.pack(pady=4)

        def choose(m):
            result["mode"] = m
            dlg.destroy()

        append_state = tk.NORMAL if (cur_tab is not None and cur_tab.kind == "import") else tk.DISABLED

        tk.Button(bf, text="加入当前标签", command=lambda: choose("append"),
                  state=append_state,
                  font=("Microsoft YaHei UI", 9),
                  fg=ACCENT_BLUE, bg=BG_CARD,
                  activeforeground=TEXT_PRIMARY, activebackground="#2d333b",
                  disabledforeground=TEXT_MUTED,
                  relief=tk.FLAT, cursor="hand2", padx=14, pady=6,
                  highlightthickness=1, highlightbackground=BORDER
                  ).pack(side=tk.LEFT, padx=6)
        tk.Button(bf, text="新建标签", command=lambda: choose("new"),
                  font=("Microsoft YaHei UI", 9),
                  fg=ACCENT_GREEN, bg=BG_CARD,
                  activeforeground=TEXT_PRIMARY, activebackground="#2d333b",
                  relief=tk.FLAT, cursor="hand2", padx=14, pady=6,
                  highlightthickness=1, highlightbackground=BORDER
                  ).pack(side=tk.LEFT, padx=6)
        tk.Button(bf, text="取消", command=dlg.destroy,
                  font=("Microsoft YaHei UI", 9),
                  fg=TEXT_MUTED, bg=BG_CARD,
                  activeforeground=TEXT_PRIMARY, activebackground="#2d333b",
                  relief=tk.FLAT, cursor="hand2", padx=14, pady=6,
                  highlightthickness=1, highlightbackground=BORDER
                  ).pack(side=tk.LEFT, padx=6)

        if append_state == tk.DISABLED:
            tk.Label(dlg, text="（实时监控标签不支持追加导入）",
                     font=("Microsoft YaHei UI", 8),
                     fg=TEXT_MUTED, bg=BG_PANEL).pack(pady=(8, 0))

        dlg.wait_window()
        return result["mode"]

    def _import_excel_worker(self, path, mode):
        try:
            col_names, imported = parse_import_excel(path)
            if not col_names:
                self.root.after(0, lambda: messagebox.showinfo("提示", "文件中没有数据"))
                return
            self.root.after(0, lambda: self._import_excel_apply(imported, col_names, path, mode))
        except Exception as e:
            err = str(e)
            self.root.after(0, lambda: messagebox.showerror("导入失败", err))

    def _import_excel_apply(self, imported, col_names, path, mode):
        cur = self._current_tab()
        target_tab = cur if (mode == "append" and cur is not None and cur.kind == "import") else None

        # 跨所有 import tab 收集已用过的颜色映射
        name_color_map = {}
        for t in self.tabs:
            if t.kind != "import":
                continue
            for r in t.imported_rows:
                key = self._clean_proc_name(r.name).lower()
                name_color_map.setdefault(key, r.color)

        rows = []
        with self._lock:
            for data in imported.values():
                if not data["history"]:
                    continue
                self._import_seq += 1
                fake_pid = -1000 - self._import_seq
                clean_name = self._clean_proc_name(data["name"])
                key = clean_name.lower()
                if key in name_color_map:
                    color = name_color_map[key]
                else:
                    color = LINE_COLORS[self.color_idx % len(LINE_COLORS)]
                    self.color_idx += 1
                    name_color_map[key] = color
                row = ProcessRow(fake_pid, clean_name, color)
                row.history = data["history"]
                row.enabled = False
                rows.append(row)

        if not rows:
            self._set_status(f"未找到可导入的数据：{os.path.basename(path)}")
            return

        if target_tab is not None:
            target_tab.imported_rows.extend(rows)
            self._refit_tab_range(target_tab)
            target_tab.mark_dirty()
            target_tab.update_chart()
            self._set_status(
                f"已追加 {len(col_names)} 条记录到标签「{target_tab.title}」：{os.path.basename(path)}")
            return

        title = os.path.splitext(os.path.basename(path))[0]
        tab = ChartTab(self, self.notebook, kind="import", title=title)
        tab.imported_rows = rows
        self._refit_tab_range(tab)

        short = title if len(title) <= 18 else title[:16] + "…"
        self.notebook.add(tab.frame, text=f"📂 {short}")
        self.tabs.append(tab)
        self.notebook.select(tab.frame)
        tab.mark_dirty()
        tab.update_chart()
        self._set_status(f"已导入 {len(col_names)} 条记录到新标签：{os.path.basename(path)}")

    def _refit_tab_range(self, tab):
        all_ts = [ts for r in tab.imported_rows for ts, _ in r.history]
        if not all_ts:
            return
        span = max(all_ts) - min(all_ts)
        target_label, target_sec = TIME_RANGES[0]
        for label, sec in TIME_RANGES:
            target_label, target_sec = label, sec
            if sec >= span:
                break
        tab.cur_range_sec = target_sec
        tab.cur_range_label = target_label
        tab._highlight_range(target_label)

    @staticmethod
    def _clean_proc_name(name):
        s = str(name).strip()
        s = re.sub(r"\s*\(\s*\d+\s*\)\s*(MB)?\s*$", "", s, flags=re.IGNORECASE)
        s = re.sub(r"^\[导入\]\s*", "", s)
        return s.strip()

    # ── 采样线程 ─────────────────────────────────────────────

    def _sample_loop(self):
        while self.running:
            if not self.paused:
                now = time.time()
                live_changed = False
                with self._lock:
                    for pid, row in list(self.tracked.items()):
                        if not row.enabled:
                            continue
                        try:
                            mb = psutil.Process(pid).memory_info().rss / 1024 / 1024
                            row.append(now, round(mb, 2))
                            live_changed = True
                        except (psutil.NoSuchProcess, psutil.AccessDenied):
                            row.append(now, 0)
                            row.enabled = False
                            live_changed = True
                            save_crash_excel(row)
                if live_changed:
                    self._mark_live_dirty()
                if now - self._last_autosave >= self._autosave_sec:
                    with self._lock:
                        rows = [r for r in self.tracked.values() if r.history and r.exe_path]
                    save_autosave_excel(rows)
                    self._last_autosave = now
                if now - self._last_cleanup >= 86400:
                    with self._lock:
                        rows = [r for r in self.tracked.values() if r.exe_path]
                    cleanup_memoryrecode(rows)
                    self._last_cleanup = now
            self.clock_var.set(datetime.datetime.now().strftime("%Y-%m-%d  %H:%M:%S"))
            time.sleep(INTERVAL_MS / 1000)

    # ── 图表刷新调度 ─────────────────────────────────────────

    def _schedule_chart_update(self):
        self._update_chart()
        if self.running:
            self._chart_after_id = self.root.after(INTERVAL_MS, self._schedule_chart_update)

    def _update_chart(self):
        cur = self._current_tab()
        if cur is not None:
            cur.update_chart()
        if self.live_tab is not None:
            with self._lock:
                rows = list(self.tracked.values())
            total = sum(row.history[-1][1] if row.history else 0 for row in rows)
            self._set_status(
                f"监控 {len(rows)} 个进程  |  合计: {total:.1f} MB  |  "
                f"{'⏸ 已暂停' if self.paused else '● 采样中'}  |  "
                f"时间窗口: {self.live_tab.cur_range_label}"
            )

    def _mark_live_dirty(self):
        if self.live_tab is not None:
            self.live_tab.mark_dirty()

    # ── 监控中图例 ───────────────────────────────────────────

    def _rebuild_legend(self):
        for w in self.legend_frame.winfo_children():
            w.destroy()
        with self._lock:
            rows = list(self.tracked.values())
        for row in rows:
            f = tk.Frame(self.legend_frame, bg=BG_PANEL)
            f.pack(fill=tk.X, pady=1)
            tk.Label(f, text="●", fg=row.color, bg=BG_PANEL,
                     font=("Consolas", 11)).pack(side=tk.LEFT)
            tk.Label(f, text=f"{row.name[:22]} ({row.pid})",
                     fg=TEXT_PRIMARY, bg=BG_PANEL,
                     font=("Microsoft YaHei UI", 8)).pack(side=tk.LEFT, padx=3)

    def _set_status(self, msg):
        try:
            self.status_var.set(msg)
        except Exception:
            pass

    # ── 关闭 / 托盘 ──────────────────────────────────────────

    def _on_close(self):
        self.root.withdraw()
        self._create_tray_icon()

    def _create_tray_icon(self):
        if self._tray_icon is not None:
            return
        self._tray_icon = tray.start_tray(self._tray_show, self._tray_quit)

    def _tray_show(self):
        self.root.after(0, self._show_window)

    def _show_window(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def _tray_quit(self):
        self.running = False
        save_history_json(self.tracked, self._lock)
        with self._lock:
            rows = [r for r in self.tracked.values() if r.history and r.exe_path]
        save_autosave_excel(rows)
        with self._lock:
            rows_all = list(self.tracked.values())
        for r in rows_all:
            if r.history:
                save_crash_excel(r)
        if self._tray_icon is not None:
            self._tray_icon.stop()
            self._tray_icon = None
        self.root.after(0, self.root.destroy)
