# 静态演示版（GitHub Pages）

- 发布地址：https://wjymtg.github.io/ai-gap-assistant-demo/
- 仓库：https://github.com/wjymtg/ai-gap-assistant-demo（个人账号 wjymtg，公开，非组织）
- 性质：只读演示，预生成 14 篇验收语料的分析结果；不含上传/解析/OCR/LLM/写操作。

## 构建

```bash
cd 06-MVP
.venv/bin/python demo/tools/build_demo.py --data <MVP数据目录，含 app.db 与 uploads/> --out demo/site
```

`build_demo.py` 从 SQLite 读取文献/证据/缺口/选题，用 PyMuPDF 渲染页图（100 DPI JPEG），
调用 `parsing.text_highlight_rects` 计算文字页高亮，OCR 页按 `page_boxes` 映射行框，
输出 `demo/site/`：`index.html`、`style.css`、`demo.js`、`demo_api.js`、`data/*.json`、`pages/<paper>/<page>.jpg`。

`demo_api.js` 用静态 JSON 实现只读 `/api` 子集；`demo.js` 由 `web/app.js` 自动改写：
API 转静态、页图路径转本地、上传/分析按钮禁用、文献抽屉只读。

## 发布

`demo/site/` 是独立 git 仓库，远端 `wjymtg/ai-gap-assistant-demo`，Pages 源为 `main` 根目录。
更新：重新构建 → `git add -A && git commit && git push`，Pages 自动重建。

## 限制

- 数据是构建时快照，不是实时分析；页图仅用于学术演示，版权归原作者。
- 不含原 PDF 下载；不含后端源码与任何密钥。
