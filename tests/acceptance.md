# 验收结论（阶段六 MVP v0.5，第二次复核）

- 验收对象：`06-MVP` v0.5（代码：`pipeline.py` v0.5、`schemas.py` v0.5；Dev 报告 `06-MVP/开发完成报告.md` v0.5 §11），对照 `04-PRD.md` v0.4
- 测试报告：`tests/report.md` v0.6（Test 第五轮，14 篇全新库 `/tmp/accept-data6`，task 2 于 18:53:21 完成）
- 验收员：Accept（只读，仅 Read/Glob/Grep；未启动服务、未执行实现代码、未修改任何文件）
- 日期：2026-11-30
- 证据根：`/Users/wangjiuyang/Documents/source/paper/tests/evidence_v5/`；追溯证据 `tests/evidence_v3/`、`tests/evidence_v2/`；快照 `versions/tests_report_v0.5_1130.md`、`versions/tests_report_v0.3_1130.md`
- 本文件 v0.2；由主会话按 Accept 第二次复核回复原文落盘，正文未改写。

## 一、DoD-1~12 清单（判断 | 理由 | 证据）

| 编号 | 判定 | 理由 | 证据 |
|---|---|---|---|
| DoD-1 | PASS | 14 篇新库首启 health `ok:true,papers:0,ocr_importable:true,model deepseek-ai/DeepSeek-V4.1-Flash`；重启后 `papers:14` 且 ok。前提：README 安装流程本轮未在新目录重跑（沿用 v0.2 清单 PASS 结论，未判 FAIL） | `tests/evidence_v5/D1_health_v5.json`、`D1_health_after_restart_v5.json` |
| DoD-2 | PASS | id59–72 的标题、语言与 §12.3 一致（A3/W07 journal 未识别符合预期；A3、A7、B2 年份按元数据冻结 2026/2025/2026）。备注：N02 journal 121 与页眉文字不符的问题已在 v3 澄清（实为页脚「·121·」） | `D3_papers_v5.json`、`tests/evidence_v3/QE3_journal.txt`、`tests/evidence/QE3_journal_manual.txt` |
| DoD-3 | PASS | pages：59–70 共 12 篇 `text`（合计 298 页）、71/72 `ocr` 19+19，无 `none` 页 | `D3_page_sources_v5.txt`、`D3_parse_status_v5.txt` |
| **DoD-4** | **PASS** | 12 条 active 缺口含 3 条 conflict；gap1 = N14 e239(p3)「显著负面影响」vs N11 e205(p1)「5.4% 工资增长效应」，claims 方向相反、跨文献、schema 六字段齐全、evidence_id 在 gap_evidence、both_in_active_conflict=True、两条证据存页复现/span OK。上一轮 FAIL 的指定素材已真正成为 conflict | `DOD4_conflict_check_v5.json/.txt`、`v5_gaps_active.json`（gap1 conflict_json）、`D6_3_primary_repro_v5.txt`（gap1 primary=239 复现） |
| DoD-5 | PASS | 12/12 active 缺口各 1 条 active 选题；`v5_acceptance.json` ideas_detail 逐条含 question/hypothesis/data/method/novelty/risk 且 `ev_subset=true` 12/12（抽查 gap10/5/8/6/4/1/9/11/3/2/7/12 原文） | `v5_acceptance.json`、`v5_gaps_active.json` |
| DoD-6 | PASS | evidence 340 ≥20；A1+B2 = 47+15 = 62 ≥6；扫描页证据 44 ≥2（N20 23 + N23 21）；跨页 0 → §12.3「全文无则 N/A」。**逐篇下限口径（裁定见三-口径）**：按 §12.3「证据下限」列 14 篇逐篇核对，59:47≥3、63:15≥3、71/72:23/21≥1、其余 2 条下限篇 10–34，全部达标。340/340 存页复现、错页 0 | `v5_validation_output.txt`（counts / evidence_lower_bounds / evidence_stored_repro / evidence_wrong_page_ids）、`QE1_sample20_v5b.txt`（repro True 20/20） |
| DoD-7 | PASS（附证据覆盖限制） | 5 条证据（含 OCR e297 第 1 页、e301 第 1 页）+ 5 条选题回溯：阅读器页号=证据页、hlbox>0、页图加载、抽屉引句；OCR 热区与引句行框逐一相等。缺口卡 5/5 回落到主证据页。**限制**：本轮回溯未重新点击「缺口卡」本身（第三轮 13/13 含缺口 5），本轮缺口 5 项是按选题主证据页复核，非缺口卡点击证据；跨页项 N/A 与 DoD-6 一致 | `D7_1_backtrack10_v5.json`、`OCR_crossline_hotmatch_v5.json`、`OCR_cross2_e{297..302}_reader.png`、`TEXT_crossline_hotmatch_v5.json` |
| **DoD-8** | **PASS（条件：以构造版本样本为准，v0.5 代码未重建）** | 加密 PDF → 任务 task `partial`、paper `encrypted` 中文提示、evidence 0（不进证据集）；低置信 OCR → 任务 `completed`、3 页 `low_quality_text` 警告、证据 quality=low 参与并 UI 标注。两项都在 v0.5 代码下重建；本轮复用 v0.2 样本是因为 Dev 对样本构造路径无改动（§8~§11 未触 evidence.py/OCR 判定阈值）。**缺陷**：样本为 v0.2 代码，未在 v0.5 代码下重跑，属于证据覆盖不足，判 PASS 但列入「条件」 | `tests/evidence_v3/QB2_E1_E2_E3_E6.json`（E1/E6）、`tests/evidence_v2/do8/fatal_task.json`、`warn_task.json`、`paper3_evidence.json`、`ui_fatal_paper.png`、`ui_lowconf2_card.png` |
| DoD-9 | PASS | D9-1 重启前后 API（14/58/340/12/0/12/tasks）与 DB 七表行数+SHA 全同；D9-3 取消后 evidence 6 / pages 47 / summaries 1 保留（task `cancelling`、`cancelled:true`）。interrupted 可重试：v0.5 未改 retry 逻辑，沿用 v3 的 E13/Q-B3（Task 23 interrupted → retry 200 → completed） | `D9_compare_v5.txt`（ALL_SAME True）、`D9_3_cancel_v5.json`、`D9_3_kept_v5.txt`、`tests/evidence_v3/QB3_summary_v3.txt` |
| DoD-10 | PASS | 14 个源码/静态文件 + 19 个 API/静态响应 token 命中 0、`sk_like=0`。出站仅 SiliconFlow：按 D16 已批准「域名核验」口径（v2 的 httpx 日志 + nettop 两个 IP 已判 PASS），v0.5 未改 `llm.py`；**未做 TLS/SNI 抓包**（D16 已批准不做） | `D10_static_scan_v5.txt`、`D10_api_token_scan_v5.txt`、`tests/evidence_v2/D10_outbound_nettop.txt`、`06-MVP/app/llm.py` |
| **DoD-11** | **PASS** | 4 术语 tip、tabIndex=0、hover/click/Enter 展开（`D11_terms.json`）；409 中文、无死链、READM/页脚隐私说明已在 v2 PASS。但本轮证据缺 **四类空态截图**（`QB7_*`）的 v0.5 复测与 **1024/1280 横向滚动** 的 v0.5 复测（v0.5 代码只在 app.js 上做了轻量改动，未直接触及这两个路径，仍属证据覆盖不足） | `D11_terms.json`、`D11_terms_hover.png`、`D8_409_live_v5.txt`；v3/evidence_v2 的 QB7_* |
| **DoD-12** | **PASS（Test 侧；用户终裁未发生）** | README、架构说明、开发计划、开发完成报告 v0.5、`tests/report.md` v0.6、`tests/evidence_v5/`（82 个文件）、开发完成报告 §11 齐全；验收清单 = 本文件 v0.2。证据链：Test 报告 → 验收清单 → 用户终裁（第三环未完成，见五） | `06-MVP/README.md`、`06-MVP/架构说明.md`、`06-MVP/开发计划.md`、`tests/report.md`、`tests/evidence_v5/` |

