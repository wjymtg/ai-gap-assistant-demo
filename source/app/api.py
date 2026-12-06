"""REST 路由（PRD §11）与统一错误体 {code, message_zh, level, retryable}。"""
from __future__ import annotations

import json
import logging
from typing import Any

from fastapi import APIRouter, File, Query, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response

from . import config, db, llm, ocr, parsing, pipeline, schemas

log = logging.getLogger("mvp.api")
router = APIRouter(prefix="/api")

ERROR_META: dict[str, tuple[str, bool]] = {
    "invalid_file": ("fatal", False),
    "encrypted": ("fatal", False),
    "over_limit": ("fatal", False),
    "ocr_failed": ("fatal", True),
    "ocr_unavailable": ("fatal", False),
    "low_quality_text": ("warning", False),
    "llm_retry_exhausted": ("fatal", True),
    "evidence_discarded": ("warning", False),
    "auth_error": ("fatal", False),
    "context_overflow": ("warning", False),
    "page_ocr_failed": ("warning", False),
    "idea_failed": ("warning", True),
    "disk_full": ("fatal", False),
    "llm_budget_exceeded": ("fatal", False),
    "llm_not_configured": ("fatal", False),
    "task_conflict": ("warning", True),
    "testset_disabled": ("warning", False),
    "testset_missing": ("warning", False),
    "testset_not_analyzable": ("warning", False),
    "llm_request_error": ("fatal", True),
    "model_not_found": ("fatal", False),
}


def error_body(code: str, message: str, level: str | None = None, retryable: bool | None = None) -> dict[str, Any]:
    lv, rt = ERROR_META.get(code, ("fatal", False))
    return {
        "code": code,
        "message_zh": message,
        "level": level or lv,
        "retryable": rt if retryable is None else retryable,
    }


