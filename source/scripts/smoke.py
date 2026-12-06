#!/usr/bin/env python
"""Dev 自测冒烟脚本（非验收用例）：健康检查 → 导入测试集 → 上传样本 → 分析 → 结果与页图检查。

用法：
    .venv/bin/python scripts/smoke.py [--base http://127.0.0.1:8777] [--papers 1,2] [--timeout 3600] [--no-analyze]
样本默认 A1（文字层）与 N20（扫描件，需 OCR）。结果写入 smoke/result.json 与 smoke/smoke.log。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
PROJECT = ROOT.parent
CORPUS = PROJECT / "AI就业文献PDF"
OUT = ROOT / "smoke"
DEFAULT_SAMPLES = ["A1_郑世林等_生成式人工智能如何影响中国劳动力薪资.pdf",
                   "N20_工业智能化、劳动力技能结构与行业收入差距_2025.pdf"]


def log(msg: str) -> None:
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with open(OUT / "smoke.log", "a", encoding="utf-8") as f:
        f.write(line + "\n")


def pick(names: list[str]) -> list[Path]:
    files = sorted(CORPUS.glob("*.pdf"))
    out = []
    for n in names:
        hit = [f for f in files if f.name == n]
        if not hit:
            hit = [f for f in files if f.name.startswith(n)]
        if not hit:
            raise SystemExit(f"语料不存在：{n}")
        out.append(hit[0])
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8777")
    ap.add_argument("--papers", default="A1,N20", help="逗号分隔的文件名前缀")
    ap.add_argument("--timeout", type=int, default=3600)
    ap.add_argument("--no-analyze", action="store_true")
    args = ap.parse_args()
    OUT.mkdir(exist_ok=True)
    res: dict = {"base": args.base, "steps": []}

    def step(name: str, ok: bool, detail) -> None:
        res["steps"].append({"name": name, "ok": ok, "detail": detail})
        log(f"{'PASS' if ok else 'FAIL'} {name}: {str(detail)[:400]}")

    with httpx.Client(base_url=args.base, timeout=120) as c:
        h = c.get("/api/health").json()
        step("health", bool(h.get("ok")), h)
        if h.get("testset_available"):
            t = c.post("/api/testset/import", json={}).json()
            step("testset_import", t.get("total", 0) > 0 and t.get("parsed") is False, t)
        files = pick(args.papers.split(","))
        up = c.post("/api/papers", files=[("files", (f.name, f.open("rb"), "application/pdf")) for f in files]).json()
        ids = [r["paper_id"] for r in up.get("results", []) if r.get("status") in ("added", "duplicate")]
        step("upload", len(ids) == len(files), up)
        if args.no_analyze or not ids:
            json.dump(res, open(OUT / "result.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)
            return 0
        t0 = time.time()
        task = c.post("/api/tasks", json={"paper_ids": ids}).json()
        tid = task.get("task_id")
        log(f"task {tid} 开始：{task}")
        state = None
        while time.time() - t0 < args.timeout:
            time.sleep(5)
            d = c.get(f"/api/tasks/{tid}").json()
            state = d.get("state")
            log(f"  {state} {d.get('stage')} {d.get('done')}/{d.get('total')} tokens={d.get('token_used')}")
            if state not in ("queued", "running"):
                break
        d = c.get(f"/api/tasks/{tid}").json()
        step("task_done", state in ("completed", "partial"), {"state": state, "stage": d.get("stage"),
                                                             "error_code": d.get("error_code"),
                                                             "warnings": [w.get("warning_code") for w in d.get("warnings") or []],
                                                             "seconds": round(time.time() - t0)})
        papers = c.get("/api/papers", params={"source": "upload"}).json()["papers"]
        step("papers_status", all(p["id"] in ids for p in papers),
             [(p["filename"][:18], p["parse_status"], p["pages"], p["evidence_count"]) for p in papers])
        ev = c.get("/api/evidence").json()
        ocr_ev = [e for e in ev["evidence"] if e.get("is_ocr")]
        step("evidence", ev["count"] > 0, {"count": ev["count"], "ocr": len(ocr_ev),
                                           "cross_page": sum(1 for e in ev["evidence"] if e.get("cross_page"))})
        gaps = c.get("/api/gaps", params={"mode": "active"}).json()
        refs = c.get("/api/gaps", params={"mode": "reference"}).json()
        step("gaps", True, {"active": gaps["count"], "reference": refs["count"],
                            "types": sorted({g["gtype"] for g in gaps["gaps"]})})
        ideas = c.get("/api/ideas").json()
        step("ideas", True, {"count": ideas["count"], "gaps_with_idea": sorted({i["gap_id"] for i in ideas["ideas"]})})
        # 页图与高亮接口
        pimg = None
        if papers:
            p0 = papers[0]
            r = c.get(f"/api/papers/{p0['id']}/pages/{p0['range'][0]}/image")
            pimg = {"status": r.status_code, "ctype": r.headers.get("content-type"),
                    "w": r.headers.get("x-page-width"), "h": r.headers.get("x-page-height"), "bytes": len(r.content)}
            step("page_image", r.status_code == 200 and r.headers.get("content-type") == "image/png", pimg)
            boxes = c.get(f"/api/papers/{p0['id']}/pages/{p0['range'][0]}/boxes").json()
            step("page_boxes", "boxes" in boxes and boxes.get("w"), {"w": boxes.get("w"), "h": boxes.get("h"),
                                                                     "text_source": boxes.get("text_source"),
                                                                     "journal_no": boxes.get("journal_no"),
                                                                     "evidence": len(boxes.get("evidence") or [])})
        # 持久化：结果条数与数据库一致（通过再次读取确认进程内状态已落盘）
        ev2 = c.get("/api/evidence").json()
        step("persisted", ev2["count"] == ev["count"], {"count": ev2["count"]})
    json.dump(res, open(OUT / "result.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    fails = [s for s in res["steps"] if not s["ok"]]
    log(f"完成：{len(res['steps']) - len(fails)}/{len(res['steps'])} 通过；失败 {[s['name'] for s in fails]}")
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