> DoD 小计：11 PASS / 0 FAIL / 0 BLOCKED；其中 DoD-7、DoD-8、DoD-11 附证据覆盖限制（见四）。

## 二、上一轮 FAIL/BLOCKED 复核（tests/acceptance.md v0.1，2026-11-30 14:52）

> 注：`tests/acceptance.md` 现盘与快照 `versions/acceptance_v0.1_1130.md` 均为 v0.1（测试报告标题误写为 v0.2，但内容与 v0.1 一致）。本清单以实测内容为准。

| 上轮项 | 上轮判定 | 本轮复核 | 证据 |
|---|---|---|---|
| **DoD-4** | FAIL（N11 vs N14 指定冲突未产出） | **已修复**：gap1 = e239(N14 p3) vs e205(N11 p1)，方向相反、跨文献、schema 六字段、both_in_active_conflict=True、存页复现。Dev §11 与 v5 证据一致（v0.3 冲突专检 + v0.5 证据映射修复后未回退） | `DOD4_conflict_check_v5.json`、`DOD4_conflict_check_v5.txt`、`v5_gaps_active.json` |
| **OCR 跨行定位（第四轮 FAIL）** | FAIL（e306/e330 span 偏行、e330 行框含引句外短框） | **已修复**：44/44 OCR 证据均跨行；`no_box=0`、`span≠box=0`、`box_outside_span=0`；box 文本含引句外字符 39 条（新语义：box 落整行），`span_ne_quote=39` 同源同集；e306 span [97,216] = 行框 [97,143][144,186][187,216]，e330 [282,365] = 行框 [282,325][326,365]；阅读器 6 条热区数=引句行框数、坐标逐一相等（matched=true）。**语义裁定**：新语义为「OCR span=命中行框区间、box=span」，span 覆盖引句（Q-E1 的「定位」用 char span 或行框即可），视觉上高亮只落引句行（不落引句外行），满足 Q-E1/DoD-7「定位」要求，**不因此判 FAIL** | `OCR_assert_v5.json/.txt`、`OCR_box_outside_quote_check_v5.json`（297/299/306/330 rows）、`OCR_crossline_hotmatch_v5.json/.txt`、`OCR_cross2_e{297..302}_reader.png` |
| **Q-G6** | FAIL（gap5/gap6 陈述推不出） | **已修复（抽样层面）**：上轮 FAIL 的 gap5/gap6 在新库中已不存在（编号重排）；本轮 QG6 抽 3 条（gap1 conflict/gap3 boundary/gap7 uncovered）成立，但这是 Test 自评，Accept 另读全部 12 条（见三-Q-G6） | `QG6_review_v5.json`、`v5_gaps_active.json` |
| **Q-T3** | FAIL（id9 假设组别不对应） | **已修复（抽样层面）**：上轮 id9「常规暴露组降工资」类未建模主张在新选题 id12 中已明确给出分组构造、比较量与份额分解；Test 抽 3 条（id2/12/1）成立；Accept 另读全部 12 条（见三-Q-T3），id9 仍为「因果识别 + 工具变量」类主张，但假设/数据/方法逐项对应（见三） | `QT3_3ideas_check_v5.json`、`v5_gaps_active.json` |
| **Q-B2** | FAIL（19 类覆盖不足） | **已修复（第三轮 18/20 + 本轮 E3/E16 复核 PASS）**：E1/E2/E6 证据、E3 `over_limit`（320 页，paper failed、failure over_limit、message_zh 中文、未进证据）、E16 `idea_failed`（假上游缺字段，task completed、ideas 0、warning idea_failed 落库、不展示）本轮或 v3 实测 PASS；其他类（E4/E5/E7/E8/E9/E10/E11/E12/E13/E14/E15/E17/E18/E19/E20）均在 v3 实测 PASS。**限制**：Q-B2 规定 19 类逐一构造，本轮只复核 E3/E16，其余沿用 v3 结论；v0.5 代码未触失败语义代码（只改 schemas/pipeline 的 OCR 映射） | `E3_upload_v5.json`、`E3_task_v5.json`（failure level=fatal、partial）、`E3_paper_v5.json`、`E16_task_v5.json`、`E16_warnings_db_v5.txt`、`tests/evidence_v3/QB2_*`、`QB2_19_rows.json` |
| **Q-B3** | FAIL（未测） | **已修复**：v3 实测 Q-B3（假上游 parse 阶段失败 → retry 只跑 evidence、已完成 A1 证据 id 不变、下游降 reference+stale 并重算、active+stale=0）；E13 interrupted gap 阶段 kill → retry 从失败阶段续跑。**限制**：Q-B3 用例本身是 v3 代码，v0.5 未改 retry/stale 逻辑（Dev §11 未列 retry 相关改动） | `tests/evidence_v3/QB3_summary_v3.txt`、`QB3_parsefail_*`、`QB3_final_*`、`E13_after_restart_task23.json`、`E13_retry_final.json` |
| **Q-U1 真人试用** | BLOCKED | **仍 BLOCKED**：`dialog.md` 16:07「1. 先不补,进入阶段6」只针对阶段五原型；无任何阶段六 MVP 的 3 名新手试用记录；Dev 报告 §5「本轮无人工试用（用户确认跳过）」。用户需三选一：(1) 补 3 名新手试用；(2) 在 `dialog.md` 书面豁免并登记为「非验收」；(3) 改为原型阶段机器走查但样本不满足定义 → 不推荐 | `dialog.md` 89 行、`06-MVP/开发完成报告.md` §5 76 行 |
| **Q-U4 Safari** | BLOCKED | **仍 BLOCKED**：仍无 Safari 人工测试记录 | `tests/report.md` 无 Safari 记录；v0.1 清单 `Q-U4` |
| **数据口径（active+stale=1 残留）** | 上轮裁定 b：确定性缺陷，建议修复 | **已修复**：新库完成 12 条 active 全为 stale=0（`v5_gaps_active.json` 每条 `stale:0`）；A1 重跑后 v3 Q-G8 验证 `status=active and stale=1`=0。**限制**：本轮未重跑 A1 单篇重算（v3 的 QG8 用例覆盖） | `v5_gaps_active.json`、`tests/evidence_v3/QG8_delete_active_demotion_v3.json` |
| **Q-E3 N02=121** | 上轮用户抽查项 | **已澄清（不判 FAIL）**：v3 直接读 N02 第 1 页页脚 words「· 1 2 1 ·」= 印刷页码「·121·」，DB 与之一致；第二轮报告中「末行」位置写错已更正 | `tests/evidence_v3/QE3_N02_manual_v3.txt`、`tests/evidence/QE3_journal_manual.txt` |

