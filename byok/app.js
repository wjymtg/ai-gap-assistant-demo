/* v0.2 BYOK 前端界面 */
"use strict";
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const E = window.BYOK_ENGINE;
const S = { view: "evidence", selected: new Set(), papers: [], evidence: [], gaps: [], ideas: [], current: null, task: null, timer: null, search: "" };
const GTYPE_CN = { conflict: "结论冲突", uncovered: "未覆盖", boundary: "边界未验证" };

function toast(msg) { const t = $("#toast"); t.textContent = msg; t.classList.add("show"); clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove("show"), 3000); }

function setBusy(on, label) {
  $("#busy").classList.toggle("hidden", !on);
  $("#busyText").textContent = label || "处理中…";
}

function refresh() {
  S.papers = E.state.papers.map((p) => ({ ...p, lang_cn: p.lang === "zh" ? "中文" : p.lang === "en" ? "英文" : "", year_cn: p.year || "年份未识别" }));
  S.evidence = E.state.evidence;
  S.gaps = E.state.gaps;
  S.ideas = E.state.ideas;
  $("#tabN1").textContent = S.evidence.length;
  $("#tabN2").textContent = S.gaps.length;
  $("#tabN3").textContent = S.ideas.length;
  renderPapers(); renderMain(); renderTask();
}

/* ---------------- 模型设置 ---------------- */
function openSettings() {
  const c = E.getConfig();
  $("#cfgProvider").value = c.provider || "anthropic";
  $("#cfgBase").value = c.base || "";
  $("#cfgModel").value = c.model || "";
  $("#cfgKey").value = c.key || "";
  $("#mCfg").classList.remove("hidden");
  updateCfgHint();
}
function updateCfgHint() {
  const provider = $("#cfgProvider").value, base = $("#cfgBase").value.trim().replace(/\/+$/, "");
  let url = "";
  if (base) url = provider === "openai" ? (base.endsWith("/v1") ? base + "/chat/completions" : base + "/v1/chat/completions")
    : (base.endsWith("/v1") ? base + "/messages" : base + "/v1/messages");
  $("#cfgHint").textContent = url ? "请求地址：" + url : "";
}
function saveSettings() {
  const cfg = { provider: $("#cfgProvider").value, base: $("#cfgBase").value.trim(), model: $("#cfgModel").value.trim(), key: $("#cfgKey").value.trim() };
  if (!cfg.base || !cfg.model || !cfg.key) { toast("endpoint、model、API key 三项都要填写"); return; }
  E.saveConfig(cfg);
  $("#mCfg").classList.add("hidden");
  $("#cfgPill").textContent = `${cfg.model} · ${cfg.provider === "openai" ? "OpenAI 兼容" : "Anthropic 兼容"}`;
  $("#cfgPill").classList.remove("warn");
  toast("模型设置已保存（key 仅保存在本标签页）");
}

/* ---------------- 文献 ---------------- */
function paperStatus(p) {
  if (p.parse_status === "failed") return ["failed", "解析失败"];
  return { pending: ["pending", "待解析"], parsed: ["parsed", "已解析"] }[p.parse_status] || ["pending", "待解析"];
}
function visiblePapers() {
  const q = $("#paperSearch").value.trim().toLowerCase();
  return S.papers.filter((p) => !q || p.filename.toLowerCase().includes(q) || (p.title || "").toLowerCase().includes(q));
}
function renderPapers() {
  const list = $("#paperList"), items = visiblePapers();
  $("#paperCount").textContent = `${S.papers.length} 篇 · 显示 ${items.length}`;
  if (!S.papers.length) { list.innerHTML = `<div class="empty-hint">还没有文献。<br>点顶部「上传 PDF」；本版本只支持文字层 PDF，扫描件不支持 OCR。</div>`; return; }
  list.innerHTML = items.map((p) => {
    const [cls, txt] = paperStatus(p);
    const fail = (p.failures || []).map((f) => `<div class="errline">✕ ${esc(f.message_zh || f.failure_code)}</div>`).join("");
    const topics = (p.topics || []).map((x) => `<span class="tag">${esc(x)}</span>`).join("") || `<span class="tag">主题未识别</span>`;
    return `<div class="paper ${S.selected.has(p.id) ? "sel" : ""}" data-pid="${p.id}">
      <input type="checkbox" ${S.selected.has(p.id) ? "checked" : ""} data-chk="${p.id}">
      <div class="meta">
        <div class="name" title="${esc(p.filename)}">${esc(p.title || p.filename)}</div>
        <div class="sub"><span class="st ${cls}">${txt}</span><span>${esc(p.year_cn)}</span><span>${esc(p.lang_cn)}</span><span>${p.pages ? p.pages + " 页" : "—"}</span>${p.evidence_count ? `<span>证据 ${p.evidence_count}</span>` : ""}</div>
        <div class="tags">${topics}</div>${fail}
      </div></div>`;
  }).join("");
  $$("[data-chk]", list).forEach((cb) => cb.onchange = (e) => { const id = +e.target.dataset.chk; e.target.checked ? S.selected.add(id) : S.selected.delete(id); renderPapers(); renderMain(); });
  $$(".paper", list).forEach((el) => el.onclick = (e) => { if (e.target.matches("input[type=checkbox]")) return; openPaper(+el.dataset.pid); });
}

