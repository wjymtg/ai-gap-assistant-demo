"""PyMuPDF 解析：元数据、页文本、页尺寸、页图渲染、期刊页码识别、文字层高亮框。

坐标基准约定（PRD §9）：pages.text 为原始文本；page_boxes 的 char_start/char_end
是行文本在该页 text 中的偏移。文字层页的 text 由 PyMuPDF «words» 按行拼接得到。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pymupdf as fitz
from PIL import Image

from . import config


class PdfFailure(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class ParsedPaper:
    pages: int
    title: str | None = None
    year: str | None = None
    lang: str | None = None
    meta_source: str | None = None
    journal: str | None = None
    page_data: list[dict[str, Any]] = field(default_factory=list)


_YEAR_FILE_RE = re.compile(r"(19[5-9]\d|20[0-4]\d)(?=[_\-.．\s]|$)")
_YEAR_META_RE = re.compile(r"(19[5-9]\d|20[0-4]\d)")
_CJK_RE = re.compile(r"[㐀-䶿一-鿿]")
_JOURNAL_NAME_YEAR_RE = re.compile(
    r"(?:^|\s|[*＊·•∙|])([一-鿿]{2,8}?)\s*[*＊·•∙]?\s*(?:19[5-9]\d|20[0-4]\d)\s*年\s*第?\s*\d+\s*[期卷]"
)
_PAGE_DOT_RE = re.compile(r"[·•∙]\s*[·•∙]?\s*(\d{1,4})")
_PAGE_CN_RE = re.compile(r"第\s*(\d{1,4})\s*页")


# ------------------------------------------------------------------ 基础
def open_pdf(path: str | Path) -> fitz.Document:
    try:
        doc = fitz.open(str(path))
    except Exception as exc:  # noqa: BLE001
        msg = str(exc).lower()
        if any(k in msg for k in ("encrypted", "password", "decrypt", "needs pass")):
            raise PdfFailure("encrypted", "文件已加密，需解密后再上传") from exc
        raise PdfFailure("invalid_file", "无法打开该文件：不是有效的 PDF 或文件已损坏") from exc
    if getattr(doc, "needs_pass", False):
        doc.close()
        raise PdfFailure("encrypted", "文件已加密，需解密后再上传")
    if doc.page_count <= 0:
        doc.close()
        raise PdfFailure("invalid_file", "该 PDF 没有页面")
    return doc


def check_limits(path: str | Path, doc: fitz.Document) -> None:
    size_mb = Path(path).stat().st_size / (1024 * 1024)
    if size_mb > config.MAX_PDF_MB:
        raise PdfFailure("over_limit", f"文件超过 {config.MAX_PDF_MB} MB 上限")
    if doc.page_count > config.MAX_PDF_PAGES:
        raise PdfFailure("over_limit", f"文件超过 {config.MAX_PDF_PAGES} 页上限")


# ------------------------------------------------------------------ 文字层
def page_words(page: fitz.Page) -> tuple[str, list[dict[str, Any]], float, float]:
    """按行拼接文字层，返回 (text, line_boxes, width, height)。"""
    words = page.get_text("words")
    lines: dict[tuple[int, int], list[tuple]] = {}
    for w in words:
        if not w[4]:
            continue
        key = (int(w[5]), int(w[6]))
        lines.setdefault(key, []).append(w)
    sorted_lines = sorted(
        lines.values(), key=lambda ws: (round(min(x[1] for x in ws), 1), min(x[0] for x in ws))
    )
    buf: list[str] = []
    boxes: list[dict[str, Any]] = []
    for ws in sorted_lines:
        ws.sort(key=lambda x: x[0])
        segs: list[str] = []
        for k, w in enumerate(ws):
            if k > 0:
                prev = ws[k - 1]
                gap = w[0] - prev[2]
                prev_word = segs[-1] if segs else ""
                need_space = gap > max(2.0, (prev[3] - prev[1]) * 0.25) or (
                    re.search(r"[A-Za-z0-9]$", prev_word) and re.match(r"[A-Za-z0-9]", w[4])
                )
                if need_space and prev_word and not prev_word.endswith(" "):
                    segs.append(" ")
            segs.append(w[4])
        text = "".join(segs)
        if not text.strip():
            continue
        buf.append(text)
        boxes.append(
            {
                "line_no": len(boxes),
                "text": text,
                "char_start": 0,
                "char_end": 0,
                "x0": min(x[0] for x in ws),
                "y0": min(x[1] for x in ws),
                "x1": max(x[2] for x in ws),
                "y1": max(x[3] for x in ws),
                "conf": 1.0,
            }
        )
    full = "\n".join(buf)
    return full, _rebuild_offsets(full, boxes), float(page.rect.width), float(page.rect.height)


def _rebuild_offsets(full: str, boxes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    pos = 0
    for b in boxes:
        idx = full.find(b["text"], pos)
        if idx < 0:
            idx = pos
        b["char_start"] = idx
        b["char_end"] = idx + len(b["text"])
        pos = b["char_end"]
    return boxes


# ------------------------------------------------------------------ 页眉/页脚
def _body_region(page: fitz.Page) -> dict[str, float] | None:
    """版心范围：优先取「跨页高、文字多」的块包围盒；否则按页高比例。"""
    try:
        blocks = [b for b in page.get_text("blocks") if (b[4] or "").strip()]
    except Exception:  # noqa: BLE001
        blocks = []
    h = page.rect.height
    body = [b for b in blocks if b[1] < h * 0.25 and b[3] > h * 0.75 and len(b[4].strip()) >= 40]
    if not body:
        body = [b for b in blocks if h * 0.2 < b[1] < h * 0.7 and len(b[4].strip()) >= 40]
    if not body:
        return None
    return {"top": min(b[1] for b in body), "bottom": h - max(b[3] for b in body)}


def _band_lines(page: fitz.Page, top: bool) -> list[str]:
    region = _body_region(page)
    h = page.rect.height
    if region:
        lo = 0.0 if top else h - region["bottom"] - 5.0
        hi = region["top"] + 5.0 if top else h
    else:
        lo, hi = (0.0, h * 0.14) if top else (h * 0.86, h)
    ws = []
    for w in page.get_text("words"):
        if not w[4]:
            continue
        yc = (w[1] + w[3]) / 2
        if lo <= yc <= hi:
            ws.append(w)
    if not ws:
        return []
    ws.sort(key=lambda x: (round(x[1], 1), x[0]))
    lines: list[list[tuple]] = []
    for w in ws:
        placed = False
        for ln in lines:
            overlap = min(w[3], ln[-1][3]) - max(w[1], ln[-1][1])
            if overlap > 0.4 * max(1e-6, w[3] - w[1]):
                ln.append(w)
                placed = True
                break
        if not placed:
            lines.append([w])
    out: list[str] = []
    for ln in lines:
        ln.sort(key=lambda x: x[0])
        segs: list[str] = []
        prev = None
        for w in ln:
            if prev is not None and w[0] - prev[2] > 2.0:
                segs.append(" ")
            segs.append(w[4])
            prev = w
        t = "".join(segs).strip()
        if t:
            out.append(t)
    return out


def _journal_name(lines: list[str], full_region: bool = True) -> str | None:
    m = _JOURNAL_NAME_YEAR_RE.search(" ".join(lines))
    if m:
        name = re.sub(r"[·•∙*＊\s]+", "", m.group(1))
        name = re.sub(r"^(?:19[5-9]\d|20[0-4]\d)", "", name)
        if len(name) >= 2:
            return name
    # 刊名常独占一行（财经研究、世界经济、劳动经济研究…），优先同行含卷期信息的行
    if full_region:
        for t in lines:
            m2 = re.search(r"[期卷]\s*[*·•∙]?\s*([一-鿿]{2,8})\s*(?:Vol\.|[A-Za-z]|$)", t)
            if m2:
                return m2.group(1)
        if any("卷" in t or "期" in t for t in lines):
            for t in lines[:8]:
                if _SKIP_BAND_RE.search(t) or len(t) > 20:
                    continue
                t2 = re.sub(r"[·•∙*＊\s]+", "", t).strip("《》")
                if re.fullmatch(r"[一-鿿]{2,8}", t2) and not re.search(r"(年第|卷第|期|卷)", t2):
                    return t2
    return None


def _band_region_for(page: fitz.Page, path: str | Path | None, page_no: int) -> dict[str, float] | None:
    return None


def _reference_region(path: str | Path) -> dict[str, float] | None:
    """首页版式常与正文页不同：取第 2–4 页中最「填满版心」的块作为页眉/页脚判定基准。"""
    doc = open_pdf(path)
    try:
        regions = []
        for i in range(1, min(4, doc.page_count)):
            r = _body_region(doc[i])
            if r:
                regions.append(r)
        if not regions:
            return None
        regions.sort(key=lambda r: r["top"] + r["bottom"], reverse=True)
        return regions[len(regions) // 2]
    finally:
        doc.close()


def _band_lines(page: fitz.Page, top: bool, region: dict[str, float] | None = None) -> list[str]:
    h = page.rect.height
    if region:
        lo = 0.0 if top else h - region["bottom"] - 5.0
        hi = region["top"] + 5.0 if top else h
    else:
        # 期刊页眉/页脚判定：固定比例比块包围盒更稳（首页版式差异大）
        lo, hi = (0.0, h * 0.16) if top else (h * 0.84, h)
    ws = []
    for w in page.get_text("words"):
        if not w[4]:
            continue
        yc = (w[1] + w[3]) / 2
        if lo <= yc <= hi:
            ws.append(w)
    if not ws:
        return []
    ws.sort(key=lambda x: (round(x[1], 1), x[0]))
    lines: list[list[tuple]] = []
    for w in ws:
        placed = False
        for ln in lines:
            overlap = min(w[3], ln[-1][3]) - max(w[1], ln[-1][1])
            if overlap > 0.4 * max(1e-6, w[3] - w[1]):
                ln.append(w)
                placed = True
                break
        if not placed:
            lines.append([w])
    out: list[str] = []
    for ln in lines:
        ln.sort(key=lambda x: x[0])
        segs: list[str] = []
        prev = None
        for w in ln:
            if prev is not None and w[0] - prev[2] > 2.0:
                segs.append(" ")
            segs.append(w[4])
            prev = w
        t = "".join(segs).strip()
        if t:
            out.append(t)
    return out


_BOOK_TITLE_RE = re.compile(r"《([一-鿿]{2,20})》")
_SKIP_BAND_RE = re.compile(r"(收稿日期|基金项目|作者简介|作者感谢|通讯作者|电子邮箱|致谢|感谢|资助|doi|http|作者：|作者单位|文责自负|基金|阶段性成果|本文为|项目编号)")


def detect_journal(page: fitz.Page, region: dict[str, float] | None = None) -> tuple[str | None, str | None, float, bool]:
    """返回 (期刊名, 期刊页码, 置信度, 是否有卷期标识)。页码只认期刊印刷页码。"""
    top = _band_lines(page, True, region)
    bottom = _band_lines(page, False, region)
    name = _journal_name(top + bottom)
    has_issue = any(re.search(r"(?:第\s*\d+\s*[卷期]|\d{4}\s*年\s*第?\s*\d+\s*期|\bVol\.?\s*\d+)", t) for t in top + bottom)
    jno = None
    conf = 0.0
    for t in top + bottom:
        if _SKIP_BAND_RE.search(t):
            continue
        m = _PAGE_DOT_RE.search(t)
        if m and 1 <= int(m.group(1)) <= 9999:
            tail = t[m.end():]
            if re.match(r"\s*(期|卷)", tail):
                continue
            jno, conf = m.group(1), (0.9 if name else 0.8)
            break
    if not jno:
        for t in top + bottom:
            if _SKIP_BAND_RE.search(t) or re.search(r"(19[5-9]\d|20[0-4]\d)", t):
                continue
            m = _PAGE_CN_RE.search(t)
            if m and 1 <= int(m.group(1)) <= 9999:
                jno, conf = m.group(1), (0.9 if name else 0.8)
                break
    if not jno and bottom:
        # 页脚孤立数字（如 A3 的「52」）；仅在有卷期标识时采用，避免把 WP 的 PDF 页序号当期刊页
        for t in bottom:
            if re.fullmatch(r"\d{1,4}", t.strip()):
                jno, conf = t.strip(), (0.9 if name else 0.7)
                break
    return name, jno, conf, has_issue


# ------------------------------------------------------------------ 标题/年份/语言
def _good_title(t: str) -> bool:
    t = (t or "").strip()
    if len(t) < 4 or len(t) > 120:
        return False
    if re.search(r"\.(tmp|docx?|pdf|indd|tex)$", t, re.I):
        return False
    allowed = len(
        re.findall(r"[一-鿿A-Za-z0-9\s，。：:；;、（）()《》“”‘’\-—–,.?!？!·|]", t)
    )
    return allowed / max(1, len(t)) >= 0.80


def title_from_filename(stem: str) -> str:
    s = re.sub(r"^[A-Za-z]+\d*[_\-\s]+", "", stem)
    s = re.sub(r"[_\-]?(?:19[5-9]\d|20[0-4]\d)$", "", s).strip()
    parts = [x for x in re.split(r"[_]+", s) if x]
    if not parts:
        return stem
    cand = parts[-1]
    return cand if len(cand) >= 4 else s


def _first_page_title(page: fitz.Page) -> str | None:
    """首页标题：页面中上部最大字号行，向下合并同字号/副标题行。"""
    try:
        d = page.get_text("dict")
    except Exception:  # noqa: BLE001
        return None
    h = page.rect.height
    cands: list[tuple[float, float, str]] = []
    for blk in d.get("blocks", []):
        for ln in blk.get("lines", []):
            text = "".join(s.get("text", "") for s in ln.get("spans", [])).strip()
            if not text or len(text) > 100:
                continue
            y0, y1 = ln["bbox"][1], ln["bbox"][3]
            if y1 > h * 0.60 or y0 < h * 0.05:
                continue
            sizes = [s.get("size", 0) for s in ln.get("spans", []) if len((s.get("text") or "").strip()) >= 2]
            size = max(sizes) if sizes else max((s.get("size", 0) for s in ln.get("spans", [])), default=0.0)
            if size < 12:
                continue
            if re.search(r"(摘\s*要|Abstract|关键词|Key\s*words|作者简介|中图|文献标识|JEL|Working Paper|NBER|DOI|ISSN)", text, re.I):
                continue
            if re.fullmatch(r"[一-鿿]{1,4}([、，,\s]+[一-鿿]{1,4}){1,4}\*?", text):
                continue
            cands.append((size, y0, text))
    if not cands:
        return None
    cands.sort(key=lambda c: (-c[0], c[1]))
    size, y0, first = cands[0]
    parts = [first]
    last_y = y0
    for s2, y2, t2 in sorted(cands[1:], key=lambda c: c[1]):
        if y2 <= last_y:
            continue
        if y2 - last_y > 42:
            continue
        sub = bool(re.match(r"^[−—–\-]", t2))
        if s2 >= size * 0.75 or sub:
            parts.append(t2)
            last_y = y2
        if len(parts) >= 3:
            break
    text = "".join(parts).strip()
    text = re.sub(r"[∗*]+$", "", text).strip()
    return text if len(text) <= 120 and _good_title(text) else None


def guess_meta(
    path: str | Path, doc: fitz.Document, first_text: str
) -> tuple[str | None, str | None, str | None, str | None]:
    """元数据：首页最大字号标题 → PDF 元数据 → 文件名。"""
    md = doc.metadata or {}
    filename = Path(path).stem
    title = None
    source = None
    try:
        title = _first_page_title(doc[0])
    except Exception:  # noqa: BLE001
        title = None
    if title:
        source = "first_page"
    if not title:
        meta_title = (md.get("title") or "").strip()
        if _good_title(meta_title):
            title, source = meta_title, "metadata"
    if not title:
        title, source = title_from_filename(filename), "filename"
    year = None
    m = _YEAR_FILE_RE.search(filename)
    if m:
        year = m.group(1)
    else:
        m = _YEAR_META_RE.search(str(md.get("creationDate") or "")[:8]) or _YEAR_META_RE.search(first_text[:500])
        if m:
            year = m.group(1)
    cjk_first = len(_CJK_RE.findall(first_text[:3000])) + (20 if _CJK_RE.search(filename) else 0)
    latin = len(re.findall(r"[A-Za-z]+", first_text[:3000])) + len(re.findall(r"[A-Za-z]+", filename))
    lang = "zh" if cjk_first >= latin else "en"
    return title, year, lang, source


# ------------------------------------------------------------------ 主页
def parse_text_paper(path: str | Path, doc: fitz.Document) -> ParsedPaper:
    page_start = 1
    page_end = doc.page_count
    pages: list[dict[str, Any]] = []
    journal_names: list[str | None] = []
    first_text = ""
    first_has_issue = False
    for i in range(page_start - 1, page_end):
        page = doc[i]
        text, boxes, w, h = page_words(page)
        if i == page_start - 1:
            first_text = text
        region = _band_region_for(page, path, i + 1)
        name, jno, conf, has_issue = detect_journal(page, region)
        journal_names.append(name)
        if i == page_start - 1:
            first_has_issue = has_issue
        pages.append(
            {
                "page_no": i + 1,
                "text": text,
                "text_source": "text" if len(text.strip()) >= config.TEXT_PAGE_MIN_CHARS else "none",
                "w": w,
                "h": h,
                "journal_no": jno,
                "journal_conf": conf,
                "_jp_name": name,
                "boxes": boxes,
            }
        )
    # 期刊名候选频率从高到低，取第一个通过「页码连续」校验的
    counts: dict[str, int] = {}
    for n in journal_names:
        if n:
            counts[n] = counts.get(n, 0) + 1
    journal = None
    for cand_name in sorted(counts, key=counts.get, reverse=True):
        cand = [(d["page_no"], int(d["journal_no"])) for d in pages if d.get("journal_no") and d.get("_jp_name") == cand_name]
        pairs = [(b[0] - a[0], b[1] - a[1]) for a, b in zip(cand, cand[1:])]
        if not pairs or sum(1 for dp, dj in pairs if dp == dj) / len(pairs) >= 0.7:
            journal = cand_name
            break
    any_issue = first_has_issue or any(d.get("journal_issue") for d in pages)
    if not journal and not any_issue:
        for d in pages:
            d["journal_no"] = None
            d["journal_conf"] = 0.0
    else:
        cand = [(d["page_no"], int(d["journal_no"])) for d in pages if d.get("journal_no")]
        pairs = [(b[0] - a[0], b[1] - a[1]) for a, b in zip(cand, cand[1:])]
        sequential = (not pairs) or sum(1 for dp, dj in pairs if dp == dj) / len(pairs) >= 0.7
        for d in pages:
            if d.get("journal_no") and not sequential:
                d["journal_no"] = None
                d["journal_conf"] = 0.0
            elif d.get("journal_no"):
                d["journal_conf"] = max(0.7, float(d.get("journal_conf") or 0))
    title, year, lang, msource = guess_meta(path, doc, first_text)
    return ParsedPaper(doc.page_count, title, year, lang, msource, journal, pages)


# ------------------------------------------------------------------ 渲染/高亮
def render_page_png(path: str | Path, sha256: str, page_no: int, dpi: int | None = None) -> tuple[Path, float, float]:
    cache = config.page_cache_path(sha256, page_no)
    doc = open_pdf(path)
    try:
        page = doc[page_no - 1]
        w, h = float(page.rect.width), float(page.rect.height)
        if not cache.exists() or cache.stat().st_size == 0:
            pix = page.get_pixmap(dpi=dpi or 144, alpha=False)
            pix.save(str(cache))
        return cache, w, h
    finally:
        doc.close()


def render_page_np(path: str | Path, page_no: int, dpi: int):
    import numpy as np

    doc = open_pdf(path)
    try:
        page = doc[page_no - 1]
        pix = page.get_pixmap(dpi=dpi, alpha=False)
        iw, ih = pix.width, pix.height
        arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(ih, iw, pix.n)
        if pix.n == 3:
            arr = arr[:, :, ::-1]  # RGB -> BGR
        # 统一到 150 DPI 基准（与 RapidOCR 默认限制同倍率），坐标按实际像素宽高换算回页面 pt
        height = min(ih, 2200)
        if height < ih:
            scale = height / ih
            nw = max(1, int(round(iw * scale)))
            img = Image.fromarray(arr)
            img = img.resize((nw, height), Image.LANCZOS)
            arr = np.array(img)
        return np.ascontiguousarray(arr), page.rect.width, page.rect.height
    finally:
        doc.close()


def text_highlight_rects(
    path: str | Path, page_no: int, page_text: str, start: int, end: int
) -> list[dict[str, float]]:
    """文字层页：char 区间 → 词框，合并同行矩形，返回归一化坐标。"""
    doc = open_pdf(path)
    try:
        page = doc[page_no - 1]
        w, h = float(page.rect.width), float(page.rect.height)
        words = sorted(page.get_text("words"), key=lambda x: (round(x[1], 1), x[0]))
        rects: list[tuple[float, float, float, float]] = []
        cursor = 0
        for wd in words:
            word = wd[4]
            if not word:
                continue
            idx = page_text.find(word, cursor)
            if idx < 0:
                idx = page_text.find(word)
            if idx < 0:
                continue
            ws, we = idx, idx + len(word)
            cursor = max(cursor, we)
            if we <= start or ws >= end:
                continue
            rects.append((wd[0], wd[1], wd[2], wd[3]))
        # 合并同一行相邻矩形
        merged: list[list[float]] = []
        for r in sorted(rects, key=lambda x: (round(x[1], 1), x[0])):
            if merged:
                m = merged[-1]
                voverlap = min(m[3], r[3]) - max(m[1], r[1])
                if voverlap > 0.5 * max(1e-6, min(m[3] - m[1], r[3] - r[1])) and r[0] - m[2] < 10:
                    m[2] = max(m[2], r[2])
                    m[3] = max(m[3], r[3])
                    m[1] = min(m[1], r[1])
                    continue
            merged.append([r[0], r[1], r[2], r[3]])
        return [
            {"x0": x0 / w, "y0": y0 / h, "x1": x1 / w, "y1": y1 / h}
            for x0, y0, x1, y1 in merged
        ]
    finally:
        doc.close()