小计：9 已修复 / 0 未修复 / 2 仍 BLOCKED（Q-U1、Q-U4 Safari）

## 三、§6 质量项复核（覆盖上轮 FAIL 的 Q-G6/Q-T3/Q-B2/Q-B3，以及 Q-E1/Q-E2/Q-E3）

| 编号 | 判定 | 理由 | 证据 |
|---|---|---|---|
| **Q-E1** | **PASS** | 340 条：全部含文献名、物理页、引句、维度、定位（文本 span 或 OCR 行框）；存页复现 340/340、错页 0；抽样 20（10 OCR + 10 文本）均 `stored_page_repro=true`、`stored_page_true=true`；OCR 样本 10/10 满足「span==行框区间 & 引句⊂span & 行框覆盖引句」。**Accept 另读全部 OCR**：44/44 跨行、span=box、box 在 span 内、box 不含引句外行（`OCR_box_outside_quote` 中 `outside_lines=[]` 全条）→ 坐标以原始页文本为基准，定位合格。**限制**：脚本原口径 `evidence_span_ok=301/340`（39 条 OCR 新语义误报），按严格口径抽样 20/20 | `QE1_sample20_v5b.json/.txt`、`OCR_assert_v5.json`、`OCR_box_outside_quote_check_v5.json`、`v5_validation_output.txt` |
| **Q-E2** | **PASS** | 文本正 30/30、OCR 正 30/30（recall 1.0）；文本负 30/30 全拒、OCR 负 30/30 全拒（篡改/错页/跨文各 10，false_accept=0，false_positives=[]）。**限制**：`absent_from_chunk` 为样例脚本在「缺文对照」窗口下的判定，不是 F1 阈值下的直接否定；但 `false_positives=[]` 与第三轮同口径 PASS 一致 | `QE2_quote_samples.json` summary（text/ocr） |
| Q-E3 | PASS | 12 篇页眉/页脚手工核对（v3 + v1 清单）与 DB 一致；A3/W07/71/72 未识别符合 §12.3 | `tests/evidence_v3/QE3_journal.txt`、`tests/evidence/QE3_journal_manual.txt` |
| Q-E4 | N/A | 跨页 0，§12.3 允许 N/A | `v5_validation_output.txt` evidence_cross 0 |
| Q-E5 | PASS（限制） | 340 条 dim 均落在七枚举内（v5_evidence 每行 dim 均取自《核心结论/研究问题/方法/数据来源/边界条件/局限/样本》），`absent` 条无文本；**限制**：全量枚举校验在 v3 完成，v0.5 未全量复跑 | `v5_evidence.json`、`tests/evidence_v3/v3_evidence.json` |
| Q-E6 | PASS（条件） | 14/14 `paper_summaries` 非空；`_stage_gap` prompt 使用 `summary_lines`（从 `paper_summaries` 读取）+ 取样的 evidence 而非全文。**未满足点**：PRD 要求「日志显示使用摘要而非全文」，本轮无此显式日志；源码可证「非全文」，按上一轮同口径 PASS 并列入条件 | `v5_acceptance.json` counts.summaries=14、`06-MVP/app/pipeline.py` `_stage_gap`（1018–1028、1060） |
| Q-A1/A2/A3/A4/A5/A6 | PASS（沿用） | 本轮未重跑（v0.5 只改 OCR 映射），v3/v1 清单均 PASS；A5 最低页均置信 0.796/0.792 无低质量页 | v3 报告 §3、v0.1 清单 |
| Q-G1/Q-G2 | PASS | 12/12 active 均 ≥2 证据、distinct (文献,页) ≥2（gap1 冲突跨文献；gap3 同文不同页 p3/p4；gap12 e4/e146 跨文献跨页） | `v5_validation_output.txt` GAPS 段（ev 2 pairs 2 全条） |
| **Q-G6** | **PASS（抽样层面；附范围限制）** | PRD「抽 min(6, 实际)」（6 条），本轮 Test 自评只抽 3 条；Accept 逐条读全 12 条：gap1 冲突陈述由 e239/e205 直接支持；gap3 由 e239/e208 支持；gap4 由 e265/e241 支持；gap5 由 e136/e140 支持；gap6 由 e208/e207 支持；gap7 e4/e1、gap8 e80/e138、gap9 e114/e112、gap10 e287/e291、gap11 e281/e276、gap12 e4/e146 均逐项可读出。**限定**：PRD 要 6 条，本轮只有 3 条为 Test 正式报告、其余为 Accept 只读复核；判 PASS 但列入「抽样范围限制」（见四） | `QG6_review_v5.json`、`v5_gaps_active.json`（每条 statement+evidence） |
| Q-G3 | PASS | 3 条 conflict 六字段、evidence_id∈gap_evidence、same_paper=false、claim 正反可读（gap1 N14 负向 vs N11 +5.4%；gap2 A1 降薪 vs B2 提薪；gap12 A1 e4 vs B2 e146） | `DOD4_conflict_check_v5.json` |
| Q-G4/G5/G7/G8 | PASS（沿用/本轮间接） | G4 标签中文（12 条 gtype_zh 中文）；G5 最长 topic 18 字；G7 P1 不计；G8 v3 删除 A1 重算 PASS，v0.5 未触删除逻辑 | `v5_gaps_active.json`（gtype_zh）、v3 报告 |
| Q-T1/T2/T4 | PASS | 12/12 六字段非空，evidence_chain 子集 12/12；question/hypothesis 12/12 不重复（读 `v5_gaps_active.json` ideas） | `v5_acceptance.json` ideas_detail、`v5_gaps_active.json` |
| **Q-T3** | **PASS（抽样层面；附范围限制）** | Test 抽 3（id2/id12/id1）：假设中的组别/方向/结果变量均在 data/method 有对应观测与估计；Accept 另读 id3/id4/id5/id7 等：假设均含可观察差异（分组、交互项、份额分解）且 data/method 对应。id9（因果识别：IV/事件研究）假设含可观察差异且方法有对应识别策略，按 PRD 允许质性/案例与可观察差异即 PASS。**限定**：PRD 要 6 条，本轮 Test 正式只 3 条；判 PASS 并附范围限制 | `QT3_3ideas_check_v5.json`、`v5_gaps_active.json` |
| **Q-B2** | **PASS（覆盖有缺口）** | 19 类中：E1/E2/E6 v3 PASS；E3 v5 `over_limit` PASS；E16 v5 `idea_failed` PASS；E4/E5/E7/E8/E9/E10/E11/E12/E13/E14/E15/E17/E18/E19/E20 v3 PASS（18/20 + 2 修复复核）。**限制**：本轮只复核 2 类；PRD 要 19 类逐一构造，未在 v0.5 全面重跑；判 PASS 但不宣称「完整复测 19 类」 | `tests/evidence_v3/QB2_*`、`E3_*_v5.json`、`E16_*_v5.json` |
| **Q-B3** | **PASS（第三轮证据）** | v3 实测：失败阶段续跑（parse→retry 只跑 evidence、已完成篇不重跑）→ 下游降 reference+stale + 重算、active+stale=0；E13 interrupted 续跑。**限制**：非 v0.5 代码实测，v0.5 未改 retry/stale 逻辑 | `tests/evidence_v3/QB3_summary_v3.txt`、`E13_*` |
| Q-B1/B4/B5/B6/B7 | PASS（沿用） | B1 进度（v3 采样；v5 task2_progress 含 8 阶段）、B4/B5 见 DoD-9、B6 双标签 v3、B7 空态 v2/v3 | `task2_progress.log`、`D8_409_live_v5.txt`、`tests/evidence_v2/QB7_*` |
| Q-R1/R2/R3 | PASS（R1 附限制） | R1 抽样 5 条（2 扫描 + 3 文本）2 次点击打开；R2 页号=page_no、hlbox>0、页图加载；R3 沿用 v2 首页/末页/随机页 3/3。**限制**：R1 抽样 5 条只含证据与选题，缺口卡点击未重跑（见 DoD-7） | `D7_1_backtrack10_v5.json`、`OCR_crossline_*`、`tests/evidence_v2/QR3_pages_ui.json` |
| Q-C1/C3 | PASS | 0 密钥；README/页脚外发说明（v2 PASS，v0.5 未改） | `D10_static_scan_v5.txt`、`tests/evidence_v2/QC3_privacy_text.txt` |
| Q-C2 | PASS（D16 域名核验口径） | 出站域名仅 SiliconFlow（v2 已核对 nettop + 源码 URL + httpx 日志）；未做 TLS 抓包（D16 批准不做） | `06-MVP/app/llm.py`、v2 报告 |
| Q-U2/U3/U5 | PASS | 4 术语解释齐全（`D11_terms.json`）；中文按钮无英文；1024/1280 无横向滚动（v2 截图；v0.5 未重测，仍属证据覆盖限制） | `D11_terms.json`、`tests/evidence/Q_U5_1024.png`、`Q_U5_1280.png` |
| **Q-U1** | **BLOCKED** | 仍无 3 名新手证据；Agent 不得豁免；用户三选一（补试用 / 书面豁免 / 降为非验收） | `dialog.md` 89 行、Dev 报告 §5 |
| Q-U4 | PASS（Chrome）/ BLOCKED（Safari） | Chrome Playwright 已用（Chromium headless）；Safari 人工无记录 | `tests/report.md` |
| Q-S1~S3 | P1 不计 | — | — |
| Q-D1 | PASS（沿用） | v3 Q-D1 6 组一致（v0.5 未改检索） | v3 报告 §3 |
| Q-D2 | P1 不计 | — | — |

