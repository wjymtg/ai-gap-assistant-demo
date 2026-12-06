# v0.2 纯前端 BYOK 版

- 在线地址（部署后）：https://wjymtg.github.io/ai-gap-assistant-demo/byok/
- 性质：纯静态页面，PDF 解析、证据/缺口/选题生成全部在浏览器内完成；不使用自建后端。
- 支持：**仅文字层 PDF**；扫描件会提示「本版本不支持 OCR」，不进入分析。
- LLM：页面上填写 `protocol / endpoint / model / API key`，支持：
  - Anthropic Messages 兼容（`/v1/messages`，如 SiliconFlow）
  - OpenAI Chat Completions 兼容（`/v1/chat/completions`）
- 密钥：只存 `sessionStorage`（关闭标签即失效），只发送到用户填写的 endpoint；页面与仓库不含固定密钥。
- 数据：文献、页文本、证据、缺口、选题存在浏览器 IndexedDB；「清空」可删除。
- 主链路：上传 → 解析 → 主题 → 摘要 → 证据（引句精确校验）→ 缺口（门槛+冲突专检）→ 选题（六字段）→ 回原文高亮。

## 部署

`byok/` 是静态目录，随 `wjymtg/ai-gap-assistant-demo` 仓库发布到 `/byok/`。无构建步骤。

## 限制

- 无 OCR；扫描件不支持。
- 大 PDF（数百页）解析与多次 LLM 调用受浏览器内存/模型服务限流影响。
- 浏览器直连端点需要该供应商允许 CORS；SiliconFlow 已实测允许 GitHub Pages 源。
- LLM 输出质量与 v0.1 后端版一致（prompt 沿用），但无服务端重试/预算控制。
