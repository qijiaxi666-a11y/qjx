import os
from typing import List, Optional

from fastapi import FastAPI, File, Header, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from pydantic import BaseModel

import crawler_bridge
import db

APP_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(APP_DIR, "static")
ADMIN_TOKEN = os.environ.get("ADMIN_TOKEN", "").strip()

app = FastAPI(title="上海市电力统调负荷与现货量价动态分析平台", version="1.0.0")


@app.on_event("startup")
def startup_event() -> None:
    db.init_db()
    # Auto-sync local Excel folders on startup if present (incremental, fast)
    if os.path.isdir(os.path.join(db.DEFAULT_DATA_ROOT, "系统负荷数据")):
        db.sync_from_folders()


def _check_admin(x_admin_token: Optional[str]) -> None:
    if ADMIN_TOKEN and (x_admin_token or "").strip() != ADMIN_TOKEN:
        raise HTTPException(status_code=401, detail="需要管理员口令（ADMIN_TOKEN）才能执行数据写入操作")


@app.get("/api/health")
def api_health():
    return {
        "status": "ok",
        "auth_required": bool(ADMIN_TOKEN),
        "crawler_available": crawler_bridge.is_crawler_available(),
    }


class CrawlRequest(BaseModel):
    start_date: str
    end_date: str
    kinds: List[str] = ["load", "da", "rt"]


@app.get("/api/crawler/status")
def api_crawler_status():
    return crawler_bridge.get_status()


@app.post("/api/crawler/launch-chrome")
def api_crawler_launch_chrome(x_admin_token: Optional[str] = Header(default=None)):
    _check_admin(x_admin_token)
    return crawler_bridge.launch_chrome()


@app.post("/api/crawler/start")
def api_crawler_start(req: CrawlRequest, x_admin_token: Optional[str] = Header(default=None)):
    _check_admin(x_admin_token)
    res = crawler_bridge.start_crawl(req.start_date, req.end_date, req.kinds)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("message", "启动失败"))
    return res


class CrawlMissingRequest(BaseModel):
    kinds: List[str] = ["load", "da", "rt"]
    include_today: bool = False


@app.post("/api/crawler/start-missing")
def api_crawler_start_missing(req: CrawlMissingRequest, x_admin_token: Optional[str] = Header(default=None)):
    _check_admin(x_admin_token)
    res = crawler_bridge.start_crawl_missing(req.kinds, include_today=req.include_today)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("message", "启动失败"))
    return res


@app.get("/api/dashboard")
def api_dashboard():
    return db.build_dashboard_payload()


@app.get("/api/dates")
def api_dates(dates: str = Query(..., description="逗号分隔的日期，例如 2026-07-17,2026-01-21")):
    date_list = [x.strip() for x in dates.split(",") if x.strip()]
    return db.get_dates_detail(date_list)


@app.post("/api/sync")
def api_sync(x_admin_token: Optional[str] = Header(default=None)):
    _check_admin(x_admin_token)
    stats = db.sync_from_folders()
    return {"ok": True, "stats": stats}


@app.post("/api/upload")
async def api_upload(
    files: List[UploadFile] = File(...),
    x_admin_token: Optional[str] = Header(default=None),
):
    _check_admin(x_admin_token)
    results = []
    ok_count = 0
    for f in files:
        raw = await f.read()
        res = db.ingest_uploaded_file(f.filename or "unknown.xlsx", raw)
        if res.get("ok"):
            ok_count += 1
        results.append(res)
    return {"ok": ok_count > 0, "uploaded": ok_count, "total": len(files), "results": results}


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
def serve_index():
    return FileResponse(os.path.join(STATIC_DIR, "index.html"))
