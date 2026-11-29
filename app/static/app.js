"use strict";
const $ = (id) => document.getElementById(id);
const state = { companies: [], symbol: null, filingId: null, list: [] };

// Build DOM without innerHTML: summary text comes from an LLM and must never be treated as markup.
function el(tag, attrs = {}, ...kids) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (v !== false && v != null) node.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) if (kid != null) node.append(kid);
  return node;
}
const api = (path) => fetch(path).then((r) => { if (!r.ok) throw new Error(r.status); return r.json(); });
const when = (iso) => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });

// ---- company rail ------------------------------------------------------------------
async function loadCompanies() {
  state.companies = await api("/api/companies");
  const rail = $("companies");
  rail.replaceChildren();
  let sector = null;
  for (const c of [...state.companies].sort((a, b) => a.sector.localeCompare(b.sector) || a.symbol.localeCompare(b.symbol))) {
    if (c.sector !== sector) { sector = c.sector; rail.append(el("div", { class: "sector" }, sector || "Other")); }
    const latest = c.latest ? `${c.latest.quarter || "-"}` : "no summary yet";
    rail.append(el("button", { class: "co", "aria-current": c.symbol === state.symbol, onclick: () => selectCompany(c.symbol) },
      el("span", { class: "badge" + (c.pending ? " busy" : "") }, c.pending ? `${c.pending} in progress` : c.summaries ? `${c.summaries}` : ""),
      el("span", { class: "sym" }, c.symbol),
      el("span", { class: "meta" }, `${c.name} · ${latest}`)));
  }
}

async function selectCompany(symbol, filingId = null) {
  state.symbol = symbol;
  state.list = await api(`/api/summaries?symbol=${symbol}`);
  await loadCompanies();
  if (!state.list.length) {
    $("reader").replaceChildren(el("h2", {}, state.companies.find((c) => c.symbol === symbol)?.name || symbol),
      el("p", { class: "empty" }, "No transcript has been summarised for this company yet. The watcher is checking NSE and BSE; this page updates by itself."));
    return;
  }
  await showSummary(filingId || state.list[0].filing_id);
}

// ---- summary reader ----------------------------------------------------------------
async function showSummary(filingId) {
  state.filingId = filingId;
  const s = await api(`/api/summaries/${encodeURIComponent(filingId)}`);
  const reader = $("reader");
  const picker = state.list.length > 1
    ? el("div", { class: "picker" }, state.list.map((x) => el("button", { "aria-pressed": x.filing_id === filingId, onclick: () => showSummary(x.filing_id) }, `${x.quarter || "?"} · ${x.call_date || "n/a"}`)))
    : null;

  const evidence = (q) => q ? el("details", { class: "ev" }, el("summary", {}, "source"), el("blockquote", {}, q)) : null;
  const bullets = (items, text) => items.length ? el("ul", {}, items.map((i) => el("li", {}, text(i), evidence(i.evidence)))) : null;
  const block = (title, body) => body ? el("section", { class: "block" }, el("h3", {}, title), body) : null;

  reader.replaceChildren(
    el("h2", {}, s.company),
    el("div", { class: "facts" },
      el("span", {}, `${s.nse_symbol} · BSE ${s.scrip_code}`), el("span", {}, s.quarter || "quarter unknown"),
      el("span", {}, s.call_date ? `call on ${s.call_date}` : "call date unknown"),
      s.tone ? el("span", { class: "tone", "data-label": s.tone.label, title: s.tone.rationale }, `tone: ${s.tone.label} (${s.tone.score > 0 ? "+" : ""}${s.tone.score.toFixed(1)})`) : null),
    picker,
    el("div", { class: "actions" },
      el("button", { onclick: () => navigator.clipboard.writeText(JSON.stringify(s, null, 2)) }, "Copy JSON"),
      el("a", { href: `/api/summaries/${encodeURIComponent(filingId)}/markdown`, target: "_blank", rel: "noopener" }, "Open Markdown"),
      ...s.sources.map((r) => el("a", { href: r.url, target: "_blank", rel: "noopener" }, `${r.exchange} filing`))),
    s.tldr.length ? el("div", { class: "tldr" }, el("ul", {}, s.tldr.map((t) => el("li", {}, t)))) : null,
    block("Management commentary", bullets(s.management_commentary, (i) => i.text)),
    block("Guidance and outlook", bullets(s.guidance, (i) => i.text)),
    block("Segment performance", s.segment_performance.length ? el("ul", {}, s.segment_performance.map((x) => el("li", {}, el("b", {}, x.segment + ": "), x.notes, evidence(x.evidence)))) : null),
    block("Key numbers", s.key_metrics.length ? el("div", { class: "scroll" }, el("table", {},
      el("thead", {}, el("tr", {}, el("th", {}, "Metric"), el("th", {}, "Value"), el("th", {}, "Context"))),
      el("tbody", {}, s.key_metrics.map((m) => el("tr", { title: m.evidence }, el("td", {}, m.metric), el("td", {}, m.value), el("td", {}, m.context)))))) : null),
    block("Notable Q&A", s.notable_qa.length ? el("div", {}, s.notable_qa.map((qa) => el("div", { class: "qa" },
      el("div", { class: "q" }, qa.question, qa.asked_by ? el("span", { class: "who" }, ` (${qa.asked_by})`) : null),
      el("div", { class: "a" }, qa.answer, evidence(qa.evidence))))) : null),
    block("Risks and concerns", bullets(s.risks, (i) => i.text)),
    el("p", { class: "foot" }, `${s.quality.pages} pages, ${s.quality.chunks} chunks, model ${s.quality.model}. ${s.quality.facts_kept} facts kept, ${s.quality.facts_dropped} dropped because they could not be matched to the transcript.` + (s.quality.partial ? " Partial summary: some steps failed." : ""))
  );
}

// ---- live wire (WebSocket) ----------------------------------------------------------
const LABELS = {
  "filing.discovered": (d) => `Found: ${d.headline || d.filing_id}`,
  "filing.processing": () => "Reading and summarising",
  "summary.created": (d) => `Summary ready: ${d.quarter || ""}`.trim(),
  "filing.failed": (d) => `Failed: ${d.error}`,
  "filing.duplicate": () => "Same call already summarised from the other exchange",
  "filing.skipped": () => "Skipped: not a call transcript",
};
let refreshTimer = null;
const refreshSoon = () => { clearTimeout(refreshTimer); refreshTimer = setTimeout(loadCompanies, 500); };

function onEvent(evt) {
  const text = LABELS[evt.type]?.(evt.data);
  if (!text || evt.replay) return;
  const li = el("li", { class: `new t-${evt.type}` }, el("time", {}, `${when(evt.ts)} · ${evt.symbol || ""}`), el("b", {}, text));
  const wire = $("wire");
  wire.prepend(li);
  while (wire.children.length > 40) wire.lastChild.remove();
  refreshSoon();
  if (evt.type === "summary.created" && evt.symbol === state.symbol) selectCompany(state.symbol, evt.data.filing_id);
}

let retry = 1000;
function connect() {
  const conn = $("conn");
  const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`);
  ws.onopen = () => { retry = 1000; conn.dataset.state = "live"; conn.textContent = "live"; };
  ws.onmessage = (m) => { try { onEvent(JSON.parse(m.data)); } catch { /* ignore malformed frames */ } };
  ws.onclose = () => {
    conn.dataset.state = "down"; conn.textContent = "reconnecting";
    setTimeout(connect, retry); retry = Math.min(retry * 2, 15000);
  };
}

loadCompanies().catch(() => {});
connect();
