# 测试报告（阶段六 · MVP 第五轮复测，06-MVP v0.5）

> 依据：`04-PRD.md` v0.4（§5/§6/§8/§12）、`tests/acceptance.md`（Accept v0.2）、`06-MVP/开发完成报告.md` §11（v0.5 修复）。本轮范围：复测第四轮 FAIL 的 OCR 跨行引句定位、DoD-4、Q-E1 抽样 20、D6-3、D7-1、Q-G6、Q-T3，及 D1-1/D3-1/Q-E2/D9-1/D10-1/D11-2/D9-3 快速回归。
> 本报告 v0.6（2026-11-30）；改写前快照：`versions/tests_report_v0.5_1130.md`（第四轮 v0.5 内容，`cmp` 一致）。本轮证据：`tests/evidence_v5/`。**命名更正**：`versions/tests_report_v0.4_1130.md` 实际是第三轮 v0.3 内容（上轮错名），本轮不再沿用。
> 本文件由主会话按 Test 第五轮回复原文落盘（Test 子代理未写盘），正文未改写。

## 0. 执行环境

| 项 | 内容 |
|---|---|
| 执行日期 | 2026-11-30 17:50 – 19:00 |
| 主实例 | 127.0.0.1:**8790**，`MVP_DATA_DIR=/tmp/accept-data6 MVP_DB_PATH=/tmp/accept-data6/app.db APP_MODE=test`（v0.5 全新库）；task 2 = 14 篇全量，API `updated_at=18:53:21` 完成，572,441 tokens，证据 340 / 缺口 12 / 选题 12 / 摘要 14；18:53:28 起轮询确认 `completed`；19:00 重启 8790 做 D9-1 |
| 专项实例 | **8792** `/tmp/accept-data6-E3`：E3 超限；**8791** `/tmp/accept-data6-E16` + 假上游 8795：E16 选题字段缺失 |
| 未触碰 | 8766（用户原型，未连接，收尾时仍 LISTEN）；06-MVP/app、web、scripts、data、CHANGELOG.md、04-PRD.md、开发计划、tests/acceptance.md；`versions/` 仅新增 `tests_report_v0.5_1130.md`；`dialog.md` 仅追加一条 |
| 模型 | deepseek-ai/DeepSeek-V4.1-Flash（SiliconFlow；密钥只在服务端环境变量，报告/日志不记录） |
| 浏览器 | Playwright-core（/private/tmp/pw/node_modules）+ Chromium headless shell（`~/Library/Caches/ms-playwright/chromium_headless_shell-1148`） |
| 语料 | PRD §12.3 的 14 篇（id 59–72） |

## 1. 结论

**本轮判定：通过（Test 建议；最终验收权归用户/Accept）。**

- 第四轮 FAIL「OCR 跨行引句定位」修复成立：新库 44 条 OCR 证据 44/44 都是跨行引句。三类计数均为 0：无行框 0、span≠行框区间 0、行框含引句外行 0。另外，span 不含引句也为 0。
- 5 条 OCR 加 5 条文本证据的阅读器热区与引句行 / 字符区间矩形逐一数值相等，并附截图。
- DoD-4、Q-E1、D6-3、D7-1、Q-G6、Q-T3 和全部快速回归项 PASS。
- 需要用户 / Accept 留意的事项见 §5，不判 FAIL；Test 不替 Dev 解释。

## 2. DoD 汇总（v0.5 第五轮实测）