function openPaper(id) {
  const p = S.papers.find((x) => x.id === id); if (!p) return;
  const [cls, txt] = paperStatus(p);
  $("#drawer").innerHTML = `<h3>文献详情</h3>
    <div class="name" style="font-weight:600">${esc(p.title)}</div>
    <div class="src">${esc(p.filename)}</div>
    <dl class="kv"><dt>状态</dt><dd><span class="st ${cls}">${txt}</span></dd><dt>页数</dt><dd>${p.pages || "—"}</dd>
    <dt>主题</dt><dd>${(p.topics || []).map(esc).join("、") || "未识别"}</dd><dt>证据</dt><dd>${p.evidence_count || 0} 条</dd></dl>
    ${(p.failures || []).map((f) => `<div class="errline">✕ ${esc(f.message_zh)}</div>`).join("")}
    ${p.pages ? `<div class="row"><button class="btn sm" data-read="${p.id}:1">打开第 1 页</button></div>` : ""}`;
  wireRead($("#drawer"));
}

/* ---------------- 结果 ---------------- */
function inSearch(t) { return !S.search || String(t || "").toLowerCase().includes(S.search); }
function onlySel() { return !!($("#onlySel") && $("#onlySel").checked) && S.selected.size > 0; }
function evVisible(e) { return !onlySel() || S.selected.has(e.paper_id); }
function gapVisible(g) { return !onlySel() || ((g.evidence || []).length && (g.evidence || []).every((e) => S.selected.has(e.paper_id))); }
function ideaVisible(i) { const g = S.gaps.find((x) => x.id === i.gap_id); return !onlySel() || (!!g && gapVisible(g)); }
function renderMain() {
  const body = $("#mainBody");
  $("#searchBox").value = S.search;
  if (S.view === "evidence") return renderEvidence(body);
  if (S.view === "gap") return renderGaps(body);
  return renderIdeas(body);
}
function renderEvidence(body) {
  const list = S.evidence.filter((e) => evVisible(e) && inSearch(e.quote + e.dim + (e.paper_title || "")));
  if (!S.evidence.length) { body.innerHTML = `<div class="empty-hint" style="margin-top:50px">还没有证据。<br>勾选文献并点「分析所选」。</div>`; return; }
  const selNote = onlySel() ? `；已按左侧勾选筛选，显示 ${list.length} 条` : "";
  body.innerHTML = `<div class="src" style="margin-bottom:8px">共 ${S.evidence.length} 条证据${selNote}；点「查看原文」直接打开对应页并高亮。</div>` +
    list.slice(0, 300).map((e) => `<div class="ev-row" data-ev="${e.id}">
      <div class="txt"><div class="row"><span class="dim">${esc(e.dim)}</span></div>
      <div class="quote">${esc(e.quote)}</div>
      <div><span class="src">${esc(e.paper_title)} · 第 ${e.page_no} 页</span></div></div>
      <button class="btn sm" data-src="${e.paper_id}:${e.page_no}" data-ev="${e.id}">查看原文</button></div>`).join("");
  $$(".ev-row .txt", body).forEach((el) => el.onclick = () => openEvidence(+el.parentNode.dataset.ev));
  $$("[data-src]", body).forEach((b) => b.onclick = (ev) => { ev.stopPropagation(); const [p, g] = b.dataset.src.split(":").map(Number); readFrom({ kind: "evidence", id: +b.dataset.ev })(p, g); });
}
function openEvidence(id) {
  const e = S.evidence.find((x) => x.id === id); if (!e) return;
  S.current = { kind: "evidence", id, evKey: e.paper_id + ":" + e.page_no };
  $("#drawer").innerHTML = `<h3>证据详情</h3><div class="quote">${esc(e.quote)}</div>
    <dl class="kv"><dt>维度</dt><dd>${esc(e.dim)}</dd><dt>文献</dt><dd>${esc(e.paper_title)}</dd><dt>位置</dt><dd>第 ${e.page_no} 页</dd><dt>校验</dt><dd>原文精确匹配</dd></dl>
    <div class="row"><button class="btn sm primary" data-read="${e.paper_id}:${e.page_no}">查看原文页并高亮</button></div>`;
  wireRead($("#drawer"));
}
function renderGaps(body) {
  if (!S.gaps.length) { body.innerHTML = `<div class="empty-hint" style="margin-top:50px">还没有缺口。<br>分析完成且证据 ≥4 条、跨 ≥2 篇时才会归纳。</div>`; return; }
  const groups = ["conflict", "uncovered", "boundary"].map((t) => [t, S.gaps.filter((g) => g.gtype === t && gapVisible(g) && inSearch(g.topic + g.statement))]);
  body.innerHTML = `<div class="src" style="margin-bottom:8px">共 ${S.gaps.length} 条正式缺口（门槛：≥2 条证据且跨文献或跨页）${onlySel() ? "；已按左侧勾选筛选（缺口证据链须全部来自选中文献）" : ""}</div>` +
    groups.filter(([, a]) => a.length).map(([t, arr]) => `<div class="group-title"><span class="gtype">${GTYPE_CN[t]}</span>${arr.length}</div>` +
      arr.map((g) => `<div class="card click" data-gap="${g.id}"><div class="row"><span class="gtype">${GTYPE_CN[g.gtype]}${g.conflict && g.conflict.same_paper === false ? " · 跨文献" : ""}</span><b>${esc(g.topic)}</b><div class="spacer"></div><span class="src">证据 ${(g.evidence || []).length} 条</span></div>
      <div style="margin-top:6px">${esc(g.statement)}</div></div>`).join("")).join("");
  $$("[data-gap]", body).forEach((el) => el.onclick = () => openGap(+el.dataset.gap));
}
function openGap(id) {
  const g = S.gaps.find((x) => x.id === id); if (!g) return;
  S.current = { kind: "gap", id };
  const c = g.conflict;
  $("#drawer").innerHTML = `<h3>缺口详情</h3><div class="row"><span class="gtype">${GTYPE_CN[g.gtype]}</span><b>${esc(g.topic)}</b></div>
    <div style="margin-top:8px">${esc(g.statement)}</div>
    ${c ? `<div class="note">主张 A：${esc(c.claim_a)}<br>主张 B：${esc(c.claim_b)}</div>` : ""}
    <div class="section-title">证据链（${(g.evidence || []).length} 条），点「查看原文」回原文</div>
    ${(g.evidence || []).map((e) => `<div class="ev-row"><div class="txt"><div class="row"><span class="dim">${esc(e.dim)}${e.role && e.role !== "support" ? " · " + (e.role === "claim_a" ? "主张 A" : "主张 B") : ""}</span></div>
      <div class="quote">${esc(e.quote)}</div><div><span class="src">${esc(e.paper_title)} · 第 ${e.page_no} 页</span></div></div>
      <button class="btn sm" data-src="${e.paper_id}:${e.page_no}">查看原文</button></div>`).join("")}`;
  $$("[data-src]", $("#drawer")).forEach((b) => b.onclick = () => { const [p, pg] = b.dataset.src.split(":").map(Number); openReader(p, pg); });
}
function renderIdeas(body) {
  if (!S.ideas.length) { body.innerHTML = `<div class="empty-hint" style="margin-top:50px">还没有选题。<br>每条正式缺口会生成一条六字段选题。</div>`; return; }
  body.innerHTML = `<div class="src" style="margin-bottom:8px">活动选题 ${S.ideas.length} 个</div>` +
    S.ideas.filter((i) => ideaVisible(i) && inSearch(i.question + i.gap_topic)).map((i) => `<div class="card click" data-idea="${i.id}">
      <div class="row"><span class="badge ok">选题</span><span class="dim">${esc(i.gap_topic)}</span><div class="spacer"></div><span class="src">证据 ${(i.evidence || []).length} 条</span></div>
      <div style="margin-top:6px;font-weight:600">${esc(i.question)}</div><div class="src" style="margin-top:4px">${esc(i.hypothesis.slice(0, 90))}…</div></div>`).join("");
  $$("[data-idea]", body).forEach((el) => el.onclick = () => openIdea(+el.dataset.idea));
}
function openIdea(id) {
  const i = S.ideas.find((x) => x.id === id); if (!i) return;
  S.current = { kind: "idea", id };
  const kv = [["假设", i.hypothesis], ["数据", i.data], ["方法", i.method], ["创新点", i.novelty], ["风险", i.risk]];
  $("#drawer").innerHTML = `<h3>选题详情</h3><div class="row"><span class="badge ok">选题</span><span class="dim">${esc(i.gap_topic)}</span></div>
    <div class="note" style="font-weight:600">研究问题：${esc(i.question)}</div>
    <dl class="kv">${kv.map(([k, v]) => `<dt>${k}</dt><dd>${esc(v)}</dd>`).join("")}</dl>
    ${(i.evidence || []).map((e) => `<div class="ev-row"><div class="txt"><div class="quote">${esc(e.quote)}</div><div><span class="src">${esc(e.paper_title)} · 第 ${e.page_no} 页</span></div></div>
      <button class="btn sm" data-src="${e.paper_id}:${e.page_no}">查看原文</button></div>`).join("")}`;
  $$("[data-src]", $("#drawer")).forEach((b) => b.onclick = () => { const [p, pg] = b.dataset.src.split(":").map(Number); openReader(p, pg); });
}

