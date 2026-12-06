"""Anthropic Messages 兼容客户端（SiliconFlow）。

要点：
- base = ANTHROPIC_BASE_URL，端点 {base}/v1/messages；Authorization: Bearer。
- 响应 content 可能含 thinking 块，只取 type=text 的文本。
- 超时/429/5xx 退避重试 ≤2 次；401/403 立即 auth_error。
- 返回内容必须是 JSON（允许 ```json 包裹）；解析失败重试一次。
- 记录 llm_calls（model/prompt_version/tokens），不落盘 prompt 原文与密钥。
"""
from __future__ import annotations

import json
import logging
import re
import time
from typing import Any

import httpx

from . import config, db

log = logging.getLogger("mvp.llm")


class LLMError(Exception):
    def __init__(self, code: str, message: str, retryable: bool = False, task_level: bool = False):
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable
        self.task_level = task_level


def configured() -> bool:
    return bool(config.ANTHROPIC_BASE_URL and config.ANTHROPIC_AUTH_TOKEN)


def endpoint() -> str:
    base = config.ANTHROPIC_BASE_URL.rstrip("/")
    if base.endswith("/v1"):
        return base + "/messages"
    return base + "/v1/messages"


def _headers() -> dict[str, str]:
    return {
        "content-type": "application/json",
        "authorization": f"Bearer {config.ANTHROPIC_AUTH_TOKEN}",
        "anthropic-version": "2023-06-01",
    }


def _extract_text(data: dict[str, Any]) -> str:
    content = data.get("content")
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for blk in content:
        if not isinstance(blk, dict):
            continue
        if blk.get("type") == "text" and isinstance(blk.get("text"), str):
            parts.append(blk["text"])
        elif isinstance(blk.get("text"), str) and blk.get("type") not in ("thinking", "redacted_thinking"):
            parts.append(blk["text"])
    return "".join(parts).strip()


def _extract_json(text: str) -> Any:
    s = (text or "").strip()
    if not s:
        raise ValueError("空响应")
    s = re.sub(r"^```(?:json|JSON)?\s*", "", s)
    s = re.sub(r"\s*```$", "", s).strip()
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        pass
    for opener, closer in (("{", "}"), ("[", "]")):
        start = s.find(opener)
        if start < 0:
            continue
        depth = 0
        in_str = False
        esc = False
        for i in range(start, len(s)):
            ch = s[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == opener:
                depth += 1
            elif ch == closer:
                depth -= 1
                if depth == 0:
                    return json.loads(s[start : i + 1])
    raise ValueError("响应不是合法 JSON")


def _record(task_id, paper_id, stage, usage, ok=True, error=None) -> None:
    try:
        with db.db() as conn:
            conn.execute(
                "INSERT INTO llm_calls(task_id,paper_id,stage,model,prompt_version,"
                "prompt_tokens,completion_tokens,ok,error,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    task_id, paper_id, stage, config.ANTHROPIC_MODEL, config.PROMPT_VERSION,
                    int((usage or {}).get("input_tokens") or 0),
                    int((usage or {}).get("output_tokens") or 0),
                    1 if ok else 0, error, db.now(),
                ),
            )
            if task_id:
                conn.execute(
                    "UPDATE tasks SET token_used=token_used+?, updated_at=? WHERE id=?",
                    (
                        int((usage or {}).get("input_tokens") or 0)
                        + int((usage or {}).get("output_tokens") or 0),
                        db.now(), task_id,
                    ),
                )
    except Exception:  # noqa: BLE001
        log.exception("记录 llm_calls 失败（不影响主流程）")


def _check_budget(task_id: int | None) -> None:
    if not task_id:
        return
    conn = db.connect()
    try:
        row = conn.execute("SELECT token_used FROM tasks WHERE id=?", (task_id,)).fetchone()
        limit_row = conn.execute("SELECT value FROM app_settings WHERE key='task_token_limit'").fetchone()
        limit = int(limit_row["value"]) if limit_row else config.TASK_TOKEN_LIMIT
        if row and int(row["token_used"] or 0) >= limit:
            raise LLMError(
                "llm_budget_exceeded",
                f"本任务 token 已超过上限（{limit}），已暂停。可在设置中提高上限或停止。",
                task_level=True,
            )
    finally:
        conn.close()


def _post(payload: dict[str, Any]) -> tuple[dict[str, Any], float]:
    t0 = time.time()
    with httpx.Client(timeout=httpx.Timeout(config.LLM_TIMEOUT_SECONDS, connect=20.0)) as client:
        resp = client.post(endpoint(), headers=_headers(), json=payload)
    return resp, time.time() - t0