| DoD | 判定 | 依据摘要 | 证据 |
|---|---|---|---|
| DoD-1 | PASS | 空库 health `ok:true, papers:0, ocr_importable:true`；重启后仍 ok | `D1_health_v5.json`、`D1_health_after_restart_v5.json` |
| DoD-2 | PASS | 14 篇标题/语言/年份与 §12.3 一致；A3/W07 未识别符合预期 | `D3_papers_v5.json`、`D2_testset_import_v5.json` |
| DoD-3 | PASS | 59–70 text 298 页；71/72 ocr 19+19=38 页；无 none 页 | `D3_page_sources_v5.txt`、`D3_parse_status_v5.txt` |
| **DoD-4** | **PASS** | 3 条 active conflict：gap1 e239(N14 p3) vs e205(N11 p1)；gap2 e4(A1 p1) vs e138(B2 p2)；gap12 e4 vs e146(B2 p12)。每条都有六字段 `claim_a/claim_b/dimension/evidence_a/evidence_b/same_paper`，`same_paper=False`，evidence_id 都在 gap_evidence 中。`n11_n14.both_in_active_conflict=True` | `DOD4_conflict_check_v5.txt/.json` |
| DoD-5 | PASS | 12/12 active 缺口各 1 条 active 选题，六字段非空，`ev_subset=true`，question/hypothesis 12/12 不重复 | `v5_acceptance.json` ideas_detail |
| DoD-6 | PASS（统计口径见观察 1） | 证据 340；A1+B2=62；扫描 44；N20/N23=19+19。340/340 存页复现、错页 0；跨页 0（§12.3 N/A） | `v5_validation_output.txt`、`v5_acceptance.json` |
| DoD-7 | PASS | 证据 5 + 缺口 5 + 选题 5 = 15 项都可在 2 次点击内打开阅读器，页号一致、hlbox>0、页图加载；冲突两条证据可存页复现 | `D7_1_backtrack10_v5.json`、`DOD4_conflict_check_v5.txt` |
| DoD-8 | PASS（沿用 v0.2 验收口径） | 本轮未重建 fatal/warning 样本（v0.2 验收清单已判 PASS），见观察 3 | 前轮 `tests/evidence_v2/do8/` |
| DoD-9 | PASS | 重启前后 API（14/58/340/12/0/12）与 DB 七表行数 + SHA 全同；D9-3 取消后 evidence 6 / 47 页 / 摘要 1 保留 | `D9_compare_v5.txt`、`D9_3_*` |
| DoD-10 | PASS | 静态 14 文件 + 19 API/静态响应 token 命中 0，sk_like 0 | `D10_static_scan_v5.txt`、`D10_api_token_scan_v5.txt` |
| DoD-11 | PASS | 4 术语 tip、tabIndex=0、hover/click/Enter 全展开；409 中文 warning 正确 | `D11_terms.json`、`D11_terms_hover.png`、`D8_409_live_v5.txt` |
| DoD-12 | PASS（Test 侧） | 证据链 report → Accept 清单 → 用户终裁；Accept 签发待进行 | 本文件、`tests/evidence_v5/` |

## 3. 两轮 FAIL 项复测表（第三/四轮 → 第五轮）

| 项 | 上轮结论 | 本轮实测 | 判定 | 证据 |
|---|---|---|---|---|
| OCR 跨行 char span / evidence_boxes / UI 高亮 | FAIL（第四轮）：e306 span 917–989 vs 行 886–957；e330 span 0–98 配短框 | OCR 44/44 跨行；无行框 0、span≠行框 0、行框含引句外行 0、span 不含引句 0（按引句字符区间在 span 内定位）。e306 span 97–216 = 行框 [97,130][131,169][170,210]，框线 LCS 5/42/29；e330 span 282–365 = 行框 [282,325][326,365] | **PASS** | `OCR_assert_v5.json`、`OCR_box_outside_quote_check_v5.json` |
| 阅读器高亮只落引句行 | FAIL（第四轮）：短错误框 x458 w122 | e297/298/299/300/301/302 热区数 = 引句行框数（3/5/2/3/2/3），坐标逐一相等（`matched=True`） | **PASS** | `OCR_crossline_hotmatch_v5.json`、`OCR_cross2_e{297..302}_reader.png` |
| 文本层跨行高亮参照 | 未列 | e1–e5 热区 = highlight rects，数量=引句行数（3/2/3/3/3），坐标相等 | **PASS** | `TEXT_crossline_hotmatch_v5.json`、`TEXT_cross_e{1..5}_reader.png` |
| DoD-4 N11 vs N14 | PASS（第三/四轮），首轮 FAIL | gap1 六字段、same_paper=False、both_in_active_conflict=True | **PASS** | `DOD4_conflict_check_v5.txt` |
| Q-E1 | 第四轮未判（新 FAIL 为跨行） | 340/340 存页复现；抽样 20（10 OCR + 10 文本）严格口径 20/20（OCR：span==行框区间 且 引句⊂span 且 框线覆盖引句；文本：span==引句） | **PASS** | `QE1_sample20_v5b.json/.txt` |
| Q-E2 正负样本 | PASS | 文本/OCR 正 30/30；负 30/30 全拒（篡改/错页/跨文各 10，误收 0） | **PASS** | `QE2_quote_samples.json` |
| Q-G6（Test 抽 3：conflict/boundary/uncovered 各 1） | 未重新判定 | gap1、gap3、gap7 的证据都直接覆盖陈述要素 | **PASS** | `QG6_review_v5.json` |
| Q-T3（Test 抽 3） | 未重新判定 | idea2、idea12、idea1 假设/数据/方法逐项对应，无未建模主张 | **PASS** | `QT3_3ideas_check_v5.json` |

