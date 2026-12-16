import glob
import json
import os
import re
import shutil
import socket
import subprocess
import threading
import time
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

import db

APP_DIR = os.path.dirname(os.path.abspath(__file__))
# Default: ../../ (c:\Users\EDY\Desktop\Power_Trading_Browser-Automation-2.0)
CRAWLER_ROOT = os.environ.get(
    "CRAWLER_ROOT",
    os.path.abspath(os.path.join(APP_DIR, "..", "..", "..")),
)
HISTORY_SCRIPT = os.path.join(CRAWLER_ROOT, "history_query.py")
HISTORY_CONFIG = os.path.join(CRAWLER_ROOT, "config", "history_config.json")
CRAWLER_PYTHON = os.path.join(CRAWLER_ROOT, ".venv", "Scripts", "python.exe")
CRAWLER_DOWNLOADS = os.path.join(CRAWLER_ROOT, "downloads")
LAUNCH_CHROME_BAT = os.path.join(CRAWLER_ROOT, "启动Chrome.bat")

TASK_KEY_MAP = {
    "load": "系统实际负荷",
    "da": "日前时段出清电量统计",
    "rt": "日内时段出清电量统计",
}

_state_lock = threading.Lock()
_crawl_state: Dict[str, Any] = {
    "running": False,
    "started_at": None,
    "started_ts": None,
    "finished_at": None,
    "exit_code": None,
    "moved_files": 0,
    "sync_stats": None,
    "total_items": 0,
    "done_items": 0,
    "ok_items": 0,
    "fail_items": 0,
    "current_label": "",
    "stage": "idle",
    "logs": [],
}


def is_crawler_available() -> bool:
    return os.path.isfile(HISTORY_SCRIPT) and os.path.isfile(HISTORY_CONFIG)


def is_chrome_debug_ready(port: int = 9222) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.6):
            return True
    except OSError:
        return False


def launch_chrome() -> Dict[str, Any]:
    if not is_crawler_available():
        return {"ok": False, "message": "未检测到本地爬虫工具"}
    if is_chrome_debug_ready():
        return {"ok": True, "already_running": True, "message": "调试版 Chrome（9222端口）已在运行，请在 Chrome 窗口中确认已登录交易平台"}
    if not os.path.isfile(LAUNCH_CHROME_BAT):
        return {"ok": False, "message": f"未找到启动脚本: {LAUNCH_CHROME_BAT}"}
    try:
        # Launch in a separate console window so user sees prompts & Chrome opens cleanly
        subprocess.Popen(
            ["cmd", "/c", "start", "", LAUNCH_CHROME_BAT],
            cwd=CRAWLER_ROOT,
            shell=False,
        )
        return {"ok": True, "already_running": False, "message": "已启动调试版 Chrome，请在新打开的窗口中手动登录上海电力交易平台"}
    except Exception as e:
        return {"ok": False, "message": f"启动 Chrome 失败: {e}"}


def _append_log(line: str) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    with _state_lock:
        _crawl_state["logs"].append(f"[{ts}] {line}")
        if len(_crawl_state["logs"]) > 300:
            _crawl_state["logs"] = _crawl_state["logs"][-300:]

        # Parse live progress indicators from crawler output
        m_cur = re.search(r"补爬\s+(.+?):\s*(20\d{2}-\d{2}-\d{2})", line)
        if m_cur:
            _crawl_state["current_label"] = f"{m_cur.group(1)} · {m_cur.group(2)}"
            _crawl_state["stage"] = "crawling"
        else:
            m_cur2 = re.search(r"下载\s+\d+/\d+:\s*(20\d{2}-\d{2}-\d{2})", line)
            if m_cur2:
                _crawl_state["current_label"] = f"下载 {m_cur2.group(1)}"
                _crawl_state["stage"] = "crawling"

        if "文件已保存:" in line:
            _crawl_state["ok_items"] += 1
            _crawl_state["done_items"] = _crawl_state["ok_items"] + _crawl_state["fail_items"]
        elif "下载失败:" in line or "防脏数据拦截" in line:
            _crawl_state["fail_items"] += 1
            _crawl_state["done_items"] = _crawl_state["ok_items"] + _crawl_state["fail_items"]
        elif "文件归类完成" in line:
            _crawl_state["stage"] = "syncing"
            _crawl_state["current_label"] = "正在增量入库与刷新看板..."
        elif "入库完成！" in line:
            _crawl_state["stage"] = "done"
            _crawl_state["current_label"] = "全部完成！"


