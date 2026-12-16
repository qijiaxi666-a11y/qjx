"""
精准缺失日期补爬执行器
复用 Power_Trading_Browser-Automation-2.0 的 Playwright 下载模块，
仅针对指定 JSON 计划中的离散缺失日期逐一爬取，不重复下载已有日期。
"""
import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--crawler-root", required=True)
    parser.add_argument("--plan-file", required=True)
    args = parser.parse_args()

    crawler_root = Path(args.crawler_root).resolve()
    sys.path.insert(0, str(crawler_root))

    from playwright.sync_api import sync_playwright
    from src.date_utils import reset_selector_state
    from src.dl_actual_load import download_actual_load
    from src.dl_day_ahead_clearing_volume_stats import download_day_ahead_clearing_volume_stats
    from src.dl_intraday_clearing_volume_stats import download_intraday_clearing_volume_stats
    from src.navigation import navigate_to_integrated_query, navigate_to_provincial_spot_info
    from src.runtime_guard import acquire_lock, close_modal, connect_and_prepare, enable_realtime_logging

    enable_realtime_logging()
    try:
        acquire_lock("history_query")
    except RuntimeError as e:
        print(f"✗ {e}")
        sys.exit(1)

    with open(args.plan_file, "r", encoding="utf-8") as fp:
        plan = json.load(fp)

    kind_map = {
        "load": ("系统实际负荷", download_actual_load),
        "da": ("日前时段出清电量统计", download_day_ahead_clearing_volume_stats),
        "rt": ("日内时段出清电量统计", download_intraday_clearing_volume_stats),
    }

    tasks = []
    for k in ["load", "da", "rt"]:
        date_strs = plan.get(k) or []
        if date_strs and k in kind_map:
            tname, fn = kind_map[k]
            tasks.append((k, tname, fn, sorted(set(date_strs))))

    if not tasks:
        print("✓ 当前所选类型无缺失日期，无需补爬。")
        return

    total_files = sum(len(t[3]) for t in tasks)
    downloads_folder = crawler_root / "downloads"
    downloads_folder.mkdir(exist_ok=True)

    print("=" * 60)
    print(f"精准缺失日期补爬模式 · 共 {len(tasks)} 类任务，计 {total_files} 个缺失文件")
    for _, tname, _, dlist in tasks:
        preview = ", ".join(dlist[:6]) + (" ..." if len(dlist) > 6 else "")
        print(f"  - {tname}: {len(dlist)} 天 ({preview})")
    print("=" * 60)

    completed_count = 0
    failed_count = 0

    with sync_playwright() as playwright:
        browser, page = connect_and_prepare(playwright)
        page1 = navigate_to_integrated_query(page)
        time.sleep(1.0)
        close_modal(page1)
        navigate_to_provincial_spot_info(page1)

        for t_idx, (_, tname, fn, dlist) in enumerate(tasks):
            print(f"\n=== 任务 {t_idx + 1}/{len(tasks)}: {tname}（共 {len(dlist)} 天） ===")
            reset_selector_state()
            ok_in_task = 0
            for d_idx, d_str in enumerate(dlist):
                target_dt = datetime.strptime(d_str, "%Y-%m-%d")
                target_compact = target_dt.strftime("%Y%m%d")
                print(f"--- [{d_idx + 1}/{len(dlist)}] 补爬 {tname}: {d_str} ---")
                try:
                    path = fn(
                        page1,
                        target_dt,
                        target_compact,
                        downloads_folder,
                        skip_navigation=(d_idx > 0),
                    )
                    if path:
                        completed_count += 1
                        ok_in_task += 1
                    else:
                        failed_count += 1
                except Exception as e:
                    print(f"✗ {d_str} 下载失败: {e}")
                    failed_count += 1
            print(f"任务 '{tname}' 完成: 成功 {ok_in_task}/{len(dlist)}")

    print("\n" + "=" * 60)
    print(f"精准补爬结束！总计成功: {completed_count}，失败: {failed_count}")
    print("=" * 60)


if __name__ == "__main__":
    main()