def complete_json(
    *,
    task_id: int | None,
    paper_id: int | None,
    stage: str,
    system: str,
    user: str,
    max_tokens: int | None = None,
    temperature: float = 0.0,
) -> tuple[Any, str]:
    """调用模型并返回 (JSON 对象, 原始文本)。失败抛 LLMError。"""
    if not configured():
        raise LLMError(
            "llm_not_configured",
            "未配置模型：请设置 ANTHROPIC_BASE_URL 与 ANTHROPIC_AUTH_TOKEN 后重启服务。",
            retryable=False,
            task_level=True,
        )
    _check_budget(task_id)
    payload = {
        "model": config.ANTHROPIC_MODEL,
        "max_tokens": max_tokens or config.LLM_MAX_TOKENS,
        "temperature": temperature,
        "system": system,
        "messages": [{"role": "user", "content": user}],
    }
    attempt = 0
    json_fix_used = False
    last_error = "unknown"
    while attempt <= config.LLM_MAX_RETRIES:
        try:
            resp, elapsed = _post(payload)
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            last_error = f"{type(exc).__name__}: {exc}"
            log.warning("LLM 网络错误 stage=%s attempt=%s %s", stage, attempt, last_error)
            if attempt >= config.LLM_MAX_RETRIES:
                break
            time.sleep(min(8 * (attempt + 1), 20))
            attempt += 1
            continue

        status = resp.status_code
        if status in (401, 403):
            _record(task_id, paper_id, stage, None, ok=False, error=f"HTTP {status}")
            raise LLMError("auth_error", "模型密钥无效或余额不足，任务已停止。", task_level=True)
        if status == 429 or status >= 500:
            last_error = f"HTTP {status}: {resp.text[:300]}"
            log.warning("LLM 限流/服务错误 stage=%s status=%s", stage, status)
            _record(task_id, paper_id, stage, None, ok=False, error=f"HTTP {status}")
            if attempt >= config.LLM_MAX_RETRIES:
                break
            time.sleep(2 * (attempt + 1))
            attempt += 1
            continue
        if status >= 400:
            body = resp.text[:500]
            code = "llm_request_error"
            low = body.lower()
            if any(k in low for k in ("context", "too long", "maximum", "token limit", "length")):
                code = "context_overflow"
            elif "model" in low and ("not found" in low or "不存在" in body):
                code = "model_not_found"
            _record(task_id, paper_id, stage, None, ok=False, error=f"HTTP {status}")
            raise LLMError(code, f"模型请求失败（HTTP {status}）。", retryable=False, task_level=False)

        try:
            data = resp.json()
        except Exception:  # noqa: BLE001
            last_error = "响应不是 JSON"
            _record(task_id, paper_id, stage, None, ok=False, error=last_error)
            if attempt >= config.LLM_MAX_RETRIES:
                break
            attempt += 1
            continue

        usage = data.get("usage") or {}
        text = _extract_text(data)
        _record(task_id, paper_id, stage, usage, ok=True)
        try:
            obj = _extract_json(text)
            return obj, text
        except Exception as exc:  # noqa: BLE001
            last_error = f"JSON 解析失败: {exc}"
            log.warning("LLM 输出非法 JSON stage=%s attempt=%s", stage, attempt)
            if not json_fix_used:
                json_fix_used = True
                payload["messages"] = [
                    {"role": "user", "content": user},
                    {"role": "assistant", "content": text[:4000]},
                    {"role": "user", "content": "上一条输出不是合法 JSON。请只输出合法 JSON，不要解释、不要 Markdown 代码块。"},
                ]
                attempt += 1
                continue
            break
    raise LLMError(
        "llm_retry_exhausted",
        f"模型调用失败（已重试）：{last_error[:200]}",
        retryable=True,
        task_level=False,
    )


def complete_text(
    *, task_id: int | None, paper_id: int | None, stage: str, system: str, user: str,
    max_tokens: int | None = None,
) -> str:
    """纯文本调用（当前 MVP 未使用；保留给诊断）。"""
    if not configured():
        raise LLMError("llm_not_configured", "未配置模型", task_level=True)
    payload = {
        "model": config.ANTHROPIC_MODEL,
        "max_tokens": max_tokens or 512,
        "temperature": 0,
        "system": system,
        "messages": [{"role": "user", "content": user}],
    }
    resp, _ = _post(payload)
    if resp.status_code >= 400:
        raise LLMError("llm_request_error", f"模型请求失败（HTTP {resp.status_code}）")
    data = resp.json()
    _record(task_id, paper_id, stage, data.get("usage") or {})
    return _extract_text(data)