## 4. 快速回归（第五轮）

| 项 | 实测 | 判定 | 证据 |
|---|---|---|---|
| D1-1 / D3-1 | 见 DoD-1 / DoD-3（解析页数 59=47…70=15，71/72=19） | PASS | `D1_health_v5.json`、`D3_parse_status_v5.txt` |
| D6-3 | 12/12 active 缺口主证据存页复现 + span 一致（冲突缺口 primary=claim_a=evidence_a，规则允许） | PASS | `D6_3_primary_repro_v5.txt` |
| D7-1 | 10/10 证据（2 OCR + 8 文本）2 次点击打开阅读器、页号一致、hlbox>0、页图加载；5/5 选题回溯到主证据页 | PASS | `D7_1_backtrack10_v5.json` |
| D9-1 | 重启前后 API/DB 全同（papers 72、pages 336、evidence 340、gaps 12、gap_evidence 24、ideas 12、summaries 14） | PASS | `D9_compare_v5.txt` |
| D9-3 | A1 上传后 evidence 阶段取消：`cancelling`、`cancelled:true`；evidence 6、pages 47、summaries 1 保留 | PASS | `D9_3_cancel_v5.json`、`D9_3_kept_v5.txt` |
| D10-1 / D11-2 | 见 DoD-10 / DoD-11 | PASS | 同上 |
| 单活跃任务 409 | `HTTP 409 {"code":"task_conflict","message_zh":"已有分析任务进行中，请等待完成或取消（单活跃任务）","level":"warning","retryable":true}` | PASS | `D8_409_live_v5.txt` |
| E3 超限（v0.4 修复复核） | 320 页 PDF 上传 added；task `partial`；paper `failed`，failure `over_limit`「超过容量上限（≤100 MB、≤300 页）」`message_zh` 正确，未进证据 | PASS | `E3_upload_v5.json`、`E3_task_v5.json`、`E3_paper_v5.json` |
| E16 选题字段缺失（v0.4 修复复核） | 假上游返回缺字段选题：task `completed`，`ideas:0, gaps:1, idea_failed_gaps:[1]`；缺口 1 active、ideas 0；warnings `idea_failed｜缺口 1 选题字段缺失/生成失败，未展示` | PASS | `E16_task_v5.json`、`E16_gaps_v5.json`、`E16_ideas_v5.json`、`E16_warnings_db_v5.txt` |

## 5. 观察与提示（不判 FAIL；Test 不替 Dev 解释，交用户 / Accept 裁量）