/* ---------------- 原文阅读器 ---------------- */
function wireRead(root) { $$("[data-read]", root).forEach((b) => b.onclick = () => { const [p, g] = b.dataset.read.split(":").map(Number); openReader(p, g); }); }
function readFrom(focus) { return (paperId, pageNo) => { S.current = focus; focus.evKey = paperId + ":" + pageNo; openReader(paperId, pageNo); }; }
let pdfDocCache = new Map();
async function getPdfDoc(paperId) {
  if (pdfDocCache.has(paperId)) return pdfDocCache.get(paperId);
  const p = E.state.papers.find((x) => x.id === paperId);
  const doc = await pdfjsLib.getDocument({ data: await p.file.arrayBuffer() }).promise;
  pdfDocCache.set(paperId, doc);
  return doc;
}
async function openReader(paperId, pageNo) {
  const p = E.state.papers.find((x) => x.id === paperId);
  $("#reader").classList.remove("hidden");
  $("#rdTitle").textContent = p ? p.title : "原文";
  $("#rdSrc").textContent = p ? `${p.pages || "?"} 页` : "";
  $("#rdBody").innerHTML = `<div class="src" style="text-align:center">正在渲染第 ${pageNo} 页…</div>`;
  try {
    const doc = await getPdfDoc(paperId);
    const page = await doc.getPage(pageNo);
    const vp = page.getViewport({ scale: 1.4 });
    const canvas = document.createElement("canvas");
    canvas.width = vp.width; canvas.height = vp.height;
    await page.render({ canvasContext: canvas.getContext("2d"), viewport: vp }).promise;
    canvas.style.maxWidth = "100%";
    const wrap = document.createElement("div");
    wrap.className = "page-img-wrap"; wrap.id = "pgWrap";
    wrap.appendChild(canvas);
    const rec = E.state.pages.find((x) => x.paper_id === paperId && x.page_no === pageNo);
    let rects = [];
    let hlIds = new Set(S.current && S.current.kind === "evidence" && S.current.evKey === paperId + ":" + pageNo ? [S.current.id] : []);
    if (S.current && S.current.kind === "gap") { const g = S.gaps.find((x) => x.id === S.current.id); hlIds = new Set((g?.evidence || []).filter((e) => e.page_no === pageNo).map((e) => e.id)); }
    if (S.current && S.current.kind === "idea") { const i = S.ideas.find((x) => x.id === S.current.id); hlIds = new Set((i?.evidence || []).filter((e) => e.page_no === pageNo).map((e) => e.id)); }
    const pageEvs = E.state.evidence.filter((e) => e.paper_id === paperId && e.page_no === pageNo);
    for (const e of pageEvs) {
      const h = E.highlightRects(rec, e.quote);
      for (const r of h.rects) rects.push({ r, hot: hlIds.has(e.id) });
      if (!h.rects.length && e.char_start >= 0) {
        const items = (rec.items || []).filter((it) => Math.min(e.char_end, it.end) > Math.max(e.char_start, it.start));
        items.forEach((it) => rects.push({ r: it.rect, hot: hlIds.has(e.id) }));
      }
    }
    for (const { r, hot } of rects) {
      const d = document.createElement("div");
      d.className = "hlbox" + (hot ? " hot cur" : "");
      d.style.left = (r[0] * 100).toFixed(3) + "%"; d.style.top = (r[1] * 100).toFixed(3) + "%";
      d.style.width = ((r[2] - r[0]) * 100).toFixed(3) + "%"; d.style.height = ((r[3] - r[1]) * 100).toFixed(3) + "%";
      wrap.appendChild(d);
    }
    const body = $("#rdBody"); body.innerHTML = ""; body.appendChild(wrap);
    $("#rdMeta").innerHTML = `<span class="badge">PDF 第 ${pageNo} 页</span><span>共 ${p ? p.pages : "?"} 页</span><span>文字层</span><span>本页证据 ${pageEvs.length} 条</span>${rects.length ? `<span>已高亮 ${rects.length} 处</span>` : ""}`;
    $("#rdFoot").innerHTML = `<button class="btn sm" id="rdPrev" ${pageNo <= 1 ? "disabled" : ""}>上一页</button><span>第 ${pageNo} 页</span><button class="btn sm" id="rdNext" ${p && pageNo >= p.pages ? "disabled" : ""}>下一页</button>`;
    $("#rdPrev").onclick = () => openReader(paperId, pageNo - 1);
    $("#rdNext").onclick = () => openReader(paperId, pageNo + 1);
  } catch (e) {
    $("#rdBody").innerHTML = `<div class="banner-err">${esc(e.message)}</div>`;
  }
}

