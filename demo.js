/* ============================================================
   AI 缺口挖掘助手 · 前端（接真实 API）
   数据全部来自 /api/*；密钥只存在于服务端。
   ============================================================ */
"use strict";

const DIMS = ["研究问题","数据来源","样本","方法","核心结论","局限","边界条件"];
const GTYPE_CN = {conflict:"结论冲突",uncovered:"未覆盖",boundary:"边界未验证"};
const GTYPE_CLS = {conflict:"conflict",uncovered:"uncovered",boundary:"boundary"};
const ST = {
  papers: [], selected: new Set(),
  evidence: [], gaps: [], refGaps: [], ideas: [],
  view: "evidence", refMode: false, search: "",
  current: null, task: null, poll: null,
  health: {}, pendingFiles: []
};

const $ = (s, r=document) => r.querySelector(s);
const $$ = (s, r=document) => [...r.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const paperById = id => ST.papers.find(p => p.id === id);
const evById = id => ST.evidence.find(e => e.id === id);

function toast(msg) {
  const t = $("#toast"); t.textContent = msg; t.classList.add("show");
  clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove("show"), 2600);
}

async function api(path, opts={}) {
  if (window.DEMO) return window.DEMO.api(path, opts);
  const res = await fetch("/api" + path, {
    headers: opts.body && !(opts.body instanceof FormData) ? {"content-type":"application/json"} : {},
    ...opts,
    body: opts.body && !(opts.body instanceof FormData) ? JSON.stringify(opts.body) : opts.body
  });
  let data = null;
  try { data = await res.json(); } catch(e) { data = null; }
  if (!res.ok) {
    const err = new Error((data && data.message_zh) || ("请求失败（HTTP " + res.status + "）"));
    err.status = res.status; err.code = data && data.code; err.data = data;
    throw err;
  }
  return data;
}

function fmtErr(e) {
  if (e && e.data && e.data.message_zh) return e.data.message_zh;
  return (e && e.message) || "操作失败";
}

/* ---------------- 文献清单 ---------------- */
function visiblePapers() {
  const t = $("#fTopic").value, y = $("#fYear").value, l = $("#fLang").value;
  const q = $("#fText").value.trim().toLowerCase();
  return ST.papers.filter(p =>
    (!t || (p.topics || []).includes(t)) &&
    (!y || p.year === y) &&
    (!l || p.lang === l) &&
    (!q || (p.filename || "").toLowerCase().includes(q) || (p.title || "").toLowerCase().includes(q)));
}

function renderFilters() {
  const t = $("#fTopic"), y = $("#fYear");
  const curT = t.value, curY = y.value;
  const topics = new Set();
  ST.papers.forEach(p => (p.topics || []).forEach(x => topics.add(x)));
  t.innerHTML = '<option value="">全部主题</option>' + [...topics].map(x => `<option ${x===curT?"selected":""}>${esc(x)}</option>`).join("");
  const years = [...new Set(ST.papers.map(p => p.year).filter(Boolean))].sort().reverse();
  y.innerHTML = '<option value="">全部年份</option>' + years.map(x => `<option ${x===curY?"selected":""}>${esc(x)}</option>`).join("");
}

function paperStatus(p) {
  if (p.parse_status === "failed") return ["failed", "解析失败"];
  if (p.source === "testset") return ["testset", "测试集·仅登记"];
  const m = {pending:["pending","待解析"], parsed:["parsed","已解析"], ocr:["ocr","已OCR"], partial:["partial","部分OCR"]};
  return m[p.parse_status] || ["pending", p.parse_status || "待解析"];
}

function renderPapers() {
  const list = $("#paperList"), items = visiblePapers();
  $("#paperCount").textContent = `${ST.papers.length} 篇 · 显示 ${items.length}`;
  if (!ST.papers.length) {
    list.innerHTML = `<div class="empty-hint">还没有文献。<br>点顶部「上传 PDF」开始。</div>`;
    return;
  }
  list.innerHTML = items.map(p => {
    const [cls, txt] = paperStatus(p);
    const topics = (p.topics || []).map(x => `<span class="tag">${esc(x)}</span>`).join("") || `<span class="tag">主题未识别</span>`;
    const fail = (p.failures || []).map(f => `<div class="errline">✕ ${esc(f.message_zh || f.failure_code)}</div>`).join("");
    const warn = (p.warnings || []).map(w => `<div class="warnline">⚠ ${esc(w.message_zh || w.warning_code)}</div>`).join("");
    const src = p.source === "testset" ? `<span class="source-tag">测试集</span>` : "";
    return `<div class="paper ${ST.selected.has(p.id)?"sel":""}" data-pid="${p.id}">
      <input type="checkbox" ${ST.selected.has(p.id)?"checked":""} data-chk="${p.id}" ${p.source==="testset"?"disabled":""}>
      <div class="meta">
        <div class="name" title="${esc(p.filename)}">${esc(p.title || p.filename)}</div>
        <div class="sub"><span class="st ${cls}">${txt}</span>${src}<span>${esc(p.year_cn || p.year || "年份未识别")}</span><span>${esc(p.lang_cn || "")}</span><span>${p.pages ? p.pages + " 页" : "—"}</span>${p.evidence_count ? `<span>证据 ${p.evidence_count}</span>` : ""}</div>
        <div class="tags">${topics}</div>
        ${(p.failures && p.failures.length) ? fail : ""}
        ${(p.warnings && p.warnings.length) ? warn.slice(0, 400) : ""}
      </div>
    </div>`;
  }).join("");
  $$("[data-chk]", list).forEach(cb => cb.onchange = e => {
    const id = +e.target.dataset.chk;
    e.target.checked ? ST.selected.add(id) : ST.selected.delete(id);
    renderPapers();
  });
  $$(".paper", list).forEach(el => el.onclick = e => {
    if (e.target.tagName === "INPUT") return;
    openPaperDrawer(+el.dataset.pid);
  });
  renderPaperRowActions(list);
}

async function loadPapers() {
  const d = await api("/papers");
  ST.papers = d.papers || [];
  // 已删文献从勾选集合移除
  const ids = new Set(ST.papers.map(p => p.id));
  [...ST.selected].forEach(id => { if (!ids.has(id)) ST.selected.delete(id); });
  renderFilters(); renderPapers();
}

