# AI 缺口挖掘助手 · MVP

本地网页版：上传 PDF → 解析/OCR → 抽取七维证据 → 归纳三类缺口 → 生成六字段选题；任意结果可在 ≤2 次点击内回到原文页并高亮。

- 依据：`04-PRD.md` v0.4、`05-原型/index.html` v0.2
- 运行目录：`06-MVP/`
- 数据全部保存在本机；只有分析阶段的文献片段会发送到配置的云端模型。

## 1. 功能范围（首轮 MVP）

| 能力 | 说明 |
|---|---|
| 文献上传 | 多 PDF 分批上传，sha256 去重；单文件 ≤100 MB、≤300 页 |
| 测试集导入 | 仅 `APP_MODE=test`；58 篇只登记清单、不解析正文（测试用，不属产品库） |
| 解析与 OCR | 文字层逐页抽取；无文本层页自动 OCR；双栏页按栏重建阅读顺序；期刊页码识别（低置信标「未识别」） |
| 主题 | 每篇 1–3 个主题；失败显示「主题未识别」 |
| 证据 | 七维（研究问题/数据来源/样本/方法/核心结论/局限/边界条件）；每条含文献、页码、引句、维度；引句逐字校验 |
| 缺口 | 三类（结论冲突/未覆盖/边界未验证）；正式缺口需 ≥2 条证据且跨文献或跨页；未达门槛进「参考缺口」，不计数量 |
| 选题 | 每条正式缺口生成六字段选题（问题/假设/数据/方法/新意/风险）；可忽略、可重新生成（旧版保留） |
| 原文回溯 | 结果 → 右栏详情 → 原文页图高亮；文字层按字符区间，扫描页按 OCR 行框；跨页引句标「续页」 |
| 任务 | 单活跃任务；进度/阶段/失败可见；取消保留已完成；失败可重试 |
| 文献管理 | 页范围调整（重算缺口）、删除（级联清理并重算）、单篇解析失败「修复」 |

**不做**：账号/公网部署、结果导出、对话式问答、独立矩阵编辑器、文献管理器、内置文献库。

## 2. 安装

要求：macOS/Linux，Python 3.11–3.13；首次安装依赖需联网（PyPI）。

```bash
cd source
./scripts/setup.sh          # 建 .venv 并安装 requirements.txt
```

OCR 使用 `rapidocr-onnxruntime`（PP-OCR 模型的 ONNX 运行时），首次 OCR 会自动加载内置模型，不需要额外下载。

## 3. 配置

仅服务端读取环境变量，前端与日志不含密钥：

```bash
export ANTHROPIC_BASE_URL="https://api.siliconflow.cn"
export ANTHROPIC_AUTH_TOKEN="<你的密钥>"
export ANTHROPIC_MODEL="deepseek-ai/DeepSeek-V4.1-Flash"   # 可选
```

未配置密钥时：上传、解析、OCR 可用；主题/摘要/证据/缺口/选题会以 `llm_not_configured` 明确失败，不会静默跳过。

## 4. 启动

```bash
./scripts/run.sh                    # http://127.0.0.1:8777/（正式模式）
APP_MODE=test ./scripts/run.sh      # 额外显示「导入测试集」按钮
MVP_PORT=8788 ./scripts/run.sh      # 换端口
```

数据目录（首次启动自动创建）：

```text
data/app.db          SQLite：文献、页、证据、缺口、选题、任务、调用记录
data/uploads/        上传的 PDF（按 sha256 命名）
data/cache/pages/    渲染页图缓存
```

删除 `data/` 即清空全部结果（不可恢复）。

## 5. 使用

1. 点「上传 PDF」，选择文件；加入清单只登记文件。
2. 左侧勾选文献（可全选当前/选中已解析），点「分析所选」；或「一键全量分析」。
3. 等待阶段：元数据 → 解析 → OCR → 主题 → 逐篇摘要 → 证据 → 缺口 → 选题；可取消（保留已完成）。
4. 在「证据 / 缺口 / 选题」查看结果；点条目看右栏详情，点「查看原文页」打开页图高亮。
5. 缺口可忽略；参考缺口可转正式；选题可忽略或重新生成；文献可改页范围或删除（均会重算缺口）。

测试集导入（仅 `APP_MODE=test`）：把本地 `AI就业文献PDF/` 的 58 篇登记为只读条目，用于核对清单，不参与分析。

## 6. 接口（摘要）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 健康、模式、模型/OCR 可用性 |
| POST/GET | `/api/papers` | 上传 / 清单 |
| GET/DELETE | `/api/papers/{id}` | 详情 / 删除 |
| PATCH | `/api/papers/{id}/range` | 页范围 |
| GET | `/api/papers/{id}/pages/{n}/image` | 页图 PNG |
| GET | `/api/papers/{id}/pages/{n}/boxes` | 页尺寸、OCR 行框、证据 |
| GET | `/api/papers/{id}/pages/{n}/highlight?start=&end=` | 文字层高亮矩形 |
| POST/GET | `/api/tasks` | 创建 / 列表 |
| GET | `/api/tasks/active` `/api/tasks/{id}` | 活跃任务 / 详情 |
| POST | `/api/tasks/{id}/cancel` `/retry` | 取消 / 重试 |
| GET | `/api/evidence` | 证据（可按 paper_id/dim） |
| GET/PATCH | `/api/gaps` `/api/gaps/{id}` | 缺口 / 忽略、转正式 |
| GET/PATCH | `/api/ideas` `/api/ideas/{id}` | 选题 / 忽略、重新生成 |
| POST | `/api/testset/import` | 测试集导入（test 模式） |

错误体统一：`{code, message_zh, level, retryable}`。

## 7. 已知限制

- 单进程、单活跃任务；未做多用户与并发隔离。
- 分析依赖云端模型，速度与费用由模型服务决定；任务 token 上限 2,000,000（超限暂停）。
- OCR 对低质量扫描件仍可能识别错误；低置信页会标 warning，证据质量标 `low`。
- 期刊页码为页眉/页脚推断，置信 <0.60 显示「未识别」。
- 页图首次渲染有延迟，之后走磁盘缓存。
- 无导出、无账号、无公网鉴权；仅建议本机使用。

## 8. 测试

```bash
# 服务已启动时
.venv/bin/python scripts/smoke.py
# 指定样本与超时
.venv/bin/python scripts/smoke.py --papers A1,N20 --timeout 1800
```

结果写入 `smoke/result.json` 与 `smoke/smoke.log`。Test 角色的正式测试报告见 `tests/report.md`（由 Test 独立编写）。

## 9. 版本与回滚

本目录文件按项目纪律留版本快照：改动前复制到项目根 `versions/`，命名 `<原文件名>_v<号>_<MMDD>`；`CHANGELOG.md` 记录当前版本与快照路径。
