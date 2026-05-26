"""文件持久化与 Excel 读写。

包含：
- 历史 JSON（程序内部短期缓存，目前未启用加载，但保留接口以便扩展）
- 单进程崩溃落盘 Excel（crashsave_*.xlsx）
- 单进程定时备份 Excel（autosave_*.xlsx，按 2 小时段切换文件）
- 全部进程导出 Excel（用户主动导出）
- 导入 Excel 解析

所有 Excel 操作集中在这里，方便替换底层库（openpyxl→xlsxwriter 等）。
"""

import datetime
import json
import os
import time

from .constants import DATA_FILE, MAX_HISTORY_DAYS


# ── 历史 JSON ──────────────────────────────────────────────

def save_history_json(tracked_dict, lock):
    """把当前监控字典 dump 成 JSON。失败静默忽略。"""
    try:
        data = []
        with lock:
            for pid, row in tracked_dict.items():
                data.append({
                    "pid": pid, "name": row.name,
                    "color": row.color, "exe_path": row.exe_path,
                    "history": row.history,
                })
        with open(DATA_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f)
    except Exception:
        pass


def load_history_json():
    """读取历史 JSON 并按 30 天阈值过滤。返回 list[dict]。"""
    if not os.path.exists(DATA_FILE):
        return []
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            saved = json.load(f)
        cutoff = time.time() - MAX_HISTORY_DAYS * 86400
        for item in saved:
            item["history"] = [
                [ts, mb] for ts, mb in item.get("history", []) if ts >= cutoff
            ]
        return saved
    except Exception:
        return []


# ── Excel ──────────────────────────────────────────────────

def _safe_filename(name):
    return "".join(c for c in name if c not in '<>:"/\\|?*')