/* ---------------- 上传 ---------------- */
function openUpload() {
  ST.pendingFiles = [];
  $("#uploadList").innerHTML = "";
  $("#mUpload").classList.remove("hidden");
}
function stageFiles(files) {
  const pdfs = files.filter(f => /\.pdf$/i.test(f.name) || f.type === "application/pdf");
  const box = $("#uploadList");
  if (!pdfs.length) { box.innerHTML = `<div class="src" style="color:var(--conflict);margin-top:10px">没有可用的 PDF 文件。</div>`; return; }
  ST.pendingFiles = pdfs;
  box.innerHTML = `<table class="filetable"><thead><tr><th>文件</th><th>大小</th><th>状态</th></tr></thead><tbody>
    ${pdfs.map(f => {
      const big = f.size > 100*1024*1024;
      return `<tr><td class="mono" style="word-break:break-all;font-size:12px">${esc(f.name)}</td><td>${(f.size/1024/1024).toFixed(1)} MB</td><td style="color:${big?"var(--conflict)":"var(--ok)"}">${big?"超过 100 MB":"待上传"}</td></tr>`;
    }).join("")}
  </tbody></table>`;
}
async function doUpload() {
  if (!ST.pendingFiles.length) { toast("请先选择 PDF 文件"); return; }
  const fd = new FormData();
  ST.pendingFiles.forEach(f => fd.append("files", f, f.name));
  $("#upConfirm").disabled = true;
  try {
    const r = await api("/papers", {method:"POST", body:fd});
    const msgs = [];
    (r.results || []).forEach(x => {
      if (x.status === "added") msgs.push(`${x.filename}：已加入`);
      else if (x.status === "duplicate") msgs.push(`${x.filename}：已存在`);
      else msgs.push(`${x.filename}：${x.message_zh || x.code}`);
    });
    $("#mUpload").classList.add("hidden");
    await loadPapers();
    toast(`上传完成：新增 ${r.added}，重复 ${r.duplicates}，错误 ${r.errors}`);
    if (r.errors) {
      const errs = r.results.filter(x => x.status === "error").map(x => `${esc(x.filename)}：${esc(x.message_zh)}`).join("<br>");
      confirmDialog("部分文件未加入", errs, null, "知道了");
    }
  } catch (e) { toast(fmtErr(e)); }
  finally { $("#upConfirm").disabled = false; }
}

/* ---------------- 任务：创建 / 进度 / 取消 / 重试 ---------------- */
const STAGE_ORDER = [["meta","元数据"],["parse","解析"],["ocr","OCR"],["topic","主题"],["summary","逐篇摘要"],["evidence","证据"],["gap","缺口"],["idea","选题"]];
const STATE_CN = {queued:"排队中",running:"分析中",completed:"已完成",partial:"部分完成",failed:"失败",cancelled:"已取消",interrupted:"已中断"};
const TASK_STAGE_CN = {meta:"元数据",parse:"解析",ocr:"OCR",topic:"主题",summary:"逐篇摘要",evidence:"证据",gap:"缺口",idea:"选题"};

async function startTask(ids) {
  try {
    const r = await api("/tasks", {method:"POST", body:{paper_ids: ids}});
    ST.task = {id:r.task_id, state:r.state || "queued", stage:"meta", total:r.total || ids.length, done:0,
               stages:[], items:[], logs:[], warnings:[], failures:[], token_used:0};
    toast("已开始分析"); renderMain(); pollTask(r.task_id);
  } catch (e) {
    toast(fmtErr(e));
    if (e.status === 409) loadActive();
    if (e.code === "llm_not_configured") confirmDialog("模型未配置", "当前环境没有配置模型密钥（ANTHROPIC_AUTH_TOKEN），上传与解析可用，但主题/摘要/证据/缺口/选题需要模型。<br>请按 README 配置后重启服务。", null, "知道了");
  }
}
async function loadActive() {
  try {
    const d = await api("/tasks/active");
    if (d.task) { ST.task = d.task; renderMain(); pollTask(d.task.id); }
  } catch(e) {}
}
function pollTask(id) {
  clearInterval(ST.poll);
  const tick = async () => {
    try {
      const t = await api("/tasks/" + id);
      ST.task = t; renderTaskProgress();
      if (!["queued","running"].includes(t.state)) {
        clearInterval(ST.poll); ST.poll = null;
        await Promise.all([loadPapers(), loadResults()]);
        $(".center-head .tabs") && setView(ST.view, true);
      }
    } catch (e) { clearInterval(ST.poll); ST.poll = null; }
  };
  tick();
  ST.poll = setInterval(tick, 1500);
}

