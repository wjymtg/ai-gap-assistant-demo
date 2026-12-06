"""把测试库导出为静态只读 demo（GitHub Pages 用）。

输入：MVP 数据目录（SQLite app.db + uploads/ 原始 PDF）
输出：out/ 静态站（index.html、app.js、style.css、data/*.json、pages/*.png）

用法：
  .venv/bin/python demo/tools/build_demo.py --data /tmp/accept-data6 --out 06-MVP/demo/out
"""
from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import sys
from pathlib import Path

import pymupdf as fitz
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]  # 06-MVP/
sys.path.insert(0, str(ROOT))

from app import parsing  # noqa: E402

IMAGE_DPI = 100
JPEG_QUALITY = 70
FONT_PX = IMAGE_DPI / 72.0  # 页图 PNG 像素 / PDF pt
OVERLAY_MARGIN = 1.2  # 高亮框外扩（像素）


def dump_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def to_rects(rects, margin=OVERLAY_MARGIN):
    out = []
    for r in rects:
        out.append([
            round(max(0.0, r["x0"] - margin), 1),
            round(max(0.0, r["y0"] - margin), 1),
            round(r["x1"] + margin, 1),
            round(r["y1"] + margin, 1),
        ])
    return out


def build(data_dir: Path, out_dir: Path) -> None:
    db_path = data_dir / "app.db"
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row

    papers = [dict(r) for r in conn.execute(
        "SELECT id,filename,title,year,lang,pages,topics_json,parse_status,source FROM papers "
        "WHERE source='upload' ORDER BY id")]
    ids = [p["id"] for p in papers]
    qm = ",".join("?" for _ in ids)

    def _json(s, default):
        try:
            v = json.loads(s) if s else default
        except Exception:  # noqa: BLE001
            return default
        return v

    paper_out = []
    for p in papers:
        paper_out.append({
            "id": p["id"], "filename": p["filename"], "title": p["title"] or p["filename"],
            "year": p["year"], "lang": p["lang"], "pages": p["pages"],
            "topics": _json(p["topics_json"], []), "parse_status": p["parse_status"],
            "source": "upload",
            "year_cn": p["year"] or "年份未识别",
            "lang_cn": {"zh": "中文", "en": "英文"}.get(p["lang"], ""),
        })

    evidence = [dict(r) for r in conn.execute(
        "SELECT e.id,e.paper_id,e.page_id,e.page_no,e.dim,e.quote,e.char_start,e.char_end,"
        "e.cross_page,e.quality,pg.text_source FROM evidence e JOIN pages pg ON pg.id=e.page_id "
        f"WHERE e.paper_id IN ({qm}) ORDER BY e.id", ids)]
    ev_by_page: dict[int, list[dict]] = {}
    for e in evidence:
        ev_by_page.setdefault(e["page_id"], []).append(e)

    boxes_by_ev: dict[int, list[int]] = {}
    for r in conn.execute(
        "SELECT eb.evidence_id,eb.box_id FROM evidence_boxes eb JOIN evidence e ON e.id=eb.evidence_id "
        f"WHERE e.paper_id IN ({qm})", ids):
        boxes_by_ev.setdefault(r["evidence_id"], []).append(r["box_id"])

    pages = [dict(r) for r in conn.execute(
        "SELECT id,paper_id,page_no,text,text_source,journal_no,journal_conf,mean_conf,w,h,ocr_json FROM pages "
        f"WHERE paper_id IN ({qm}) AND text_source IN ('text','ocr') ORDER BY paper_id,page_no", ids)]

    # 证据数（清单展示用）
    ev_count: dict[int, int] = {}
    for e in evidence:
        ev_count[e["paper_id"]] = ev_count.get(e["paper_id"], 0) + 1
    for p in paper_out:
        p["evidence_count"] = ev_count.get(p["id"], 0)

    # 原文页：页图 + 本页证据 + 高亮坐标
    pages_out = out_dir / "pages"
    text_pages = 0
    ocr_pages = 0
    highlight_fail = 0
    for i, pg in enumerate(pages, 1):
        pdf_path = Path(next(r["file_path"] for r in conn.execute(
            "SELECT file_path FROM papers WHERE id=?", (pg["paper_id"],))))
        pdir = pages_out / str(pg["paper_id"])
        pdir.mkdir(parents=True, exist_ok=True)
        png = pdir / f"{pg['page_no']}.jpg"
        doc = fitz.open(pdf_path)
        try:
            pix = doc[pg["page_no"] - 1].get_pixmap(dpi=IMAGE_DPI)
            _img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
            _img.save(png, "JPEG", quality=JPEG_QUALITY, optimize=True, progressive=True)
        finally:
            doc.close()
        width_px, height_px = pix.width, pix.height

        page_ev = []
        boxes: list[dict] = []
        if pg["text_source"] == "ocr":
            ocr_pages += 1
            boxes = [dict(r) for r in conn.execute(
                "SELECT id,line_no,x0,y0,x1,y1 FROM page_boxes WHERE page_id=? ORDER BY line_no,x0", (pg["id"],))]
            bmap = {b["id"]: b for b in boxes}
            for e in ev_by_page.get(pg["id"], []):
                ids_ = boxes_by_ev.get(e["id"], [])
                rects = []
                for bid in ids_:
                    b = bmap.get(bid)
                    if not b:
                        continue
                    rects.append([round(b["x0"] * FONT_PX, 1), round(b["y0"] * FONT_PX, 1),
                                  round(b["x1"] * FONT_PX, 1), round(b["y1"] * FONT_PX, 1)])
                page_ev.append({"id": e["id"], "char_start": e["char_start"], "char_end": e["char_end"],
                                "box_ids": ids_, "rects": to_rects_px(rects)})
        else:
            text_pages += 1
            for e in ev_by_page.get(pg["id"], []):
                try:
                    rects = parsing.text_highlight_rects(str(pdf_path), pg["page_no"], pg["text"] or "",
                                                        e["char_start"], e["char_end"])
                except Exception:  # noqa: BLE001
                    highlight_fail += 1
                    rects = []
                px = [[r["x0"] * FONT_PX, r["y0"] * FONT_PX, r["x1"] * FONT_PX, r["y1"] * FONT_PX] for r in rects]
                page_ev.append({"id": e["id"], "char_start": e["char_start"], "char_end": e["char_end"],
                                "box_ids": [], "rects": to_rects_px(px)})
        dump_json(pdir / f"{pg['page_no']}.json", {
            "paper_id": pg["paper_id"], "page_no": pg["page_no"],
            "w": round(width_px, 2), "h": round(height_px, 2),
            "text_source": pg["text_source"],
            "journal_no": pg["journal_no"], "journal_conf": pg["journal_conf"],
            "mean_conf": pg["mean_conf"],
            "boxes": boxes,
            "evidence": page_ev,
        })
        if i % 50 == 0:
            print(f"  pages {i}/{len(pages)}", flush=True)

    dump_json(out_dir / "data" / "papers.json", {"papers": paper_out})
    evidence_out = []
    for e in evidence:
        evidence_out.append({
            "id": e["id"], "paper_id": e["paper_id"], "page_no": e["page_no"], "dim": e["dim"],
            "quote": e["quote"], "char_start": e["char_start"], "char_end": e["char_end"],
            "cross_page": bool(e["cross_page"]), "quality": e["quality"],
            "text_source": e["text_source"],
        })
    dump_json(out_dir / "data" / "evidence.json", {"evidence": evidence_out})

    gap_rows = [dict(r) for r in conn.execute(
        "SELECT id,topic,gtype,statement,status,primary_evidence_id,conflict_json,stale FROM gaps "
        "WHERE stale=0 AND status IN ('active','reference') ORDER BY id")]
    gap_ev_rows = [dict(r) for r in conn.execute(
        "SELECT ge.gap_id,ge.evidence_id,ge.role FROM gap_evidence ge WHERE ge.gap_id IN "
        "(SELECT id FROM gaps WHERE stale=0 AND status IN ('active','reference'))")]
    ev_index = {e["id"]: e for e in evidence}
    gaps_active, gaps_ref = [], []
    for g in gap_rows:
        evs = [ev_index[r["evidence_id"]] for r in gap_ev_rows
               if r["gap_id"] == g["id"] and r["evidence_id"] in ev_index]
        conflict = None
        if g["conflict_json"]:
            try:
                conflict = json.loads(g["conflict_json"])
            except Exception:  # noqa: BLE001
                conflict = None
        item = {
            "id": g["id"], "topic": g["topic"], "gtype": g["gtype"], "statement": g["statement"],
            "status": g["status"], "gtype_zh": {"conflict": "结论冲突", "uncovered": "未覆盖",
                                               "boundary": "边界未验证"}.get(g["gtype"], g["gtype"]),
            "conflict": conflict,
            "primary_evidence_id": g["primary_evidence_id"],
            "evidence": [{
                "id": e["id"], "paper_id": e["paper_id"], "page_no": e["page_no"], "dim": e["dim"],
                "quote": e["quote"], "paper_title": next(p["title"] for p in paper_out if p["id"] == e["paper_id"]),
                "role": next(r["role"] for r in gap_ev_rows
                             if r["gap_id"] == g["id"] and r["evidence_id"] == e["id"]),
            } for e in evs],
        }
        (gaps_active if g["status"] == "active" else gaps_ref).append(item)
    dump_json(out_dir / "data" / "gaps.json", {"gaps": gaps_active, "reference": gaps_ref})

    ideas = [dict(r) for r in conn.execute(
        "SELECT i.id,i.gap_id,i.question,i.hypothesis,i.data,i.method,i.novelty,i.risk FROM ideas i "
        "JOIN gaps g ON g.id=i.gap_id WHERE i.status='active' AND g.stale=0 AND g.status='active' ORDER BY i.id")]
    idea_ev = [dict(r) for r in conn.execute(
        "SELECT ie.idea_id,ie.evidence_id FROM idea_evidence ie ORDER BY ie.idea_id,ie.evidence_id")]
    ideas_out = []
    for it in ideas:
        ids_ = [r["evidence_id"] for r in idea_ev if r["idea_id"] == it["id"] and r["evidence_id"] in ev_index]
        gap_topic = next((g["topic"] for g in gaps_active if g["id"] == it["gap_id"]), "")
        ideas_out.append({
            **{k: it[k] for k in ("id", "gap_id", "question", "hypothesis", "data", "method", "novelty", "risk")},
            "status": "active", "gap_active": True, "gap_topic": gap_topic,
            "evidence": [{"id": ev_index[i]["id"], "paper_id": ev_index[i]["paper_id"],
                          "page_no": ev_index[i]["page_no"], "dim": ev_index[i]["dim"],
                          "quote": ev_index[i]["quote"],
                          "paper_title": next(p["title"] for p in paper_out if p["id"] == ev_index[i]["paper_id"])}
                         for i in ids_],
        })
    dump_json(out_dir / "data" / "ideas.json", {"ideas": ideas_out})

    conn.close()
    print(f"完成：papers {len(paper_out)}，evidence {len(evidence_out)}，"
          f"gaps {len(gaps_active)}/ref {len(gaps_ref)}，ideas {len(ideas_out)}，"
          f"pages {len(pages)}（text {text_pages} / ocr {ocr_pages}），"
          f"高亮计算失败 {highlight_fail}")


