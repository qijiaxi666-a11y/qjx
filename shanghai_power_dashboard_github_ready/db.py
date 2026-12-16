import glob
import io
import json
import os
import re
import sqlite3
import warnings
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import openpyxl

warnings.filterwarnings("ignore", category=UserWarning, module="openpyxl")

APP_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("DB_PATH", os.path.join(APP_DIR, "data", "shanghai_power.db"))
DEFAULT_DATA_ROOT = os.environ.get("DATA_ROOT", os.path.abspath(os.path.join(APP_DIR, "..")))

TIME_LABELS_96 = [
    f"{(i * 15) // 60:02d}:{(i * 15) % 60:02d}" if i < 96 else "00:00"
    for i in range(1, 97)
]


def get_conn() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with get_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS load_daily (
                date TEXT PRIMARY KEY,
                curve_json TEXT NOT NULL,
                energy_mwh REAL NOT NULL,
                max_load REAL NOT NULL,
                min_load REAL NOT NULL,
                mean_load REAL NOT NULL,
                max_time TEXT NOT NULL,
                min_time TEXT NOT NULL,
                pv_diff REAL NOT NULL,
                pv_ratio REAL NOT NULL,
                load_factor REAL NOT NULL,
                mtime REAL DEFAULT 0,
                source TEXT DEFAULT ''
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS spot_daily (
                date TEXT NOT NULL,
                kind TEXT NOT NULL,
                price_json TEXT NOT NULL,
                coal_n_json TEXT NOT NULL,
                gas_n_json TEXT NOT NULL,
                mean_price REAL NOT NULL,
                max_price REAL NOT NULL,
                min_price REAL NOT NULL,
                coal_n_avg REAL,
                gas_n_avg REAL,
                mtime REAL DEFAULT 0,
                source TEXT DEFAULT '',
                PRIMARY KEY (date, kind)
            )
            """
        )
        conn.commit()


def _to_float(v: Any) -> Optional[float]:
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace(",", "")
    if not s or s == "-":
        return None
    try:
        return float(s)
    except Exception:
        return None


def _extract_date_from_name(filename: str) -> Optional[str]:
    m = re.search(r"(20\d{2})[-_]?(\d{2})[-_]?(\d{2})", os.path.basename(filename))
    if not m:
        return None
    try:
        dt = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        return dt.isoformat()
    except ValueError:
        return None


def _parse_xlsx_rows(file_obj_or_path: Any) -> List[Tuple[Any, ...]]:
    wb = openpyxl.load_workbook(file_obj_or_path, data_only=True)
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    wb.close()
    return rows


def _parse_load_rows(rows: List[Tuple[Any, ...]]) -> Optional[Dict[str, Any]]:
    if len(rows) < 10:
        return None
    header = [str(x).strip() if x is not None else "" for x in rows[0]]
    ti = next((i for i, h in enumerate(header) if "时点" in h), None)
    pi = next((i for i, h in enumerate(header) if "负荷功率" in h), None)
    if ti is None or pi is None:
        return None
    pts_t, pts_p = [], []
    for r in rows[1:]:
        t = str(r[ti]).strip() if ti < len(r) and r[ti] is not None else ""
        v = _to_float(r[pi]) if pi < len(r) else None
        if t and v is not None:
            pts_t.append(t)
            pts_p.append(v)
    if len(pts_p) != 96:
        return None
    arr = np.array(pts_p, dtype=float)
    bad = arr <= 0
    if np.any(bad):
        good = np.where(~bad)[0]
        if len(good) > 0:
            arr[bad] = np.interp(np.where(bad)[0], good, arr[good])
    mx, mn, mu = float(np.max(arr)), float(np.min(arr)), float(np.mean(arr))
    return {
        "curve": [round(float(x), 1) for x in arr],
        "energy_mwh": round(float(np.sum(arr) * 0.25), 1),
        "max_load": round(mx, 1),
        "min_load": round(mn, 1),
        "mean_load": round(mu, 1),
        "max_time": pts_t[int(np.argmax(arr))],
        "min_time": pts_t[int(np.argmin(arr))],
        "pv_diff": round(mx - mn, 1),
        "pv_ratio": round((mx - mn) / mx * 100.0, 2) if mx > 0 else 0.0,
        "load_factor": round(mu / mx * 100.0, 2) if mx > 0 else 0.0,
    }


def _parse_spot_rows(rows: List[Tuple[Any, ...]]) -> Optional[Dict[str, Any]]:
    if len(rows) < 10:
        return None
    header = [str(x).strip() if x is not None else "" for x in rows[0]]
    ti = next((i for i, h in enumerate(header) if "时点" in h), None)
    p_idx = next((i for i, h in enumerate(header) if "市场化加权电价" in h), None)
    coal_idx = next((i for i, h in enumerate(header) if "市场化燃煤机组出清台数" in h), None)
    gas_idx = next((i for i, h in enumerate(header) if "市场化燃气机组出清台数" in h), None)
    if ti is None or p_idx is None:
        return None
    prices, coal_n, gas_n = [], [], []
    for r in rows[1:]:
        t = str(r[ti]).strip() if ti < len(r) and r[ti] is not None else ""
        pv = _to_float(r[p_idx]) if p_idx < len(r) else None
        if not t or pv is None:
            continue
        prices.append(pv)
        cn = _to_float(r[coal_idx]) if (coal_idx is not None and coal_idx < len(r)) else None
        gn = _to_float(r[gas_idx]) if (gas_idx is not None and gas_idx < len(r)) else None
        coal_n.append(cn)
        gas_n.append(gn)
    if len(prices) != 96:
        return None
    p_arr = np.array(prices, dtype=float)
    c_valid = [x for x in coal_n if x is not None]
    g_valid = [x for x in gas_n if x is not None]
    return {
        "price": [round(float(x), 2) for x in p_arr],
        "coal_n": [round(float(x), 1) if x is not None else None for x in coal_n],
        "gas_n": [round(float(x), 1) if x is not None else None for x in gas_n],
        "mean_price": round(float(np.mean(p_arr)), 2),
        "max_price": round(float(np.max(p_arr)), 2),
        "min_price": round(float(np.min(p_arr)), 2),
        "coal_n_avg": round(float(np.mean(c_valid)), 2) if c_valid else None,
        "gas_n_avg": round(float(np.mean(g_valid)), 2) if g_valid else None,
    }


def _upsert_load(conn: sqlite3.Connection, dt_iso: str, parsed: Dict[str, Any], mtime: float, source: str) -> None:
    conn.execute(
        """
        INSERT INTO load_daily
          (date, curve_json, energy_mwh, max_load, min_load, mean_load, max_time, min_time, pv_diff, pv_ratio, load_factor, mtime, source)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(date) DO UPDATE SET
          curve_json=excluded.curve_json, energy_mwh=excluded.energy_mwh,
          max_load=excluded.max_load, min_load=excluded.min_load, mean_load=excluded.mean_load,
          max_time=excluded.max_time, min_time=excluded.min_time, pv_diff=excluded.pv_diff,
          pv_ratio=excluded.pv_ratio, load_factor=excluded.load_factor,
          mtime=excluded.mtime, source=excluded.source
        """,
        (
            dt_iso,
            json.dumps(parsed["curve"]),
            parsed["energy_mwh"],
            parsed["max_load"],
            parsed["min_load"],
            parsed["mean_load"],
            parsed["max_time"],
            parsed["min_time"],
            parsed["pv_diff"],
            parsed["pv_ratio"],
            parsed["load_factor"],
            mtime,
            source,
        ),
    )


def _upsert_spot(
    conn: sqlite3.Connection, dt_iso: str, kind: str, parsed: Dict[str, Any], mtime: float, source: str
) -> None:
    conn.execute(
        """
        INSERT INTO spot_daily
          (date, kind, price_json, coal_n_json, gas_n_json, mean_price, max_price, min_price, coal_n_avg, gas_n_avg, mtime, source)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(date, kind) DO UPDATE SET
          price_json=excluded.price_json, coal_n_json=excluded.coal_n_json, gas_n_json=excluded.gas_n_json,
          mean_price=excluded.mean_price, max_price=excluded.max_price, min_price=excluded.min_price,
          coal_n_avg=excluded.coal_n_avg, gas_n_avg=excluded.gas_n_avg,
          mtime=excluded.mtime, source=excluded.source
        """,
        (
            dt_iso,
            kind,
            json.dumps(parsed["price"]),
            json.dumps(parsed["coal_n"]),
            json.dumps(parsed["gas_n"]),
            parsed["mean_price"],
            parsed["max_price"],
            parsed["min_price"],
            parsed["coal_n_avg"],
            parsed["gas_n_avg"],
            mtime,
            source,
        ),
    )


def sync_from_folders(data_root: Optional[str] = None) -> Dict[str, Any]:
    """Incrementally scan the 3 Excel folders and upsert only new/modified files."""
    init_db()
    root = data_root or DEFAULT_DATA_ROOT
    folder_map = [
        ("load", os.path.join(root, "系统负荷数据")),
        ("da", os.path.join(root, "日前时段出清电量统计")),
        ("rt", os.path.join(root, "日内时段出清电量统计")),
    ]
    stats = {"scanned": 0, "updated": 0, "skipped": 0, "failed": 0, "data_root": root}

    with get_conn() as conn:
        existing_load = {
            r["date"]: r["mtime"] for r in conn.execute("SELECT date, mtime FROM load_daily").fetchall()
        }
        existing_spot = {
            (r["date"], r["kind"]): r["mtime"]
            for r in conn.execute("SELECT date, kind, mtime FROM spot_daily").fetchall()
        }

        for kind, folder in folder_map:
            if not os.path.isdir(folder):
                continue
            for fpath in sorted(glob.glob(os.path.join(folder, "*.xlsx"))):
                stats["scanned"] += 1
                dt_iso = _extract_date_from_name(fpath)
                if not dt_iso:
                    stats["failed"] += 1
                    continue
                mtime = os.path.getmtime(fpath)
                if kind == "load":
                    if dt_iso in existing_load and abs(existing_load[dt_iso] - mtime) < 0.01:
                        stats["skipped"] += 1
                        continue
                else:
                    if (dt_iso, kind) in existing_spot and abs(existing_spot[(dt_iso, kind)] - mtime) < 0.01:
                        stats["skipped"] += 1
                        continue
                try:
                    rows = _parse_xlsx_rows(fpath)
                    if kind == "load":
                        parsed = _parse_load_rows(rows)
                        if parsed:
                            _upsert_load(conn, dt_iso, parsed, mtime, os.path.basename(fpath))
                            existing_load[dt_iso] = mtime
                            stats["updated"] += 1
                        else:
                            stats["failed"] += 1
                    else:
                        parsed = _parse_spot_rows(rows)
                        if parsed:
                            _upsert_spot(conn, dt_iso, kind, parsed, mtime, os.path.basename(fpath))
                            existing_spot[(dt_iso, kind)] = mtime
                            stats["updated"] += 1
                        else:
                            stats["failed"] += 1
                except Exception:
                    stats["failed"] += 1
        conn.commit()
    return stats


def ingest_uploaded_file(filename: str, raw_bytes: bytes, force_kind: Optional[str] = None) -> Dict[str, Any]:
    init_db()
    dt_iso = _extract_date_from_name(filename)
    if not dt_iso:
        return {"ok": False, "filename": filename, "message": "文件名未识别到有效日期（需包含 YYYYMMDD）"}

    kind = force_kind
    if not kind:
        if "负荷" in filename:
            kind = "load"
        elif "日前" in filename:
            kind = "da"
        elif "日内" in filename or "实时" in filename:
            kind = "rt"

    try:
        rows = _parse_xlsx_rows(io.BytesIO(raw_bytes))
    except Exception as e:
        return {"ok": False, "filename": filename, "message": f"Excel 解析失败: {e}"}

    if not kind and rows:
        header_str = " ".join(str(x) for x in rows[0] if x is not None)
        if "负荷功率" in header_str:
            kind = "load"
        else:
            return {"ok": False, "filename": filename, "message": "无法自动判断类型，请确保文件名含“负荷/日前/日内”"}

    now_ts = datetime.now().timestamp()
    with get_conn() as conn:
        if kind == "load":
            parsed = _parse_load_rows(rows)
            if not parsed:
                return {"ok": False, "filename": filename, "message": "未找到完整的 96 点负荷功率数据"}
            _upsert_load(conn, dt_iso, parsed, now_ts, f"upload:{filename}")
        else:
            parsed = _parse_spot_rows(rows)
            if not parsed:
                return {"ok": False, "filename": filename, "message": "未找到完整的 96 点市场化加权电价数据"}
            _upsert_spot(conn, dt_iso, kind, parsed, now_ts, f"upload:{filename}")
        conn.commit()

    kind_cn = {"load": "系统实际负荷", "da": "日前出清统计", "rt": "日内出清统计"}.get(kind, kind)
    return {"ok": True, "filename": filename, "date": dt_iso, "kind": kind, "message": f"已入库 {dt_iso} ({kind_cn})"}


def _find_missing_dates(dates_set: set, start_iso: str, end_iso: str) -> List[str]:
    if not start_iso or not end_iso:
        return []
    cur = date.fromisoformat(start_iso)
    end = date.fromisoformat(end_iso)
    miss = []
    while cur <= end:
        s = cur.isoformat()
        if s not in dates_set:
            miss.append(s)
        cur += timedelta(days=1)
    return miss


def build_dashboard_payload() -> Dict[str, Any]:
    init_db()
    with get_conn() as conn:
        load_rows = conn.execute("SELECT * FROM load_daily ORDER BY date ASC").fetchall()
        spot_rows = conn.execute("SELECT * FROM spot_daily ORDER BY date ASC").fetchall()

    load_map: Dict[str, Dict[str, Any]] = {}
    for r in load_rows:
        dt = date.fromisoformat(r["date"])
        load_map[r["date"]] = {
            "date": r["date"],
            "year": dt.year,
            "month": dt.month,
            "weekday": dt.weekday(),
            "is_weekend": dt.weekday() >= 5,
            "curve": json.loads(r["curve_json"]),
            "energy_mwh": r["energy_mwh"],
            "max_load": r["max_load"],
            "min_load": r["min_load"],
            "mean_load": r["mean_load"],
            "max_time": r["max_time"],
            "min_time": r["min_time"],
            "pv_diff": r["pv_diff"],
            "pv_ratio": r["pv_ratio"],
            "load_factor": r["load_factor"],
        }

    da_map: Dict[str, Dict[str, Any]] = {}
    rt_map: Dict[str, Dict[str, Any]] = {}
    for r in spot_rows:
        obj = {
            "price": json.loads(r["price_json"]),
            "mean_price": r["mean_price"],
            "max_price": r["max_price"],
            "min_price": r["min_price"],
            "coal_n_avg": r["coal_n_avg"],
            "gas_n_avg": r["gas_n_avg"],
        }
        if r["kind"] == "da":
            da_map[r["date"]] = obj
        elif r["kind"] == "rt":
            rt_map[r["date"]] = obj

    all_dates = sorted(set(load_map) | set(da_map) | set(rt_map))
    if not all_dates:
        return {"empty": True, "meta": {"load_days": 0, "da_days": 0, "rt_days": 0}}

    start_date, end_date = all_dates[0], all_dates[-1]
    common_da_rt = sorted(set(da_map) & set(rt_map))
    common_all3 = sorted(set(load_map) & set(da_map) & set(rt_map))

    # Daily combined timeline
    daily = []
    for d in all_dates:
        dt = date.fromisoformat(d)
        lr = load_map.get(d)
        da = da_map.get(d)
        rt = rt_map.get(d)
        spread = round(da["mean_price"] - rt["mean_price"], 2) if (da and rt) else None
        daily.append(
            {
                "date": d,
                "month": dt.month,
                "weekday": dt.weekday(),
                "is_weekend": dt.weekday() >= 5,
                "max_load": lr["max_load"] if lr else None,
                "mean_load": lr["mean_load"] if lr else None,
                "min_load": lr["min_load"] if lr else None,
                "pv_diff": lr["pv_diff"] if lr else None,
                "pv_ratio": lr["pv_ratio"] if lr else None,
                "da_price": da["mean_price"] if da else None,
                "rt_price": rt["mean_price"] if rt else None,
                "spread": spread,
                "coal_n": da["coal_n_avg"] if da else (rt["coal_n_avg"] if rt else None),
                "gas_n": da["gas_n_avg"] if da else (rt["gas_n_avg"] if rt else None),
            }
        )

    # Overall KPIs
    load_vals = list(load_map.values())
    max_rec = max(load_vals, key=lambda x: x["max_load"]) if load_vals else None
    min_rec = min(load_vals, key=lambda x: x["min_load"]) if load_vals else None
    pv_rec = max(load_vals, key=lambda x: x["pv_diff"]) if load_vals else None

    all_sp = (
        np.concatenate([np.array(da_map[d]["price"]) - np.array(rt_map[d]["price"]) for d in common_da_rt])
        if common_da_rt
        else np.array([])
    )
    overall = {
        "total_energy_yi_kwh": round(sum(x["energy_mwh"] for x in load_vals) / 100000.0, 2) if load_vals else 0.0,
        "avg_load": round(float(np.mean([x["mean_load"] for x in load_vals])), 1) if load_vals else 0.0,
        "avg_load_factor": round(float(np.mean([x["load_factor"] for x in load_vals])), 2) if load_vals else 0.0,
        "max_load": max_rec["max_load"] if max_rec else 0.0,
        "max_load_date": f"{max_rec['date']} {max_rec['max_time']}" if max_rec else "",
        "min_load": min_rec["min_load"] if min_rec else 0.0,
        "min_load_date": f"{min_rec['date']} {min_rec['min_time']}" if min_rec else "",
        "max_pv_diff": pv_rec["pv_diff"] if pv_rec else 0.0,
        "max_pv_date": pv_rec["date"] if pv_rec else "",
        "avg_pv_diff": round(float(np.mean([x["pv_diff"] for x in load_vals])), 1) if load_vals else 0.0,
        "avg_pv_ratio": round(float(np.mean([x["pv_ratio"] for x in load_vals])), 2) if load_vals else 0.0,
        "da_mean": round(float(np.mean([da_map[d]["mean_price"] for d in da_map])), 2) if da_map else None,
        "rt_mean": round(float(np.mean([rt_map[d]["mean_price"] for d in rt_map])), 2) if rt_map else None,
        "spread_mean": round(float(np.mean(all_sp)), 2) if len(all_sp) else None,
        "spread_pos_pct": round(float(np.mean(all_sp > 0) * 100.0), 1) if len(all_sp) else None,
    }

    # Monthly stats (1..12 where data exists)
    months_present = sorted({date.fromisoformat(d).month for d in all_dates})
    monthly = []
    for m in months_present:
        l_recs = [x for x in load_vals if x["month"] == m]
        da_ds = [d for d in sorted(da_map) if date.fromisoformat(d).month == m]
        rt_ds = [d for d in sorted(rt_map) if date.fromisoformat(d).month == m]
        b_ds = [d for d in common_da_rt if date.fromisoformat(d).month == m]

        m_obj: Dict[str, Any] = {
            "month": m,
            "load_days": len(l_recs),
            "da_days": len(da_ds),
            "rt_days": len(rt_ds),
            "both_days": len(b_ds),
        }

        if l_recs:
            curves = np.array([r["curve"] for r in l_recs])
            wkday_c = np.array([r["curve"] for r in l_recs if not r["is_weekend"]])
            wkend_c = np.array([r["curve"] for r in l_recs if r["is_weekend"]])
            avg_c = np.mean(curves, axis=0)
            p10_c = np.percentile(curves, 10, axis=0)
            p90_c = np.percentile(curves, 90, axis=0)
            wkday_avg_c = np.mean(wkday_c, axis=0) if len(wkday_c) else avg_c
            wkend_avg_c = np.mean(wkend_c, axis=0) if len(wkend_c) else avg_c
            n = len(l_recs)
            early = float(np.mean([r["mean_load"] for r in l_recs[: max(1, n // 3)]]))
            late = float(np.mean([r["mean_load"] for r in l_recs[max(2, 2 * n // 3) :]]))
            mx_r = max(l_recs, key=lambda x: x["max_load"])
            mn_r = min(l_recs, key=lambda x: x["min_load"])
            m_obj.update(
                {
                    "total_energy_yi_kwh": round(sum(r["energy_mwh"] for r in l_recs) / 100000.0, 2),
                    "avg_load": round(float(np.mean([r["mean_load"] for r in l_recs])), 1),
                    "max_load": mx_r["max_load"],
                    "max_date": mx_r["date"],
                    "min_load": mn_r["min_load"],
                    "min_date": mn_r["date"],
                    "avg_pv_diff": round(float(np.mean([r["pv_diff"] for r in l_recs])), 1),
                    "avg_pv_ratio": round(float(np.mean([r["pv_ratio"] for r in l_recs])), 2),
                    "avg_load_factor": round(float(np.mean([r["load_factor"] for r in l_recs])), 2),
                    "band_width": round(float(np.mean(p90_c - p10_c)), 1),
                    "trend_pct": round((late - early) / early * 100.0, 1) if early > 0 else 0.0,
                    "wkday_wkend_diff_pct": round(
                        (float(np.mean(wkday_avg_c)) - float(np.mean(wkend_avg_c)))
                        / float(np.mean(wkday_avg_c))
                        * 100.0,
                        2,
                    ),
                    "avg_curve": [round(float(x), 1) for x in avg_c],
                    "p10_curve": [round(float(x), 1) for x in p10_c],
                    "p90_curve": [round(float(x), 1) for x in p90_c],
                    "wkday_curve": [round(float(x), 1) for x in wkday_avg_c],
                    "wkend_curve": [round(float(x), 1) for x in wkend_avg_c],
                }
            )

        if da_ds:
            da_mat = np.array([da_map[d]["price"] for d in da_ds])
            c_vals = [da_map[d]["coal_n_avg"] for d in da_ds if da_map[d]["coal_n_avg"] is not None]
            g_vals = [da_map[d]["gas_n_avg"] for d in da_ds if da_map[d]["gas_n_avg"] is not None]
            m_obj["da_mean"] = round(float(np.mean(da_mat)), 2)
            m_obj["da_curve"] = [round(float(x), 2) for x in np.mean(da_mat, axis=0)]
            m_obj["coal_units"] = round(float(np.mean(c_vals)), 2) if c_vals else None
            m_obj["gas_units"] = round(float(np.mean(g_vals)), 2) if g_vals else None
        if rt_ds:
            rt_mat = np.array([rt_map[d]["price"] for d in rt_ds])
            m_obj["rt_mean"] = round(float(np.mean(rt_mat)), 2)
            m_obj["rt_curve"] = [round(float(x), 2) for x in np.mean(rt_mat, axis=0)]
        if b_ds:
            sp_arr = np.concatenate([np.array(da_map[d]["price"]) - np.array(rt_map[d]["price"]) for d in b_ds])
            m_obj["spread_mean"] = round(float(np.mean(sp_arr)), 2)
            m_obj["spread_pos_pct"] = round(float(np.mean(sp_arr > 0) * 100.0), 1)

        monthly.append(m_obj)

    # Holiday summary (2026 calendar)
    holiday_defs = [
        ("春节", "2026-02-14", "2026-02-23", "2026-01-19", "2026-02-06", "提前6天退坡，节后7-8天恢复，总影响约22天"),
        ("国庆节", "2026-10-01", "2026-10-07", "2026-10-12", "2026-10-23", "提前2天预降，10/8开工速复，总影响约9-10天"),
        ("清明节", "2026-04-04", "2026-04-06", "2026-03-23", "2026-04-03", "无提前退坡，节后次日快复，总影响约4天"),
        ("五一", "2026-05-01", "2026-05-05", "2026-04-20", "2026-04-30", "无提前退坡，5/6立刻满血复原，严格5天"),
        ("中秋节", "2026-09-25", "2026-09-27", "2026-09-14", "2026-09-24", "空调与消费托底，几乎无深谷，1-3天"),
        ("端午节", "2026-06-19", "2026-06-21", "2026-06-08", "2026-06-18", "初夏制冷托底，降幅极浅，几乎无深谷"),
    ]
    holidays = []
    for name, s, e, bs, be, note in holiday_defs:
        b_recs = [x for x in load_vals if bs <= x["date"] <= be and not x["is_weekend"]]
        h_recs = [x for x in load_vals if s <= x["date"] <= e]
        base_avg = float(np.mean([x["mean_load"] for x in b_recs])) if b_recs else None
        if h_recs and base_avg:
            min_d = min(h_recs, key=lambda x: x["mean_load"])
            max_drop = round((min_d["mean_load"] - base_avg) / base_avg * 100.0, 1)
            min_date = min_d["date"]
        else:
            max_drop, min_date = None, ""
        ds_da = [d for d in sorted(da_map) if s <= d <= e]
        ds_rt = [d for d in sorted(rt_map) if s <= d <= e]
        ds_b = [d for d in common_da_rt if s <= d <= e]
        da_m = round(float(np.mean([da_map[d]["mean_price"] for d in ds_da])), 1) if ds_da else None
        rt_m = round(float(np.mean([rt_map[d]["mean_price"] for d in ds_rt])), 1) if ds_rt else None
        if ds_b:
            sp = np.concatenate([np.array(da_map[d]["price"]) - np.array(rt_map[d]["price"]) for d in ds_b])
            sp_m = round(float(np.mean(sp)), 2)
            sp_pos = round(float(np.mean(sp > 0) * 100.0), 1)
        else:
            sp_m, sp_pos = None, None
        holidays.append(
            {
                "name": name,
                "period": f"{s[5:]} ~ {e[5:]}",
                "base_avg": round(base_avg, 1) if base_avg else None,
                "max_drop_pct": max_drop,
                "min_date": min_date,
                "da_mean": da_m,
                "rt_mean": rt_m,
                "spread_mean": sp_m,
                "spread_pos_pct": sp_pos,
                "note": note,
            }
        )

    return {
        "empty": False,
        "meta": {
            "start_date": start_date,
            "end_date": end_date,
            "load_days": len(load_map),
            "da_days": len(da_map),
            "rt_days": len(rt_map),
            "matched_all3_days": len(common_all3),
            "missing_load": _find_missing_dates(set(load_map), start_date, end_date),
            "missing_da": _find_missing_dates(set(da_map), start_date, end_date),
            "missing_rt": _find_missing_dates(set(rt_map), start_date, end_date),
            "time_labels": TIME_LABELS_96,
            "available_dates": all_dates,
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        },
        "overall": overall,
        "daily": daily,
        "monthly": monthly,
        "holidays": holidays,
    }


def get_dates_detail(dates: List[str]) -> Dict[str, Any]:
    init_db()
    clean_dates = [d.strip() for d in dates if re.match(r"^\d{4}-\d{2}-\d{2}$", d.strip())][:5]
    result = {}
    with get_conn() as conn:
        for d in clean_dates:
            lr = conn.execute("SELECT curve_json, mean_load, max_load, min_load FROM load_daily WHERE date=?", (d,)).fetchone()
            da = conn.execute("SELECT price_json, mean_price FROM spot_daily WHERE date=? AND kind='da'", (d,)).fetchone()
            rt = conn.execute("SELECT price_json, mean_price FROM spot_daily WHERE date=? AND kind='rt'", (d,)).fetchone()
            result[d] = {
                "load": json.loads(lr["curve_json"]) if lr else None,
                "da_price": json.loads(da["price_json"]) if da else None,
                "rt_price": json.loads(rt["price_json"]) if rt else None,
                "summary": {
                    "mean_load": lr["mean_load"] if lr else None,
                    "max_load": lr["max_load"] if lr else None,
                    "da_mean": da["mean_price"] if da else None,
                    "rt_mean": rt["mean_price"] if rt else None,
                },
            }
    return {"time_labels": TIME_LABELS_96, "dates": result}