function renderTaskProgress() {
  const T = ST.task; if (!T) return;
  $("#taskPill").classList.remove("hidden");
  const running = ["queued","running"].includes(T.state);
  $("#pillText").textContent = `${STATE_CN[T.state] || T.state} · ${T.stage_zh || TASK_STAGE_CN[T.stage] || ""}${T.total ? " · " + T.done + "/" + T.total : ""}`;
  const cur = T.current_paper ? esc(T.current_paper.title || T.current_paper.filename) : "—";
  const stageStates = {};
  (T.stages || []).forEach(s => stageStates[s.stage] = s.state);
  const curIdx = STAGE_ORDER.findIndex(([k]) => k === T.stage);
  const tags = STAGE_ORDER.map(([k, cn], i) => {
    const ss = stageStates[k];
    let cls = "";
    if (ss === "done") cls = "done";
    else if (ss === "running") cls = "now";
    else if (ss === "failed") cls = "fail";
    else if (i === curIdx && running) cls = "now";
    return `<span class="${cls}">${cn}</span>`;
  }).join("");
  const failers = (T.items || []).filter(i => i.state === "failed");
  const failHtml = failers.length ? `<div class="banner-err">${failers.map(i => `✕ ${esc(i.title || i.filename)}（${esc(TASK_STAGE_CN[i.stage] || i.stage)}）：${esc(i.detail || i.error_code)}`).join("<br>")}</div>` : "";
  const warnHtml = (T.warnings || []).slice(0,6).map(w => `<div class="mini-src">⚠ ${esc(w.filename)}：${esc(w.message_zh)}</div>`).join("");
  const logs = (T.logs || []).slice(0, 10).map(l => `<div>${esc(l.ts.slice(11))} · ${esc(l.message)}</div>`).join("");
  let note = "";
  if (T.note) { try { const n = JSON.parse(T.note); if (n.gaps_rejected && n.gaps_rejected.length) note = `<div class="note">门槛拒绝清单（${n.gaps_rejected.length}）：${n.gaps_rejected.slice(0,8).map(esc).join("；")}</div>`; } catch(e) {} }
  const errBox = T.error_code ? `<div class="banner-err">任务失败：${esc(T.error_code)}${T.note && !note ? " —— " + esc(String(T.note).slice(0, 300)) : ""}</div>` : "";
  $("#mainBody").innerHTML = `<div class="progress">
    <div class="row" style="justify-content:space-between">
      <div><b>${STATE_CN[T.state] || T.state}</b> <span class="src">${running ? "当前文献：" + cur : ""}${T.state==="cancelled" ? "（已完成的结果保留）" : ""}</span></div>
      <div class="src">完成 ${T.done}/${T.total}${T.token_used ? " · tokens " + T.token_used.toLocaleString() : ""}</div>
    </div>
    <div class="bar"><i style="width:${T.total ? Math.round(T.done / T.total * 100) : 5}%"></i></div>
    <div class="stage-tags">${tags}</div>
    ${errBox}${failHtml}
    <div class="row" style="margin-top:12px">
      ${running ? `<button class="btn sm danger" id="btnCancel">取消任务（已完成结果保留）</button>` : ""}
      ${["failed","interrupted","cancelled"].includes(T.state) ? `<button class="btn sm" id="btnRetryAll">重试失败阶段</button>` : ""}
      ${failers.length ? `<button class="btn sm" id="btnRetryTask">重试本任务失败文献</button>` : ""}
      ${["completed","partial","failed","cancelled","interrupted"].includes(T.state) ? `<button class="btn sm" id="btnBackResults">返回结果</button>` : ""}
    </div>
    <div class="note">数据说明：分析时文献片段会发送至 SiliconFlow（deepseek-ai/DeepSeek-V4.1-Flash）。单活跃任务：重复发起会被拒绝。</div>
    ${warnHtml ? `<div style="margin-top:6px">${warnHtml}</div>` : ""}
    ${note}
    <div class="log">${logs}</div>
  </div>`;
  if ($("#btnCancel")) $("#btnCancel").onclick = async () => {
    try { await api(`/tasks/${T.id}/cancel`, {method:"POST"}); toast("已请求取消；已完成的结果保留"); }
    catch(e) { toast(fmtErr(e)); }
  };
  const retry = async () => {
    try {
      const r = await api(`/tasks/${T.id}/retry`, {method:"POST", body:{}});
      toast("已重新发起（从失败阶段继续）");
      ST.task = {id:r.task_id, state:r.state || "queued", stage:"meta", total:r.total || 0, done:0, stages:[], items:[], logs:[], warnings:[], failures:[], token_used:0};
      forceResultsShown = false; renderMain(); pollTask(r.task_id);
    }
    catch(e) { toast(fmtErr(e)); }
  };
  if ($("#btnRetryAll")) $("#btnRetryAll").onclick = retry;
  if ($("#btnRetryTask")) $("#btnRetryTask").onclick = retry;
  if ($("#btnBackResults")) $("#btnBackResults").onclick = async () => {
    forceResultsShown = true; $("#taskPill").classList.add("hidden");
    ST.task = null; await Promise.all([loadPapers(), loadResults()]); setView(ST.view, true);
  };
}

/* ---------------- 结果加载与主视图 ---------------- */
async function loadResults() {
  const [ev, gp, rf, id] = await Promise.all([
    api("/evidence").catch(() => ({evidence:[]})),
    api("/gaps?mode=active").catch(() => ({gaps:[]})),
    api("/gaps?mode=reference").catch(() => ({gaps:[]})),
    api("/ideas").catch(() => ({ideas:[]}))
  ]);
  ST.evidence = ev.evidence || [];
  ST.gaps = gp.gaps || [];
  ST.refGaps = rf.gaps || [];
  ST.ideas = id.ideas || [];
  $("#tabN1").textContent = ST.evidence.length;
  $("#tabN2").textContent = ST.gaps.length;
  $("#tabN3").textContent = ST.ideas.filter(i => i.status === "active" && i.gap_active).length;
  $("#btnRefToggle").classList.toggle("hidden", ST.gaps.length === 0);
  renderMain();
}

function setView(view, force) {
  if (!force && ST.view === view) return;
  ST.view = view; ST.refMode = false;
  $$(".tab").forEach(b => b.classList.toggle("on", b.dataset.view === view));
  $("#btnRefToggle").classList.toggle("hidden", view !== "gap" || ST.gaps.length === 0);
  $("#btnRefBack").classList.add("hidden");
  $("#btnRefToggle").textContent = "查看参考缺口" + (ST.refGaps.length ? `（${ST.refGaps.length}）` : "");
  renderMain();
}

function inSearch(text) {
  const q = ($("#searchBox").value || "").trim().toLowerCase();
  return !q || String(text || "").toLowerCase().includes(q);
}

function renderMain() {
  const T = ST.task;
  if (T && !["completed","partial","failed","cancelled"].includes(T.state)) {
    renderTaskProgress(); return;
  }
  if (T && ["failed","cancelled","partial","completed"].includes(T.state) && !forceResultsShown) {
    renderTaskProgress(); return;
  }
  $("#taskPill").classList.toggle("hidden", !T);
  if (!["evidence","gap","idea"].includes(ST.view)) ST.view = "evidence";
  $$(".tab").forEach(b => b.classList.toggle("on", b.dataset.view === ST.view));
  if (ST.view === "evidence") renderEvidence();
  else if (ST.view === "gap") renderGaps();
  else renderIdeas();
}

/* 进度失败/取消后，点「返回结果」才显示结果视图 */
let forceResultsShown = false;

function emptyMain(title, sub) {
  return `<div class="empty-hint" style="margin-top:60px">${title}<br><span class="src">${sub || ""}</span></div>`;
}

function evSource(e) {
  const p = {title: e.paper_title || e.filename, page: e.page_no};
  return `<span class="src">${esc(p.title)} · 第 ${e.page_no} 页${e.journal_no ? " · 期刊页 " + esc(e.journal_no) : ""}</span>`;
}

function evTags(e) {
  const t = [`<span class="dim">${esc(e.dim)}</span>`];
  if (e.is_ocr) t.push(`<span class="badge">OCR</span>`);
  if (e.cross_page) t.push(`<span class="badge">跨页</span>`);
  if (e.quality === "low") t.push(`<span class="badge warn">OCR 质量低</span>`);
  return t.join("");
}