def error_response(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(error_body(code, message), status_code=status)


STATUS_CN = {
    "pending": "待解析",
    "parsed": "已解析",
    "ocr": "已OCR",
    "partial": "部分OCR",
    "failed": "解析失败",
    "encrypted": "加密",
}
TASK_STATE_CN = {
    "queued": "排队中",
    "running": "分析中",
    "completed": "已完成",
    "partial": "部分完成",
    "failed": "失败",
    "cancelled": "已取消",
    "interrupted": "已中断（可重试）",
}
FAILURE_CN = {
    "encrypted": "文件已加密，需解密后重新上传",
    "invalid_file": "不是有效的 PDF 或文件已损坏",
    "over_limit": "超过容量上限（≤100 MB、≤300 页）",
    "ocr_failed": "无文本层且 OCR 失败，可重试",
    "ocr_unavailable": "OCR 组件未安装，请按 README 安装",
    "llm_retry_exhausted": "模型调用失败（已重试），可重试",
    "auth_error": "模型密钥无效或余额不足",
    "llm_not_configured": "未配置模型（缺少 ANTHROPIC_AUTH_TOKEN）",
    "llm_budget_exceeded": "本任务 token 超过上限，已暂停",
    "disk_full": "磁盘空间不足",
    "internal_error": "内部错误",
}
WARNING_CN = {
    "low_quality_text": "OCR 文本质量较低",
    "page_ocr_failed": "部分扫描页 OCR 失败",
    "ocr_unavailable": "OCR 组件不可用，仅使用文本层",
    "evidence_discarded": "部分证据引句未通过校验已丢弃",
    "context_overflow": "分块超出上下文已跳过",
    "idea_failed": "部分选题生成失败",
    "summary_failed": "逐篇摘要失败",
    "topic_failed": "主题未识别",
}


def _paper_row(r) -> dict[str, Any]:
    d = dict(r)
    try:
        topics = json.loads(d.get("topics_json") or "[]")
    except Exception:  # noqa: BLE001
        topics = []
    pages = int(d.get("pages") or 0)
    d["topics"] = topics
    d["status_cn"] = STATUS_CN.get(d.get("parse_status"), d.get("parse_status"))
    d["title_cn"] = d.get("title") or "未识别"
    d["year_cn"] = d.get("year") or "未识别"
    d["lang_cn"] = {"zh": "中文", "en": "英文"}.get(d.get("lang"), "未识别")
    d["range"] = [int(d.get("page_start") or 1), int(d.get("page_end") or pages or 0)]
    d.pop("file_path", None)
    d.pop("sha256", None)
    return d


def _paper_flags(conn, papers: list[dict[str, Any]]) -> None:
    ids = [p["id"] for p in papers]
    if not ids:
        return
    q = ",".join("?" for _ in ids)
    fails: dict[int, list] = {}
    for r in conn.execute(
        f"SELECT paper_id,failure_code,message FROM paper_failures WHERE paper_id IN ({q}) ORDER BY id", ids
    ):
        fails.setdefault(r["paper_id"], []).append(dict(r))
    warns: dict[int, list] = {}
    for r in conn.execute(
        f"SELECT paper_id,warning_code,detail FROM paper_warnings WHERE paper_id IN ({q}) ORDER BY id", ids
    ):
        warns.setdefault(r["paper_id"], []).append(dict(r))
    evcnt: dict[int, int] = {}
    for r in conn.execute(f"SELECT paper_id,COUNT(*) AS n FROM evidence WHERE paper_id IN ({q}) GROUP BY paper_id", ids):
        evcnt[r["paper_id"]] = r["n"]
    conn2 = db.connect()
    try:
        for p in papers:
            f = fails.get(p["id"], [])
            w = warns.get(p["id"], [])
            p["failures"] = [{**x, "message_zh": FAILURE_CN.get(x["failure_code"], x["message"])} for x in f]
            p["warnings"] = [{**x, "message_zh": WARNING_CN.get(x["warning_code"], x["detail"])} for x in w]
            p["evidence_count"] = evcnt.get(p["id"], 0)
            jn = [r["journal_no"] for r in conn2.execute(
                "SELECT journal_no FROM pages WHERE paper_id=? AND journal_no IS NOT NULL ORDER BY page_no LIMIT 1",
                (p["id"],),
            )]
            p["journal_no_sample"] = jn[0] if jn else None
    finally:
        conn2.close()


def _evidence_row(r) -> dict[str, Any]:
    d = dict(r)
    d["is_ocr"] = d.get("text_source") == "ocr" or d.pop("is_ocr", 0) == 1
    d["dim_absent"] = False
    return d


def _evidence_query(conn, where: str, args: tuple) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT e.*,p.title AS paper_title,p.filename,p.page_start,p.page_end,pg.text_source,pg.journal_no,pg.text "
        "FROM evidence e JOIN papers p ON p.id=e.paper_id JOIN pages pg ON pg.id=e.page_id "
        f"WHERE {where} ORDER BY p.id,pg.page_no,e.id",
        args,
    ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["paper_title"] = d.get("paper_title") or d["filename"]
        out.append(_evidence_row(d))
    return out


def _gap_row(r) -> dict[str, Any]:
    d = dict(r)
    d["gtype_zh"] = schemas.GTYPES.get(d.get("gtype"), d.get("gtype"))
    if d.get("conflict_json"):
        try:
            d["conflict"] = json.loads(d["conflict_json"])
        except Exception:  # noqa: BLE001
            d["conflict"] = None
    else:
        d["conflict"] = None
    evs = d.get("evidence") or []
    d["evidence_count"] = len(evs)
    d["has_low_quality"] = any(e.get("quality") == "low" for e in evs)
    return d


def _idea_row(r) -> dict[str, Any]:
    d = dict(r)
    d["gap_topic"] = d.get("topic")
    d["has_low_quality"] = any(e.get("quality") == "low" for e in (d.get("evidence") or []))
    return d


# ------------------------------------------------------------------ 健康
@router.get("/health")
def health() -> dict[str, Any]:
    conn = db.connect()
    try:
        papers = conn.execute("SELECT COUNT(*) AS n FROM papers WHERE source='upload'").fetchone()["n"]
        schema = conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
    finally:
        conn.close()
    active = pipeline._active_task()
    return {
        "ok": True,
        "mode": config.APP_MODE,
        "db": str(config.DB_PATH),
        "schema_version": schema["value"] if schema else None,
        "papers": papers,
        "llm_configured": llm.configured(),
        "model": config.ANTHROPIC_MODEL if llm.configured() else None,
        "ocr_importable": ocr.importable(),
        "active_task": active["id"] if active else None,
        "testset_available": config.APP_MODE == "test" and config.CORPUS_DIR.exists(),
    }


# ------------------------------------------------------------------ 文献
@router.post("/papers")
async def upload_papers(files: list[UploadFile] = File(...)) -> dict[str, Any]:
    results = []
    for f in files:
        name = f.filename or "unnamed.pdf"
        try:
            content = await f.read()
        except Exception as exc:  # noqa: BLE001
            results.append({"status": "error", "filename": name, "code": "invalid_file", "message_zh": f"读取失败：{exc}"})
            continue
        if not name.lower().endswith(".pdf"):
            results.append({"status": "error", "filename": name, "code": "invalid_file", "message_zh": "仅支持 PDF 文件"})
            continue
        try:
            results.append(pipeline.save_upload(name, content))
        except Exception as exc:  # noqa: BLE001
            log.exception("上传失败")
            results.append({"status": "error", "filename": name, "code": "internal_error", "message_zh": str(exc)})
    added = sum(1 for r in results if r["status"] == "added")
    dup = sum(1 for r in results if r["status"] == "duplicate")
    return {"results": results, "added": added, "duplicates": dup, "errors": len(results) - added - dup}


@router.get("/papers")
def list_papers(source: str | None = Query(None)) -> dict[str, Any]:
    conn = db.connect()
    try:
        if source in ("upload", "testset"):
            rows = conn.execute("SELECT * FROM papers WHERE source=? ORDER BY id", (source,)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM papers ORDER BY id").fetchall()
        papers = [_paper_row(r) for r in rows]
        _paper_flags(conn, papers)
    finally:
        conn.close()
    return {"papers": papers, "count": len(papers)}


@router.get("/papers/{paper_id}")
def get_paper(paper_id: int) -> Any:
    conn = db.connect()
    try:
        r = conn.execute("SELECT * FROM papers WHERE id=?", (paper_id,)).fetchone()
        if not r:
            return error_response(404, "not_found", "文献不存在")
        p = _paper_row(r)
        _paper_flags(conn, [p])
        pages = [dict(x) for x in conn.execute(
            "SELECT page_no,text_source,journal_no,journal_conf,mean_conf,length(text) AS text_len "
            "FROM pages WHERE paper_id=? ORDER BY page_no", (paper_id,),
        )]
        p["page_list"] = pages
    finally:
        conn.close()
    return p


@router.delete("/papers/{paper_id}")
def delete_paper(paper_id: int) -> Any:
    if not pipeline.delete_paper(paper_id):
        return error_response(404, "not_found", "文献不存在")
    return {"ok": True, "paper_id": paper_id}


@router.get("/papers/{paper_id}/file")
def paper_file(paper_id: int) -> Any:
    p = pipeline._paper(paper_id)
    if not p or not p.get("file_path"):
        return error_response(404, "not_found", "文献文件不存在")
    path = p["file_path"]
    import os

    if not os.path.exists(path):
        return error_response(404, "not_found", "文件已不在磁盘上")
    return FileResponse(path, media_type="application/pdf", filename=p["filename"])


@router.get("/papers/{paper_id}/pages/{page_no}/boxes")
def page_boxes(paper_id: int, page_no: int) -> Any:
    conn = db.connect()
    try:
        page = conn.execute("SELECT * FROM pages WHERE paper_id=? AND page_no=?", (paper_id, page_no)).fetchone()
        if not page:
            return error_response(404, "not_found", "该页未解析或超出解析范围")
        boxes = [dict(r) for r in conn.execute("SELECT * FROM page_boxes WHERE page_id=? ORDER BY line_no", (page["id"],))]
        conn2 = db.connect()
        try:
            evs = [dict(r) for r in conn2.execute(
                "SELECT e.id,e.dim,e.page_no,e.quote,e.char_start,e.char_end,(pg.text_source='ocr') AS is_ocr "
                "FROM evidence e JOIN pages pg ON pg.id=e.page_id WHERE e.paper_id=? AND pg.page_no=? ORDER BY e.id",
                (paper_id, page_no),
            )]
            ids = [e["id"] for e in evs]
            mapping: dict[int, list[int]] = {}
            if ids:
                q = ",".join("?" for _ in ids)
                for r in conn2.execute(
                    f"SELECT evidence_id,box_id FROM evidence_boxes WHERE evidence_id IN ({q})", ids
                ):
                    mapping.setdefault(r["evidence_id"], []).append(r["box_id"])
        finally:
            conn2.close()
        for e in evs:
            e["box_ids"] = mapping.get(e["id"], [])
            e["is_ocr"] = bool(e["is_ocr"])
    finally:
        conn.close()
    data = {
        "paper_id": paper_id,
        "page_no": page_no,
        "w": page["w"],
        "h": page["h"],
        "text_source": page["text_source"],
        "journal_no": page["journal_no"],
        "journal_conf": page["journal_conf"],
        "mean_conf": page["mean_conf"],
        "text": page["text"],
        "boxes": boxes,
        "evidence": evs,
    }
    return data


@router.get("/papers/{paper_id}/pages/{page_no}/image")
def page_image(paper_id: int, page_no: int) -> Any:
    p = pipeline._paper(paper_id)
    if not p or not p.get("file_path"):
        return error_response(404, "not_found", "文献不存在")
    total = int(p.get("pages") or 0)
    if page_no < 1 or (total and page_no > total):
        return error_response(404, "not_found", "页码超出范围")
    try:
        path, w, h = parsing.render_page_png(p["file_path"], p.get("sha256") or f"p{paper_id}", page_no)
    except parsing.PdfFailure as exc:
        return error_response(500, exc.code, exc.message)
    resp = FileResponse(path, media_type="image/png")
    resp.headers["X-Page-Width"] = f"{w:.2f}"
    resp.headers["X-Page-Height"] = f"{h:.2f}"
    resp.headers["Cache-Control"] = "public, max-age=86400"
    return resp


@router.get("/papers/{paper_id}/pages/{page_no}/highlight")
def page_highlight(paper_id: int, page_no: int, start: int, end: int) -> Any:
    """文字层页：char 区间 → 归一化矩形（词框）。扫描页前端用 /boxes 的行框。"""
    p = pipeline._paper(paper_id)
    if not p:
        return error_response(404, "not_found", "文献不存在")
    conn = db.connect()
    try:
        page = conn.execute("SELECT * FROM pages WHERE paper_id=? AND page_no=?", (paper_id, page_no)).fetchone()
    finally:
        conn.close()
    if not page:
        return error_response(404, "not_found", "该页不存在")
    if page["text_source"] == "ocr":
        c2 = db.connect()
        try:
            boxes = [dict(r) for r in c2.execute(
                "SELECT * FROM page_boxes WHERE page_id=? ORDER BY line_no", (page["id"],)
            )]
        finally:
            c2.close()
        return {"paper_id": paper_id, "page_no": page_no, "text_source": "ocr", "rects": [], "boxes": boxes}
    start = max(0, min(int(start), len(page["text"])))
    end = max(start, min(int(end), len(page["text"])))
    try:
        rects = parsing.text_highlight_rects(p["file_path"], page_no, page["text"], start, end)
    except Exception as exc:  # noqa: BLE001
        log.exception("文字层高亮失败")
        return error_response(500, "highlight_failed", str(exc))
    return {"paper_id": paper_id, "page_no": page_no, "text_source": "text", "rects": rects}


@router.patch("/papers/{paper_id}/range")
def patch_range(paper_id: int, body: dict[str, Any]) -> Any:
    try:
        start = int(body.get("page_start"))
        end = int(body.get("page_end"))
    except (TypeError, ValueError):
        return error_response(400, "bad_request", "page_start / page_end 必须是整数")
    try:
        return pipeline.update_range(paper_id, start, end)
    except pipeline.PipelineError as e:
        return error_response(e.status, e.code, e.message)


# ------------------------------------------------------------------ 证据
@router.get("/evidence")
def list_evidence(paper_id: int | None = None, dim: str | None = None) -> dict[str, Any]:
    conn = db.connect()
    try:
        where, args = [], []
        if paper_id:
            where.append("e.paper_id=?")
            args.append(paper_id)
        if dim:
            where.append("e.dim=?")
            args.append(dim)
        items = _evidence_query(conn, " AND ".join(where) or "1=1", tuple(args))
    finally:
        conn.close()
    return {"evidence": items, "count": len(items)}


# ------------------------------------------------------------------ 任务
@router.post("/tasks")
def create_task(body: dict[str, Any] | None = None) -> Any:
    ids = None
    if body and body.get("paper_ids"):
        try:
            ids = [int(x) for x in body["paper_ids"]]
        except (TypeError, ValueError):
            return error_response(400, "bad_request", "paper_ids 必须是整数数组")
    try:
        return pipeline.create_task(ids)
    except pipeline.PipelineError as e:
        return error_response(e.status, e.code, e.message)


@router.get("/tasks")
def list_tasks(limit: int = 20) -> dict[str, Any]:
    conn = db.connect()
    try:
        rows = [dict(r) for r in conn.execute(
            "SELECT id,kind,state,stage,total,done,error_code,note,created_at,updated_at FROM tasks ORDER BY id DESC LIMIT ?",
            (limit,),
        )]
    finally:
        conn.close()
    for r in rows:
        r["state_cn"] = TASK_STATE_CN.get(r["state"], r["state"])
        r["stage_cn"] = pipeline.STAGE_CN.get(r["stage"], r["stage"])
    return {"tasks": rows}


@router.get("/tasks/active")
def active_task() -> dict[str, Any]:
    a = pipeline._active_task()
    return {"task": pipeline.task_detail(a["id"]) if a else None}


@router.get("/tasks/{task_id}")
def get_task(task_id: int) -> Any:
    d = pipeline.task_detail(task_id)
    if not d:
        return error_response(404, "not_found", "任务不存在")
    d["state_cn"] = TASK_STATE_CN.get(d["state"], d["state"])
    for f in d["failures"]:
        f["message_zh"] = FAILURE_CN.get(f["failure_code"], f.get("message"))
        f["level"] = "fatal"
    for w in d["warnings"]:
        w["message_zh"] = WARNING_CN.get(w["warning_code"], w.get("detail"))
        w["level"] = "warning"
    return d


@router.post("/tasks/{task_id}/cancel")
def cancel(task_id: int) -> Any:
    try:
        return pipeline.cancel_task(task_id)
    except pipeline.PipelineError as e:
        return error_response(e.status, e.code, e.message)


@router.post("/tasks/{task_id}/retry")
def retry(task_id: int, body: dict[str, Any] | None = None) -> Any:
    pid = None
    if body and body.get("paper_id") not in (None, "", 0):
        try:
            pid = int(body["paper_id"])
        except (TypeError, ValueError):
            return error_response(400, "bad_request", "paper_id 必须是整数")
    try:
        return pipeline.retry_task(task_id, pid)
    except pipeline.PipelineError as e:
        return error_response(e.status, e.code, e.message)


# ------------------------------------------------------------------ 缺口 / 选题
@router.get("/gaps")
def list_gaps(mode: str = Query("active")) -> dict[str, Any]:
    if mode not in ("active", "reference"):
        return error_response(400, "bad_request", "mode 只能是 active / reference")
    items = [_gap_row(g) for g in pipeline.list_gaps(mode)]
    return {"gaps": items, "count": len(items), "mode": mode}


@router.patch("/gaps/{gap_id}")
def patch_gap(gap_id: int, body: dict[str, Any]) -> Any:
    status = str(body.get("status") or "")
    try:
        return pipeline.set_gap_status(gap_id, status)
    except pipeline.PipelineError as e:
        return error_response(e.status, e.code, e.message)


@router.get("/ideas")
def list_ideas() -> dict[str, Any]:
    items = [_idea_row(i) for i in pipeline.list_ideas()]
    active = [i for i in items if i["status"] == "active" and i.get("gap_active")]
    return {"ideas": items, "count": len(active)}


@router.patch("/ideas/{idea_id}")
def patch_idea(idea_id: int, body: dict[str, Any]) -> Any:
    action = str(body.get("action") or "")
    try:
        return pipeline.set_idea_action(idea_id, action)
    except pipeline.PipelineError as e:
        return error_response(e.status, e.code, e.message)


# ------------------------------------------------------------------ 设置 / 测试集
@router.get("/settings/budget")
def get_budget() -> dict[str, Any]:
    conn = db.connect()
    try:
        limit = db.get_setting(conn, "task_token_limit")
        tasks = [dict(r) for r in conn.execute(
            "SELECT id,state,token_used FROM tasks WHERE kind='analyze' ORDER BY id DESC LIMIT 10"
        )]
    finally:
        conn.close()
    return {"task_token_limit": int(limit or config.TASK_TOKEN_LIMIT), "recent_tasks": tasks}


@router.patch("/settings/budget")
def patch_budget(body: dict[str, Any]) -> Any:
    try:
        val = int(body.get("task_token_limit"))
    except (TypeError, ValueError):
        return error_response(400, "bad_request", "task_token_limit 必须是整数")
    if val < 10000 or val > 100_000_000:
        return error_response(400, "bad_request", "task_token_limit 需在 10,000–100,000,000 之间")
    with db.db() as conn:
        conn.execute("UPDATE app_settings SET value=? WHERE key='task_token_limit'", (str(val),))
    return {"task_token_limit": val}


@router.post("/testset/import")
def testset_import() -> Any:
    try:
        return pipeline.import_testset()
    except pipeline.PipelineError as e:
        return error_response(e.status, e.code, e.message)


# ------------------------------------------------------------------ 兼容别名
@router.get("/tasks/{task_id}/stage")
def stage_alias(task_id: int) -> Any:
    return get_task(task_id)


@router.get("/papers/{paper_id}/boxes")
def boxes_alias(paper_id: int, page: int = Query(1)) -> Any:
    return page_boxes(paper_id, page)