/* ---------------- 任务 ---------------- */
function renderTask() {
  const t = E.state.currentTask ? E.getTask(E.state.currentTask) : (E.state.tasks[0] || null);
  const pill = $("#taskPill");
  if (!t) { pill.classList.add("hidden"); return; }
  pill.classList.remove("hidden");
  const stageCn = { parse: "解析", topic: "主题", summary: "逐篇摘要", evidence: "证据", gap: "缺口", idea: "选题", queued: "排队" }[t.stage] || t.stage;
  $("#pillText").textContent = t.state === "running" || t.state === "queued" ? `分析中 · ${stageCn} · ${t.done}/${t.total}` : `${({ completed: "已完成", failed: "失败", cancelled: "已取消", interrupted: "已中断 · 可重试" })[t.state] || t.state}`;
  pill.classList.toggle("failed", t.state === "failed");
  $("#btnCancel").classList.toggle("hidden", !(t.state === "running" || t.state === "queued"));
  const wp = $("#warnings");
  const ws = t.warnings || [];
  wp.classList.toggle("hidden", !ws.length);
  wp.innerHTML = ws.length ? `<b>警告 ${ws.length} 条：</b>` + ws.slice(-5).map((w) => `<div>⚠ ${esc(w)}</div>`).join("") : "";
  if (t.state === "failed") { wp.classList.remove("hidden"); wp.innerHTML += `<div class="errline">✕ ${esc(t.note || "任务失败")}</div>`; }
  if (t.state === "interrupted") { wp.classList.remove("hidden"); wp.innerHTML += `<div class="errline">✕ ${esc(t.note || "任务已中断，可重新分析")}</div>`; }
}
function pollTask() {
  clearInterval(S.timer);
  S.timer = setInterval(() => {
    refresh();
    const t = E.state.currentTask ? E.getTask(E.state.currentTask) : E.state.tasks[0];
    if (!t || !["running", "queued"].includes(t.state)) { clearInterval(S.timer); S.timer = null; refresh(); if (t && t.state === "completed") toast("分析完成"); }
  }, 1500);
}