async function renderEvidence() {
  const body = $("#mainBody");
  if (!ST.evidence.length) {
    body.innerHTML = emptyMain("还没有证据。", ST.papers.length ? "在左侧勾选文献后，点顶部「分析所选」开始抽取证据。" : "先点顶部「上传 PDF」加入文献。");
    return;
  }
  const items = ST.evidence.filter(e => inSearch((e.paper_title||"") + e.filename + e.quote + e.dim));
  const dims = [...DIMS];
  const groups = dims.map(d => [d, items.filter(e => e.dim === d)]);
  const missing = DIMS.filter(d => !items.some(e => e.dim === d));
  const row = e => `<div class="ev-row" data-ev="${e.id}">
      <div class="txt">
        <div class="row">${evTags(e)}</div>
        <div class="quote${e.quality === "low" ? " low" : ""}">${esc(e.quote)}${e.cross_page ? ` <span class="cont-hint" data-src="${e.paper_id}:${e.page_no}">续页</span>` : ""}</div>
        <div>${evSource(e)}</div>
      </div>
      <button class="btn sm" data-src="${e.paper_id}:${e.page_no}">查看原文</button>
    </div>`;
  body.innerHTML = `<div class="src" style="margin-bottom:8px">共 ${items.length} 条证据${ST.evidence.length !== items.length ? `（筛选自 ${ST.evidence.length}）` : ""}；点击证据或「查看原文」在右栏查看详情，再点原文页可高亮跳转。</div>` +
    groups.filter(([, arr]) => arr.length).map(([d, arr]) =>
      `<div class="group-title">${d}<span class="count">${arr.length}</span></div><div class="stack">${arr.map(row).join("")}</div>`
    ).join("") +
    (missing.length ? `<div class="note" style="margin-top:12px;color:var(--muted);font-size:12px">未识别维度：${missing.join("、")}（不补造证据）</div>` : "");
  $$("[data-go]", body).forEach(b => b.onclick = e => { e.stopPropagation(); openEvidence(+b.dataset.go); });
  $$("[data-src]", body).forEach(b => b.onclick = e => {
    e.stopPropagation();
    const [pid, pg] = b.dataset.src.split(":").map(Number);
    openReader(pid, pg);
  });
  $$(".ev-row", body).forEach(el => el.onclick = () => openEvidence(+el.dataset.ev));
}
/* ---------------- 缺口视图 ---------------- */
function gapRefs(g) {
  const evs = g.evidence || [];
  return evs.filter(e => e.role === "claim_a" || e.role === "claim_b");
}

function gapCard(g, ref) {
  const evs = g.evidence || [];
  const cls = ref ? "reference" : (GTYPE_CLS[g.gtype] || "");
  const cn = ref ? "参考缺口" : (GTYPE_CN[g.gtype] || g.gtype_zh || g.gtype);
  const crossTag = !ref && g.gtype === "conflict" && g.conflict && g.conflict.same_paper === false ? " · 跨文献" : "";
  const claim = gapRefs(g);
  const conflict = g.conflict ? `<div class="note" style="margin-top:6px;font-size:12px">冲突：A「${esc(g.conflict.claim_a || "")}」 vs B「${esc(g.conflict.claim_b || "")}」${g.conflict.reason ? "；" + esc(g.conflict.reason) : ""}</div>` : "";
  return `<div class="card click${ST.current && ST.current.kind === "gap" && ST.current.id === g.id ? " hl" : ""}" data-gap="${g.id}">
    <div class="row"><span class="gtype ${cls}">${cn}${crossTag}</span><b>${esc(g.topic)}</b><div class="spacer"></div><span class="src">证据 ${evs.length} 条</span></div>
    <div style="margin-top:6px;font-size:13.5px;line-height:1.7">${esc(g.statement)}</div>
    ${conflict}
    <div class="row" style="margin-top:8px">${evs.slice(0, 4).map(e => `<span class="badge">${esc(e.paper_title || e.paper_filename || e.filename)} · 第 ${e.page_no} 页</span>`).join("")}${evs.length > 4 ? `<span class="src">等 ${evs.length} 条</span>` : ""}</div>
  </div>`;
}

function renderGaps() {
  const body = $("#mainBody");
  const list = ST.refMode ? ST.refGaps : ST.gaps;
  $("#btnRefToggle").classList.toggle("hidden", ST.gaps.length === 0);
  $("#btnRefBack").classList.toggle("hidden", !ST.refMode);
  $("#btnRefToggle").textContent = "查看参考缺口" + (ST.refGaps.length ? `（${ST.refGaps.length}）` : "");
  if (ST.refMode) {
    body.innerHTML = `<div class="note" style="font-size:12.5px;color:var(--muted);margin-bottom:10px">参考缺口：证据门槛未达（少于 2 条证据或未跨文献/跨页），<b>不计入缺口数量</b>，仅供观察。</div>` +
      (list.length ? `<div class="stack">${list.map(g => gapCard(g, true)).join("")}</div>` : emptyMain("暂无参考缺口。", "分析后未达门槛的候选会出现在这里。"));
  } else if (!ST.gaps.length) {
    body.innerHTML = emptyMain("还没有缺口。", "分析完成后，结论冲突 / 未覆盖 / 边界未验证三类缺口会列在这里。");
  } else {
    const groups = ["conflict","uncovered","boundary"].map(t => [t, ST.gaps.filter(g => g.gtype === t && inSearch(g.topic + g.statement))]);
    body.innerHTML = `共 ${ST.gaps.length} 条缺口（门槛：≥2 条证据且跨文献或跨页）` +
      groups.filter(([, arr]) => arr.length).map(([t, arr]) =>
        `<div class="group-title"><span class="gtype ${GTYPE_CLS[t]}">${GTYPE_CN[t]}</span><span class="count">${arr.length}</span></div><div class="stack">${arr.map(g => gapCard(g)).join("")}</div>`
      ).join("");
  }
  $$("[data-gap]", body).forEach(el => el.onclick = () => openGap(+el.dataset.gap, ST.refMode));
}

/* ---------------- 选题视图 ---------------- */
const IDEA_FIELDS = [["question","研究问题"],["hypothesis","假设"],["data","数据"],["method","方法"],["novelty","新意"],["risk","风险"]];