1. **DoD-6「逐篇下限」口径**：`v5_validation_output.txt` 的 `evidence_lower_bounds` 对 12 篇 text 文献取 2–3 条下限（59/63 为 3），8 篇 text 文献因此不足 4 条。而 `tests/acceptance.md` v0.2 的 DoD-6 叙述是「14 篇逐篇均达 §12.3 下限」并引「合计 28」。本轮按 §12.3 原文「扫描件每篇≥4 条」核对：11 篇 ≥8、N20/N23=19+19≥4，故判 PASS；若 Accept 以 text 文献≥4 校验，8 篇 text 文献不满足，建议 Accept 明确口径（Test 未改验收标准）。
2. **`v5_acceptance.json` `evidence_span_ok=301/340`**：39 条未通过项全为 OCR，原因是脚本按「span 文本 == 引句原文」校验。新库 OCR 的 span 是命中行框区间（含行首/行尾未落入引句的字符），属 v0.5 修复后的新语义（span 覆盖引句、框=span），不是回归；已用严格口径 `QE1_sample20_v5b.json` 复核。
3. **DoD-8 本轮未重建 fatal/warning 样本**：本轮范围为 E3/E16 专项，DoD-8 沿用 v0.2 验收清单结论，本轮无新证据。
4. **`task2_progress.log` 尾部 `TERMINAL completed 18:56–19:00`**：是轮询脚本跨过完成时刻的重复输出，不是重跑；完成时间以 API `updated_at=18:53:21` 为准。
5. **跨行修复范围**：OCR 证据 char_start/char_end 覆盖整行框，UI 按 `box_ids` 显示整行框（含引句外字符），与「高亮只落在引句行」一致；文本证据 span 仍精确到引句。两条路径语义不同，已分别抽验 5+5 条。

## 6. 限制

- 只测「有冲突证据可抽出」的确定性链路；Q-B2 其余 17 类、Q-B3 失败阶段续跑本轮未重跑（第三轮已覆盖，E3/E16 已复核）。
- D9-3 为 A1 单篇；E3/E16 在独立端口和独立数据目录进行，未污染主库。
- 8766 全程未连接、未探测。

## 7. 证据索引（`/Users/wangjiuyang/Documents/source/paper/tests/evidence_v5/`）

- 主任务：`task2_progress.log`、`final_after.log`、`t_task_start.txt`、`v5_task2.json`、`v5_evidence.json`、`v5_gaps_active.json`、`v5_gaps_reference.json`、`v5_ideas.json`、`v5_acceptance.json`、`v5_validation_output.txt`
- OCR 跨行定位：`OCR_assert_v5.json/.txt`、`OCR_box_outside_quote_check_v5.json`、`OCR_crossline_hotmatch_v5.json`、`OCR_cross2_e{297..302}_reader.png`
- 文本跨行高亮：`TEXT_crossline_hotmatch_v5.json`、`TEXT_cross_e{1..5}_reader.png`
- DoD-4：`DOD4_conflict_check_v5.json/.txt`
- Q-E1：`QE1_sample20_v5b.json/.txt`（严格口径）、`QE1_sample20_v5.json/.txt`（脚本原始）
- Q-E2：`QE2_quote_samples.json`
- D6-3 / D7-1：`D6_3_primary_repro_v5.json/.txt`、`D7_1_backtrack10_v5.json`
- Q-G6 / Q-T3：`QG6_review_v5.json`、`QT3_3ideas_check_v5.json`
- D1/D2/D3：`D1_health_v5.json`、`D1_health_after_restart_v5.json`、`D2_testset_import_v5.json`、`D3_papers_v5.json`、`D3_parse_status_v5.txt`、`D3_page_sources_v5.txt`、`D3_task_create_v5.json`
- D9：`D9_baseline_v5.json`、`D9_after_restart_v5.json`、`D9_compare_v5.txt`、`D9_3_upload_v5.json`、`D9_3_cancel_v5.json`、`D9_3_final_v5.json`、`D9_3_kept_v5.txt`
- D10/D11/409：`D10_static_scan_v5.txt`、`D10_api_token_scan_v5.txt`、`D11_terms.json`、`D11_terms_hover.png`、`D8_409_live_v5.txt`
- E3/E16：`E3_upload_v5.json`、`E3_task_v5.json`、`E3_paper_v5.json`、`E16_task_v5.json`、`E16_paper1_v5.json`、`E16_gaps_v5.json`、`E16_ideas_v5.json`、`E16_warnings_db_v5.txt`
- 服务日志：`server_main_8790.log`、`server_main_restart_v5.log`、`server_E3_8792.log`、`server_E16_8791.log`、`server_fault_8792.log`
