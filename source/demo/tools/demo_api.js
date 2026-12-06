/* 静态演示版数据层：用预生成 JSON 替代 /api；所有写操作拒绝。 */
"use strict";
window.DEMO = (() => {
  const cache = new Map();
  let ready = null;
  const get = async (url) => {
    if (cache.has(url)) return cache.get(url);
    const p = fetch(url).then(r => { if (!r.ok) throw new Error(url + " " + r.status); return r.json(); });
    cache.set(url, p);
    return p;
  };
  const load = () => {
    if (!ready) {
      ready = Promise.all([
        get("data/papers.json"), get("data/evidence.json"), get("data/gaps.json"), get("data/ideas.json")
      ]).then(([papers, evidence, gaps, ideas]) => {
        const byPage = new Map();
        return { papers: papers.papers, evidence: evidence.evidence, gaps,
                 active: gaps.gaps, reference: gaps.reference, ideas: ideas.ideas, byPage };
      });
    }
    return ready;
  };
  const page = async (pid, pg) => get(`pages/${pid}/${pg}.json`);
  const deny = () => { const e = new Error("静态演示版只读：上传、解析、编辑与删除不可用"); e.status = 403; e.data = { message_zh: e.message }; throw e; };

  return {
    pageImage: (pid, pg) => `pages/${pid}/${pg}.jpg`,
    async api(path, opts = {}) {
      const method = (opts.method || "GET").toUpperCase();
      if (method !== "GET") return deny();
      const [p, qs] = path.split("?");
      const q = new URLSearchParams(qs || "");
      const d = await load();
      if (p === "/health") return {
        ok: true, mode: "demo", papers: d.papers.length, schema_version: "demo",
        llm_configured: false, model: "deepseek-ai/DeepSeek-V4.1-Flash",
        ocr_importable: false, active_task: null, testset_available: false
      };
      if (p === "/papers") return { papers: d.papers };
      if (p === "/evidence") return { evidence: d.evidence };
      if (p === "/gaps") return { gaps: q.get("mode") === "reference" ? d.reference : d.active };
      if (p === "/ideas") return { ideas: d.ideas };
      if (p === "/tasks" || p === "/tasks/active") return null;
      let m = p.match(/^\/papers\/(\d+)\/pages\/(\d+)\/boxes$/);
      if (m) return page(+m[1], +m[2]);
      m = p.match(/^\/papers\/(\d+)\/pages\/(\d+)\/highlight$/);
      if (m) {
        const doc = await page(+m[1], +m[2]);
        const start = +q.get("start"), end = +q.get("end");
        const ev = (doc.evidence || []).find(e => e.char_start === start && e.char_end === end);
        return { rects: (ev?.rects || []).map(([x0, y0, x1, y1]) => ({
          x0: x0 / doc.w, y0: y0 / doc.h, x1: x1 / doc.w, y1: y1 / doc.h
        })) };
      }
      return deny();
    }
  };
})();