function renderIdeas() {
  const body = $("#mainBody");
  const list = ST.ideas.filter(i => i.status === "active" && i.gap_active && inSearch(i.question + i.gap_topic));
  if (!ST.ideas.length) { body.innerHTML = emptyMain("还没有选题。", "每条缺口会生成至少一个六字段选题。"); return; }
  if (!list.length) { body.innerHTML = emptyMain("没有可显示的选题。", "可能已被忽略或所属缺口已失效。"); return; }
  body.innerHTML = `<div class="src" style="margin-bottom:8px">活动选题 ${list.length} 个；每条附证据链，可点回原文。</div>` +
    list.map(i => `<div class="card click${ST.current && ST.current.kind === "idea" && ST.current.id === i.id ? " hl" : ""}" data-idea="${i.id}">
      <div class="row"><span class="badge ok">选题</span><span class="dim">${esc(i.gap_topic || i.topic || "")}</span><div class="spacer"></div><span class="src">证据 ${(i.evidence||[]).length} 条</span></div>
      <div style="margin-top:6px;font-size:14px;font-weight:600;line-height:1.6">${esc(i.question)}</div>
      <div class="src" style="margin-top:4px">${esc((i.hypothesis || "").slice(0, 90))}${(i.hypothesis||"").length > 90 ? "…" : ""}</div>
    </div>`).join("");
  $$("[data-idea]", body).forEach(el => el.onclick = () => openIdea(+el.dataset.idea));
}

/* ---------------- 确认弹窗 ---------------- */
function confirmDialog(title, bodyHtml, onYes, yesText) {
  $("#cfTitle").textContent = title;
  $("#cfBody").innerHTML = bodyHtml || "";
  $("#mConfirm").classList.remove("hidden");
  $("#cfYes").textContent = yesText || "确定";
  $("#cfNo").classList.toggle("hidden", !onYes);
  $("#cfYes").classList.toggle("hidden", !!onYes && false);
  $("#cfYes").onclick = async () => {
    $("#mConfirm").classList.add("hidden");
    if (onYes) await onYes();
  };
  $("#cfNo").onclick = () => $("#mConfirm").classList.add("hidden");
}
/* ---------------- 文献行操作（删除/单篇重试） ---------------- */
function renderPaperRowActions(list) {
  $$(".st.failed", list).forEach(sp => {
    const id = +sp.closest(".paper").dataset.pid;
    if (sp.parentElement.querySelector("[data-fix]")) return;
    const b = document.createElement("button");
    b.className = "btn sm"; b.textContent = "修复"; b.dataset.fix = String(id);
    b.onclick = async e => {
      e.stopPropagation();
      try {
        const r = await api("/tasks", {method:"POST", body:{paper_ids:[id]}});
        toast("已重试解析该文献");
        ST.task = {id:r.task_id, state:"queued", stage:"meta", total:1, done:0, stages:[], items:[], logs:[], warnings:[], failures:[], token_used:0};
        forceResultsShown = false; renderMain(); pollTask(r.task_id);
      } catch (err) { toast(fmtErr(err)); }
    };
    sp.after(b);
  });
}

/* ---------------- 右栏抽屉：证据 / 缺口 / 选题 / 文献 ---------------- */
function setCurrent(kind, obj) {
  ST.current = {kind, id: obj ? (obj.id ?? obj.paper_id) : null, obj};
  $$(".card.hl").forEach(el => el.classList.remove("hl"));
  if (obj && kind !== "paper") {
    const sel = kind === "evidence" ? `.ev-row[data-ev="${obj.id}"]` : kind === "gap" ? `.card[data-gap="${obj.id}"]` : `.card[data-idea="${obj.id}"]`;
    $$(sel).forEach(el => el.classList.add("hl"));
  }
}

function goBtn(pid, page, label) {
  return `<button class="btn sm" data-read="${pid}:${page}" data-read-text="${esc(label || "查看原文页")}">${esc(label || "查看原文页")}</button>`;
}

function openEvidence(id) {
  const e = evById(id); if (!e) return;
  setCurrent("evidence", e);
  const d = $("#drawer");
  d.innerHTML = `<h3>证据详情</h3>
    ${evTags(e)}
    <div class="quote${e.quality === "low" ? " low" : ""}" style="margin-top:8px">${esc(e.quote)}${e.cross_page ? ` <span class="cont-hint" data-read="${e.paper_id}:${e.page_no}" data-read-text="从起始页查看">续页</span>` : ""}</div>
    <dl class="kv">
      <dt>维度</dt><dd>${esc(e.dim)}</dd>
      <dt>文献</dt><dd>${esc(e.paper_title || e.filename)}</dd>
      <dt>位置</dt><dd>第 ${e.page_no} 页${e.journal_no ? ` · 期刊页 ${esc(e.journal_no)}` : " · 期刊页未识别"}</dd>
      <dt>文本层</dt><dd>${e.is_ocr ? `OCR${e.quality === "low" ? "（质量低）" : ""}` : "文字层"}</dd>
      <dt>校验</dt><dd>${e.is_ocr ? "2-gram F1 ≥ 0.90" : "原文精确匹配"}</dd>
    </dl>
    ${goBtn(e.paper_id, e.page_no, "查看原文页并高亮")}`;
  wireRead(d);
}

