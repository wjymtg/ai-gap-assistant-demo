"""任务队列与主链路：解析 → OCR → 主题 → 逐篇摘要 → 证据 → 缺口 → 选题。

单进程后台线程 + SQLite 状态；同一时间仅一个活跃任务；取消保留已完成结果。
失败分级：fatal（文献不进证据集）/ warning（降级可参与，界面标注）。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import threading
from pathlib import Path
from typing import Any, Iterable

from . import config, db, llm, ocr, parsing, schemas

log = logging.getLogger("mvp.pipeline")

PAPER_STAGES = ["meta", "parse", "ocr", "topic", "summary", "evidence"]
ALL_STAGES = PAPER_STAGES + ["gap", "idea"]
STAGE_CN = {
    "meta": "元数据",
    "parse": "解析",
    "ocr": "OCR",
    "topic": "主题",
    "summary": "逐篇摘要",
    "evidence": "证据",
    "gap": "缺口",
    "idea": "选题",
}

_create_lock = threading.Lock()
_retry_plan: dict[int, dict[int, int]] = {}


class PipelineError(Exception):
    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


class ConflictError(PipelineError):
    def __init__(self, message: str = "已有分析任务进行中，请等待完成或取消（单活跃任务）"):
        super().__init__("task_conflict", message, 409)


class Cancelled(Exception):
    pass


class TaskFatal(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class PaperFatal(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


# ------------------------------------------------------------------ 工具
def _setting_int(conn, key: str, default: int) -> int:
    row = conn.execute("SELECT value FROM app_settings WHERE key=?", (key,)).fetchone()
    try:
        return int(row["value"]) if row else default
    except (TypeError, ValueError):
        return default


def _task_log(task_id: int, message: str) -> None:
    try:
        with db.db() as conn:
            conn.execute(
                "INSERT INTO task_logs(task_id,ts,message) VALUES(?,?,?)",
                (task_id, db.now(), message[:800]),
            )
    except Exception:  # noqa: BLE001
        log.exception("写任务日志失败")


def _is_cancelled(task_id: int) -> bool:
    conn = db.connect()
    try:
        row = conn.execute("SELECT cancel_requested,state FROM tasks WHERE id=?", (task_id,)).fetchone()
        return bool(row and (row["cancel_requested"] or row["state"] == "cancelled"))
    finally:
        conn.close()


def _check_cancel(task_id: int) -> None:
    if _is_cancelled(task_id):
        raise Cancelled()


def _stage(task_id: int, stage: str, state: str, done: int = 0, total: int = 0, detail: str | None = None) -> None:
    with db.db() as conn:
        conn.execute(
            "INSERT INTO task_stages(task_id,stage,state,done,total,detail) VALUES(?,?,?,?,?,?) "
            "ON CONFLICT(task_id,stage) DO UPDATE SET state=excluded.state, done=excluded.done, "
            "total=excluded.total, detail=excluded.detail",
            (task_id, stage, state, done, total, detail),
        )
        conn.execute(
            "UPDATE tasks SET stage=?, updated_at=? WHERE id=?",
            (stage, db.now(), task_id),
        )


def _item(task_id: int, paper_id: int, stage: str, state: str, error_code: str | None = None, detail: str | None = None) -> None:
    with db.db() as conn:
        conn.execute(
            "INSERT INTO task_items(task_id,paper_id,stage,state,attempts,error_code,detail,updated_at) "
            "VALUES(?,?,?,?,1,?,?,?) ON CONFLICT(task_id,paper_id) DO UPDATE SET stage=excluded.stage, "
            "state=excluded.state, attempts=task_items.attempts+1, error_code=excluded.error_code, "
            "detail=excluded.detail, updated_at=excluded.updated_at",
            (task_id, paper_id, stage, state, error_code, detail, db.now()),
        )


def _touch_task(task_id: int, **fields) -> None:
    if not fields:
        return
    cols = ", ".join(f"{k}=?" for k in fields)
    vals = list(fields.values()) + [db.now(), task_id]
    with db.db() as conn:
        conn.execute(f"UPDATE tasks SET {cols}, updated_at=? WHERE id=?", vals)


def _failure(paper_id: int, stage: str, code: str, message: str) -> None:
    with db.db() as conn:
        conn.execute(
            "INSERT INTO paper_failures(paper_id,stage,failure_code,message,created_at) VALUES(?,?,?,?,?)",
            (paper_id, stage, code, message[:800], db.now()),
        )
        if stage in ("meta", "parse", "ocr"):
            conn.execute("UPDATE papers SET parse_status='failed', updated_at=? WHERE id=?", (db.now(), paper_id))


def _warning(paper_id: int, stage: str, code: str, detail: str) -> None:
    with db.db() as conn:
        conn.execute(
            "INSERT INTO paper_warnings(paper_id,stage,warning_code,detail,created_at) VALUES(?,?,?,?,?)",
            (paper_id, stage, code, detail[:800], db.now()),
        )


def _paper(paper_id: int) -> dict[str, Any] | None:
    conn = db.connect()
    try:
        row = conn.execute("SELECT * FROM papers WHERE id=?", (paper_id,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def _pages(paper_id: int) -> list[dict[str, Any]]:
    conn = db.connect()
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM pages WHERE paper_id=? ORDER BY page_no", (paper_id,))]
    finally:
        conn.close()


def _evidence(paper_id: int) -> list[dict[str, Any]]:
    conn = db.connect()
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM evidence WHERE paper_id=? ORDER BY page_no,id", (paper_id,))]
    finally:
        conn.close()


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _check_disk() -> None:
    free = shutil.disk_usage(config.DATA_DIR).free
    if free < config.DISK_MIN_FREE_BYTES:
        raise PipelineError("disk_full", "磁盘剩余空间不足 2 GB，已拒绝新任务", 507)


def _first_text(pages: Iterable[dict[str, Any]], limit: int = 12000) -> str:
    buf: list[str] = []
    total = 0
    for p in pages:
        t = (p.get("text") or "").strip()
        if not t:
            continue
        seg = f"【第{p['page_no']}页】\n{t}"
        buf.append(seg)
        total += len(seg)
        if total >= limit:
            break
    return "\n\n".join(buf)[:limit]


# ------------------------------------------------------------------ 上传/删除
def save_upload(filename: str, content: bytes) -> dict[str, Any]:
    """登记上传：sha256 去重；不在此阶段解析正文。"""
    if len(content) == 0:
        return {"status": "error", "filename": filename, "code": "invalid_file", "message_zh": "文件为空"}
    if len(content) > config.MAX_PDF_MB * 1024 * 1024:
        return {"status": "error", "filename": filename, "code": "over_limit", "message_zh": f"超过 {config.MAX_PDF_MB} MB 上限"}
    if not content[:5].startswith(b"%PDF"):
        return {"status": "error", "filename": filename, "code": "invalid_file", "message_zh": "不是有效的 PDF 文件"}
    sha = hashlib.sha256(content).hexdigest()
    conn = db.connect()
    try:
        row = conn.execute("SELECT * FROM papers WHERE sha256=?", (sha,)).fetchone()
    finally:
        conn.close()
    if row:
        return {
            "status": "duplicate",
            "filename": filename,
            "paper_id": row["id"],
            "message_zh": "已存在",
        }
    config.ensure_dirs()
    dest = config.UPLOAD_DIR / f"{sha}.pdf"
    if not dest.exists():
        dest.write_bytes(content)
    stem = Path(filename).stem
    title = parsing.title_from_filename(stem)
    year_m = re.search(r"(19[5-9]\d|20[0-4]\d)(?=[_\-.．\s]|$)", stem)
    lang = "zh" if re.search(r"[一-鿿]", stem) else "en"
    with db.db() as conn:
        cur = conn.execute(
            "INSERT INTO papers(filename,file_path,file_size,sha256,title,year,lang,pages,topics_json,"
            "page_start,page_end,source,parse_status,meta_source,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,0,'[]',1,NULL,'upload','pending','filename',?,?)",
            (filename, str(dest), len(content), sha, title, year_m.group(1) if year_m else None,
             lang, db.now(), db.now()),
        )
        pid = cur.lastrowid
    return {"status": "added", "filename": filename, "paper_id": pid, "message_zh": "已加入清单"}


def delete_paper(paper_id: int) -> bool:
    conn = db.connect()
    try:
        row = conn.execute("SELECT id FROM papers WHERE id=?", (paper_id,)).fetchone()
    finally:
        conn.close()
    if not row:
        return False
    with db.db() as conn:
        conn.execute("DELETE FROM papers WHERE id=?", (paper_id,))
    recompute_gaps()
    return True


def update_range(paper_id: int, start: int, end: int) -> dict[str, Any]:
    p = _paper(paper_id)
    if not p:
        raise PipelineError("not_found", "文献不存在", 404)
    total = int(p.get("pages") or 0)
    if start < 1 or end < start or (total and end > total):
        raise PipelineError("bad_range", f"页范围无效：需 1 ≤ 起始 ≤ 结束 ≤ {total or '总页数'}")
    with db.db() as conn:
        conn.execute(
            "UPDATE papers SET page_start=?, page_end=?, updated_at=? WHERE id=?",
            (start, end, db.now(), paper_id),
        )
        conn.execute("DELETE FROM evidence WHERE paper_id=? AND (page_no<? OR page_no>?)", (paper_id, start, end))
        conn.execute("DELETE FROM paper_summaries WHERE paper_id=?", (paper_id,))
    recompute_gaps()
    return {"paper_id": paper_id, "page_start": start, "page_end": end}


def import_testset() -> dict[str, Any]:
    if config.APP_MODE != "test":
        raise PipelineError("testset_disabled", "测试集导入仅在 APP_MODE=test 时启用", 404)
    if not config.CORPUS_DIR.exists():
        raise PipelineError("testset_missing", f"测试集路径不存在：{config.CORPUS_DIR}", 404)
    files = sorted([p for p in config.CORPUS_DIR.iterdir() if p.suffix.lower() == ".pdf"])
    if not files:
        raise PipelineError("testset_missing", "测试集目录中没有 PDF", 404)
    added = 0
    with db.db() as conn:
        for f in files:
            exists = conn.execute(
                "SELECT id FROM papers WHERE source='testset' AND file_path=?", (str(f),)
            ).fetchone()
            if exists:
                continue
            stem = f.stem
            title = parsing.title_from_filename(stem)
            ym = re.search(r"(19[5-9]\d|20[0-4]\d)(?=[_\-.．\s]|$)", stem)
            lang = "zh" if re.search(r"[一-鿿]", stem) else "en"
            conn.execute(
                "INSERT INTO papers(filename,file_path,file_size,sha256,title,year,lang,pages,topics_json,"
                "page_start,page_end,source,parse_status,meta_source,created_at,updated_at) "
                "VALUES(?,?,?,NULL,?,?,?,0,'[]',1,NULL,'testset','pending','filename',?,?)",
                (f.name, str(f), f.stat().st_size, title, ym.group(1) if ym else None, lang, db.now(), db.now()),
            )
            added += 1
        cur = conn.execute(
            "INSERT INTO tasks(kind,state,stage,total,done,paper_ids_json,note,created_at,updated_at) "
            "VALUES('testset_import','completed','meta',?,?, '[]', ?, ?, ?)",
            (len(files), len(files), f"测试集导入：新增 {added} 条，共 {len(files)} 条，仅登记不解析", db.now(), db.now()),
        )
    return {"total": len(files), "added": added, "task_id": cur.lastrowid, "parsed": False}


# ------------------------------------------------------------------ 任务创建
def _active_task() -> dict[str, Any] | None:
    conn = db.connect()
    try:
        row = conn.execute(
            "SELECT * FROM tasks WHERE state IN ('queued','running') ORDER BY id DESC LIMIT 1"
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def create_task(paper_ids: list[int] | None = None) -> dict[str, Any]:
    _check_disk()
    with _create_lock:
        active = _active_task()
        if active:
            raise ConflictError()
        conn = db.connect()
        try:
            if paper_ids:
                qmarks = ",".join("?" for _ in paper_ids)
                rows = [dict(r) for r in conn.execute(f"SELECT * FROM papers WHERE id IN ({qmarks})", paper_ids)]
            else:
                rows = [dict(r) for r in conn.execute("SELECT * FROM papers WHERE source='upload' ORDER BY id")]
        finally:
            conn.close()
        testset = [r for r in rows if r["source"] == "testset"]
        if testset:
            raise PipelineError(
                "testset_not_analyzable",
                "测试集条目仅登记清单、不解析正文；请上传自己的 PDF 后分析。",
            )
        rows = [r for r in rows if r["source"] == "upload" and r["parse_status"] != "failed"]
        if not rows:
            raise PipelineError("no_papers", "没有可分析的文献：请先上传并勾选文献（解析失败的文献需单篇重试）")
        max_papers = config.MAX_PAPERS_PER_TASK
        if len(rows) > max_papers:
            raise PipelineError("over_limit", f"单任务最多 {max_papers} 篇")
        total_bytes = sum(int(r.get("file_size") or 0) for r in rows)
        if total_bytes > config.MAX_TASK_BYTES:
            raise PipelineError("over_limit", "单任务总文件大小超过 1 GB")
        pid_list = [r["id"] for r in rows]
        with db.db() as conn:
            cur = conn.execute(
                "INSERT INTO tasks(kind,state,stage,total,done,paper_ids_json,created_at,updated_at) "
                "VALUES('analyze','queued','meta',?,0,?,?,?)",
                (len(pid_list), json.dumps(pid_list), db.now(), db.now()),
            )
            tid = cur.lastrowid
            for pid in pid_list:
                conn.execute(
                    "INSERT INTO task_items(task_id,paper_id,stage,state,attempts,updated_at) "
                    "VALUES(?,?,'meta','pending',0,?)",
                    (tid, pid, db.now()),
                )
    thread = threading.Thread(target=_run_task, args=(tid,), name=f"task-{tid}", daemon=True)
    thread.start()
    return {"task_id": tid, "total": len(pid_list), "state": "queued"}


def retry_task(task_id: int, paper_id: int | None = None) -> dict[str, Any]:
    _check_disk()
    with _create_lock:
        active = _active_task()
        if active:
            raise ConflictError()
        conn = db.connect()
        try:
            task = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            if not task:
                raise PipelineError("not_found", "任务不存在", 404)
            ids = json.loads(task["paper_ids_json"] or "[]")
            if paper_id:
                if paper_id not in ids:
                    raise PipelineError("bad_request", "该文献不属于此任务")
                ids = [paper_id]
            interrupted = task["state"] == "interrupted"
            plan: dict[int, int] = {}
            for pid in ids:
                item = conn.execute(
                    "SELECT * FROM task_items WHERE task_id=? AND paper_id=?", (task_id, pid)
                ).fetchone()
                failures = conn.execute(
                    "SELECT stage FROM paper_failures WHERE paper_id=? ORDER BY id DESC LIMIT 1", (pid,)
                ).fetchone()
                stage = None
                if item and item["state"] == "failed" and item["stage"]:
                    stage = item["stage"]
                elif interrupted and item and item["state"] in ("stale", "pending", "running") and item["stage"]:
                    # 重启中断的任务：从该文献未完成的阶段继续
                    stage = item["stage"]
                elif failures and failures["stage"]:
                    stage = failures["stage"]
                if stage is None:
                    if paper_id:
                        raise PipelineError("no_failure", "该文献没有失败阶段可重试")
                    continue
                plan[pid] = PAPER_STAGES.index(stage) if stage in PAPER_STAGES else 0
            if not plan and interrupted and task["stage"] in ("gap", "idea"):
                # 中断发生在跨文献阶段：逐篇阶段已完成，只重跑缺口/选题
                plan = {pid: len(PAPER_STAGES) for pid in ids}
            if not plan:
                raise PipelineError("no_failure", "没有可重试的失败文献")
            # 下游结果标记 stale 待重算；旧 active 缺口同时降为 reference，
            # 避免 DB 残留 status=active 且 stale=1 的旧行。
            with db.db() as c2:
                c2.execute(
                    "UPDATE gaps SET stale=1, status=CASE WHEN status='active' THEN 'reference' ELSE status END, "
                    "reason=COALESCE(reason,'重试任务已创建，旧缺口降为参考') WHERE stale=0"
                )
                c2.execute("UPDATE ideas SET status='stale' WHERE status='active'")
            pid_list = list(plan.keys())
            cur = conn.execute(
                "INSERT INTO tasks(kind,state,stage,total,done,paper_ids_json,note,created_at,updated_at) "
                "VALUES('analyze','queued','meta',?,0,?,?,?,?)",
                (len(pid_list), json.dumps(pid_list), "单篇/失败阶段重试", db.now(), db.now()),
            )
            tid = cur.lastrowid
            for pid in pid_list:
                conn.execute(
                    "INSERT INTO task_items(task_id,paper_id,stage,state,attempts,updated_at) "
                    "VALUES(?,?,?,'pending',0,?)",
                    (tid, pid, PAPER_STAGES[plan[pid]] if plan[pid] < len(PAPER_STAGES) else "evidence", db.now()),
                )
        finally:
            conn.close()
    _retry_plan[tid] = plan
    threading.Thread(target=_run_task, args=(tid,), name=f"task-{tid}", daemon=True).start()
    return {"task_id": tid, "total": len(pid_list), "state": "queued", "retry": True}


def cancel_task(task_id: int) -> dict[str, Any]:
    with db.db() as conn:
        row = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        if not row:
            raise PipelineError("not_found", "任务不存在", 404)
        if row["state"] not in ("queued", "running"):
            return {"task_id": task_id, "state": row["state"], "cancelled": False}
        conn.execute(
            "UPDATE tasks SET cancel_requested=1, state=?, updated_at=? WHERE id=?",
            ("cancelled" if row["state"] == "queued" else row["state"], db.now(), task_id),
        )
    return {"task_id": task_id, "state": "cancelling", "cancelled": True}


def mark_interrupted() -> int:
    """服务重启：running/queued 任务标 interrupted，可重试。"""
    with db.db() as conn:
        rows = conn.execute("SELECT id FROM tasks WHERE state IN ('queued','running')").fetchall()
        for r in rows:
            conn.execute(
                "UPDATE tasks SET state='interrupted', updated_at=? WHERE id=?", (db.now(), r["id"])
            )
            conn.execute(
                "UPDATE task_stages SET state='stale' WHERE task_id=? AND state IN ('pending','running')",
                (r["id"],),
            )
            conn.execute(
                "UPDATE task_items SET state='stale' WHERE task_id=? AND state IN ('pending','running')",
                (r["id"],),
            )
        return len(rows)


# ------------------------------------------------------------------ 阶段实现
def _stage_meta(task_id: int, pid: int) -> None:
    p = _paper(pid)
    if not p:
        raise PaperFatal("invalid_file", "文献记录不存在")
    try:
        doc = parsing.open_pdf(p["file_path"])
    except parsing.PdfFailure as exc:
        raise PaperFatal(exc.code, exc.message) from exc
    try:
        try:
            parsing.check_limits(p["file_path"], doc)
        except parsing.PdfFailure as exc:
            raise PaperFatal(exc.code, exc.message) from exc
        try:
            first_text = parsing.page_words(doc[0])[0]
        except Exception:  # noqa: BLE001
            first_text = ""
        title, year, lang, msource = parsing.guess_meta(p["filename"], doc, first_text)
        total = doc.page_count
    finally:
        doc.close()
    with db.db() as conn:
        final_title = title
        conn.execute(
            "UPDATE papers SET title=?, year=?, lang=?, pages=?, page_end=COALESCE(page_end,?), "
            "meta_source=?, updated_at=? WHERE id=?",
            (final_title, year, lang, total, total, msource, db.now(), pid),
        )
    _task_log(task_id, f"元数据：{final_title or p['filename']}（{total} 页，{lang}）")


def _stage_parse(task_id: int, pid: int) -> None:
    p = _paper(pid)
    try:
        doc = parsing.open_pdf(p["file_path"])
    except parsing.PdfFailure as exc:
        raise PaperFatal(exc.code, exc.message) from exc
    try:
        try:
            parsing.check_limits(p["file_path"], doc)
        except parsing.PdfFailure as exc:
            raise PaperFatal(exc.code, exc.message) from exc
        parsed = parsing.parse_text_paper(p["filename"], doc)
    finally:
        doc.close()
    start = int(p.get("page_start") or 1)
    end = int(p.get("page_end") or parsed.pages)
    start = max(1, min(start, parsed.pages))
    end = max(start, min(end, parsed.pages))
    rows = [d for d in parsed.page_data if start <= d["page_no"] <= end]
    with db.db() as conn:
        conn.execute("DELETE FROM pages WHERE paper_id=?", (pid,))
        conn.execute("UPDATE papers SET pages=?, page_start=?, page_end=?, updated_at=? WHERE id=?", (parsed.pages, start, end, db.now(), pid))
        for d in rows:
            conn.execute(
                "INSERT INTO pages(paper_id,page_no,text,text_source,w,h,journal_no,journal_conf,mean_conf) "
                "VALUES(?,?,?,?,?,?,?,?,NULL)",
                (pid, d["page_no"], d["text"], d["text_source"], d["w"], d["h"],
                 d["journal_no"], d["journal_conf"]),
            )
        conn.execute(
            "UPDATE papers SET topics_json='[]', parse_status='pending', updated_at=? WHERE id=?",
            (db.now(), pid),
        )
    text_pages = sum(1 for d in rows if d["text_source"] == "text")
    _task_log(task_id, f"解析：第 {start}–{end} 页，文本层 {text_pages}/{len(rows)} 页")


def _stage_ocr(task_id: int, pid: int) -> None:
    p = _paper(pid)
    pages = _pages(pid)
    todo = [x for x in pages if x["text_source"] == "none"]
    if not todo:
        with db.db() as conn:
            conn.execute("UPDATE papers SET parse_status='parsed', updated_at=? WHERE id=?", (db.now(), pid))
        _item(task_id, pid, "ocr", "skipped", detail="无扫描页")
        _task_log(task_id, "OCR：无需 OCR")
        return
    ocr_ok = 0
    failed_pages = 0
    low_pages = 0
    unavailable = False
    for page in todo:
        _check_cancel(task_id)
        try:
            arr, pw, ph = parsing.render_page_np(p["file_path"], page["page_no"], config.OCR_DPI)
            res = ocr.ocr_page(arr, float(page["w"] or pw), float(page["h"] or ph))
        except ocr.OcrUnavailable as exc:
            unavailable = True
            _task_log(task_id, f"OCR 组件不可用：{exc}")
            break
        except Exception as exc:  # noqa: BLE001
            failed_pages += 1
            _warning(pid, "ocr", "page_ocr_failed", f"第{page['page_no']}页 OCR 失败：{exc}")
            continue
        with db.db() as conn:
            conn.execute(
                "UPDATE pages SET text=?, text_source='ocr', mean_conf=?, ocr_json=? WHERE id=?",
                (res["text"], res["mean_conf"], json.dumps(res["boxes"], ensure_ascii=False), page["id"]),
            )
            conn.execute("DELETE FROM page_boxes WHERE page_id=?", (page["id"],))
            for box in res["boxes"]:
                conn.execute(
                    "INSERT INTO page_boxes(page_id,line_no,text,char_start,char_end,x0,y0,x1,y1,conf,kind) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,'ocr')",
                    (page["id"], box["line_no"], box["text"], box["char_start"], box["char_end"],
                     box["x0"], box["y0"], box["x1"], box["y1"], box["conf"]),
                )
        ocr_ok += 1
        if res["mean_conf"] < config.OCR_MIN_CONF:
            low_pages += 1
            _warning(pid, "ocr", "low_quality_text", f"第{page['page_no']}页 OCR 页均置信 {res['mean_conf']:.2f} < 0.70")
    pages = _pages(pid)
    n_text = sum(1 for x in pages if x["text_source"] == "text")
    n_ocr = sum(1 for x in pages if x["text_source"] == "ocr")
    if unavailable and n_text == 0:
        raise PaperFatal("ocr_unavailable", "OCR 组件不可用，且该文献没有文本层；请按 README 安装 OCR 依赖后重试")
    if unavailable and n_text > 0:
        _warning(pid, "ocr", "ocr_unavailable", "OCR 组件不可用；仅使用文本层页")
    if n_text == 0 and n_ocr == 0:
        raise PaperFatal("ocr_failed", "该文献无文本层且 OCR 未产出可用文本")
    if n_ocr == 0 and n_text > 0:
        status = "parsed"
    elif n_text == 0 and n_ocr > 0:
        status = "ocr"
    else:
        status = "partial"
    with db.db() as conn:
        conn.execute("UPDATE papers SET parse_status=?, updated_at=? WHERE id=?", (status, db.now(), pid))
    detail = f"OCR {ocr_ok} 页"
    if failed_pages:
        detail += f"，失败 {failed_pages} 页"
    if low_pages:
        detail += f"，低质量 {low_pages} 页"
    _task_log(task_id, detail)


def _topic_prompt(title: str, text: str) -> tuple[str, str]:
    system = "你是严谨的社科文献主题标注器。只输出合法 JSON，不解释。"
    user = (
        f"文献标题：{title}\n\n正文节选：\n{text}\n\n"
        "请归纳 1–3 个研究主题。每个主题不超过 30 字，必须是研究主题（如「机器人工资效应」「技能结构」），"
        "不是方法或数据名。若无法判断，返回空数组。\n"
        '只输出 JSON：{"topics":["主题1","主题2"]}'
    )
    return system, user


def _summary_prompt(title: str, text: str) -> tuple[str, str]:
    dim_list = "、".join(schemas.DIMS)
    system = "你是严谨的社科文献摘要器。只依据原文，不推断；只输出合法 JSON。"
    user = (
        f"文献标题：{title}\n\n正文节选：\n{text}\n\n"
        f"请按七个维度做逐篇摘要：{dim_list}。每个维度给出 1–2 句摘要；原文未提及则 present=false、summary 留空。"
        "另给一句总体摘要 abstract。\n"
        '只输出 JSON：{"abstract":"...","dims":{"研究问题":{"present":true,"summary":"..."},'
        '"数据来源":{"present":false,"summary":""},"样本":{"present":true,"summary":"..."},'
        '"方法":{"present":true,"summary":"..."},"核心结论":{"present":true,"summary":"..."},'
        '"局限":{"present":false,"summary":""},"边界条件":{"present":true,"summary":"..."}}}'
    )
    return system, user


def _stage_topic(task_id: int, pid: int) -> None:
    p = _paper(pid)
    pages = _pages(pid)
    text = _first_text(pages, 8000)
    if not text.strip():
        with db.db() as conn:
            conn.execute("UPDATE papers SET topics_json='[]', updated_at=? WHERE id=?", (db.now(), pid))
        return
    system, user = _topic_prompt(p.get("title") or p["filename"], text)
    try:
        obj, _ = llm.complete_json(task_id=task_id, paper_id=pid, stage="topic", system=system, user=user, max_tokens=400)
    except llm.LLMError as e:
        if e.task_level:
            raise TaskFatal(e.code, e.message) from e
        _warning(pid, "topic", "topic_failed", e.message)
        with db.db() as conn:
            conn.execute("UPDATE papers SET topics_json='[]', updated_at=? WHERE id=?", (db.now(), pid))
        return
    topics = schemas.validate_topics(obj) or []
    with db.db() as conn:
        conn.execute("UPDATE papers SET topics_json=?, updated_at=? WHERE id=?", (json.dumps(topics, ensure_ascii=False), db.now(), pid))
    _task_log(task_id, f"主题：{'、'.join(topics) if topics else '未识别'}")


def _stage_summary(task_id: int, pid: int) -> None:
    p = _paper(pid)
    pages = _pages(pid)
    text = _first_text(pages, 12000)
    if not text.strip():
        _item(task_id, pid, "summary", "skipped", detail="无正文")
        return
    system, user = _summary_prompt(p.get("title") or p["filename"], text)
    try:
        obj, _ = llm.complete_json(task_id=task_id, paper_id=pid, stage="summary", system=system, user=user, max_tokens=1600)
    except llm.LLMError as e:
        if e.task_level:
            raise TaskFatal(e.code, e.message) from e
        _warning(pid, "summary", "summary_failed", e.message)
        _item(task_id, pid, "summary", "done", detail="摘要失败，继续证据阶段")
        return
    summary = schemas.validate_summary(obj)
    if not summary:
        _warning(pid, "summary", "summary_failed", "模型输出无法通过 schema 校验")
        return
    conn = db.connect()
    try:
        tokens = conn.execute(
            "SELECT COALESCE(SUM(prompt_tokens+completion_tokens),0) AS t FROM llm_calls WHERE task_id=? AND paper_id=? AND stage='summary'",
            (task_id, pid),
        ).fetchone()["t"]
    finally:
        conn.close()
    with db.db() as conn:
        conn.execute("DELETE FROM paper_summaries WHERE paper_id=?", (pid,))
        conn.execute(
            "INSERT INTO paper_summaries(paper_id,summary_json,model,prompt_version,tokens,created_at) "
            "VALUES(?,?,?,?,?,?)",
            (pid, json.dumps(summary, ensure_ascii=False), config.ANTHROPIC_MODEL,
             config.PROMPT_VERSION, tokens, db.now()),
        )


def _column_split(boxes: list[dict[str, Any]], page_w: float) -> float | None:
    """双栏页检测：右栏左边界集中在页面中部（0.42–0.75w）。

    对「左边界在中部」的框做 20pt 直方图，取最密集一簇作为右栏起点；
    要求该簇 ≥2 个框、分界两侧各 ≥5 个框。单栏页通常中部框很少或分散。
    """
    if not boxes or not page_w:
        return None
    mid = [float(b.get("x0", 0)) for b in boxes if 0.42 * page_w < float(b.get("x0", 0)) < 0.75 * page_w]
    if len(mid) < 3:
        return None
    bins: dict[int, int] = {}
    for x in mid:
        bins[int(x // 20)] = bins.get(int(x // 20), 0) + 1
    k, n = max(bins.items(), key=lambda kv: kv[1])
    if n < 2:
        return None
    split = (k + 0.5) * 20
    left = sum(1 for b in boxes if float(b.get("x1", 0)) <= split + 2)
    right = sum(1 for b in boxes if float(b.get("x0", 0)) >= split - 2)
    if left < 5 or right < 5:
        return None
    return split


def _boxes_to_text(boxes: list[dict[str, Any]], by_line: bool) -> str:
    """按阅读顺序把行框拼成文本；by_line=True 时按 OCR 行号分组，否则按 y 聚行。"""
    lines: list[str] = []
    cur_key = None
    segs: list[str] = []
    prev = None
    key = (lambda b: b.get("line_no", 0)) if by_line else (lambda b: round(b.get("y0", 0) / 3.0))
    for b in sorted(boxes, key=lambda x: (x.get("line_no", 0) if by_line else x.get("y0", 0), x.get("x0", 0))):
        k = key(b)
        if cur_key is None or k != cur_key:
            if segs:
                lines.append("".join(segs))
            cur_key = k
            segs = []
            prev = None
        if prev is not None and (b.get("x0", 0) - prev.get("x1", 0)) > 3.0:
            segs.append(" ")
        segs.append(b.get("text") or "")
        prev = b
    if segs:
        lines.append("".join(segs))
    return "\n".join(lines)


def _ocr_match_text(page: dict[str, Any]) -> str:
    """把 OCR 行框按阅读顺序拼成接近视觉原样的文本；双栏页先左栏后右栏。"""
    try:
        boxes = json.loads(page.get("ocr_json") or "[]")
    except Exception:  # noqa: BLE001
        boxes = []
    if not boxes:
        return page.get("text") or ""
    page_w = float(page.get("w") or 0)
    split = _column_split(boxes, page_w)
    if split is None:
        return _boxes_to_text(boxes, by_line=True)
    left = [b for b in boxes if (b.get("x0", 0) + b.get("x1", 0)) / 2 < split]
    right = [b for b in boxes if (b.get("x0", 0) + b.get("x1", 0)) / 2 >= split]
    return _boxes_to_text(left, by_line=False) + "\n" + _boxes_to_text(right, by_line=False)


def _evidence_prompt(title: str, page_nos: list[int], chunk_text: str) -> tuple[str, str]:
    system = "你是严谨的社科文献证据抽取器。只抽取原文明确写出的内容，不得推断、改写或拼接。只输出合法 JSON。"
    dim_defs = (
        "七维：研究问题、数据来源、样本、方法、核心结论、局限、边界条件。"
    )
    user = (
        f"文献标题：{title}\n本次原文页码：{page_nos}\n\n{dim_defs}\n\n"
        "任务：从下面原文中抽取 3–8 条证据（每个维度最多 2 条）。要求：\n"
        "1) quote 必须是原文中连续的一段文字（25–300 字），不得改写、不得用省略号；\n"
        "2) page_no 是引句起始的 PDF 物理页码，必须在本次页码内；\n"
        "3) 只抽取有明确原文依据的条目；没有依据的维度不要输出；\n"
        "4) 扫描页文本为 OCR 逐行转录：quote 必须从同一页的连续行中逐字复制，可只取一行或相邻几行，"
        "不要补字、改错字、合并远近无关的行；扫描页引句至少 25 个汉字。\n\n"
        f"原文：\n{chunk_text}\n\n"
        '只输出 JSON：{"evidence":[{"dim":"核心结论","page_no":12,"quote":"原文连续片段"}]}'
    )
    return system, user


def _ocr_page_boxes(page_id: int) -> list[dict[str, Any]]:
    conn = db.connect()
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM page_boxes WHERE page_id=? ORDER BY line_no,x0", (page_id,))]
    finally:
        conn.close()


def _stage_evidence(task_id: int, pid: int) -> None:
    p = _paper(pid)
    pages = [x for x in _pages(pid) if (x["text"] or "").strip() and x["text_source"] in ("text", "ocr")]
    if not pages:
        _item(task_id, pid, "evidence", "skipped", detail="无正文")
        return
    with db.db() as conn:
        conn.execute("DELETE FROM evidence WHERE paper_id=?", (pid,))
    chunk_pages = max(1, config.CHUNK_PAGES)
    overlap = max(0, min(config.CHUNK_OVERLAP, chunk_pages - 1))
    chunks: list[list[dict[str, Any]]] = []
    i = 0
    while i < len(pages):
        chunks.append(pages[i : i + chunk_pages])
        if i + chunk_pages >= len(pages):
            break
        i += chunk_pages - overlap
    seen: set[tuple[str, str]] = set()
    discarded = 0
    total_inserted = 0
    for chunk in chunks:
        _check_cancel(task_id)
        page_nos = [x["page_no"] for x in chunk]
        parts: list[str] = []
        used = 0
        chunk_view: list[dict[str, Any]] = []
        for x in chunk:
            view = dict(x)
            if x["text_source"] == "ocr":
                view["match_text"] = _ocr_match_text(x)
                view["visual_text"] = view["match_text"]
                try:
                    view["reading_text"] = "".join(b.get("text") or "" for b in sorted(
                        json.loads(x.get("ocr_json") or "[]"), key=lambda b: (b.get("line_no", 0), b.get("x0", 0))))
                except Exception:  # noqa: BLE001
                    view["reading_text"] = ""
            view["page_index_text"] = x["text"]
            text_view = view.get("match_text") or (x["text"] or "")
            seg = f"【第{x['page_no']}页|{x['text_source']}】\n{text_view[:4000]}"
            parts.append(seg)
            used += len(seg)
            chunk_view.append(view)
            if used >= 24000:
                break
        chunk_text = "\n\n".join(parts)[:26000]
        if not chunk_text.strip():
            continue
        system, user = _evidence_prompt(p.get("title") or p["filename"], page_nos, chunk_text)
        try:
            obj, _ = llm.complete_json(
                task_id=task_id, paper_id=pid, stage="evidence", system=system, user=user,
                max_tokens=config.LLM_MAX_TOKENS, temperature=config.LLM_TEMPERATURE_EVIDENCE,
            )
        except llm.LLMError as e:
            if e.task_level:
                raise TaskFatal(e.code, e.message) from e
            if e.code == "context_overflow":
                _warning(pid, "evidence", "context_overflow", f"第{page_nos[0]}–{page_nos[-1]}页分块超限，已跳过")
                continue
            raise PaperFatal(e.code, e.message) from e
        items = obj.get("evidence") if isinstance(obj, dict) else obj
        if not isinstance(items, list):
            discarded += 1
            continue
        for raw in items:
            item = schemas.validate_evidence_item(raw)
            if not item:
                discarded += 1
                continue
            match = schemas.match_quote(chunk_view, item["quote"], item["page_no"])
            if not match:
                discarded += 1
                continue
            key = (item["dim"], schemas.normalize(item["quote"]))
            if key in seen:
                continue
            # match_quote 在带 hint 页时会重排页序，page_index 是重排后下标；
            # 必须按物理页号回查，不能按 page_index 落库。
            page = next((x for x in chunk_view if x["page_no"] == match["page_no"]), None)
            if page is None:
                discarded += 1
                continue
            quality = "normal"
            warning_code = None
            if page["text_source"] == "ocr" and float(page.get("mean_conf") or 1.0) < config.OCR_MIN_CONF:
                quality = "low"
                warning_code = "low_quality_text"
            char_start, char_end = match["char_start"], match["char_end"]
            boxes: list[dict[str, Any]] = []
            box_ids: list[int] = []
            if page["text_source"] == "ocr" and not match["cross_page"]:
                boxes = _ocr_page_boxes(page["id"])
                box_ids = schemas.map_ocr_boxes(boxes, item["quote"])
                if box_ids:
                    # 字符区间与高亮行框保持同一来源：取命中行框在页文本中的区间，
                    # 避免 OCR 阅读顺序差异导致 span 偏到同页重复行。
                    spans = [(b["char_start"], b["char_end"]) for b in boxes if b["id"] in box_ids and b["char_end"] > b["char_start"]]
                    if spans:
                        char_start = min(s for s, _ in spans)
                        char_end = max(e for _, e in spans)
            with db.db() as conn:
                cur = conn.execute(
                    "INSERT INTO evidence(paper_id,page_id,page_no,dim,quote,quote_norm,char_start,char_end,"
                    "cross_page,quality,warning_code,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (pid, page["id"], page["page_no"], item["dim"], item["quote"],
                     schemas.normalize(item["quote"]), char_start, char_end,
                     1 if match["cross_page"] else 0, quality, warning_code, db.now()),
                )
                eid = cur.lastrowid
                if page["text_source"] == "ocr" and not match["cross_page"]:
                    if not box_ids:
                        # 回退：按字符区间重叠 ≥50% 的行框
                        for b in boxes:
                            overlap_len = max(0, min(b["char_end"], char_end) - max(b["char_start"], char_start))
                            if b["char_end"] > b["char_start"] and overlap_len >= 0.5 * (b["char_end"] - b["char_start"]):
                                box_ids.append(b["id"])
                    for bid in box_ids:
                        conn.execute(
                            "INSERT OR IGNORE INTO evidence_boxes(evidence_id,box_id,role) VALUES(?,?,'highlight')",
                            (eid, bid),
                        )
            seen.add(key)
            total_inserted += 1
    if discarded:
        _warning(pid, "evidence", "evidence_discarded", f"丢弃 {discarded} 条不匹配/非法引句")
    _task_log(task_id, f"证据：新增 {total_inserted} 条，丢弃 {discarded} 条")


def _conflict_pass(task_id: int, evs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """冲突专检：在跨文献证据中单列「同一结果变量、方向相反」的对子。

    主缺口归纳有时把相反结论拆进 boundary/uncovered；这里用一次聚焦调用补检，
    只接受跨文献、schema 完整的冲突候选，交由 _stage_gap 的统一校验落库。
    """
    cand = [e for e in evs if e["dim"] in ("核心结论", "边界条件")]
    if len({e["paper_id"] for e in cand}) < 2:
        return []
    cap = 6
    picked: dict[int, int] = {}
    lines: list[str] = []
    for e in cand:
        n = picked.get(e["paper_id"], 0)
        if n >= cap:
            continue
        picked[e["paper_id"]] = n + 1
        lines.append(
            f"- id={e['id']} | 文献={e['paper_id']}《{(e['title'] or e['filename'])[:36]}》 | 第{e['page_no']}页 | {e['dim']} | {e['quote'][:200]}"
        )
    system = "你是研究结论冲突检测器。只依据证据清单判断，不得编造证据 id。只输出合法 JSON。"
    user = (
        "请找出不同文献对**同一结果变量**给出**方向相反**结论的对子。重点检查：\n"
        "- 工资 / 收入（提高 vs 降低）；就业数量（增加 vs 减少）；就业结构（升级 vs 极化）；\n"
        "- 技能溢价（扩大 vs 缩小）；收入差距（扩大 vs 缩小）。\n\n"
        "判定规则：\n"
        "1) 必须是不同文献、同一国家或相近技术冲击、对同一结果变量方向相反；\n"
        "2) 因样本行业/时期/制度不同造成的差异属于「边界条件」，不算冲突，不要输出；\n"
        "3) 不确定或只有单向证据时不输出；宁缺勿滥；\n"
        "4) claim_a/claim_b 各用一句话概括该文献的方向性结论。\n\n"
        f"证据清单：\n{chr(10).join(lines)}\n\n"
        '只输出 JSON：{"conflicts":[{"topic":"不超过30字","statement":"冲突说明",'
        '"dimension":"工资效应","claim_a":"...","claim_b":"...","evidence_a":1,"evidence_b":2}]}'
    )
    try:
        obj, _ = llm.complete_json(
            task_id=task_id, paper_id=None, stage="gap", system=system, user=user,
            max_tokens=1600,
        )
    except llm.LLMError as e:
        if e.task_level:
            raise TaskFatal(e.code, e.message) from e
        _task_log(task_id, f"冲突专检失败（{e.message}），跳过")
        return []
    out: list[dict[str, Any]] = []
    raw = obj.get("conflicts") if isinstance(obj, dict) else None
    for c in raw if isinstance(raw, list) else []:
        if not isinstance(c, dict):
            continue
        try:
            a, b = int(c.get("evidence_a")), int(c.get("evidence_b"))
        except (TypeError, ValueError):
            continue
        out.append({
            "topic": str(c.get("topic") or "")[:30],
            "gtype": "conflict",
            "statement": str(c.get("statement") or ""),
            "evidence_ids": [a, b],
            "conflict": {
                "claim_a": c.get("claim_a"),
                "claim_b": c.get("claim_b"),
                "evidence_a": a,
                "evidence_b": b,
                "dimension": c.get("dimension"),
                "same_paper": False,
            },
        })
    return out


def _stage_gap(task_id: int) -> None:
    conn = db.connect()
    try:
        evs = [dict(r) for r in conn.execute(
            "SELECT e.id,e.page_no,e.dim,e.quote,e.quality,p.id AS paper_id,p.title,p.filename "
            "FROM evidence e JOIN papers p ON p.id=e.paper_id ORDER BY p.id,e.page_no,e.id"
        )]
        summaries = [dict(r) for r in conn.execute(
            "SELECT s.paper_id,s.summary_json,p.title FROM paper_summaries s JOIN papers p ON p.id=s.paper_id"
        )]
    finally:
        conn.close()
    if len(evs) < 4 or len({e["paper_id"] for e in evs}) < 2:
        _task_log(task_id, f"缺口：证据不足（{len(evs)} 条 / {len({e['paper_id'] for e in evs})} 篇），未归纳")
        _touch_task(task_id, note=json.dumps({"gaps_rejected": ["证据总数或跨文献数不足"], "evidence": len(evs)}, ensure_ascii=False))
        _stage(task_id, "gap", "skipped", 0, 0, "证据不足")
        return
    summary_lines = []
    for s in summaries[:20]:
        try:
            data = json.loads(s["summary_json"])
        except Exception:  # noqa: BLE001
            continue
        dims = data.get("dims") or {}
        line = f"- [{s['paper_id']}] {s['title']}：" + "；".join(
            f"{d}:{v.get('summary','')}" for d, v in dims.items() if v.get("present") and v.get("summary")
        )
        summary_lines.append(line[:600])
    # 证据清单按文献取样而非简单截断：每篇至少保留若干条，确保跨文献
    # 冲突（如 N11/N14 的工资方向）不会因前 120 条截断而缺席。
    per_paper_cap = max(4, 120 // max(1, len({e["paper_id"] for e in evs})))
    picked: dict[int, int] = {}
    selected: list[dict[str, Any]] = []
    ev_lines: list[str] = []
    for e in evs:
        used = picked.get(e["paper_id"], 0)
        if used < per_paper_cap:
            selected.append(e)
            picked[e["paper_id"]] = used + 1
    for e in selected[:120]:
        ev_lines.append(
            f"- id={e['id']} | 文献={e['paper_id']}《{(e['title'] or e['filename'])[:36]}》 | 第{e['page_no']}页 | {e['dim']} | {e['quote'][:180]}"
        )
    system = "你是严谨的社科研究缺口归纳器。只依据给定摘要与证据，不得编造证据 id。只输出合法 JSON。"
    user = (
        "下面是文献逐篇摘要与证据清单。请归纳「研究机会型」缺口，分三类：\n"
        "- uncovered（未覆盖）：现有研究没有回答的问题；\n"
        "- conflict（结论冲突）：不同文献对同一问题结论相反；\n"
        "- boundary（边界未验证）：结论成立的条件/样本/数据层级未检验。\n\n"
        "硬性要求：\n"
        "1) 输出 6–12 条缺口；每条 evidence_ids 至少 2 条，且至少来自不同文献或不同页码；\n"
        "2) evidence_ids 只能使用清单中的 id，不得编造；\n"
        "3) topic 不超过 30 字；statement 必须能由所列证据推出；\n"
        "4) 若不同文献对同一问题给出方向相反的结论（例如机器人应用对工资/就业的影响），"
        "必须产出至少 1 条 conflict，并填写 conflict={claim_a,claim_b,evidence_a,evidence_b,dimension,same_paper}；\n"
        "5) 证据不足 2 条的候选缺口可放入 candidates（只给 1 个 evidence_id 与理由），不计正式缺口；\n"
        "6) 陈述里的关键判断（如「正效应」「非制造业」「不同制度环境」）必须在所列证据引句中有直接文字依据，"
        "证据只能推出「样本期限制」时，陈述不得外推为「制度环境是否成立」；\n"
        "7) conflict 类缺口只列冲突双方证据（evidence_a / evidence_b），不得把与冲突无关的证据塞入。\n\n"
        f"逐篇摘要：\n{chr(10).join(summary_lines)}\n\n"
        f"证据清单：\n{chr(10).join(ev_lines)}\n\n"
        '只输出 JSON：{"gaps":[{"topic":"...","gtype":"uncovered","statement":"...",'
        '"evidence_ids":[1,2],"conflict":null}],"candidates":[{"topic":"...","statement":"...",'
        '"evidence_ids":[3],"reason":"..."}]}'
    )
    try:
        obj, _ = llm.complete_json(task_id=task_id, paper_id=None, stage="gap", system=system, user=user, max_tokens=config.LLM_MAX_TOKENS)
    except llm.LLMError as e:
        if e.task_level:
            raise TaskFatal(e.code, e.message) from e
        raise TaskFatal("llm_retry_exhausted", f"缺口归纳失败：{e.message}") from e
    raw_gaps = obj.get("gaps") if isinstance(obj, dict) else None
    raw_cands = obj.get("candidates") if isinstance(obj, dict) else None
    if not isinstance(raw_gaps, list):
        raw_gaps = []
    # 冲突专检：主归纳可能把相反结论拆进 boundary/uncovered；补检并去重同一对证据。
    extra_conflicts = _conflict_pass(task_id, evs)
    if extra_conflicts:
        existing_pairs = set()
        for raw in raw_gaps:
            c = raw.get("conflict") if isinstance(raw, dict) else None
            if isinstance(c, dict):
                try:
                    existing_pairs.add(frozenset((int(c.get("evidence_a")), int(c.get("evidence_b")))))
                except (TypeError, ValueError):
                    pass
        for c in extra_conflicts:
            pair = frozenset((c["conflict"]["evidence_a"], c["conflict"]["evidence_b"]))
            if pair not in existing_pairs:
                raw_gaps.append(c)
                existing_pairs.add(pair)
    ev_by_id = {e["id"]: e for e in evs}
    prepared: list[dict[str, Any]] = []
    rejected: list[str] = []
    for raw in raw_gaps + (raw_cands or []):
        g = schemas.validate_gap(raw)
        if not g:
            rejected.append(f"schema 不合法：{str(raw)[:80]}")
            continue
        ids = [i for i in g["evidence_ids"] if i in ev_by_id]
        if len(ids) < len(g["evidence_ids"]):
            rejected.append(f"引用不存在的证据 id（{g['topic']}）")
        if not ids:
            rejected.append(f"无有效证据（{g['topic']}）")
            continue
        pairs = {(ev_by_id[i]["paper_id"], ev_by_id[i]["page_no"]) for i in ids}
        formal = len(ids) >= 2 and len(pairs) >= 2
        conflict = g["conflict"]
        if conflict:
            if conflict["evidence_a"] not in ids or conflict["evidence_b"] not in ids or conflict["evidence_a"] == conflict["evidence_b"]:
                conflict = None
            if conflict:
                pa = ev_by_id[conflict["evidence_a"]]
                pb = ev_by_id[conflict["evidence_b"]]
                if pa["paper_id"] == pb["paper_id"] and pa["page_no"] == pb["page_no"]:
                    conflict = None
                else:
                    conflict["same_paper"] = pa["paper_id"] == pb["paper_id"]
                    # 冲突缺口证据只保留冲突双方，去掉不相关的「凑数」证据
                    ids = [conflict["evidence_a"], conflict["evidence_b"]]
                    pairs = {(ev_by_id[i]["paper_id"], ev_by_id[i]["page_no"]) for i in ids}
                    formal = len(ids) >= 2 and len(pairs) >= 2
            if g["gtype"] == "conflict" and not conflict:
                rejected.append(f"冲突 schema 不完整或证据无效（{g['topic']}）")
                formal = False
        if g["gtype"] == "conflict" and not conflict:
            prepared.append({**g, "ids": ids, "formal": False, "reason": "冲突双方证据不足"})
            continue
        prepared.append({**g, "ids": ids, "formal": formal, "conflict": conflict, "reason": None if formal else "证据少于 2 条或来自同一文献同一页"})
    formal_prepared = [g for g in prepared if g["formal"]]
    if not formal_prepared:
        _task_log(task_id, "缺口：模型输出无满足门槛的正式缺口；保留旧结果")
        with db.db() as conn:
            conn.execute(
                "UPDATE tasks SET note=?, updated_at=? WHERE id=?",
                (json.dumps({"gaps_rejected": rejected[:30]}, ensure_ascii=False), db.now(), task_id),
            )
        return
    inserted = 0
    refs = 0
    with db.db() as conn:
        # 新结果通过校验后才把旧结果降级；重算期间旧结果仍可查看。
        # 旧行同时从 active 降为 reference（并记原因），避免 DB 中残留
        # status=active 且 stale=1 的旧缺口与「active 缺口须 ≥2 证据」口径冲突。
        conn.execute(
            "UPDATE gaps SET stale=1, status=CASE WHEN status='active' THEN 'reference' ELSE status END, "
            "reason=COALESCE(reason,'新结果已生成，旧缺口降为参考') WHERE stale=0"
        )
        conn.execute("UPDATE ideas SET status='stale' WHERE status='active'")
        for g in prepared:
            status = "active" if g["formal"] else "reference"
            conflict = g.get("conflict")
            if conflict:
                primary = conflict["evidence_a"]
            else:
                primary = min(g["ids"], key=lambda i: (ev_by_id[i]["page_no"], ev_by_id[i]["paper_id"], i))
            cur = conn.execute(
                "INSERT INTO gaps(topic,gtype,statement,status,primary_evidence_id,conflict_json,reason,"
                "model,prompt_version,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    g["topic"], g["gtype"], g["statement"], status, primary,
                    json.dumps(conflict, ensure_ascii=False) if conflict else None,
                    g["reason"], config.ANTHROPIC_MODEL, config.PROMPT_VERSION, db.now(),
                ),
            )
            gid = cur.lastrowid
            for eid in g["ids"]:
                if conflict and eid == conflict["evidence_a"]:
                    role = "claim_a"
                elif conflict and eid == conflict["evidence_b"]:
                    role = "claim_b"
                elif eid == primary:
                    role = "primary"
                else:
                    role = "support"
                conn.execute("INSERT OR IGNORE INTO gap_evidence(gap_id,evidence_id,role) VALUES(?,?,?)", (gid, eid, role))
            inserted += 1
            if status == "reference":
                refs += 1
    note = {"gaps_active": inserted - refs, "gaps_reference": refs, "gaps_rejected": rejected[:30]}
    with db.db() as conn:
        conn.execute("UPDATE tasks SET note=?, updated_at=? WHERE id=?", (json.dumps(note, ensure_ascii=False), db.now(), task_id))
    _task_log(task_id, f"缺口：正式 {inserted - refs} 条，参考 {refs} 条，拒绝 {len(rejected)} 条")


def _idea_prompt(gaps: list[dict[str, Any]], evs_by_gap: dict[int, list[dict[str, Any]]]) -> tuple[str, str]:
    system = "你是严谨的社科研究设计助手。只依据给定缺口与证据，不编造。只输出合法 JSON。"
    blocks = []
    for g in gaps:
        ev = evs_by_gap.get(g["id"], [])
        evs = "\n".join(
            f"  - id={e['id']} | 《{(e['title'] or e['filename'])[:30]}》第{e['page_no']}页 | {e['dim']} | {e['quote'][:160]}"
            for e in ev
        )
        conflict = ""
        if g.get("conflict_json"):
            try:
                c = json.loads(g["conflict_json"])
                conflict = f"\n  冲突：A={c.get('claim_a')} / B={c.get('claim_b')} / 维度={c.get('dimension')}"
            except Exception:  # noqa: BLE001
                pass
        blocks.append(
            f"[gap_id={g['id']}] 类型={schemas.GTYPES.get(g['gtype'], g['gtype'])} 主题={g['topic']}\n"
            f"  缺口：{g['statement']}{conflict}\n  证据：\n{evs}"
        )
    user = (
        "请为下面每个缺口各生成 1 条可检验的研究选题，六字段齐全：\n"
        "question（研究问题）、hypothesis（可检验假设，须指出可观察差异/变量/可比较案例）、"
        "data（建议数据）、method（建议方法）、novelty（创新点）、risk（风险）。\n"
        "证据链 evidence_ids 必须是该缺口证据的子集，不得引用其他缺口的证据。\n"
        "hypothesis 中提出的每一组对比/差异（分组、方向、结果变量）必须在 data 与 method 里"
        "有对应的可观测变量、样本分组或识别策略；不得提出 data/method 未覆盖的组别或结果。\n"
        "data 与 method 必须与缺口证据的数据来源/样本层级一致，不得改用与证据无关的数据源"
        "（例如证据来自上市公司面板时，不要改用招聘平台面板做同一检验，除非缺口本身要求跨数据源衔接）。\n"
        "创新点与风险不得逐字重复。\n\n"
        + "\n\n".join(blocks)
        + '\n\n只输出 JSON：{"ideas":[{"gap_id":1,"question":"...","hypothesis":"...","data":"...",'
        '"method":"...","novelty":"...","risk":"...","evidence_ids":[1,2]}]}'
    )
    return system, user


def _insert_idea(conn, gap_id: int, idea: dict[str, Any], allowed: set[int]) -> int:
    ids = [i for i in idea["evidence_ids"] if i in allowed]
    if not ids:
        primary = conn.execute(
            "SELECT evidence_id FROM gap_evidence WHERE gap_id=? ORDER BY CASE role WHEN 'primary' THEN 0 WHEN 'claim_a' THEN 0 ELSE 1 END LIMIT 1",
            (gap_id,),
        ).fetchone()
        ids = [primary["evidence_id"]] if primary else []
    cur = conn.execute(
        "INSERT INTO ideas(gap_id,question,hypothesis,data,method,novelty,risk,status,superseded_id,"
        "model,prompt_version,created_at) VALUES(?,?,?,?,?,?,?,'active',NULL,?,?,?)",
        (gap_id, idea["question"], idea["hypothesis"], idea["data"], idea["method"],
         idea["novelty"], idea["risk"], config.ANTHROPIC_MODEL, config.PROMPT_VERSION, db.now()),
    )
    iid = cur.lastrowid
    for eid in ids:
        conn.execute("INSERT OR IGNORE INTO idea_evidence(idea_id,evidence_id) VALUES(?,?)", (iid, eid))
    return iid


def _stage_idea(task_id: int) -> None:
    conn = db.connect()
    try:
        gaps = [dict(r) for r in conn.execute(
            "SELECT * FROM gaps WHERE status='active' AND stale=0 ORDER BY id"
        )]
        ev_rows = [dict(r) for r in conn.execute(
            "SELECT ge.gap_id,e.id,e.page_no,e.dim,e.quote,p.title,p.filename "
            "FROM gap_evidence ge JOIN evidence e ON e.id=ge.evidence_id JOIN papers p ON p.id=e.paper_id "
            "WHERE ge.gap_id IN (SELECT id FROM gaps WHERE status='active' AND stale=0) "
            "ORDER BY ge.gap_id,e.page_no,e.id"
        )]
    finally:
        conn.close()
    if not gaps:
        _stage(task_id, "idea", "skipped", 0, 0, "无正式缺口")
        _task_log(task_id, "选题：无正式缺口，跳过")
        return
    evs_by_gap: dict[int, list[dict[str, Any]]] = {}
    for e in ev_rows:
        evs_by_gap.setdefault(e["gap_id"], []).append(e)
    gap_ids = {g["id"] for g in gaps}
    made: dict[int, dict[str, Any]] = {}
    failed_gaps: list[int] = []

    # 第一批：一次调用生成全部缺口选题
    system, user = _idea_prompt(gaps, evs_by_gap)
    try:
        obj, _ = llm.complete_json(
            task_id=task_id, paper_id=None, stage="idea", system=system, user=user,
            max_tokens=config.LLM_MAX_TOKENS,
        )
        raw = obj.get("ideas") if isinstance(obj, dict) else obj
        for x in raw if isinstance(raw, list) else []:
            if not isinstance(x, dict):
                continue
            try:
                gid = int(x.get("gap_id"))
            except (TypeError, ValueError):
                continue
            if gid not in gap_ids or gid in made:
                continue
            idea = schemas.validate_idea(x)
            if idea:
                made[gid] = idea
    except llm.LLMError as e:
        if e.task_level:
            raise TaskFatal(e.code, e.message) from e
        _task_log(task_id, f"选题：批量生成失败（{e.message}），尝试逐条生成")

    # 第二批：对缺失缺口逐条补生成（LLM 调用在事务外）
    for g in gaps:
        if g["id"] in made:
            continue
        _check_cancel(task_id)
        try:
            s2, u2 = _idea_prompt([g], evs_by_gap)
            obj2, _ = llm.complete_json(
                task_id=task_id, paper_id=None, stage="idea", system=s2, user=u2, max_tokens=1600
            )
            raw2 = obj2.get("ideas") if isinstance(obj2, dict) else obj2
            for x in raw2 if isinstance(raw2, list) else []:
                if isinstance(x, dict):
                    idea = schemas.validate_idea(x)
                    if idea:
                        made[g["id"]] = idea
                        break
        except llm.LLMError as e:
            if e.task_level:
                raise TaskFatal(e.code, e.message) from e
        if g["id"] not in made:
            failed_gaps.append(g["id"])

    inserted = 0
    with db.db() as conn:
        for gid, idea in made.items():
            allowed = {e["id"] for e in evs_by_gap.get(gid, [])}
            _insert_idea(conn, gid, idea, allowed)
            inserted += 1
        for gid in failed_gaps:
            row = conn.execute(
                "SELECT e.paper_id FROM gap_evidence ge JOIN evidence e ON e.id=ge.evidence_id "
                "WHERE ge.gap_id=? LIMIT 1",
                (gid,),
            ).fetchone()
            if row:
                conn.execute(
                    "INSERT INTO paper_warnings(paper_id,stage,warning_code,detail,created_at) "
                    "VALUES(?,'idea','idea_failed',?,?)",
                    (row["paper_id"], f"缺口 {gid} 选题字段缺失/生成失败，未展示", db.now()),
                )
    _task_log(task_id, f"选题：新增 {inserted}/{len(gaps)} 条")
    with db.db() as conn:
        conn.execute(
            "UPDATE tasks SET note=?, updated_at=? WHERE id=?",
            (json.dumps({"ideas": inserted, "gaps": len(gaps), "idea_failed_gaps": failed_gaps}, ensure_ascii=False), db.now(), task_id),
        )


# ------------------------------------------------------------------ 编排
def _run_stage(task_id: int, pid: int, stage: str) -> None:
    {
        "meta": _stage_meta,
        "parse": _stage_parse,
        "ocr": _stage_ocr,
        "topic": _stage_topic,
        "summary": _stage_summary,
        "evidence": _stage_evidence,
    }[stage](task_id, pid)


def _run_task(task_id: int) -> None:
    conn = db.connect()
    try:
        task = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        pid_list = json.loads(task["paper_ids_json"] or "[]")
    finally:
        conn.close()
    plan = _retry_plan.pop(task_id, {})
    with db.db() as conn:
        conn.execute("UPDATE tasks SET state='running', updated_at=? WHERE id=?", (db.now(), task_id))
    fatal_papers: set[int] = set()
    try:
        for stage in PAPER_STAGES:
            sidx = PAPER_STAGES.index(stage)
            _check_cancel(task_id)
            _stage(task_id, stage, "running", 0, len(pid_list))
            done = 0
            for pid in pid_list:
                _check_cancel(task_id)
                if pid in fatal_papers:
                    _item(task_id, pid, stage, "skipped", detail="文献已失败")
                    continue
                start = plan.get(pid, 0)
                if sidx < start:
                    _item(task_id, pid, stage, "skipped", detail="重试从失败阶段开始")
                    continue
                _item(task_id, pid, stage, "running")
                _touch_task(task_id, current_paper_id=pid, stage=stage)
                try:
                    _run_stage(task_id, pid, stage)
                    _item(task_id, pid, stage, "done")
                except PaperFatal as exc:
                    fatal_papers.add(pid)
                    _failure(pid, stage, exc.code, exc.message)
                    _item(task_id, pid, stage, "failed", exc.code, exc.message)
                    _task_log(task_id, f"失败：文献 {pid} 在 {STAGE_CN[stage]} 阶段——{exc.message}")
                except TaskFatal:
                    raise
                done += 1
                _stage(task_id, stage, "running", done, len(pid_list))
            _stage(task_id, stage, "done", done, len(pid_list))
            with db.db() as conn:
                conn.execute(
                    "UPDATE tasks SET done=?, updated_at=? WHERE id=?",
                    (max(0, len(pid_list) - len(fatal_papers)), db.now(), task_id),
                )
        # 跨文献阶段
        _stage(task_id, "gap", "running", 0, 1)
        _touch_task(task_id, stage="gap", current_paper_id=None)
        _check_cancel(task_id)
        _stage_gap(task_id)
        _stage(task_id, "gap", "done", 1, 1)
        _stage(task_id, "idea", "running", 0, 1)
        _touch_task(task_id, stage="idea")
        _check_cancel(task_id)
        _stage_idea(task_id)
        _stage(task_id, "idea", "done", 1, 1)
        state = "partial" if fatal_papers else "completed"
        with db.db() as conn:
            conn.execute(
                "UPDATE tasks SET state=?, stage='idea', done=?, total=?, current_paper_id=NULL, updated_at=? WHERE id=?",
                (state, max(0, len(pid_list) - len(fatal_papers)), len(pid_list), db.now(), task_id),
            )
        _task_log(task_id, "任务完成" + (f"（{len(fatal_papers)} 篇失败）" if fatal_papers else ""))
    except Cancelled:
        with db.db() as conn:
            conn.execute("UPDATE tasks SET state='cancelled', updated_at=? WHERE id=?", (db.now(), task_id))
        _task_log(task_id, "任务已取消；已完成结果保留")
    except TaskFatal as exc:
        with db.db() as conn:
            conn.execute(
                "UPDATE tasks SET state='failed', error_code=?, note=?, updated_at=? WHERE id=?",
                (exc.code, exc.message[:800], db.now(), task_id),
            )
        _task_log(task_id, f"任务失败：{exc.message}")
    except Exception as exc:  # noqa: BLE001
        log.exception("任务异常")
        with db.db() as conn:
            conn.execute(
                "UPDATE tasks SET state='failed', error_code='internal_error', note=?, updated_at=? WHERE id=?",
                (str(exc)[:800], db.now(), task_id),
            )
        _task_log(task_id, f"任务异常：{exc}")


# ------------------------------------------------------------------ 缺口重算
def recompute_gaps() -> dict[str, int]:
    """删除文献/证据或修改页范围后重算：不足 2 条证据或同页同文降为参考；主证据重选。"""
    conn = db.connect()
    try:
        gaps = [dict(r) for r in conn.execute("SELECT * FROM gaps WHERE status IN ('active','reference')")]
        affected = 0
        demoted = 0
        removed = 0
        for g in gaps:
            evs = [dict(r) for r in conn.execute(
                "SELECT e.id,e.page_no,e.paper_id FROM gap_evidence ge JOIN evidence e ON e.id=ge.evidence_id "
                "WHERE ge.gap_id=? ORDER BY e.page_no,e.paper_id,e.id", (g["id"],),
            )]
            ids = {e["id"] for e in evs}
            if not evs:
                conn.execute("DELETE FROM gaps WHERE id=?", (g["id"],))
                removed += 1
                continue
            pairs = {(e["paper_id"], e["page_no"]) for e in evs}
            status = g["status"]
            reason = g.get("reason")
            if len(evs) < 2 or len(pairs) < 2:
                status = "reference"
                reason = "删除/范围调整后有效证据不足 2 条或来自同一文献同一页"
            conflict = None
            if g.get("conflict_json"):
                try:
                    conflict = json.loads(g["conflict_json"])
                except Exception:  # noqa: BLE001
                    conflict = None
                if conflict and (conflict.get("evidence_a") not in ids or conflict.get("evidence_b") not in ids):
                    status = "reference"
                    reason = "冲突任一方证据失效，降为参考"
            primary = g.get("primary_evidence_id")
            if primary not in ids:
                if conflict and conflict.get("evidence_a") in ids:
                    primary = conflict["evidence_a"]
                else:
                    primary = min(evs, key=lambda e: (e["page_no"], e["paper_id"], e["id"]))["id"]
            conn.execute("UPDATE gaps SET status=?, reason=?, primary_evidence_id=? WHERE id=?",
                         (status, reason, primary, g["id"]))
            # 重刷角色：先全部 support，再按冲突/主证据设角色
            conn.execute("UPDATE gap_evidence SET role='support' WHERE gap_id=?", (g["id"],))
            if conflict and conflict.get("evidence_a") in ids:
                conn.execute("UPDATE gap_evidence SET role='claim_a' WHERE gap_id=? AND evidence_id=?", (g["id"], conflict["evidence_a"]))
            if conflict and conflict.get("evidence_b") in ids:
                conn.execute("UPDATE gap_evidence SET role='claim_b' WHERE gap_id=? AND evidence_id=?", (g["id"], conflict["evidence_b"]))
            if not conflict:
                conn.execute("UPDATE gap_evidence SET role='primary' WHERE gap_id=? AND evidence_id=?", (g["id"], primary))
            if status == "reference":
                demoted += 1
                conn.execute("UPDATE ideas SET status='stale' WHERE gap_id=? AND status='active'", (g["id"],))
            affected += 1
        return {"affected": affected, "demoted": demoted, "removed": removed}
    finally:
        conn.close()


# ------------------------------------------------------------------ 忽略/重生成
def set_gap_status(gap_id: int, status: str) -> dict[str, Any]:
    if status not in ("active", "reference", "ignored"):
        raise PipelineError("bad_request", "status 只能是 active/reference/ignored")
    with db.db() as conn:
        row = conn.execute("SELECT * FROM gaps WHERE id=?", (gap_id,)).fetchone()
        if not row:
            raise PipelineError("not_found", "缺口不存在", 404)
        conn.execute("UPDATE gaps SET status=? WHERE id=?", (status, gap_id))
        if status != "active":
            conn.execute("UPDATE ideas SET status='stale' WHERE gap_id=? AND status='active'", (gap_id,))
    return {"id": gap_id, "status": status}


def set_idea_action(idea_id: int, action: str) -> dict[str, Any]:
    if action not in ("ignore", "regenerate"):
        raise PipelineError("bad_request", "action 只能是 ignore/regenerate")
    conn = db.connect()
    try:
        row = conn.execute("SELECT * FROM ideas WHERE id=?", (idea_id,)).fetchone()
        if not row:
            raise PipelineError("not_found", "选题不存在", 404)
        idea = dict(row)
    finally:
        conn.close()
    if action == "ignore":
        with db.db() as conn:
            conn.execute("UPDATE ideas SET status='ignored' WHERE id=?", (idea_id,))
        return {"id": idea_id, "status": "ignored"}
    gap = _gap_detail(idea["gap_id"])
    if not gap or gap["status"] != "active":
        raise PipelineError("gap_not_active", "所属缺口不是正式缺口，不能重新生成选题")
    evs = gap["evidence"]
    g = {"id": gap["id"], "gtype": gap["gtype"], "topic": gap["topic"], "statement": gap["statement"],
         "conflict_json": gap.get("conflict_json")}
    evs_by_gap = {gap["id"]: [
        {"id": e["id"], "page_no": e["page_no"], "dim": e["dim"], "quote": e["quote"],
         "title": e.get("paper_title"), "filename": e.get("paper_filename")}
        for e in evs
    ]}
    system, user = _idea_prompt([g], evs_by_gap)
    try:
        obj, _ = llm.complete_json(task_id=None, paper_id=None, stage="idea_regenerate", system=system, user=user, max_tokens=1600)
    except llm.LLMError as e:
        raise PipelineError("idea_failed", f"重新生成失败：{e.message}", 502) from e
    raw = obj.get("ideas") if isinstance(obj, dict) else obj
    parsed = None
    for x in (raw or []):
        if isinstance(x, dict):
            parsed = schemas.validate_idea(x)
            if parsed:
                break
    if not parsed:
        raise PipelineError("idea_failed", "重新生成结果字段缺失，未保存", 502)
    allowed = {e["id"] for e in evs}
    with db.db() as conn:
        old = conn.execute("SELECT * FROM ideas WHERE id=?", (idea_id,)).fetchone()
        cur = conn.execute(
            "INSERT INTO ideas(gap_id,question,hypothesis,data,method,novelty,risk,status,superseded_id,"
            "model,prompt_version,created_at) VALUES(?,?,?,?,?,?,?,'active',?,?,?,?)",
            (idea["gap_id"], parsed["question"], parsed["hypothesis"], parsed["data"], parsed["method"],
             parsed["novelty"], parsed["risk"], idea_id, config.ANTHROPIC_MODEL, config.PROMPT_VERSION, db.now()),
        )
        new_id = cur.lastrowid
        ids = [i for i in parsed["evidence_ids"] if i in allowed] or [e["id"] for e in evs[:1]]
        for eid in ids:
            conn.execute("INSERT OR IGNORE INTO idea_evidence(idea_id,evidence_id) VALUES(?,?)", (new_id, eid))
        conn.execute("UPDATE ideas SET status='superseded' WHERE id=?", (idea_id,))
    return {"id": new_id, "superseded_id": idea_id, "status": "active"}


# ------------------------------------------------------------------ 查询
def task_detail(task_id: int) -> dict[str, Any] | None:
    conn = db.connect()
    try:
        task = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        if not task:
            return None
        stages = [dict(r) for r in conn.execute("SELECT stage,state,done,total,detail FROM task_stages WHERE task_id=? ORDER BY id", (task_id,))]
        items = [dict(r) for r in conn.execute(
            "SELECT ti.*,p.title,p.filename FROM task_items ti JOIN papers p ON p.id=ti.paper_id WHERE ti.task_id=? ORDER BY ti.id",
            (task_id,),
        )]
        logs = [dict(r) for r in conn.execute("SELECT ts,message FROM task_logs WHERE task_id=? ORDER BY id DESC LIMIT 40", (task_id,))]
        cur_paper = None
        if task["current_paper_id"]:
            cur_paper = conn.execute("SELECT id,title,filename FROM papers WHERE id=?", (task["current_paper_id"],)).fetchone()
            cur_paper = dict(cur_paper) if cur_paper else None
        failures = [dict(r) for r in conn.execute(
            "SELECT pf.*,p.title,p.filename FROM paper_failures pf JOIN papers p ON p.id=pf.paper_id "
            "WHERE pf.paper_id IN (SELECT paper_id FROM task_items WHERE task_id=?) ORDER BY pf.id DESC LIMIT 50",
            (task_id,),
        )]
        warnings = [dict(r) for r in conn.execute(
            "SELECT pw.*,p.title,p.filename FROM paper_warnings pw JOIN papers p ON p.id=pw.paper_id "
            "WHERE pw.paper_id IN (SELECT paper_id FROM task_items WHERE task_id=?) ORDER BY pw.id DESC LIMIT 100",
            (task_id,),
        )]
        total = int(task["total"] or 0)
        done = int(task["done"] or 0)
        return {
            "id": task["id"],
            "kind": task["kind"],
            "state": task["state"],
            "stage": task["stage"],
            "stage_zh": STAGE_CN.get(task["stage"], task["stage"]),
            "total": total,
            "done": done,
            "percent": round(done / total * 100) if total else 0,
            "current_paper": cur_paper,
            "paper_ids": json.loads(task["paper_ids_json"] or "[]"),
            "error_code": task["error_code"],
            "note": task["note"],
            "token_used": task["token_used"],
            "stages": stages,
            "items": items,
            "logs": logs,
            "failures": failures,
            "warnings": warnings,
            "created_at": task["created_at"],
            "updated_at": task["updated_at"],
        }
    finally:
        conn.close()


def _gap_detail(gap_id: int) -> dict[str, Any] | None:
    conn = db.connect()
    try:
        g = conn.execute("SELECT * FROM gaps WHERE id=?", (gap_id,)).fetchone()
        if not g:
            return None
        d = dict(g)
        d["evidence"] = [dict(r) for r in conn.execute(
            "SELECT ge.role,e.*,p.title AS paper_title,p.filename AS paper_filename,pg.text_source,pg.journal_no "
            "FROM gap_evidence ge JOIN evidence e ON e.id=ge.evidence_id JOIN papers p ON p.id=e.paper_id "
            "JOIN pages pg ON pg.id=e.page_id WHERE ge.gap_id=? ORDER BY e.page_no,e.id",
            (gap_id,),
        )]
        d["ideas"] = [dict(r) for r in conn.execute(
            "SELECT * FROM ideas WHERE gap_id=? AND status='active' ORDER BY id", (gap_id,)
        )]
        return d
    finally:
        conn.close()


def list_gaps(mode: str = "active") -> list[dict[str, Any]]:
    conn = db.connect()
    try:
        status = "reference" if mode == "reference" else "active"
        rows = conn.execute(
            "SELECT id FROM gaps WHERE status=? AND stale=0 ORDER BY topic,id", (status,)
        ).fetchall()
    finally:
        conn.close()
    out = []
    for r in rows:
        d = _gap_detail(r["id"])
        if d:
            out.append(d)
    return out


def list_ideas() -> list[dict[str, Any]]:
    conn = db.connect()
    try:
        rows = [dict(r) for r in conn.execute(
            "SELECT i.*,g.topic,g.gtype,g.status AS gap_status FROM ideas i JOIN gaps g ON g.id=i.gap_id "
            "WHERE i.status IN ('active','ignored') ORDER BY g.topic,i.id"
        )]
        out = []
        for r in rows:
            d = dict(r)
            d["gap_active"] = r["gap_status"] == "active"
            d["evidence"] = [dict(x) for x in conn.execute(
                "SELECT e.id,e.paper_id,e.dim,e.page_no,e.quote,e.quality,e.cross_page,p.title AS paper_title,"
                "p.filename AS paper_filename,pg.text_source "
                "FROM idea_evidence ie JOIN evidence e ON e.id=ie.evidence_id JOIN papers p ON p.id=e.paper_id "
                "JOIN pages pg ON pg.id=e.page_id WHERE ie.idea_id=? ORDER BY e.page_no,e.id",
                (r["id"],),
            )]
            d["old_versions"] = [
                {k: ov[k] for k in ("id", "question", "hypothesis", "data", "method", "novelty", "risk", "created_at")}
                for ov in conn.execute(
                    "SELECT * FROM ideas WHERE superseded_id=? AND status='superseded' ORDER BY id", (r["id"],)
                )
            ]
            out.append(d)
        return out
    finally:
        conn.close()


def regenerate_done() -> None:  # 兼容命名，无实际作用
    return None