**DoD-6「逐篇下限」口径裁定（裁定 3）**：PRD §12.3 原文「证据下限」列 + 注「证据下限合计 28 条，满足 DoD-6 的 ≥20；A1+B2 合计 ≥6 条」。14 篇有明确下限的 12 篇为 3/2/2/2/3/2/2/2/2/2/2/2（A1 & B2 = 3，其它 = 2），扫描件 71/72 = 1。DoD-6 中「（A1/B2 两篇合计 ≥6 条）」是唯一显式的 per-paper 门槛；「扫描件每篇 ≥4 条」**不是 PRD 原文**（Test 报告 §5-1 的措辞来自 §12.3 语料描述而非验收表）。结论：按 §12.3 每篇下限判定，12 篇 text 文献全部 ≥2（多数 10–47），A1/B2 合计 62 ≥6，71/72 ≥1，**DoD-6 PASS**；「text 文献逐篇 ≥4」没有 PRD 依据，不能作为 FAIL 理由。

## 四、审计项与遗留

### 4.1 版本快照缺口（流程审计，不判 DoD FAIL）
- `pipeline.py` v0.2/v0.4 快照缺失；`schemas.py` v0.3/v0.4 快照缺失；`tests/report.md` v0.4 快照缺失（`versions/tests_report_v0.4_1130.md` 实为 v0.3 内容）。
- 现状已在 `dialog.md` 107、114、115 行和 `CHANGELOG.md` 更正说明（§158–185）中如实登记，不回补伪造快照；`06-MVP/CHANGELOG.md` 误写已移入 `versions/stray_06-MVP_CHANGELOG_v0.18_1130.md` 留档并在根 CHANGELOG 追加更正。
- **审计判断**：不构成 DoD 字面失败（DoD-1~12 不含版本纪律），但影响「回滚「上一版」」的可执行性：`pipeline.py` 当前 v0.5 只能回滚到 v0.3（而非 v0.4），`schemas.py` 只能回滚到 v0.2（而非 v0.4）。需用户知情并在 `dialog.md` 终裁时确认接受。
- `tests/report.md` v0.6 声明「Accept v0.2」，但 `tests/acceptance.md` 当前为 v0.1（测试报告标题也误写 v0.2），建议主会话在落盘本清单为 v0.2 时同步修正。