function openGap(id, ref) {
  const g = (ref ? ST.refGaps : ST.gaps).find(x => x.id === id) || ST.gaps.find(x => x.id === id) || ST.refGaps.find(x => x.id === id);
  if (!g) return;
  setCurrent("gap", g);
  const d = $("#drawer");
  const evs = g.evidence || [];
  const claims = evs.filter(e => e.role === "claim_a" || e.role === "claim_b");
  const others = evs.filter(e => e.role !== "claim_a" && e.role !== "claim_b");
  const cls = g.status === "reference" ? "reference" : (GTYPE_CLS[g.gtype] || "");
  const evHtml = e => `<div class="evline"><div class="row">${evTags(e)}<span class="role">${e.role === "claim_a" ? "主张 A" : e.role === "claim_b" ? "主张 B" : e.role === "primary" ? "主证据" : "支撑"}</span></div>
      <div class="q">${esc(e.quote)}</div>
      <div class="row"><span class="src">${esc(e.paper_title || e.paper_filename || e.filename)} · 第 ${e.page_no} 页${e.journal_no ? " · 期刊页 " + esc(e.journal_no) : ""}${e.cross_page ? " · 跨页" : ""}</span><div class="spacer"></div>${goBtn(e.paper_id || e.paper_id, e.page_no, "查看原文")}</div></div>`;
  d.innerHTML = `<h3>缺口详情</h3>
    <div class="row"><span class="gtype ${cls}">${g.status === "reference" ? "参考缺口" : GTYPE_CN[g.gtype]}</span><b>${esc(g.topic)}</b></div>
    <div style="margin-top:8px;font-size:13.5px;line-height:1.7">${esc(g.statement)}</div>
    ${g.conflict ? `<div class="fields" style="grid-template-columns:70px 1fr"><dt style="color:var(--muted)">主张 A</dt><dd>${esc(g.conflict.claim_a || claims.filter(c => c.role === "claim_a").map(c => c.quote).join("；"))}</dd><dt style="color:var(--muted)">主张 B</dt><dd>${esc(g.conflict.claim_b || claims.filter(c => c.role === "claim_b").map(c => c.quote).join("；"))}</dd>${g.conflict.reason ? `<dt style="color:var(--muted)">为何冲突</dt><dd>${esc(g.conflict.reason)}</dd>` : ""}</div>` : ""}
    ${g.reason ? `<div class="note" style="margin-top:8px">判定说明：${esc(g.reason)}</div>` : ""}
    <div class="section-title" style="margin-top:12px">证据链（${evs.length} 条）</div>
    ${g.conflict ? `<div class="group-title">冲突双方</div>${claims.map(evHtml).join("")}` : ""}
    ${others.length || !g.conflict ? `<div class="group-title">支撑证据</div>${(g.conflict ? others : evs).map(evHtml).join("") || `<div class="mini-src">无</div>`}` : ""}
    <div class="row" style="margin-top:12px">
      ${g.status === "reference" ? `<button class="btn sm" data-gap-act="activate:${g.id}">转为正式缺口</button>` : `<button class="btn sm" data-gap-act="ignore:${g.id}">忽略缺口</button>`}
    </div>
    <div class="note" style="margin-top:6px;font-size:12px">${g.status === "reference" ? "参考缺口不计入缺口数量；转为正式缺口需人工确认，会自动重算选题。" : "忽略后该缺口不再计入数量，其选题停止显示。"}</div>`;
  wireRead(d);
  $$("[data-gap-act]", d).forEach(b => b.onclick = async () => {
    const [act, id2] = b.dataset.gapAct.split(":");
    const status = act === "ignore" ? "ignored" : "active";
    try {
      await api("/gaps/" + id2, {method:"PATCH", body:{status}});
      toast(act === "ignore" ? "已忽略缺口" : "已转为正式缺口");
      await Promise.all([loadResults(), loadPapers()]);
      if (act === "ignore") { ST.current = null; $("#drawer").innerHTML = `<div class="empty">已忽略该缺口。</div>`; }
    } catch (e) { toast(fmtErr(e)); }
  });
}

function ideaField(k, v) {
  return `<div class="fields" style="grid-template-columns:60px 1fr;margin:0"><dt style="color:var(--muted)">${IDEA_FIELDS.find(x => x[0] === k)?.[1] || k}</dt><dd style="white-space:pre-wrap">${esc(v)}</dd></div>`;
}

function openIdea(id) {
  const i = ST.ideas.find(x => x.id === id); if (!i) return;
  setCurrent("idea", i);
  const d = $("#drawer");
  const evs = i.evidence || [];
  d.innerHTML = `<h3>选题详情</h3>
    <div class="row"><span class="badge ok">选题</span><span class="dim">${esc(i.gap_topic || i.topic || "")}</span></div>
    <div class="stack" style="margin-top:10px;gap:6px">
      ${IDEA_FIELDS.map(([k]) => ideaField(k, i[k])).join("")}
    </div>
    <div class="section-title" style="margin-top:14px">证据链（${evs.length} 条，均来自所属缺口）</div>
    ${evs.map(e => `<div class="evline"><div class="row">${evTags(e)}</div><div class="q">${esc(e.quote)}</div>
      <div class="row"><span class="src">${esc(e.paper_title || e.paper_filename)} · 第 ${e.page_no} 页</span><div class="spacer"></div>${goBtn(e.paper_id, e.page_no, "查看原文")}</div></div>`).join("") || `<div class="mini-src">无</div>`}
    <div class="row" style="margin-top:12px">
      <button class="btn sm" id="ideaRegen">重新生成</button>
      <button class="btn sm danger" id="ideaIgnore">忽略选题</button>
    </div>
    ${(i.old_versions || []).length ? `<div class="section-title" style="margin-top:12px">旧版本（${i.old_versions.length}）</div>${i.old_versions.map(v => `<div class="old card" style="padding:8px 10px"><div class="mini-src">${esc(v.created_at)} 已被新版本替代</div><div style="font-size:12.5px;margin-top:4px">${esc(v.question)}</div></div>`).join("")}` : ""}`;
  wireRead(d);
  $("#ideaRegen").onclick = async e => {
    e.target.disabled = true; toast("正在重新生成…");
    try { await api("/ideas/" + i.id, {method:"PATCH", body:{action:"regenerate"}}); toast("已重新生成，旧版本保留"); await loadResults(); const n = ST.ideas.find(x => x.superseded_id === i.id && x.status === "active"); if (n) openIdea(n.id); }
    catch (err) { toast(fmtErr(err)); e.target.disabled = false; }
  };
  $("#ideaIgnore").onclick = async () => {
    try { await api("/ideas/" + i.id, {method:"PATCH", body:{action:"ignore"}}); toast("已忽略选题"); ST.current = null; $("#drawer").innerHTML = `<div class="empty">已忽略该选题。</div>`; await loadResults(); }
    catch (err) { toast(fmtErr(err)); }
  };
}