async function startTask(ids) {
  if (!ids.length) { toast("请先勾选文献"); return; }
  const c = E.getConfig();
  if (!c.key || !c.base || !c.model) { toast("请先点右上角「模型设置」填写 endpoint 与 API key"); openSettings(); return; }
  try {
    await E.startTask(ids);
    refresh(); pollTask();
  } catch (e) { toast(e.message); }
}

/* ---------------- 初始化 ---------------- */
async function init() {
  await E.init();
  $("#cfgProvider").onchange = updateCfgHint;
  $("#cfgBase").oninput = updateCfgHint;
  $("#btnCfg").onclick = openSettings;
  $("#cfgCancel").onclick = () => $("#mCfg").classList.add("hidden");
  $("#cfgSave").onclick = saveSettings;
  $("#btnUpload").onclick = () => $("#fileInput").click();
  $("#fileInput").onchange = async (e) => {
    const files = [...e.target.files]; e.target.value = "";
    if (!files.length) return;
    setBusy(true, `解析 ${files.length} 个 PDF…`);
    try { const r = await E.addFiles(files); toast(`已加入 ${r.added} 篇` + (r.duplicates ? `，重复 ${r.duplicates}` : "") + (r.errors ? `，错误 ${r.errors}` : "")); }
    catch (err) { toast(err.message); }
    finally { setBusy(false); refresh(); }
  };
  $("#btnAnalyzeSelected").onclick = () => startTask([...S.selected]);
  $("#btnAnalyzeAll").onclick = () => {
    const ids = S.papers.filter((p) => p.parse_status !== "failed").map((p) => p.id);
    if (!ids.length) { toast("没有可分析的文献"); return; }
    startTask(ids);
  };
  $("#btnCancel").onclick = async () => { const t = E.state.currentTask; if (t) { await E.cancelTask(t); refresh(); } };
  $("#btnClear").onclick = async () => {
    if (!confirm("清空本浏览器保存的全部结果（文献、证据、缺口、选题）？")) return;
    indexedDB.deleteDatabase("ai-gap-byok"); pdfDocCache = new Map();
    S.selected.clear(); setTimeout(() => location.reload(), 300);
  };
  $("#btnSelectAll").onclick = () => { visiblePapers().forEach((p) => S.selected.add(p.id)); renderPapers(); renderMain(); };
  $("#btnSelectNone").onclick = () => { S.selected.clear(); renderPapers(); renderMain(); };
  $("#onlySel").onchange = renderMain;
  $("#paperSearch").oninput = renderPapers;
  $$(".tab").forEach((b) => b.onclick = () => {
    S.view = b.dataset.view;
    $$(".tab").forEach((x) => x.classList.toggle("on", x === b));
    renderMain();
  });
  $("#searchBox").oninput = (e) => { S.search = e.target.value.trim().toLowerCase(); renderMain(); };
  $("#rdClose").onclick = () => $("#reader").classList.add("hidden");
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") $("#reader").classList.add("hidden"); });
  const c = E.getConfig();
  if (c.model) $("#cfgPill").textContent = `${c.model} · ${c.provider === "openai" ? "OpenAI 兼容" : "Anthropic 兼容"}`;
  if (!c.key) $("#cfgPill").classList.add("warn"); else $("#cfgPill").classList.remove("warn");
  $$(".term").forEach((t) => {
    t.tabIndex = 0; t.setAttribute("role", "button");
    t.onclick = (e) => { e.stopPropagation(); $$(".term").forEach((x) => { if (x !== t) x.classList.remove("open"); }); t.classList.toggle("open"); };
    t.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); t.click(); } };
  });
  document.addEventListener("click", (e) => { if (!e.target.closest || !e.target.closest(".term")) $$(".term").forEach((x) => x.classList.remove("open")); });
  refresh();
  const t = E.state.currentTask ? E.getTask(E.state.currentTask) : null;
  if (t && ["running", "queued"].includes(t.state)) pollTask();
}
init();