def _move_downloaded_files() -> int:
    """Move newly downloaded xlsx files from crawler/downloads into the 3 categorized folders."""
    dest_root = db.DEFAULT_DATA_ROOT
    rules = [
        ("*_系统实际负荷.xlsx", os.path.join(dest_root, "系统负荷数据")),
        ("*系统实际负荷*.xlsx", os.path.join(dest_root, "系统负荷数据")),
        ("*日前时段出清电量统计*.xlsx", os.path.join(dest_root, "日前时段出清电量统计")),
        ("*日内时段出清电量统计*.xlsx", os.path.join(dest_root, "日内时段出清电量统计")),
    ]
    moved = 0
    if not os.path.isdir(CRAWLER_DOWNLOADS):
        return 0
    for pattern, target_dir in rules:
        os.makedirs(target_dir, exist_ok=True)
        for src in glob.glob(os.path.join(CRAWLER_DOWNLOADS, pattern)):
            if not os.path.isfile(src):
                continue
            dst = os.path.join(target_dir, os.path.basename(src))
            try:
                shutil.move(src, dst)
                moved += 1
                _append_log(f"已归类文件 → {os.path.basename(target_dir)}/{os.path.basename(src)}")
            except Exception as e:
                _append_log(f"移动文件失败 {os.path.basename(src)}: {e}")
    return moved