async function openPaperDrawer(id) {
  const p = paperById(id); if (!p) return;
  setCurrent("paper", p);
  const d = $("#drawer");
  const [cls, txt] = paperStatus(p);
  d.innerHTML = `<h3>文献详情</h3>
    <div class="name" style="font-weight:600;line-height:1.6">${esc(p.title || p.filename)}</div>
    <div class="src" style="margin-top:2px">${esc(p.filename)}</div>
    <dl class="kv" style="margin-top:10px">
      <dt>状态</dt><dd><span class="st ${cls}">${txt}</span></dd>
      <dt>年份</dt><dd>${esc(p.year_cn)}</dd>
      <dt>语言</dt><dd>${esc(p.lang_cn)}</dd>
      <dt>页数</dt><dd>${p.pages || "—"}</dd>
      <dt>主题</dt><dd>${(p.topics || []).map(esc).join("、") || "未识别"}</dd>
      <dt>证据</dt><dd>${p.evidence_count || 0} 条</dd>
      <dt>期刊页样例</dt><dd>${esc(p.journal_no_sample || "未识别")}</dd>
    </dl>
    ${p.source === "testset" ? `<div class="note">测试集条目仅登记清单，不解析正文。</div>` : `
    <div class="section-title">解析页范围</div>
    <div class="range-editor" id="rangeEd"><input id="rgStart" value="${p.range[0]}" type="number" min="1"><span>—</span><input id="rgEnd" value="${p.range[1]}" type="number" min="1"><span class="src">共 ${p.pages || "?"} 页</span></div>
    <div class="row" style="margin-top:8px"><button class="btn sm" id="rgSave">保存页范围（重算缺口）</button><button class="btn sm" id="rgOpen">打开第 ${p.range[0]} 页</button></div>
    <div class="note" style="font-size:12px">缩小页范围会删除范围外的证据并重算缺口。</div>
    <div class="row" style="margin-top:14px"><button class="btn sm danger" id="pDelete">删除文献</button></div>`}`;
  wireRead(d);
  if ($("#rgSave")) {
    $("#rgSave").onclick = async () => {
      const s = +$("#rgStart").value, e2 = +$("#rgEnd").value;
      confirmDialog("调整页范围", `把《${esc(p.title || p.filename)}》的解析页范围设为第 ${s}–${e2} 页？<br>会删除范围外证据并重算缺口。`, async () => {
        try { await api(`/papers/${p.id}/range`, {method:"PATCH", body:{page_start:s, page_end:e2}}); toast("页范围已保存，缺口已重算"); await Promise.all([loadPapers(), loadResults()]); openPaperDrawer(p.id); }
        catch (err) { toast(fmtErr(err)); }
      }, "保存");
    };
    $("#rgOpen").onclick = () => openReader(p.id, p.range[0], []);
    $("#pDelete").onclick = () => confirmDialog("删除文献", `确定删除《${esc(p.title || p.filename)}》？<br>其证据、相关缺口与选题会一并清理，缺口数量将重算。此操作不可撤销。`, async () => {
      try { await api("/papers/" + p.id, {method:"DELETE"}); toast("已删除文献，缺口已重算"); ST.current = null; $("#drawer").innerHTML = `<div class="empty">已删除。</div>`; await Promise.all([loadPapers(), loadResults()]); }
      catch (err) { toast(fmtErr(err)); }
    }, "删除");
  }
}

/* ---------------- 原文阅读器：页图 + 坐标高亮 ---------------- */
function wireRead(root) {
  $$("[data-read]", root).forEach(b => b.onclick = e => {
    const [pid, pg] = b.dataset.read.split(":").map(Number);
    openReader(pid, pg);
  });
}

async function openReader(paperId, pageNo) {
  const p = paperById(paperId);
  $("#reader").classList.remove("hidden");
  $("#rdTitle").textContent = p ? (p.title || p.filename) : "原文";
  $("#rdSrc").textContent = p ? `${p.pages || "?"} 页 · ${p.lang_cn || ""}` : "";
  $("#rdFoot").textContent = "";
  $("#rdBody").innerHTML = `<div class="src" style="text-align:center">正在加载第 ${pageNo} 页…</div>`;
  try {
    const boxes = await api(`/papers/${paperId}/pages/${pageNo}/boxes`);
    const img = new Image();
    img.src = window.DEMO.pageImage(paperId, pageNo);
    await new Promise((res, rej) => { img.onload = res; img.onerror = () => rej(new Error("页图加载失败")); });
    // 叠加：本页所有证据在原文中的位置（OCR 用行框，文字层用字符区间矩形）
    const overlays = [];
    const hl = new Set((ST.current && ST.current.kind === "evidence" && ST.current.obj.page_no === pageNo && ST.current.obj.paper_id === paperId) ? [ST.current.obj.id] : []);
    for (const e of (boxes.evidence || [])) {
      if (boxes.text_source === "ocr") {
        const ids = new Set(e.box_ids || []);
        (boxes.boxes || []).filter(b => ids.has(b.id)).forEach(b =>
          overlays.push([b.x0 / boxes.w, b.y0 / boxes.h, (b.x1 - b.x0) / boxes.w, (b.y1 - b.y0) / boxes.h, hl.has(e.id)]));
      } else {
        try {
          const r = await api(`/papers/${paperId}/pages/${pageNo}/highlight?start=${e.char_start}&end=${e.char_end}`);
          (r.rects || []).forEach(x => overlays.push([x.x0, x.y0, x.x1 - x.x0, x.y1 - x.y0, hl.has(e.id)]));
        } catch (err) { /* 单条高亮失败不影响其余 */ }
      }
    }
    $("#rdBody").innerHTML = `<div class="page-img-wrap" id="pgWrap"><img src="${img.src}" alt="第 ${pageNo} 页">${overlays.map(([x,y,w,h,hot]) => `<div class="hlbox" style="${hot ? "background:rgba(47,111,237,.34);border-color:rgba(47,111,237,1)" : ""};left:${(x*100).toFixed(3)}%;top:${(y*100).toFixed(3)}%;width:${(w*100).toFixed(3)}%;height:${(h*100).toFixed(3)}%"></div>`).join("")}</div>`;
    const jn = boxes.journal_no ? `期刊页 ${boxes.journal_no}${boxes.journal_conf != null && boxes.journal_conf < 0.6 ? "（低置信）" : ""}` : "期刊页未识别";
    $("#rdMeta").innerHTML = `<span class="badge">PDF 第 ${pageNo} 页</span><span>共 ${p ? p.pages : "?"} 页</span><span>${jn}</span><span>${boxes.text_source === "ocr" ? `OCR${boxes.mean_conf ? " · 页均置信 " + Number(boxes.mean_conf).toFixed(2) : ""}` : boxes.text_source === "text" ? "文字层" : "无正文"}</span><span>本页证据 ${(boxes.evidence || []).length} 条</span>${overlays.length ? `<span>已高亮 ${overlays.length} 处</span>` : ""}`;
    $("#rdFoot").innerHTML = `<button class="btn sm" id="rdPrev" ${pageNo <= 1 ? "disabled" : ""}>上一页</button><span>第 ${pageNo} 页</span><button class="btn sm" id="rdNext" ${p && pageNo >= p.pages ? "disabled" : ""}>下一页</button><div class="spacer"></div><span class="src">静态演示不含原 PDF 下载</span>`;
    $("#rdPrev").onclick = () => openReader(paperId, pageNo - 1);
    $("#rdNext").onclick = () => openReader(paperId, pageNo + 1);
    $$(".hlbox", $("#rdBody")).forEach((b, i) => b.title = "");
  } catch (e) {
    $("#rdBody").innerHTML = `<div class="banner-err">${esc(fmtErr(e))}</div>`;
  }
}
$("#rdClose").onclick = () => $("#reader").classList.add("hidden");
document.addEventListener("keydown", e => { if (e.key === "Escape") { $("#reader").classList.add("hidden"); $$(".modal").forEach(m => m.classList.add("hidden")); } });
/* ---------------- 设置 / 测试集 ---------------- */
async function loadHealth() {
  try {
    const h = await api("/health");
    ST.health = h;
    $("#footModel").textContent = h.model || "未配置";
    $("#btnTestset").classList.toggle("hidden", !h.testset_available);
    if (!h.llm_configured) {
      const pill = $("#taskPill");
      pill.classList.remove("hidden");
      $("#pillText").textContent = "模型未配置：可上传/解析，分析需配置密钥";
    }
  } catch (e) {
    toast("服务未就绪：" + fmtErr(e));
  }
}

