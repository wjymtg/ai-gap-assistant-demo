"""FastAPI 入口：静态页、健康检查、启动迁移与中断恢复。"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import api, config, db, pipeline

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("mvp.main")


@asynccontextmanager
async def lifespan(app: FastAPI):
    config.ensure_dirs()
    db.init_db()
    n = pipeline.mark_interrupted()
    if n:
        log.warning("服务重启：%s 个运行中任务已标记 interrupted，可重试", n)
    log.info("AI 缺口挖掘助手启动：mode=%s db=%s", config.APP_MODE, config.DB_PATH)
    yield


app = FastAPI(title="AI 缺口挖掘助手", version="0.1.0", lifespan=lifespan)
app.include_router(api.router)


@app.exception_handler(RequestValidationError)
async def validation_handler(request: Request, exc: RequestValidationError):
    return JSONResponse(
        api.error_body("bad_request", "请求参数不合法"),
        status_code=422,
    )


@app.exception_handler(Exception)
async def unhandled_handler(request: Request, exc: Exception):
    log.exception("未处理异常：%s", exc)
    return JSONResponse(api.error_body("internal_error", "服务内部错误"), status_code=500)


@app.get("/")
def index():
    config.ensure_dirs()
    return FileResponse(config.WEB_DIR / "index.html", media_type="text/html")


@app.get("/favicon.ico")
def favicon():
    return JSONResponse({}, status_code=204)


app.mount("/static", StaticFiles(directory=str(config.WEB_DIR)), name="static")
