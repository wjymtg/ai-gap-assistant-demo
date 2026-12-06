"""RapidOCR 封装：整页 OCR → 栏检测 → 按栏行聚类。

- 坐标返回 PDF 页面 pt（左上原点），与 PyMuPDF 一致。
- 双栏页按栏识别，保证行框不跨栏；单栏页退化为按 y 聚行。
"""
from __future__ import annotations

import threading
from typing import Any

_engine = None
_lock = threading.Lock()


class OcrUnavailable(Exception):
    pass


class OcrFailed(Exception):
    pass


def _get_engine():
    global _engine
    with _lock:
        if _engine is None:
            try:
                from rapidocr_onnxruntime import RapidOCR  # noqa: PLC0415
            except Exception as exc:  # noqa: BLE001
                raise OcrUnavailable(f"OCR 组件未安装：{exc}") from exc
            try:
                _engine = RapidOCR()
            except Exception as exc:  # noqa: BLE001
                raise OcrUnavailable(f"OCR 组件初始化失败：{exc}") from exc
    return _engine


def importable() -> bool:
    import importlib.util

    try:
        return importlib.util.find_spec("rapidocr_onnxruntime") is not None
    except Exception:  # noqa: BLE001
        return False


def engine_ready() -> bool:
    try:
        _get_engine()
        return True
    except OcrUnavailable:
        return False


def _box_text(box) -> str:
    return str(box or "").strip()


def detect_column_split(img_bgr) -> float | None:
    """按图像墨迹检测双栏分栏位置（返回 0–1 归一化横坐标），单栏返回 None。"""
    try:
        import numpy as np
    except Exception:  # noqa: BLE001
        return None
    g = img_bgr.mean(axis=2) if img_bgr.ndim == 3 else img_bgr
    ink = g < 160
    H, W = ink.shape
    if H < 50 or W < 50:
        return None
    cs = ink[: int(0.6 * H)].sum(0).astype(float)
    k = 5
    sm = np.convolve(cs, np.ones(k) / k, mode="same")
    lo, hi = int(0.35 * W), int(0.65 * W)
    if hi - lo < 10:
        return None
    mn = int(np.argmin(sm[lo:hi]) + lo)
    left = float(sm[int(0.15 * W) : int(0.30 * W)].mean())
    right = float(sm[int(0.70 * W) : int(0.85 * W)].mean())
    ref = max(1.0, (left + right) / 2)
    # 中缝墨迹明显低于两侧正文，且两侧都有正文
    if left > 0 and right > 0 and sm[mn] < 0.65 * ref:
        return mn / W
    return None


def ocr_page(img_bgr, page_w: float, page_h: float) -> dict[str, Any]:
    """对整页图做 OCR。

    返回 {text, boxes:[{line_no,text,char_start,char_end,x0,y0,x1,y1,conf}], mean_conf, columns}
    """
    engine = _get_engine()
    split = detect_column_split(img_bgr)
    try:
        result, _elapse = engine(img_bgr)
    except Exception as exc:  # noqa: BLE001
        raise OcrFailed(str(exc)) from exc
    if not result:
        return {"text": "", "boxes": [], "mean_conf": 0.0, "columns": 1}

    ph, pw = img_bgr.shape[0], img_bgr.shape[1]
    sx = page_w / max(1, pw)
    sy = page_h / max(1, ph)
    split_pt = split * page_w if split is not None else None

    items = []
    for box, text, score in result:
        text = _box_text(text)
        if not text:
            continue
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        x0, x1 = min(xs) * sx, max(xs) * sx
        y0, y1 = min(ys) * sy, max(ys) * sy
        items.append({"text": text, "conf": float(score or 0.0), "x0": x0, "y0": y0, "x1": x1, "y1": y1})

    def group(items_in: list[dict[str, Any]]) -> list[dict[str, Any]]:
        items_in.sort(key=lambda it: (it["y0"], it["x0"]))
        lines: list[dict[str, Any]] = []
        for it in items_in:
            placed = False
            for ln in lines:
                overlap = min(it["y1"], ln["y1"]) - max(it["y0"], ln["y0"])
                h_it = it["y1"] - it["y0"]
                if overlap > 0.5 * max(1e-6, h_it):
                    ln["parts"].append(it)
                    ln["y0"] = min(ln["y0"], it["y0"])
                    ln["y1"] = max(ln["y1"], it["y1"])
                    placed = True
                    break
            if not placed:
                lines.append({"y0": it["y0"], "y1": it["y1"], "parts": [it]})
        lines.sort(key=lambda ln: (round(ln["y0"]), min(p["x0"] for p in ln["parts"])))
        return lines

    if split_pt is not None:
        left = [it for it in items if (it["x0"] + it["x1"]) / 2 < split_pt]
        right = [it for it in items if (it["x0"] + it["x1"]) / 2 >= split_pt]
        lines = group(left) + group(right)
        columns = 2
    else:
        lines = group(items)
        columns = 1

    buf: list[str] = []
    boxes: list[dict[str, Any]] = []
    cursor = 0
    confs: list[float] = []
    for line_no, ln in enumerate(lines):
        parts = sorted(ln["parts"], key=lambda p: p["x0"])
        segs: list[str] = []
        for k, p in enumerate(parts):
            if k > 0:
                gap = p["x0"] - parts[k - 1]["x1"]
                if gap > 6.0 and segs and not segs[-1].endswith(" "):
                    segs.append(" ")
            segs.append(p["text"])
            confs.append(p["conf"])
        line_text = "".join(segs)
        if not line_text.strip():
            continue
        buf.append(line_text)
        boxes.append(
            {
                "line_no": line_no,
                "text": line_text,
                "char_start": cursor,
                "char_end": cursor + len(line_text),
                "x0": min(p["x0"] for p in parts),
                "y0": ln["y0"],
                "x1": max(p["x1"] for p in parts),
                "y1": ln["y1"],
                "conf": sum(p["conf"] for p in parts) / len(parts),
            }
        )
        cursor += len(line_text) + 1
    text = "\n".join(buf)
    mean_conf = sum(confs) / len(confs) if confs else 0.0
    return {"text": text, "boxes": boxes, "mean_conf": mean_conf, "columns": columns}
