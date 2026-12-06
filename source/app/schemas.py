"""结构化输出 schema、文本规范化与引句校验（PRD §6.2 / §10 / D4 / D12）。"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from difflib import SequenceMatcher
from typing import Any, Iterable

DIMS = ["研究问题", "数据来源", "样本", "方法", "核心结论", "局限", "边界条件"]
DIM_SET = set(DIMS)
GTYPES = {"uncovered": "未覆盖", "conflict": "结论冲突", "boundary": "边界未验证"}
IDEA_FIELDS = ["question", "hypothesis", "data", "method", "novelty", "risk"]

_CJK_RE = re.compile(r"[㐀-䶿一-鿿]")


def has_cjk(s: str) -> bool:
    return bool(_CJK_RE.search(s or ""))


def cjk_count(s: str) -> int:
    return len(_CJK_RE.findall(s or ""))


def normalize_with_map(text: str) -> tuple[str, list[int]]:
    """NFKC + 小写 + 去空白，保留「规范化字符 → 原文索引」映射。"""
    out: list[str] = []
    imap: list[int] = []
    for i, ch in enumerate(text or ""):
        norm = unicodedata.normalize("NFKC", ch).lower()
        if not norm or norm.isspace() or norm in ("​", "﻿"):
            continue
        for nch in norm:
            out.append(nch)
            imap.append(i)
    return "".join(out), imap


def normalize(text: str) -> str:
    return normalize_with_map(text)[0]


def _map_span(imap: list[int], norm_start: int, norm_end: int, orig_len: int) -> tuple[int, int]:
    if not imap or norm_start >= len(imap):
        return 0, 0
    start = imap[norm_start]
    end = imap[min(norm_end, len(imap)) - 1] + 1 if norm_end > norm_start else start + 1
    return max(0, start), min(orig_len, max(start + 1, end))


def find_exact_span(page_text: str, quote: str) -> tuple[int, int] | None:
    """文本页：规范化后精确子串；返回原文 char_start/char_end。"""
    pnorm, imap = normalize_with_map(page_text)
    qnorm = normalize(quote)
    if not qnorm:
        return None
    pos = pnorm.find(qnorm)
    if pos < 0:
        # 容忍模型把中文引号/省略号换成 ASCII 的极小差异：仅当规范化后再去标点可匹配时，
        # 仍要求长度一致，避免误收。
        p2 = re.sub(r"[\s\"'“”‘’…—–\-·.,，。；;：:！!？?（）()《》<>\[\]【】]", "", pnorm)
        q2 = re.sub(r"[\s\"'“”‘’…—–\-·.,，。；;：:！!？?（）()《》<>\[\]【】]", "", qnorm)
        if q2 and q2 in p2:
            # 二次匹配无法可靠映射回原文，按不匹配处理（文本页误收 0 优先）
            return None
        return None
    return _map_span(imap, pos, pos + len(qnorm), len(page_text))


# 常见形近 OCR 混字（保守、零长度映射）：仅用于相似度比对，不改原文、不改落库引句
_FOLD_GROUPS = [
    "一—–-", "人入", "已巳己", "未末", "垒垄", "履产", "酒业", "距差", "余全",
    "（(", "）)", "，,", "。.", "；;", "：:", "０0", "１1", "２2", "３3", "４4",
    "５5", "６6", "７7", "８8", "９9",
]
_FOLD_MAP: dict[str, str] = {}
for _g in _FOLD_GROUPS:
    for _ch in _g:
        _FOLD_MAP[_ch] = _g[0]


def _fold(s: str) -> str:
    return "".join(_FOLD_MAP.get(ch, ch) for ch in s)


def two_gram_f1(a: str, b: str) -> float:
    na, nb = _fold(normalize(a)), _fold(normalize(b))
    if len(na) < 2 or len(nb) < 2:
        return 1.0 if na == nb and na else 0.0
    ca = Counter(na[i : i + 2] for i in range(len(na) - 1))
    cb = Counter(nb[i : i + 2] for i in range(len(nb) - 1))
    inter = sum((ca & cb).values())
    if inter == 0:
        return 0.0
    precision = inter / max(1, sum(cb.values()))
    recall = inter / max(1, sum(ca.values()))
    return 2 * precision * recall / max(1e-9, precision + recall)


def aligned_f1(page_text: str, quote: str) -> float:
    """OCR 页相似度：先按相同长度窗口对齐到最相近的一段，再算 2-gram F1。

    OCR 页文本长（整页），LLM 引句只是其中一段；直接用整页文本算 F1 会把好引句误判为不匹配。
    对齐窗口：引句规范化长度 ±40%；若整页精确子串存在，直接返回 1.0。
    """
    nt, nq = normalize(page_text), normalize(quote)
    if not nq:
        return 0.0
    if nq in nt:
        return 1.0
    Lq = len(nq)
    lo, hi = max(2, int(Lq * 0.6)), min(len(nt), int(Lq * 1.4))
    if hi - lo < 2 or len(nt) < 2:
        return two_gram_f1(page_text, quote)
    best = 0.0
    for size in {lo, hi, Lq}:
        if size < 2 or size > len(nt):
            continue
        for s in range(0, len(nt) - size + 1, max(1, size // 4)):
            f = two_gram_f1(nt[s : s + size], nq)
            if f > best:
                best = f
                if best >= 0.999:
                    return best
    return best


def ocr_length_ok(quote: str) -> bool:
    return cjk_count(quote) >= 15 or len(normalize(quote)) >= 30


def _best_span(page_text: str, quote: str) -> tuple[int, int]:
    """OCR 模糊匹配时给出近似原文区间（用于落库与行框回退）。"""
    pnorm, imap = normalize_with_map(page_text)
    qnorm = normalize(quote)
    if not pnorm or not qnorm:
        return 0, 0
    m = SequenceMatcher(None, pnorm, qnorm, autojunk=False).find_longest_match(
        0, len(pnorm), 0, len(qnorm)
    )
    if m.size <= 0:
        return 0, 0
    start, end = _map_span(imap, m.a, m.a + m.size, len(page_text))
    return start, end


def _concat_pages(pages: list[dict[str, Any]]) -> tuple[str, list[tuple[int, int, int]]]:
    """拼接页文本（不加分隔符），返回 [原文起点, 原文终点, 页序号]。"""
    buf: list[str] = []
    spans: list[tuple[int, int, int]] = []
    cursor = 0
    for idx, p in enumerate(pages):
        t = p.get("text") or ""
        buf.append(t)
        spans.append((cursor, cursor + len(t), idx))
        cursor += len(t)
    return "".join(buf), spans


def _locate_in_concat(concat: str, spans: list[tuple[int, int, int]], quote: str) -> tuple[int, int, int] | None:
    span = find_exact_span(concat, quote)
    if not span:
        return None
    s, e = span
    start_idx = None
    for a, b, idx in spans:
        if a <= s < b:
            start_idx = idx
            break
    if start_idx is None:
        return None
    return start_idx, s - spans[start_idx][0], e - spans[start_idx][0]


def _hamming_window_span(page_text: str, quote: str, max_diff: int = 1) -> tuple[int, int] | None:
    """在规范化文本中找与引句等长、字符差异 ≤ max_diff 的连续窗口。

    用于 OCR 引句的近似逐字校验：容忍 OCR 级个别字符差异，但拒绝被替换
    两个及以上字符的「伪引句」。返回原文坐标（用于高亮）。
    """
    pnorm, imap = normalize_with_map(page_text)
    qnorm = normalize(quote)
    if not pnorm or not qnorm or len(qnorm) > len(pnorm):
        return None
    L = len(qnorm)
    for s in range(0, len(pnorm) - L + 1):
        diff = 0
        for k in range(L):
            if pnorm[s + k] != qnorm[k]:
                diff += 1
                if diff > max_diff:
                    break
        if diff <= max_diff:
            a, b = _map_span(imap, s, s + L, len(page_text))
            return a, b
    return None


def _ocr_quote_span(page: dict[str, Any], quote: str) -> tuple[int, int] | None:
    """OCR 页引句定位：优先规范化精确子串，其次容忍 1 个字符差异的等长窗口。"""
    texts = [page.get("match_text"), page.get("reading_text"), page.get("visual_text"), page.get("text")]
    for t in texts:
        if t:
            span = find_exact_span(t, quote)
            if span:
                return span
    for t in texts:
        if t:
            span = _hamming_window_span(t, quote, max_diff=1)
            if span:
                return span
    return None


def match_quote(pages: list[dict[str, Any]], quote: str, hint_page: int | None = None) -> dict[str, Any] | None:
    """在给定页集合中校验引句并定位。

    pages: [{page_no,text,text_source,mean_conf}]
    返回 {page_index,page_no,char_start,char_end,cross_page,match,similarity}
    文本页要求规范化精确子串；OCR 页要求 2-gram F1 ≥0.90、长度达标，且
    引句能在页面文本中精确命中或仅差 1 个字符；跨页按两页拼接。
    """
    if not quote or not pages:
        return None
    ordered = sorted(pages, key=lambda p: p["page_no"])
    if hint_page:
        ordered = sorted(ordered, key=lambda p: 0 if p["page_no"] == hint_page else 1)

    # 1) 单页精确 / OCR 相似
    ocr_candidates: list[tuple[float, dict[str, Any]]] = []
    for i, p in enumerate(ordered):
        text = p.get("text") or ""
        if (p.get("text_source") or "none") == "text":
            span = find_exact_span(text, quote)
            if span:
                return {
                    "page_index": i,
                    "page_no": p["page_no"],
                    "char_start": span[0],
                    "char_end": span[1],
                    "cross_page": False,
                    "match": "exact",
                    "similarity": 1.0,
                }
        elif (p.get("text_source") or "none") == "ocr":
            f1 = max(two_gram_f1(text, quote),
                     two_gram_f1(p.get("match_text") or "", quote),
                     aligned_f1(text, quote),
                     aligned_f1(p.get("match_text") or "", quote),
                     aligned_f1(p.get("reading_text") or "", quote))
            if f1 >= 0.90 and ocr_length_ok(quote):
                span = _ocr_quote_span(p, quote)
                if not span:
                    continue
                ocr_candidates.append(
                    (
                        f1,
                        {
                            "page_index": i,
                            "page_no": p["page_no"],
                            "char_start": span[0],
                            "char_end": span[1],
                            "cross_page": False,
                            "match": "ocr_f1",
                            "similarity": f1,
                        },
                    )
                )
    if ocr_candidates:
        ocr_candidates.sort(key=lambda x: -x[0])
        return ocr_candidates[0][1]

    # 2) 跨页：两页拼接后比对（优先文本页精确，其次 OCR F1）
    by_no = {p["page_no"]: p for p in pages}
    for i, p in enumerate(ordered[:-1]):
        nxt = by_no.get(p["page_no"] + 1)
        if not nxt:
            continue
        pair = [p, nxt]
        if (p.get("text_source") or "none") == "text" and (nxt.get("text_source") or "none") == "text":
            concat, spans = _concat_pages(pair)
            loc = _locate_in_concat(concat, spans, quote)
            if loc and loc[1] < len(p.get("text") or "") and loc[2] > 0:
                idx, cs, ce = loc
                real_idx = i + idx
                return {
                    "page_index": real_idx,
                    "page_no": pair[idx]["page_no"],
                    "char_start": cs,
                    "char_end": ce,
                    "cross_page": bool(ce > len(pair[idx].get("text") or "")),
                    "match": "exact_cross",
                    "similarity": 1.0,
                }
        elif (p.get("text_source") or "none") == "ocr" or (nxt.get("text_source") or "none") == "ocr":
            concat = (p.get("text") or "") + (nxt.get("text") or "")
            concat2 = (p.get("match_text") or p.get("text") or "") + (nxt.get("match_text") or nxt.get("text") or "")
            f1 = max(two_gram_f1(concat, quote), two_gram_f1(concat2, quote))
            near = find_exact_span(concat, quote) or find_exact_span(concat2, quote) \
                or _hamming_window_span(concat, quote) or _hamming_window_span(concat2, quote)
            if f1 >= 0.90 and ocr_length_ok(quote) and near:
                return {
                    "page_index": i,
                    "page_no": p["page_no"],
                    "char_start": 0,
                    "char_end": len(concat),
                    "cross_page": True,
                    "match": "ocr_cross",
                    "similarity": f1,
                }
    return None


def map_ocr_boxes(boxes: Iterable[dict[str, Any]], quote: str) -> list[int]:
    """D12：引句 → 行框映射（按阅读顺序做对齐，支持跨行引句）。

    把行框按 (line_no, x0) 拼成行文本，逐行规范化后与引句做对齐匹配：
    - 短行（≤24 字）必须整体出现在引句中，避免匹配到引句以外的短行；
    - 长行要求被引句覆盖 ≥60% 且命中块 ≥6 字；
    - 对齐得分低于阈值（引句 6 折）即停止，引句之后的后续行不纳入。
    """
    qn = normalize(quote)
    if not qn:
        return []
    rows: list[tuple[int, str, list[int]]] = []
    cur_key: Any = None
    for b in sorted(boxes, key=lambda x: (x.get("line_no", 0), x.get("x0", 0))):
        bn = normalize(b.get("text") or "")
        if not bn:
            continue
        k = b.get("line_no", 0)
        if rows and k == cur_key:
            rows[-1] = (rows[-1][0], rows[-1][1] + bn, rows[-1][2] + [int(b["id"])])
        else:
            rows.append((k, bn, [int(b["id"])]))
            cur_key = k
    T = "".join(r[1] for r in rows)
    if len(T) < 2:
        return []
    sm = SequenceMatcher(None, T, qn, autojunk=False)
    blocks = [m for m in sm.get_matching_blocks() if m.size > 0]
    if not blocks:
        return []
    # 锚点：最长的严格递增命中块（长度 ≥6），只覆盖该块前后相邻行，
    # 避免引句前/后的重复行被误配。
    anchor = None
    for a in sorted([m for m in blocks if m.size >= 6], key=lambda m: -m.size):
        qpos = a.b
        ok = all(not (p.a >= a.a and p.b < qpos) for p in blocks if p is not a)
        if ok:
            anchor = a
            break
    out: list[int] = []
    covered_short: dict[int, bool] = {r[0]: (len(r[1]) <= 24) for r in rows}
    if anchor is not None:
        a_start, a_end = anchor.a, anchor.a + anchor.size
        q_start, q_end = anchor.b, anchor.b + anchor.size
        first_idx = last_idx = None
        pos = 0
        for idx, (key, rn, ids) in enumerate(rows):
            rs, re_ = pos, pos + len(rn)
            pos = re_
            overlap = max(0, min(a_end, re_) - max(a_start, rs))
            if overlap > 0:
                if first_idx is None:
                    first_idx = idx
                last_idx = idx
        if first_idx is None:
            return []
        # 短引句（≤12 字）可能整句落在短行内，无需相邻行
        lo = max(0, first_idx - 1) if q_start < 6 else first_idx
        hi = min(len(rows) - 1, last_idx + 1) if (len(qn) - q_end) < 6 else last_idx
        for idx in range(lo, hi + 1):
            _, rn, ids = rows[idx]
            # 相邻行须有与引句对应的命中块，否则不纳入
            if idx != first_idx and idx != last_idx:
                rs = sum(len(r[1]) for r in rows[:idx])
                re_ = rs + len(rn)
                if not any(max(0, min(m.a + m.size, re_) - max(m.a, rs)) > 0 for m in blocks):
                    continue
            if covered_short.get(rows[idx][0]) and len(rn) > q_end - q_start and idx not in (first_idx, last_idx):
                continue
            for bid in ids:
                if bid not in out:
                    out.append(bid)
        return out
    # 无足够长锚点时退回逐块覆盖（短引句）
    need = max(1, int(len(qn) * 0.6))
    total = 0
    for m in blocks:
        if total >= need and m.size < 4:
            break
        if m.size < 4 and total > 0:
            continue
        start, end = m.a, m.a + m.size
        pos = 0
        for key, rn, ids in rows:
            rs, re_ = pos, pos + len(rn)
            pos = re_
            overlap = max(0, min(end, re_) - max(start, rs))
            if overlap <= 0:
                continue
            if covered_short.get(key) and overlap < len(rn):
                continue  # 短行必须整体被引句覆盖
            if not covered_short.get(key) and overlap < max(6, int(0.6 * len(rn))):
                continue
            for bid in ids:
                if bid not in out:
                    out.append(bid)
        total += m.size
    return out


def validate_evidence_item(obj: Any) -> dict[str, Any] | None:
    if not isinstance(obj, dict):
        return None
    dim = str(obj.get("dim") or "").strip()
    quote = str(obj.get("quote") or "").strip()
    if dim not in DIM_SET or not quote:
        return None
    if len(quote) > 1200:
        quote = quote[:1200]
    try:
        page_no = int(obj.get("page_no"))
    except (TypeError, ValueError):
        page_no = None
    return {"dim": dim, "quote": quote, "page_no": page_no}


def validate_topics(obj: Any) -> list[str] | None:
    if isinstance(obj, list):
        items = obj
    elif isinstance(obj, dict):
        items = obj.get("topics")
    else:
        return None
    if not isinstance(items, list):
        return None
    out: list[str] = []
    for x in items:
        if isinstance(x, dict):
            x = x.get("name") or x.get("topic")
        s = str(x or "").strip()
        if not s:
            continue
        s = s[:30]
        if s not in out:
            out.append(s)
        if len(out) >= 3:
            break
    return out or None


def validate_summary(obj: Any) -> dict[str, Any] | None:
    if not isinstance(obj, dict):
        return None
    dims = obj.get("dims") or obj.get("summary") or obj
    if not isinstance(dims, dict):
        return None
    out: dict[str, Any] = {}
    found = False
    for d in DIMS:
        item = dims.get(d)
        if isinstance(item, dict):
            text = str(item.get("summary") or item.get("text") or "").strip()
            present = bool(item.get("present", bool(text)))
        else:
            text = str(item or "").strip()
            present = bool(text)
        text = text[:600]
        out[d] = {"present": present, "summary": text if present else ""}
        found = found or present
    if not found:
        return None
    abstract = str(obj.get("abstract") or "").strip()[:600]
    return {"abstract": abstract, "dims": out}


def validate_gap(obj: Any) -> dict[str, Any] | None:
    if not isinstance(obj, dict):
        return None
    topic = str(obj.get("topic") or "").strip()
    gtype = str(obj.get("gtype") or "").strip()
    statement = str(obj.get("statement") or "").strip()
    if not topic or len(topic) > 30 or gtype not in GTYPES or not statement:
        return None
    ids = obj.get("evidence_ids") or obj.get("evidence") or []
    if not isinstance(ids, list):
        ids = []
    clean_ids: list[int] = []
    for x in ids:
        try:
            v = int(x)
        except (TypeError, ValueError):
            continue
        if v not in clean_ids:
            clean_ids.append(v)
    conflict = obj.get("conflict")
    if gtype != "conflict":
        conflict = None
    elif not isinstance(conflict, dict):
        return None
    else:
        for k in ("claim_a", "claim_b", "dimension"):
            if not str(conflict.get(k) or "").strip():
                return None
        for k in ("evidence_a", "evidence_b"):
            try:
                conflict[k] = int(conflict.get(k))
            except (TypeError, ValueError):
                return None
    return {
        "topic": topic,
        "gtype": gtype,
        "statement": statement[:600],
        "evidence_ids": clean_ids,
        "conflict": conflict,
    }


def validate_idea(obj: Any) -> dict[str, Any] | None:
    if not isinstance(obj, dict):
        return None
    out: dict[str, Any] = {}
    for f in IDEA_FIELDS:
        s = str(obj.get(f) or "").strip()
        if not s:
            return None
        out[f] = s[:1200]
    ids = obj.get("evidence_ids") or []
    out["evidence_ids"] = [int(x) for x in ids if str(x).strip().lstrip("-").isdigit()] if isinstance(ids, list) else []
    return out