async function importTestset() {
  confirmDialog("导入测试集", "把本地测试集的 58 篇 PDF 登记到清单，<b>只显示条目、不解析正文</b>，也不会计入分析。确定导入？", async () => {
    try {
      const r = await api("/testset/import", {method:"POST", body:{}});
      toast(`测试集导入：新增 ${r.added} 条，共 ${r.total} 条（仅登记）`);
      $("#btnTestset").classList.add("hidden");
      await loadPapers();
    } catch (e) { toast(fmtErr(e)); }
  }, "导入");
}

/* ---------------- 启动 ---------------- */
async function init() {
  // 顶部/筛选
  $("#btnUpload").onclick = openUpload;
  $("#btnAnalyzeSelected").onclick = () => {
    if (!ST.selected.size) { toast("请先在左侧勾选要分析的文献"); return; }
    startTask([...ST.selected]);
  };
  $("#btnAnalyzeAll").onclick = () => {
    const ids = ST.papers.filter(p => p.source === "upload" && p.parse_status !== "failed").map(p => p.id);
    if (!ids.length) { toast("没有可分析的文献，请先上传 PDF"); return; }
    startTask(ids);
  };
  $("#btnTestset").onclick = importTestset;
  $("#btnRefresh").onclick = async () => { await Promise.all([loadPapers(), loadResults()]); toast("已刷新"); };
  $("#btnSelectAllVisible").onclick = () => {
    visiblePapers().forEach(p => { if (p.source === "upload") ST.selected.add(p.id); });
    renderPapers();
  };
  $("#btnClearSel").onclick = () => { ST.selected.clear(); renderPapers(); };
  $("#btnSelAnalyzed").onclick = () => {
    ST.papers.forEach(p => { if (p.source === "upload" && ["parsed","ocr","partial"].includes(p.parse_status)) ST.selected.add(p.id); });
    renderPapers();
  };
  $$(".tab").forEach(b => b.onclick = () => setView(b.dataset.view));
  $("#btnRefToggle").onclick = () => { ST.refMode = true; renderGaps(); };
  $("#btnRefBack").onclick = () => { ST.refMode = false; renderGaps(); };
  $("#searchBox").oninput = () => renderMain();
  $("#fTopic").onchange = renderPapers;
  $("#fYear").onchange = renderPapers;
  $("#fLang").onchange = renderPapers;
  $("#fText").oninput = renderPapers;
  $("#guideClose").onclick = () => $("#guideBar").classList.add("hidden");
  // 四个术语：悬停显示解释，点按/键盘聚焦切换（触屏与键盘可用）
  $$(".term").forEach(t => {
    t.tabIndex = 0;
    t.onclick = e => { e.stopPropagation(); t.classList.toggle("open"); };
    t.onkeydown = e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); t.classList.toggle("open"); } };
  });
  document.addEventListener("click", () => $$(".term.open").forEach(t => t.classList.remove("open")));

  // 上传模态
  $("#upCancel").onclick = () => $("#mUpload").classList.add("hidden");
  $("#browseBtn").onclick = e => { e.preventDefault(); $("#fileInput").click(); };
  $("#fileInput").onchange = e => { stageFiles([...e.target.files]); e.target.value = ""; };
  $("#upConfirm").onclick = doUpload;
  const dz = $("#dropZone");
  dz.addEventListener("dragover", e => { e.preventDefault(); dz.classList.add("over"); });
  dz.addEventListener("dragleave", () => dz.classList.remove("over"));
  dz.addEventListener("drop", e => { e.preventDefault(); dz.classList.remove("over"); stageFiles([...e.dataTransfer.files]); });

  // 模态背景关闭
  $$(".modal").forEach(m => m.addEventListener("click", e => { if (e.target === m) m.classList.add("hidden"); }));

  await loadHealth();
  await Promise.all([loadPapers(), loadResults()]);
  await loadActive();
}

init();


/* ---------------- 静态 demo：禁用写操作入口 ---------------- */
if (window.DEMO) {
  ["#btnUpload", "#btnAnalyzeSelected", "#btnAnalyzeAll", "#btnTestset"].forEach(s => {
    const b = $(s); if (b) { b.disabled = true; b.title = "静态演示版不可用"; b.classList.add("demo-disabled"); }
  });
  // 文献卡：静态数据无 range 字段，只读展示元信息，打开第 1 页
  ST.papers.forEach(p => { p.range = [1, p.pages || 1]; });
  openPaperDrawer = async function (id) {
    const p = paperById(id); if (!p) return;
    setCurrent("paper", p);
    const [cls, txt] = paperStatus(p);
    $("#drawer").innerHTML = `<h3>文献详情</h3>
      <div class="name" style="font-weight:600;line-height:1.6">${esc(p.title || p.filename)}</div>
      <div class="src" style="margin-top:2px">${esc(p.filename)}</div>
      <dl class="kv" style="margin-top:10px">
        <dt>状态</dt><dd><span class="st ${cls}">${txt}</span></dd>
        <dt>年份</dt><dd>${esc(p.year_cn)}</dd>
        <dt>语言</dt><dd>${esc(p.lang_cn)}</dd>
        <dt>页数</dt><dd>${p.pages || "—"}</dd>
        <dt>主题</dt><dd>${(p.topics || []).map(esc).join("、") || "未识别"}</dd>
        <dt>证据</dt><dd>${p.evidence_count || 0} 条</dd>
      </dl>
      <div class="row" style="margin-top:8px"><button class="btn sm" data-read="${p.id}:1">打开第 1 页</button></div>
      <div class="note" style="font-size:12px">静态演示版：不支持调整页范围与删除。</div>`;
    wireRead($("#drawer"));
  };
  window.DEMO.api("/health").then(h => { $("#footModel").textContent = h.model; }).catch(() => {});
}
