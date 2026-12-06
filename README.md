# AI 缺口挖掘助手（课程作业）

- **在线演示（免安装，评审先看这个）**：https://wjymtg.github.io/ai-gap-assistant-demo/
- **完整源码**：本仓库 `source/`（FastAPI + SQLite + PyMuPDF + RapidOCR），运行方式见 `source/README.md`
- **测试与验收**：`tests/report.md`（Test 五轮）、`tests/acceptance.md`（Accept 两次）、`tests/evidence_v5/`（最后轮证据）

## 在线演示版

展示 14 篇验收文献的预生成分析结果：证据 340 条、正式缺口 12 条（含「结论冲突 · 跨文献」）、选题 12 条、任意结果 ≤2 次点击回到原文页并高亮。

演示版限制：不含上传、解析/OCR、真实 LLM 分析、删除/页范围/忽略/重生成等写操作；数据为构建时快照，页图仅用于学术演示，版权归原作者。

## 完整版（本机运行）

`source/` 是完整 MVP 代码，LLM 供应商与密钥由使用者自行配置，仓库不含任何密钥：

```bash
cd source
./scripts/setup.sh
export ANTHROPIC_BASE_URL="https://api.siliconflow.cn"   # 或其他 Anthropic 兼容端点
export ANTHROPIC_AUTH_TOKEN="<你自己的密钥>"
./scripts/run.sh            # http://127.0.0.1:8777/
```

未配置密钥时上传/解析/OCR 可用，主题/摘要/证据/缺口/选题会明确报 `llm_not_configured`。

## 目录

```text
index.html / demo.js / demo_api.js / style.css   静态演示（GitHub Pages 根目录）
data/ pages/                                     演示预生成数据与页图
source/                                          完整 MVP 源码与说明文档
tests/                                           测试报告、验收清单、最后轮证据
```