def _write_single_proc_excel(path, row, history_slice):
    """把一个进程的 history 写入 Excel。"""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment

    wb = Workbook()
    ws = wb.active
    ws.title = "内存监控记录"

    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="1F6FEB", end_color="1F6FEB", fill_type="solid")
    header_align = Alignment(horizontal="center")

    headers = ["时间", f"{row.name} ({row.pid}) MB"]
    for col, h in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=h)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = header_align

    for r, (ts, mb) in enumerate(history_slice, 2):
        ws.cell(row=r, column=1,
                value=datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S"))
        ws.cell(row=r, column=2, value=mb)

    ws.column_dimensions["A"].width = 20
    ws.column_dimensions["B"].width = 18
    wb.save(path)


def save_crash_excel(row):
    """进程关闭或程序退出时，把进程历史落盘到其 exe 同目录 memoryrecode/。"""
    if not row.history or not row.exe_path:
        return
    try:
        save_dir = os.path.join(row.exe_path, "memoryrecode")
        os.makedirs(save_dir, exist_ok=True)
        end_str = datetime.datetime.now().strftime("%Y%m%d%H%M%S")
        filename = _safe_filename(f"crashsave_{row.name}_{end_str}.xlsx")
        save_path = os.path.join(save_dir, filename)
        _write_single_proc_excel(save_path, row, row.history)
    except Exception:
        pass


def save_autosave_excel(rows):
    """定时自动保存：按日期文件夹，每 2 小时切一个新文件。

    传入的 ``rows`` 应当只包含 ``exe_path`` 已知且 history 非空的行。
    """
    try:
        now = time.time()
        SEGMENT_DURATION = 2 * 3600

        for row in rows:
            if not row.history or not row.exe_path:
                continue

            # 检查是否需要开始新的 2 小时段
            if now - row._segment_start >= SEGMENT_DURATION:
                row._segment_start = now
                row._segment_history = []
                row._last_autosave_path = ""

            row._segment_history = [
                [ts, mb] for ts, mb in row.history if ts >= row._segment_start
            ]
            if not row._segment_history:
                row._segment_history = row.history[-1:]

            date_str = datetime.datetime.now().strftime("%Y-%m-%d")
            save_dir = os.path.join(row.exe_path, "memoryrecode", date_str)
            os.makedirs(save_dir, exist_ok=True)

            start_str = datetime.datetime.fromtimestamp(row._segment_start).strftime("%Y%m%d%H%M")
            end_str = datetime.datetime.fromtimestamp(now).strftime("%Y%m%d%H%M")
            filename = _safe_filename(f"autosave_{row.name}_{start_str}_{end_str}.xlsx")
            save_path = os.path.join(save_dir, filename)

            # 删除同段内上一次的文件（文件名因结束时间变化）
            if row._last_autosave_path and row._last_autosave_path != save_path:
                try:
                    os.remove(row._last_autosave_path)
                except OSError:
                    pass
            row._last_autosave_path = save_path

            try:
                _write_single_proc_excel(save_path, row, row._segment_history)
            except PermissionError:
                fallback = save_path.replace(".xlsx", f"_{int(now)}.xlsx")
                _write_single_proc_excel(fallback, row, row._segment_history)
                row._last_autosave_path = fallback
    except Exception:
        pass


def cleanup_memoryrecode(rows, max_size=2 * 1024 * 1024 * 1024):
    """所有被监控进程的 memoryrecode 总大小超过阈值则删除最早文件。"""
    checked_dirs = set()
    for row in rows:
        if not row.exe_path:
            continue
        recode_dir = os.path.join(row.exe_path, "memoryrecode")
        if recode_dir in checked_dirs or not os.path.isdir(recode_dir):
            continue
        checked_dirs.add(recode_dir)
        try:
            all_files = []
            for root, dirs, files in os.walk(recode_dir):
                for f in files:
                    fp = os.path.join(root, f)
                    all_files.append((fp, os.path.getmtime(fp), os.path.getsize(fp)))

            total_size = sum(size for _, _, size in all_files)
            if total_size <= max_size:
                continue

            all_files.sort(key=lambda x: x[1])
            for fp, _, size in all_files:
                if total_size <= max_size:
                    break
                try:
                    os.remove(fp)
                    total_size -= size
                except OSError:
                    pass

            for root, dirs, files in os.walk(recode_dir, topdown=False):
                if root != recode_dir and not os.listdir(root):
                    try:
                        os.rmdir(root)
                    except OSError:
                        pass
        except Exception:
            pass


# ── 用户主动导出 / 导入 ───────────────────────────────────

def export_excel(snap, names, path):
    """把多个进程历史合并到一张表导出。"""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment

    wb = Workbook()
    ws = wb.active
    ws.title = "内存监控记录"

    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="1F6FEB", end_color="1F6FEB", fill_type="solid")
    header_align = Alignment(horizontal="center")

    headers = ["时间"] + [f"{names[p]}({p})" for p in snap]
    for col, h in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=h)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = header_align

    all_ts = sorted({ts for pts in snap.values() for ts, _ in pts})
    lookup = {pid: dict(pts) for pid, pts in snap.items()}
    for r, ts in enumerate(all_ts, 2):
        ws.cell(row=r, column=1,
                value=datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S"))
        for c, pid in enumerate(snap.keys(), 2):
            val = lookup[pid].get(ts)
            if val is not None:
                ws.cell(row=r, column=c, value=val)

    ws.column_dimensions["A"].width = 20
    for col in range(2, len(headers) + 1):
        ws.column_dimensions[ws.cell(row=1, column=col).column_letter].width = 18
    wb.save(path)


def parse_import_excel(path):
    """读取导入 Excel，返回 (col_names, imported_dict)。

    ``imported_dict`` 形如 ``{i: {"name": str, "history": list}}``。
    颜色由调用方根据规范名映射决定，所以这里不放 color。
    """
    from openpyxl import load_workbook

    wb = load_workbook(path, read_only=True, data_only=True)
    ws = wb.active

    rows_iter = ws.iter_rows(min_row=1, values_only=True)
    try:
        headers = next(rows_iter)
    except StopIteration:
        wb.close()
        return [], {}

    col_names = [str(h) for h in headers[1:] if h]
    n_cols = len(col_names)

    imported = {i: {"name": name, "history": []} for i, name in enumerate(col_names)}

    time_fmt = "%Y-%m-%d %H:%M:%S"
    for row in rows_iter:
        time_val = row[0]
        if not time_val:
            continue
        if isinstance(time_val, datetime.datetime):
            ts = time_val.timestamp()
        elif isinstance(time_val, str):
            try:
                ts = datetime.datetime.strptime(time_val, time_fmt).timestamp()
            except ValueError:
                continue
        else:
            continue

        row_len = len(row)
        for i in range(n_cols):
            if i + 1 >= row_len:
                break
            val = row[i + 1]
            if val is not None and isinstance(val, (int, float)):
                imported[i]["history"].append([ts, float(val)])

    wb.close()
    return col_names, imported