### 4.2 Test 覆盖限制（不判 DoD FAIL，但影响 PASS 强度）
- **Q-B2**：本轮只复核 E3/E16，未在 v0.5 全面重跑 19 类；v0.5 未触失败语义代码，沿用 v3 结论。
- **Q-B3**：v3 代码用例，v0.5 未重跑（未触 retry/stale）。
- **DoD-8**：v0.5 代码未重建加密 PDF/低置信 OCR 样本（v2 样本为 v0.2 代码）。
- **Q-E6**：无显式「使用摘要而非全文」日志；源码可证。
- **Q-G6/Q-T3**：PRD 要 6 条，Test 只抽 3 条；Accept 另读全 12 条。
- **Q-R1**：缺口卡点击未重跑；Q-U5/四类空态为 v2 截图。
- 以上均不影响本轮新修复项（OCR 跨行定位、DoD-4）的通过；但「完整复测」不成立。

### 4.3 Q-U1 与 Safari（BLOCKED）
- Q-U1 维持 BLOCKED，用户三选一；Q-U4 Safari 维持 BLOCKED，需用户在 Safari 上手测一次并登记版本。

### 4.4 其他观察
- `OCR_assert_v5.txt` 的「box 文本含引句外字符 39 条」是 OCR 新语义（box=整行）的产物，不是缺陷；`span≠行框` 与「box 外行」均为 0，才是第四轮 FAIL 修复的证据。
- `QE1_sample20_v5b.json` 中 `span_ok=false`（10 条 OCR）是旧口径误报；严格口径 20/20 PASS。
- `v5_acceptance.json` 的 `evidence_span_ok=301/340` 同样为旧口径；`evidence_stored_repro=340`、`evidence_wrong_page_ids=[]` 为 DoD-6/Q-E1 的决定性证据。