def to_rects_px(rects):
    return [[round(a, 1) for a in r] for r in rects]


def copy_assets(out_dir: Path) -> None:
    web = ROOT / "web"
    shutil.copy2(web / "style.css", out_dir / "style.css")
    shutil.copy2(Path(__file__).parent / "demo_api.js", out_dir / "demo_api.js")

    html = (web / "index.html").read_text(encoding="utf-8")
    html = (html.replace("/static/style.css", "style.css")
                .replace("/static/app.js", "demo_api.js\"></script><script src=\"demo.js")
                .replace("<body>", "<body>\n<div class=\"demo-banner\">静态演示版：展示 14 篇文献的预生成分析结果（证据 / 缺口 / 选题 / 原文高亮）；"
                                     "上传、解析与 OCR、真实分析、编辑与删除不可用。完整版在本机运行。页图仅用于学术演示，版权归原作者。</div>"))
    (out_dir / "index.html").write_text(html, encoding="utf-8")

    js = (web / "app.js").read_text(encoding="utf-8")
    js = js.replace("async function api(path, opts={}) {\n",
                    "async function api(path, opts={}) {\n  if (window.DEMO) return window.DEMO.api(path, opts);\n", 1)
    js = js.replace("img.src = `/api/papers/${paperId}/pages/${pageNo}/image`;",
                    "img.src = window.DEMO.pageImage(paperId, pageNo);")
    js = js.replace(
        '<a class="linkish" href="/api/papers/${paperId}/file" target="_blank" rel="noopener">打开原 PDF</a>',
        '<span class="src">静态演示不含原 PDF 下载</span>')
    js += """

/* ---------------- 静态 demo：禁用写操作入口 ---------------- */
if (window.DEMO) {
  ["#btnUpload", "#btnAnalyzeSelected", "#btnAnalyzeAll", "#btnTestset"].forEach(s => {
    const b = $(s); if (b) { b.disabled = true; b.title = "静态演示版不可用"; b.classList.add("demo-disabled"); }
  });
  // 文献卡：静态数据无 range 字段，只读展示元信息，打开第 1 页
  ST.papers.forEach(p => { p.range = [1, p.pages || 1]; });
  openPaperDrawer = async function (id) {
    const p = paperById(id); if (!p) return;
    setCurrent("paper", p);
    const [cls, txt] = paperStatus(p);
    $("#drawer").innerHTML = `<h3>文献详情</h3>
      <div class="name" style="font-weight:600;line-height:1.6">${esc(p.title || p.filename)}</div>
      <div class="src" style="margin-top:2px">${esc(p.filename)}</div>
      <dl class="kv" style="margin-top:10px">
        <dt>状态</dt><dd><span class="st ${cls}">${txt}</span></dd>
        <dt>年份</dt><dd>${esc(p.year_cn)}</dd>
        <dt>语言</dt><dd>${esc(p.lang_cn)}</dd>
        <dt>页数</dt><dd>${p.pages || "—"}</dd>
        <dt>主题</dt><dd>${(p.topics || []).map(esc).join("、") || "未识别"}</dd>
        <dt>证据</dt><dd>${p.evidence_count || 0} 条</dd>
      </dl>
      <div class="row" style="margin-top:8px"><button class="btn sm" data-read="${p.id}:1">打开第 1 页</button></div>
      <div class="note" style="font-size:12px">静态演示版：不支持调整页范围与删除。</div>`;
    wireRead($("#drawer"));
  };
  window.DEMO.api("/health").then(h => { $("#footModel").textContent = h.model; }).catch(() => {});
}
"""
    (out_dir / "demo.js").write_text(js, encoding="utf-8")

    css = (out_dir / "style.css").read_text(encoding="utf-8")
    css += """
.demo-banner{padding:8px 16px;background:#fff7e6;border-bottom:1px solid #f0d9a8;color:#7a5a12;font-size:12.5px}
.demo-disabled{opacity:.55;cursor:not-allowed}
.demo-disabled:hover{filter:none}
"""
    (out_dir / "style.css").write_text(css, encoding="utf-8")
    (out_dir / ".nojekyll").write_text("", encoding="utf-8")
    print("资源：index.html/style.css/demo.js/demo_api.js/.nojekyll 已生成")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True, help="MVP 数据目录（含 app.db 与 uploads/）")
    ap.add_argument("--out", required=True, help="输出目录")
    args = ap.parse_args()
    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    copy_assets(out_dir)
    build(Path(args.data).resolve(), out_dir)


if __name__ == "__main__":
    main()
