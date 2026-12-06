/* v0.2 纯前端 BYOK 引擎：PDF.js 解析 + LLM 客户端 + 证据/缺口/选题 + IndexedDB */
"use strict";
(function () {
  const DIMS = ["研究问题", "数据来源", "样本", "方法", "核心结论", "局限", "边界条件"];
  const DIM_SET = new Set(DIMS);
  const GTYPES = { uncovered: "未覆盖", conflict: "结论冲突", boundary: "边界未验证" };
  const IDEA_FIELDS = ["question", "hypothesis", "data", "method", "novelty", "risk"];
  const DB_NAME = "ai-gap-byok", STORE = "state";
  const CFG_KEY = "byok-config";

  pdfjsLib.GlobalWorkerOptions.workerSrc = "vendor/pdf.worker.min.js";

  const now = () => new Date().toISOString().slice(0, 19).replace("T", " ");
  const esc = (s) => String(s ?? "");

  function normalizeWithMap(text) {
    const out = [], map = [];
    for (let i = 0; i < (text || "").length; i++) {
      const ch = text[i];
      const n = ch.normalize("NFKC").toLowerCase();
      if (!n || !n.trim()) continue;
      for (const x of n) { out.push(x); map.push(i); }
    }
    return { text: out.join(""), map };
  }
  const normalize = (t) => normalizeWithMap(t).text;

  function findExactSpan(pageText, quote) {
    const { text: pn, map } = normalizeWithMap(pageText);
    const qn = normalize(quote);
    if (!qn) return null;
    const pos = pn.indexOf(qn);
    if (pos < 0) return null;
    return [map[pos], map[pos + qn.length - 1] + 1];
  }

  function loadConfig() {
    let base = { provider: "anthropic", base: "https://api.siliconflow.cn", model: "deepseek-ai/DeepSeek-V4.1-Flash" };
    try { base = { ...base, ...(JSON.parse(localStorage.getItem(CFG_KEY) || "{}")) }; } catch (e) { /* ignore */ }
    base.key = sessionStorage.getItem("byok-key") || "";
    return base;
  }
  function saveConfig(cfg) {
    const { key, ...rest } = cfg;
    localStorage.setItem(CFG_KEY, JSON.stringify(rest));
    if (key) sessionStorage.setItem("byok-key", key);
    else sessionStorage.removeItem("byok-key");
  }

  function endpointFor(cfg) {
    const base = (cfg.base || "").trim().replace(/\/+$/, "");
    if (cfg.provider === "openai") {
      return base.endsWith("/v1") ? base + "/chat/completions" : base + "/v1/chat/completions";
    }
    return base.endsWith("/v1") ? base + "/messages" : base + "/v1/messages";
  }

  function extractJson(text) {
    let t = String(text || "").trim();
    t = t.replace(/^```(?:json)?/i, "").replace(/```$/, "").trim();
    const first = Math.min(...["{", "["].map((c) => { const i = t.indexOf(c); return i < 0 ? Infinity : i; }));
    if (!isFinite(first)) throw new Error("模型未返回 JSON");
    const open = t[first];
    const close = open === "{" ? "}" : "]";
    let depth = 0, inStr = false, started = false, end = -1;
    for (let i = first; i < t.length; i++) {
      const c = t[i];
      if (c === '"' && t[i - 1] !== "\\") inStr = !inStr;
      if (inStr) continue;
      if (c === open) { depth++; started = true; }
      else if (c === close) { depth--; if (started && depth === 0) { end = i; break; } }
    }
    if (end < 0) throw new Error("JSON 不完整");
    return JSON.parse(t.slice(first, end + 1));
  }

  async function llmComplete({ system, user, maxTokens = 2400, temperature = 0.3 }) {
    const cfg = loadConfig();
    if (!cfg.base || !cfg.key || !cfg.model) throw new Error("请先在「模型设置」填写 endpoint、API key 与 model");
    const url = endpointFor(cfg);
    const headers = { "content-type": "application/json", authorization: "Bearer " + cfg.key };
    let body;
    if (cfg.provider === "openai") {
      body = {
        model: cfg.model, max_tokens: maxTokens, temperature,
        messages: [{ role: "system", content: system }, { role: "user", content: user }],
      };
    } else {
      headers["anthropic-version"] = "2023-06-01";
      body = { model: cfg.model, max_tokens: maxTokens, temperature, system, messages: [{ role: "user", content: user }] };
    }
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 150000);
    let res;
    try {
      res = await fetch(url, { method: "POST", headers, body: JSON.stringify(body), signal: ctrl.signal });
    } catch (e) {
      if (e && e.name === "AbortError") throw new Error("模型调用超时（150s）");
      throw new Error("模型请求失败：" + (e.message || e));
    } finally { clearTimeout(timer); }
    let data = null;
    try { data = await res.json(); } catch (e) { data = null; }
    if (!res.ok) {
      const msg = data?.error?.message || data?.message || `HTTP ${res.status}`;
      if (res.status === 401 || res.status === 403) throw new Error("密钥无效或无权限：" + msg);
      throw new Error("模型调用失败：" + msg);
    }
    let text = "";
    if (cfg.provider === "openai") {
      text = data?.choices?.[0]?.message?.content || "";
    } else {
      text = (data?.content || []).filter((x) => x?.type === "text").map((x) => x.text || "").join("");
    }
    return { text, raw: data };
  }

  function isFatalLLM(e) {
    return /密钥|权限|余额|HTTP 40[13]|auth/i.test(String((e && e.message) || e));
  }

  async function llmJson(opts) {
    let lastErr = null;
    for (let attempt = 0; attempt < 2; attempt++) {
      try {
        const { text } = await llmComplete(opts);
        return extractJson(text);
      } catch (e) {
        lastErr = e;
        if (/密钥|权限|endpoint/.test(e.message)) throw e;
      }
    }
    throw lastErr;
  }

  /* ---------------- IndexedDB 单键状态 ---------------- */
  function openDb() {
    return new Promise((resolve, reject) => {
      const req = indexedDB.open(DB_NAME, 1);
      req.onupgradeneeded = () => req.result.createObjectStore(STORE);
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error);
    });
  }
  async function loadState() {
    const db = await openDb();
    return new Promise((resolve) => {
      const tx = db.transaction(STORE, "readonly");
      const req = tx.objectStore(STORE).get("state");
      req.onsuccess = () => resolve(req.result || null);
      req.onerror = () => resolve(null);
    });
  }
  async function saveState(state) {
    const db = await openDb();
    return new Promise((resolve, reject) => {
      const tx = db.transaction(STORE, "readwrite");
      tx.objectStore(STORE).put(state, "state");
      tx.oncomplete = resolve;
      tx.onerror = () => reject(tx.error);
    });
  }

  /* ---------------- 解析 ---------------- */
  async function parsePdf(file) {
    const buf = await file.arrayBuffer();
    const doc = await pdfjsLib.getDocument({ data: buf }).promise;
    const pages = [];
    for (let n = 1; n <= doc.numPages; n++) {
      const page = await doc.getPage(n);
      const viewport = page.getViewport({ scale: 1 });
      const tc = await page.getTextContent();
      let text = "";
      const items = [];
      for (const it of tc.items || []) {
        const s = String(it.str || "");
        if (!s.trim()) { if (it.hasEOL) text += "\n"; continue; }
        // 中文逐字 item 之间不能补空格；仅在西文单词之间补
        if (text && !/\s$/.test(text) && /[A-Za-z0-9]$/.test(text) && /^[A-Za-z0-9]/.test(s)) text += " ";
        const start = text.length;
        text += s;
        const tr = it.transform || [1, 0, 0, 1, 0, 0];
        const x = tr[4], y = tr[5], w = it.width || 0, h = it.height || 10;
        items.push({
          start, end: text.length, text: s,
          rect: [x / viewport.width, (viewport.height - y - h) / viewport.height,
                 (x + w) / viewport.width, (viewport.height - y) / viewport.height],
        });
        if (it.hasEOL) text += "\n";
      }
      pages.push({ page_no: n, text, w: viewport.width, h: viewport.height, text_source: "text", items });
      if (n % 10 === 0) await new Promise((r) => setTimeout(r, 0));
    }
    return { pages, numPages: doc.numPages };
  }

  function highlightRects(page, quote) {
    const span = findExactSpan(page.text, quote);
    if (!span) return { span: null, rects: [] };
    const [s, e] = span;
    const rects = [];
    for (const it of page.items || []) {
      const ov = Math.max(0, Math.min(e, it.end) - Math.max(s, it.start));
      if (ov > 0) rects.push(it.rect);
    }
    return { span, rects };
  }

  /* ---------------- 校验 ---------------- */
  function validateEvidence(obj) {
    if (!obj || typeof obj !== "object") return null;
    const dim = String(obj.dim || "").trim(), quote = String(obj.quote || "").trim();
    let page = Number(obj.page_no);
    if (!DIM_SET.has(dim) || !quote || !Number.isFinite(page)) return null;
    if (quote.length > 1200) return null;
    return { dim, quote: quote.slice(0, 1200), page_no: Math.trunc(page) };
  }
  function validateGap(obj) {
    if (!obj || typeof obj !== "object") return null;
    const topic = String(obj.topic || "").trim(), gtype = String(obj.gtype || "").trim();
    const statement = String(obj.statement || "").trim();
    if (!topic || topic.length > 30 || !(gtype in GTYPES) || !statement) return null;
    const ids = Array.isArray(obj.evidence_ids) ? obj.evidence_ids.map(Number).filter(Number.isFinite) : [];
    let conflict = obj.conflict;
    if (gtype !== "conflict") conflict = null;
    else if (!conflict || typeof conflict !== "object") return null;
    else {
      for (const k of ["claim_a", "claim_b", "dimension"]) if (!String(conflict[k] || "").trim()) return null;
      conflict.evidence_a = Number(conflict.evidence_a); conflict.evidence_b = Number(conflict.evidence_b);
      if (!Number.isFinite(conflict.evidence_a) || !Number.isFinite(conflict.evidence_b)) return null;
    }
    return { topic, gtype, statement: statement.slice(0, 600), evidence_ids: [...new Set(ids)], conflict };
  }
  function validateIdea(obj) {
    if (!obj || typeof obj !== "object") return null;
    const out = {};
    for (const f of IDEA_FIELDS) {
      const s = String(obj[f] || "").trim();
      if (!s) return null;
      out[f] = s.slice(0, 1200);
    }
    const ids = Array.isArray(obj.evidence_ids) ? obj.evidence_ids.map(Number).filter(Number.isFinite) : [];
    out.evidence_ids = ids;
    return out;
  }

  function promptsFor(title, chunkText, pageNos) {
    const system = "你是严谨的社科文献证据抽取器。只抽取原文明确写出的内容，不得推断、改写或拼接。只输出合法 JSON。";
    const user =
      `文献标题：${title}\n本次原文页码：${pageNos}\n\n七维：研究问题、数据来源、样本、方法、核心结论、局限、边界条件。\n\n` +
      "任务：从下面原文中抽取 3–8 条证据（每个维度最多 2 条）。要求：\n" +
      "1) quote 必须是原文中连续的一段文字（25–300 字），不得改写、不得用省略号；\n" +
      "2) page_no 是引句起始的 PDF 物理页码，必须在本次页码内；\n" +
      "3) 只抽取有明确原文依据的条目；没有依据的维度不要输出；\n" +
      "4) 本版本只支持文字层 PDF：引句必须从同一页原文逐字复制，不得跨页拼接。\n\n" +
      `原文：\n${chunkText}\n\n` +
      '只输出 JSON：{"evidence":[{"dim":"核心结论","page_no":12,"quote":"原文连续片段"}]}';
    return { system, user };
  }

  function summaryPrompt(title, text) {
    const system = "你是严谨的社科文献摘要器。只依据原文，不推断；只输出合法 JSON。";
    const user =
      `文献标题：${title}\n\n正文节选：\n${text}\n\n` +
      `请按七个维度做逐篇摘要：${DIMS.join("、")}。每个维度给出 1–2 句摘要；原文未提及则 present=false、summary 留空。另给一句总体摘要 abstract。\n` +
      '只输出 JSON：{"abstract":"...","dims":{"研究问题":{"present":true,"summary":"..."},"数据来源":{"present":false,"summary":""},"样本":{"present":true,"summary":"..."},"方法":{"present":true,"summary":"..."},"核心结论":{"present":true,"summary":"..."},"局限":{"present":false,"summary":""},"边界条件":{"present":true,"summary":"..."}}}';
    return { system, user };
  }

  function topicPrompt(title, text) {
    const system = "你是严谨的社科文献主题标注器。只输出合法 JSON，不解释。";
    const user =
      `文献标题：${title}\n\n正文节选：\n${text}\n\n` +
      "请归纳 1–3 个研究主题。每个主题不超过 30 字，必须是研究主题（如「机器人工资效应」「技能结构」），不是方法或数据名。若无法判断，返回空数组。\n" +
      '只输出 JSON：{"topics":["主题1","主题2"]}';
    return { system, user };
  }

  function gapPrompt(summaries, evs) {
    const perPaper = Math.max(4, Math.floor(120 / Math.max(1, new Set(evs.map((e) => e.paper_id)).size)));
    const picked = new Map(), selected = [];
    for (const e of evs) {
      const n = picked.get(e.paper_id) || 0;
      if (n < perPaper) { selected.push(e); picked.set(e.paper_id, n + 1); }
    }
    const lines = selected.slice(0, 120).map((e) =>
      `- id=${e.id} | 文献=${e.paper_id}《${(e.paper_title || e.filename || "").slice(0, 36)}》 | 第${e.page_no}页 | ${e.dim} | ${e.quote.slice(0, 180)}`);
    const system = "你是严谨的社科研究缺口归纳器。只依据给定摘要与证据，不得编造证据 id。只输出合法 JSON。";
    const user =
      "下面是文献逐篇摘要与证据清单。请归纳「研究机会型」缺口，分三类：\n" +
      "- uncovered（未覆盖）：现有研究没有回答的问题；\n- conflict（结论冲突）：不同文献对同一问题结论相反；\n- boundary（边界未验证）：结论成立的条件/样本/数据层级未检验。\n\n" +
      "硬性要求：\n1) 输出 6–12 条缺口；每条 evidence_ids 至少 2 条，且至少来自不同文献或不同页码；\n" +
      "2) evidence_ids 只能使用清单中的 id，不得编造；\n3) topic 不超过 30 字；statement 必须能由所列证据推出；\n" +
      "4) 若不同文献对同一问题给出方向相反的结论（例如机器人应用对工资/就业的影响），必须产出至少 1 条 conflict，并填写 conflict={claim_a,claim_b,evidence_a,evidence_b,dimension,same_paper}；\n" +
      "5) 证据不足 2 条的候选缺口可放入 candidates（只给 1 个 evidence_id 与理由），不计正式缺口；\n" +
      "6) 陈述里的关键判断（如「正效应」「非制造业」「不同制度环境」）必须在所列证据引句中有直接文字依据，证据只能推出「样本期限制」时，陈述不得外推为「制度环境是否成立」；\n" +
      "7) conflict 类缺口只列冲突双方证据（evidence_a / evidence_b），不得把与冲突无关的证据塞入。\n\n" +
      `逐篇摘要：\n${summaries.join("\n")}\n\n证据清单：\n${lines.join("\n")}\n\n` +
      '只输出 JSON：{"gaps":[{"topic":"...","gtype":"uncovered","statement":"...","evidence_ids":[1,2],"conflict":null}],"candidates":[{"topic":"...","statement":"...","evidence_ids":[3],"reason":"..."}]}';
    return { system, user };
  }

  function conflictPrompt(evs) {
    const cand = evs.filter((e) => e.dim === "核心结论" || e.dim === "边界条件");
    if (new Set(cand.map((e) => e.paper_id)).size < 2) return null;
    const picked = new Map(), lines = [];
    for (const e of cand) {
      const n = picked.get(e.paper_id) || 0;
      if (n >= 6) continue;
      picked.set(e.paper_id, n + 1);
      lines.push(`- id=${e.id} | 文献=${e.paper_id}《${(e.paper_title || e.filename || "").slice(0, 36)}》 | 第${e.page_no}页 | ${e.dim} | ${e.quote.slice(0, 200)}`);
    }
    const system = "你是研究结论冲突检测器。只依据证据清单判断，不得编造证据 id。只输出合法 JSON。";
    const user =
      "请找出不同文献对**同一结果变量**给出**方向相反**结论的对子。重点检查：\n" +
      "- 工资 / 收入（提高 vs 降低）；就业数量（增加 vs 减少）；就业结构（升级 vs 极化）；\n" +
      "- 技能溢价（扩大 vs 缩小）；收入差距（扩大 vs 缩小）。\n\n" +
      "判定规则：\n" +
      "1) 必须是不同文献、同一国家或相近技术冲击、对同一结果变量方向相反；\n" +
      "2) 因样本行业/时期/制度不同造成的差异属于「边界条件」，不算冲突，不要输出；\n" +
      "3) 不确定或只有单向证据时不输出；宁缺勿滥；\n" +
      "4) claim_a/claim_b 各用一句话概括该文献的方向性结论。\n\n" +
      `证据清单：\n${lines.join("\n")}\n\n` +
      '只输出 JSON：{"conflicts":[{"topic":"不超过30字","statement":"冲突说明","dimension":"工资效应","claim_a":"...","claim_b":"...","evidence_a":1,"evidence_b":2}]}';
    return { system, user };
  }

  function ideaPrompt(gaps, evsByGap) {
    const blocks = gaps.map((g) => {
      const evs = (evsByGap.get(g.id) || []).map((e) =>
        `  - id=${e.id} | 《${(e.paper_title || e.filename || "").slice(0, 30)}》第${e.page_no}页 | ${e.dim} | ${e.quote.slice(0, 160)}`).join("\n");
      const c = g.conflict ? `\n  冲突：A=${g.conflict.claim_a} / B=${g.conflict.claim_b} / 维度=${g.conflict.dimension}` : "";
      return `[gap_id=${g.id}] 类型=${GTYPES[g.gtype]} 主题=${g.topic}\n  缺口：${g.statement}${c}\n  证据：\n${evs}`;
    });
    const system = "你是严谨的社科研究设计助手。只依据给定缺口与证据，不编造。只输出合法 JSON。";
    const user =
      "请为下面每个缺口各生成 1 条可检验的研究选题，六字段齐全：question、hypothesis（可检验假设，须指出可观察差异/变量/可比较案例）、data、method、novelty、risk。\n" +
      "证据链 evidence_ids 必须是该缺口证据的子集。\n" +
      "hypothesis 的每组对比/差异必须在 data 与 method 里有对应观测；data/method 须与证据数据来源一致。\n" +
      "创新点与风险不得逐字重复。\n\n" + blocks.join("\n\n") +
      '\n\n只输出 JSON：{"ideas":[{"gap_id":1,"question":"...","hypothesis":"...","data":"...","method":"...","novelty":"...","risk":"...","evidence_ids":[1,2]}]}';
    return { system, user };
  }

  /* ---------------- 任务引擎 ---------------- */
  const Engine = {
    state: null,
    task: null,
    config: null,
    async init() {
      this.state = (await loadState()) || {
        nextId: 1, papers: [], pages: [], evidence: [], gaps: [], ideas: [], tasks: [], currentTask: null,
      };
      // 页面刷新/关闭后，原 running 任务不可能继续：标记 interrupted 可重试（DoD-9）
      if (this.state.currentTask) {
        const t = this.state.tasks.find((x) => x.id === this.state.currentTask);
        if (t && (t.state === "running" || t.state === "queued")) {
          t.state = "interrupted"; t.error_code = "interrupted";
          t.note = "页面刷新/关闭导致任务中断，可重新点「分析所选」重试";
          t.updated_at = now(); this.state.currentTask = null;
          await this.persist();
        }
      }
      this.config = loadConfig();
    },
    async persist() { await saveState(this.state); },
    nextId() { return this.state.nextId++; },
    getConfig() { return loadConfig(); },
    saveConfig(cfg) { saveConfig(cfg); this.config = cfg; },

    async addFiles(files) {
      const results = [];
      for (const f of files) {
        if (!/\.pdf$/i.test(f.name)) { results.push({ status: "error", filename: f.name, message_zh: "不是 PDF" }); continue; }
        if (f.size > 100 * 1024 * 1024) { results.push({ status: "error", filename: f.name, message_zh: "文件超过 100 MB（over_limit）" }); continue; }
        const dup = this.state.papers.find((p) => p.filename === f.name && p.file_size === f.size);
        if (dup) { results.push({ status: "duplicate", filename: f.name, message_zh: "已存在" }); continue; }
        const id = this.nextId();
        this.state.papers.push({
          id, filename: f.name, title: f.name.replace(/\.pdf$/i, ""), year: (f.name.match(/20\d{2}/) || [null])[0],
          lang: /[一-鿿]/.test(f.name) ? "zh" : "en", pages: 0, topics: [], parse_status: "pending",
          source: "upload", page_start: 1, page_end: null, file_size: f.size, evidence_count: 0,
          range: [1, 1], file: f, created_at: now(),
        });
        results.push({ status: "added", filename: f.name, paper_id: id, message_zh: "已加入清单" });
      }
      await this.persist();
      return { results, added: results.filter((r) => r.status === "added").length,
        duplicates: results.filter((r) => r.status === "duplicate").length,
        errors: results.filter((r) => r.status === "error").length };
    },

    async deletePaper(id) {
      this.state.papers = this.state.papers.filter((p) => p.id !== id);
      this.state.pages = this.state.pages.filter((p) => p.paper_id !== id);
      this.state.evidence = this.state.evidence.filter((e) => e.paper_id !== id);
      const gids = new Set(this.state.gaps.filter((g) => (g.evidence || []).some((e) => e.paper_id === id)).map((g) => g.id));
      this.state.gaps = this.state.gaps.filter((g) => !gids.has(g.id));
      this.state.ideas = this.state.ideas.filter((i) => !gids.has(i.gap_id));
      await this.persist();
    },

    async activeTask() { return this.state.currentTask ? this.getTask(this.state.currentTask) : null; },
    getTask(id) {
      const t = this.state.tasks.find((x) => x.id === id);
      return t ? { ...t, stage_zh: { parse: "解析", topic: "主题", summary: "逐篇摘要", evidence: "证据", gap: "缺口", idea: "选题" }[t.stage] || t.stage } : null;
    },
    async cancelTask(id) {
      const t = this.state.tasks.find((x) => x.id === id);
      if (t && (t.state === "running" || t.state === "queued")) { t.cancel_requested = true; t.state = "cancelled"; await this.persist(); }
      return { task_id: id, state: t?.state || "not_found", cancelled: true };
    },

    async startTask(paperIds) {
      if (this.state.currentTask) {
        const cur = this.getTask(this.state.currentTask);
        if (cur && (cur.state === "running" || cur.state === "queued")) throw new Error("已有分析任务进行中");
      }
      const papers = this.state.papers.filter((p) => paperIds.includes(p.id));
      if (!papers.length) throw new Error("没有可分析的文献");
      const noFile = papers.find((p) => !p.file);
      if (noFile && !papers.every((p) => !p.file)) throw new Error(`「${noFile.title}」需重新上传后再分析`);
      const id = this.nextId();
      const task = { id, state: "queued", stage: "parse", total: papers.length, done: 0, percent: 0,
        paper_ids: paperIds, token_used: 0, created_at: now(), updated_at: now(), warnings: [] };
      this.state.tasks.unshift(task); this.state.currentTask = id;
      await this.persist();
      this.runTask(id, papers).catch((e) => console.error(e));
      return { task_id: id, total: papers.length, state: "queued" };
    },

    async runTask(id, papers) {
      const task = this.state.tasks.find((x) => x.id === id);
      const finishCancel = async () => {
        task.state = "cancelled";
        task.updated_at = now(); task.current_paper = null;
        if (this.state.currentTask === id) this.state.currentTask = null;
        await this.persist();
      };
      const setStage = async (stage, done = 0) => {
        if (task.cancel_requested) { await finishCancel(); return false; }
        task.stage = stage; task.done = done; task.state = "running";
        task.percent = Math.round((["parse", "topic", "summary", "evidence", "gap", "idea"].indexOf(stage) * 100) / 6);
        task.updated_at = now(); await this.persist();
        return true;
      };
      try {
        // 解析
        if (!(await setStage("parse"))) return;
        for (let i = 0; i < papers.length; i++) {
          const p = papers[i];
          if (task.cancel_requested) return;
          task.current_paper = { id: p.id, title: p.title };
          try {
            if (!p.file) throw new Error("浏览器未保存该 PDF 文件（刷新后需重新上传）");
            const { pages, numPages } = await parsePdf(p.file);
            if (numPages > 300) throw Object.assign(new Error("超过 300 页（over_limit）"), { code: "over_limit" });
            const totalChars = pages.reduce((n, x) => n + (x.text || "").length, 0);
            this.state.pages = this.state.pages.filter((x) => x.paper_id !== p.id);
            if (totalChars < 50) {
              p.parse_status = "failed"; p.failures = [{ failure_code: "ocr_unsupported", message_zh: "本版本不支持扫描件 OCR：该 PDF 没有可提取的文字层" }];
            } else {
              p.pages = pages.length; p.page_end = pages.length; p.range = [1, pages.length];
              p.parse_status = "parsed"; p.failures = [];
              this.state.pages.push(...pages.map((x) => ({ ...x, paper_id: p.id, id: this.nextId() })));
            }
          } catch (e) {
            const code = e?.code === "over_limit" ? "over_limit"
              : e?.name === "PasswordException" ? "encrypted" : "invalid_file";
            p.parse_status = "failed";
            p.failures = [{ failure_code: code, message_zh: code === "encrypted" ? "PDF 已加密，需解密后重传" : code === "over_limit" ? "超过 300 页（over_limit）" : "PDF 文件损坏或无法解析（invalid_file）" }];
          }
          task.done = i + 1; task.updated_at = now(); await this.persist();
        }
        const okPapers = papers.filter((p) => p.parse_status === "parsed");
        if (!okPapers.length) {
          const codes = [...new Set(papers.flatMap((p) => (p.failures || []).map((f) => f.failure_code)))];
          throw Object.assign(new Error(codes.includes("ocr_unsupported")
            ? "没有可分析的文字层 PDF（扫描件不支持 OCR）"
            : "所选文献全部解析失败：见左侧各文献的失败原因"), { code: codes.join(",") || "invalid_file" });
        }

        // 主题 + 摘要
        if (!(await setStage("topic"))) return;
        for (let i = 0; i < okPapers.length; i++) {
          if (task.cancel_requested) return;
          const p = okPapers[i]; task.current_paper = { id: p.id, title: p.title };
          const text = this.paperText(p.id, 8000);
          try {
            const obj = await llmJson({ ...topicPrompt(p.title, text), maxTokens: 400 });
            if (task.cancel_requested) return;
            p.topics = (Array.isArray(obj.topics) ? obj.topics : []).map((x) => String(x).slice(0, 30)).filter(Boolean).slice(0, 3);
          } catch (e) { if (isFatalLLM(e)) throw e; p.topics = []; task.warnings.push(`主题失败：${p.title}（${e.message}）`); }
          task.done = i + 1; await this.persist();
        }
        if (!(await setStage("summary"))) return;
        for (let i = 0; i < okPapers.length; i++) {
          if (task.cancel_requested) return;
          const p = okPapers[i]; task.current_paper = { id: p.id, title: p.title };
          try {
            const obj = await llmJson({ ...summaryPrompt(p.title, this.paperText(p.id, 12000)), maxTokens: 1600 });
            if (task.cancel_requested) return;
            p.summary = obj;
          } catch (e) { if (isFatalLLM(e)) throw e; p.summary = null; task.warnings.push(`摘要失败：${p.title}（${e.message}）`); }
          task.done = i + 1; await this.persist();
        }

        // 证据
        if (!(await setStage("evidence"))) return;
        for (let i = 0; i < okPapers.length; i++) {
          if (task.cancel_requested) return;
          const p = okPapers[i]; task.current_paper = { id: p.id, title: p.title };
          await this.evidenceFor(p, task);
          if (task.cancel_requested) return;
          task.done = i + 1; await this.persist();
        }

        // 缺口
        if (task.cancel_requested) return;
        if (!(await setStage("gap"))) return;
        const evs = this.state.evidence;
        if (evs.length >= 4 && new Set(evs.map((e) => e.paper_id)).size >= 2) {
          await this.buildGaps(okPapers, evs, task);
        } else task.warnings.push("缺口：证据不足（<4 条或 <2 篇），未归纳");

        // 选题
        if (task.cancel_requested) return;
        if (!(await setStage("idea"))) return;
        await this.buildIdeas(task);
        if (task.cancel_requested) return;

        task.state = "completed"; task.stage = "idea"; task.percent = 100; task.done = papers.length;
        task.current_paper = null; task.updated_at = now();
        this.state.currentTask = null;
        await this.persist();
      } catch (e) {
        task.state = "failed";
        task.error_code = /密钥|权限|余额|HTTP 40[13]|auth/i.test(String(e.message || e)) ? "auth_error" : (e && e.code) || "internal_error";
        task.note = e.message; task.updated_at = now();
        this.state.currentTask = null; await this.persist();
      } finally {
        if (task.cancel_requested) await finishCancel();
      }
    },

    paperText(paperId, limit) {
      const pages = this.state.pages.filter((p) => p.paper_id === paperId).sort((a, b) => a.page_no - b.page_no);
      let out = "";
      for (const p of pages) {
        const seg = `【第${p.page_no}页】\n${p.text}\n`;
        if (out.length + seg.length > limit) break;
        out += seg;
      }
      return out;
    },

    async evidenceFor(p, task) {
      const pages = this.state.pages.filter((x) => x.paper_id === p.id).sort((a, b) => a.page_no - b.page_no);
      const chunkSize = 8, overlap = 1;
      const prev = this.state.evidence.filter((e) => e.paper_id === p.id);
      const restorePrev = () => {
        this.state.evidence = this.state.evidence.filter((e) => e.paper_id !== p.id).concat(prev);
        p.evidence_count = prev.length;
      };
      this.state.evidence = this.state.evidence.filter((e) => e.paper_id !== p.id);
      for (let i = 0; i < pages.length; i += chunkSize - overlap) {
        if (task.cancel_requested) { restorePrev(); return; }
        const chunk = pages.slice(i, i + chunkSize);
        if (!chunk.length) break;
        const text = chunk.map((pg) => `【第${pg.page_no}页】\n${pg.text.slice(0, 4000)}`).join("\n\n");
        const pageNos = chunk.map((pg) => pg.page_no).join("、");
        let obj;
        try { obj = await llmJson({ ...promptsFor(p.title, text, pageNos), maxTokens: 2400 }); }
        catch (e) { if (isFatalLLM(e)) { restorePrev(); throw e; } task.warnings.push(`证据失败：${p.title} 第${pageNos}页（${e.message}）`); break; }
        if (task.cancel_requested) { restorePrev(); return; }
        const items = Array.isArray(obj.evidence) ? obj.evidence : [];
        for (const raw of items) {
          if (task.cancel_requested) break;
          const it = validateEvidence(raw);
          if (!it) continue;
          const pg = chunk.find((x) => x.page_no === it.page_no);
          if (!pg) continue;
          const span = findExactSpan(pg.text, it.quote);
          if (!span) continue;
          const key = it.dim + "|" + normalize(it.quote);
          if (this.state.evidence.some((e) => e.paper_id === p.id && e.dim + "|" + normalize(e.quote) === key)) continue;
          this.state.evidence.push({
            id: this.nextId(), paper_id: p.id, page_no: it.page_no, dim: it.dim, quote: it.quote,
            char_start: span[0], char_end: span[1], cross_page: false, quality: "normal", text_source: "text",
            paper_title: p.title, filename: p.filename,
          });
        }
        if (i + chunkSize >= pages.length) break;
      }
      p.evidence_count = this.state.evidence.filter((e) => e.paper_id === p.id).length;
      if (task.cancel_requested) {
        // 取消：恢复该篇原有证据，丢弃半完成的本次结果
        this.state.evidence = this.state.evidence.filter((e) => e.paper_id !== p.id).concat(prev);
        p.evidence_count = prev.length;
      }
    },

    async buildGaps(papers, evs, task) {
      const summaryLines = papers.map((p) => {
        if (!p.summary) return `- [${p.id}] ${p.title}：（无摘要）`;
        const dims = p.summary.dims || {};
        return `- [${p.id}] ${p.title}：` + Object.entries(dims).filter(([, v]) => v?.present && v?.summary)
          .map(([d, v]) => `${d}:${v.summary}`).join("；").slice(0, 600);
      });
      let obj;
      try { obj = await llmJson({ ...gapPrompt(summaryLines, evs), maxTokens: 2400 }); }
      catch (e) { if (isFatalLLM(e)) throw e; task.warnings.push(`缺口失败：${e.message}`); return; }
      if (task.cancel_requested) return;
      let raws = Array.isArray(obj.gaps) ? obj.gaps.slice() : [];
      const cp = conflictPrompt(evs);
      if (cp) {
        try {
          const co = await llmJson({ ...cp, maxTokens: 1600 });
          if (task.cancel_requested) return;
          for (const c of (co.conflicts || [])) {
            const a = Number(c.evidence_a), b = Number(c.evidence_b);
            raws.push({ topic: String(c.topic || "").slice(0, 30), gtype: "conflict", statement: c.statement,
              evidence_ids: [a, b], conflict: { claim_a: c.claim_a, claim_b: c.claim_b, evidence_a: a, evidence_b: b, dimension: c.dimension, same_paper: false } });
          }
        } catch (e) { if (isFatalLLM(e)) throw e; task.warnings.push(`冲突专检失败：${e.message}`); }
      }
      const byId = new Map(evs.map((e) => [e.id, e]));
      const prepared = [];
      for (const raw of raws) {
        const g = validateGap(raw);
        if (!g) continue;
        let ids = g.evidence_ids.filter((i) => byId.has(i));
        if (!ids.length) continue;
        let conflict = g.conflict;
        if (conflict) {
          if (!ids.includes(conflict.evidence_a) || !ids.includes(conflict.evidence_b) || conflict.evidence_a === conflict.evidence_b) conflict = null;
          else {
            const a = byId.get(conflict.evidence_a), b = byId.get(conflict.evidence_b);
            if (a.paper_id === b.paper_id && a.page_no === b.page_no) conflict = null;
            else { conflict.same_paper = a.paper_id === b.paper_id; ids = [conflict.evidence_a, conflict.evidence_b]; }
          }
        }
        if (g.gtype === "conflict" && !conflict) continue;
        const pairs = new Set(ids.map((i) => `${byId.get(i).paper_id}:${byId.get(i).page_no}`));
        const formal = ids.length >= 2 && pairs.size >= 2;
        if (!formal) continue;
        prepared.push({ ...g, ids, conflict, formal });
      }
      if (task.cancel_requested) return;
      // 去重证据对
      const seen = new Set();
      this.state.gaps = [];
      for (const g of prepared) {
        const key = g.conflict ? `c:${[g.conflict.evidence_a, g.conflict.evidence_b].sort((a, b) => a - b).join("-")}` : `${g.topic}|${g.ids.join(",")}`;
        if (seen.has(key)) continue;
        seen.add(key);
        const id = this.nextId();
        const evsG = g.ids.map((i) => byId.get(i));
        this.state.gaps.push({
          id, topic: g.topic, gtype: g.gtype, statement: g.statement, status: "active",
          conflict: g.conflict, primary_evidence_id: g.conflict ? g.conflict.evidence_a : g.ids[0],
          gtype_zh: GTYPES[g.gtype],
          evidence: evsG.map((e) => ({ ...e, paper_title: e.paper_title, role: g.conflict && e.id === g.conflict.evidence_a ? "claim_a" : g.conflict && e.id === g.conflict.evidence_b ? "claim_b" : "support" })),
        });
      }
    },

    async buildIdeas(task) {
      const gaps = this.state.gaps;
      const prevIdeas = this.state.ideas;
      this.state.ideas = [];
      if (!gaps.length) return;
      // 逐缺口生成选题：单次大调用易超时且一处失败会丢掉全部选题
      for (const g of gaps) {
        if (task.cancel_requested) { this.state.ideas = prevIdeas; await this.persist(); return; }
        const evsByGap = new Map([[g.id, g.evidence || []]]);
        let obj;
        try { obj = await llmJson({ ...ideaPrompt([g], evsByGap), maxTokens: 1200 }); }
        catch (e) {
          if (isFatalLLM(e)) throw e;
          task.warnings.push(`选题失败：${g.topic}（${e.message}）`);
          continue;
        }
        if (task.cancel_requested) { this.state.ideas = prevIdeas; await this.persist(); return; }
        const ideas = (obj.ideas || []).filter((x) => Number(x.gap_id) === g.id);
        const raw = ideas[0] || (obj.ideas || [])[0];
        if (!raw) { task.warnings.push(`选题失败：${g.topic}（模型未返回该缺口）`); continue; }
        const idea = validateIdea(raw);
        if (!idea) { task.warnings.push(`选题失败：${g.topic}（字段不全）`); continue; }
        const allowed = new Set((g.evidence || []).map((e) => e.id));
        let ids = idea.evidence_ids.filter((i) => allowed.has(i));
        if (!ids.length) ids = [g.primary_evidence_id];
        const id = this.nextId();
        const evs = ids.map((i) => (g.evidence || []).find((e) => e.id === i)).filter(Boolean);
        this.state.ideas.push({
          id, ...idea, gap_id: g.id, evidence_ids: ids, status: "active", gap_active: true, gap_topic: g.topic,
          evidence: evs,
        });
        await this.persist();
      }
    },
  };

  window.BYOK_ENGINE = Engine;
  Engine.highlightRects = highlightRects;
  Engine.findExactSpan = findExactSpan;
})();