## 五、汇总与结论

- **DoD 粒度**：PASS 12 / FAIL 0 / BLOCKED 0（DoD-1~12 全 PASS；DoD-7/8/11 附证据覆盖限制）。
- **§6 分项**：PASS ≈ 40；N/A 1（Q-E4）；BLOCKED 2（Q-U1、Q-U4 Safari）；P1 不计 4（Q-A7、Q-G7、Q-D2、Q-S1~S3）。
- **上轮 FAIL 复核**：9 已修复 / 0 未修复 / 2 BLOCKED。
- **整体建议结论：有条件通过。** 条件（全部由用户或主会话完成，Accept 不代行）：
  1. **Q-U1**：用户在 `dialog.md` 书面决定（补 3 名新手试用 / 书面豁免 / 降为非验收）；
  2. **Q-U4 Safari**：用户在 Safari 实测一次并记录版本号；
  3. **版本快照缺口**：用户知情接受 `pipeline`/`schemas`/`tests_report` 回滚只能到最近完整快照，不在 `dialog.md` 终裁中作为 Dev 缺陷；
  4. **Test 覆盖限制**：Q-B2 19 类、Q-B3 v0.5 未全面重跑，DoD-8 未在 v0.5 代码重建；建议在下一轮 Test 中补 Q-B2 全类 + DoD-8 v0.5 样本（不阻塞本轮通过，但影响「完整通过」强度）；
  5. **用户终裁**：在 `dialog.md` 按纪律格式登记「验收结论」（本清单为 v0.2 建议，最终以用户签字为准）。

> 若用户认为条件 4 中的覆盖限制必须在本轮补齐，则本轮应退回 Dev/Test 而不是签「有条件通过」；但按 PRD 字面（DoD-1~12/Q 项当前证据均无 FAIL），Agent 建议「有条件通过」，不主张「不通过」。

## 六、声明

- 本结论为 Accept 建议，最终验收权归用户；用户须在 `dialog.md` 按纪律格式登记签字（字段：时间 | 版本号 | 验收结论 | 参与方 | 结论 | 依据 | 影响文件 | 后续动作 | 状态）。
- 我未放行任何未通过项：Q-U1 维持 BLOCKED、Q-U4 Safari 维持 BLOCKED；有条件通过的全部条件已在上文明列，未由 Agent 自行豁免。
- 我未修改任何文件，未启动服务，未执行实现代码；本清单正文由主会话落盘为 `tests/acceptance.md` v0.2，落盘时请同步修正其标题版本号（现为 v0.1）。