def _worker(start_iso: str, end_iso: str, kinds: List[str]) -> None:
    try:
        s_dt = date.fromisoformat(start_iso)
        e_dt = date.fromisoformat(end_iso)

        # 1. Update history_config.json safely (only enable chosen tasks)
        with open(HISTORY_CONFIG, "r", encoding="utf-8") as fp:
            cfg = json.load(fp)
        tasks = cfg.get("tasks", {})
        selected_names = {TASK_KEY_MAP[k] for k in kinds if k in TASK_KEY_MAP}
        for tname, tcfg in tasks.items():
            if tname in selected_names:
                tcfg["enabled"] = 1
                tcfg["start_date"] = {"year": s_dt.year, "month": s_dt.month, "day": s_dt.day}
                tcfg["end_date"] = {"year": e_dt.year, "month": e_dt.month, "day": e_dt.day}
            else:
                tcfg["enabled"] = 0
        with open(HISTORY_CONFIG, "w", encoding="utf-8") as fp:
            json.dump(cfg, fp, ensure_ascii=False, indent=2)

        _append_log(f"已生成配置：{start_iso} ~ {end_iso}，任务：{', '.join(sorted(selected_names))}")

        # 2. Run history_query.py --yes
        py_exe = CRAWLER_PYTHON if os.path.isfile(CRAWLER_PYTHON) else "python"
        _append_log(f"正在启动爬虫: {os.path.basename(py_exe)} history_query.py --yes")
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        proc = subprocess.Popen(
            [py_exe, "-u", HISTORY_SCRIPT, "--yes"],
            cwd=CRAWLER_ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            line = raw_line.rstrip()
            if line:
                _append_log(line)
        rc = proc.wait()
        _append_log(f"爬虫进程结束，退出码: {rc}")

        # 3. Move downloaded files & run incremental DB sync
        moved = _move_downloaded_files()
        _append_log(f"文件归类完成，共归类 {moved} 个新文件，正在同步入库...")
        sync_stats = db.sync_from_folders()
        _append_log(
            f"入库完成！扫描 {sync_stats['scanned']}，新增/更新 {sync_stats['updated']}，跳过 {sync_stats['skipped']}"
        )

        with _state_lock:
            _crawl_state["exit_code"] = rc
            _crawl_state["moved_files"] = moved
            _crawl_state["sync_stats"] = sync_stats
    except Exception as e:
        _append_log(f"执行异常: {e}")
        with _state_lock:
            _crawl_state["exit_code"] = -1
    finally:
        with _state_lock:
            _crawl_state["running"] = False
            _crawl_state["finished_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def start_crawl(start_iso: str, end_iso: str, kinds: List[str]) -> Dict[str, Any]:
    if not is_crawler_available():
        return {"ok": False, "message": "当前环境未配置本地爬虫工具（公网模式不支持）"}
    if not is_chrome_debug_ready():
        return {"ok": False, "message": "未检测到调试版 Chrome（9222端口未监听）。请先点击“1. 启动登录 Chrome”并登录交易平台！"}
    valid_kinds = [k for k in kinds if k in TASK_KEY_MAP]
    if not valid_kinds:
        return {"ok": False, "message": "请至少勾选一种数据类型（系统负荷 / 日前出清 / 日内出清）"}
    try:
        s_dt = date.fromisoformat(start_iso)
        e_dt = date.fromisoformat(end_iso)
        if s_dt > e_dt:
            return {"ok": False, "message": "起始日期不能晚于结束日期"}
    except ValueError:
        return {"ok": False, "message": "日期格式无效，应为 YYYY-MM-DD"}

    total_expected = ((e_dt - s_dt).days + 1) * len(valid_kinds)
    with _state_lock:
        if _crawl_state["running"]:
            return {"ok": False, "message": "爬虫任务正在运行中，请等待当前任务完成"}
        _crawl_state["running"] = True
        _crawl_state["started_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        _crawl_state["started_ts"] = time.time()
        _crawl_state["finished_at"] = None
        _crawl_state["exit_code"] = None
        _crawl_state["moved_files"] = 0
        _crawl_state["sync_stats"] = None
        _crawl_state["total_items"] = total_expected
        _crawl_state["done_items"] = 0
        _crawl_state["ok_items"] = 0
        _crawl_state["fail_items"] = 0
        _crawl_state["current_label"] = "正在连接 Chrome..."
        _crawl_state["stage"] = "starting"
        _crawl_state["logs"] = []

    t = threading.Thread(target=_worker, args=(start_iso, end_iso, valid_kinds), daemon=True)
    t.start()
    return {"ok": True, "message": f"已启动补爬任务：{start_iso} 至 {end_iso}"}


def _worker_missing(plan: Dict[str, List[str]]) -> None:
    plan_file = os.path.join(APP_DIR, "data", "_missing_crawl_plan.json")
    runner_script = os.path.join(APP_DIR, "crawl_missing_runner.py")
    try:
        os.makedirs(os.path.dirname(plan_file), exist_ok=True)
        with open(plan_file, "w", encoding="utf-8") as fp:
            json.dump(plan, fp, ensure_ascii=False, indent=2)

        summary_str = " / ".join(f"{TASK_KEY_MAP[k]}:{len(v)}天" for k, v in plan.items() if v)
        _append_log(f"已自动识别缺失日期 → {summary_str}")

        py_exe = CRAWLER_PYTHON if os.path.isfile(CRAWLER_PYTHON) else "python"
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        proc = subprocess.Popen(
            [py_exe, "-u", runner_script, "--crawler-root", CRAWLER_ROOT, "--plan-file", plan_file],
            cwd=CRAWLER_ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            line = raw_line.rstrip()
            if line:
                _append_log(line)
        rc = proc.wait()
        _append_log(f"精准补爬进程结束，退出码: {rc}")

        moved = _move_downloaded_files()
        _append_log(f"文件归类完成，共归类 {moved} 个新文件，正在同步入库...")
        sync_stats = db.sync_from_folders()
        _append_log(
            f"入库完成！扫描 {sync_stats['scanned']}，新增/更新 {sync_stats['updated']}，跳过 {sync_stats['skipped']}"
        )

        with _state_lock:
            _crawl_state["exit_code"] = rc
            _crawl_state["moved_files"] = moved
            _crawl_state["sync_stats"] = sync_stats
    except Exception as e:
        _append_log(f"执行异常: {e}")
        with _state_lock:
            _crawl_state["exit_code"] = -1
    finally:
        with _state_lock:
            _crawl_state["running"] = False
            _crawl_state["finished_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def start_crawl_missing(kinds: List[str], include_today: bool = False) -> Dict[str, Any]:
    if not is_crawler_available():
        return {"ok": False, "message": "当前环境未配置本地爬虫工具（公网模式不支持）"}
    if not is_chrome_debug_ready():
        return {"ok": False, "message": "未检测到调试版 Chrome（9222端口未监听）。请先点击“1. 启动登录 Chrome”并登录交易平台！"}
    valid_kinds = [k for k in kinds if k in TASK_KEY_MAP]
    if not valid_kinds:
        return {"ok": False, "message": "请至少勾选一种要补爬的数据类型"}

    payload = db.build_dashboard_payload()
    meta = payload.get("meta", {})
    today_iso = date.today().isoformat()
    key_to_meta = {"load": "missing_load", "da": "missing_da", "rt": "missing_rt"}

    plan: Dict[str, List[str]] = {}
    total_missing = 0
    for k in valid_kinds:
        dates_list = list(meta.get(key_to_meta[k], []))
        if not include_today:
            dates_list = [d for d in dates_list if d < today_iso]
        plan[k] = dates_list
        total_missing += len(dates_list)

    if total_missing == 0:
        return {"ok": False, "message": "所选数据类型在昨日及以前均无缺失日期，无需补爬！"}

    with _state_lock:
        if _crawl_state["running"]:
            return {"ok": False, "message": "爬虫任务正在运行中，请等待当前任务完成"}
        _crawl_state["running"] = True
        _crawl_state["started_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        _crawl_state["started_ts"] = time.time()
        _crawl_state["finished_at"] = None
        _crawl_state["exit_code"] = None
        _crawl_state["moved_files"] = 0
        _crawl_state["sync_stats"] = None
        _crawl_state["total_items"] = total_missing
        _crawl_state["done_items"] = 0
        _crawl_state["ok_items"] = 0
        _crawl_state["fail_items"] = 0
        _crawl_state["current_label"] = "正在连接 Chrome..."
        _crawl_state["stage"] = "starting"
        _crawl_state["logs"] = []

    t = threading.Thread(target=_worker_missing, args=(plan,), daemon=True)
    t.start()
    return {"ok": True, "total_missing": total_missing, "message": f"已启动精准补爬，共 {total_missing} 个缺失文件"}


def get_status() -> Dict[str, Any]:
    avail = is_crawler_available()
    with _state_lock:
        state_copy = dict(_crawl_state)
        state_copy["logs"] = list(_crawl_state["logs"])
    yesterday = (date.today() - timedelta(days=1)).isoformat()

    total = state_copy.get("total_items") or 0
    done = state_copy.get("done_items") or 0
    started_ts = state_copy.get("started_ts")
    elapsed_s = int(time.time() - started_ts) if (started_ts and state_copy["running"]) else 0
    if state_copy["stage"] == "done":
        pct = 100
        eta_s = 0
    elif total > 0:
        pct = min(99, int(round(done / total * 100)))
        if done > 0 and elapsed_s > 0:
            avg_sec = elapsed_s / done
            eta_s = int(round((total - done) * avg_sec))
        else:
            eta_s = int(total * 3.5)
    else:
        pct = 0
        eta_s = 0

    return {
        "available": avail,
        "chrome_ready": is_chrome_debug_ready() if avail else False,
        "yesterday": yesterday,
        "progress_pct": pct,
        "elapsed_s": elapsed_s,
        "eta_s": eta_s,
        **state_copy,
    }
