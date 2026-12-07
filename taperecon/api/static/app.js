// TapeRecon UI: vanilla JS, no build step. Every number shown comes from the API, which serves
// script-generated results (demo/bundle) or runs the real pipeline on the committed sample.
const DEAL = "carmax-2025-2";
const $main = document.getElementById("main");
const get = (u) => fetch(u).then((r) => { if (!r.ok) throw new Error(`${u}: ${r.status}`); return r.json(); });
const post = (u, b) => fetch(u, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(b) }).then(async (r) => { const j = await r.json(); if (!r.ok) throw new Error(j.detail || r.status); return j; });
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const money = (v) => (v === null || v === undefined || v === "") ? "" : Number(v).toLocaleString("en-US", { style: "currency", currency: "USD" });
const num = (v, d = 0) => (v === null || v === undefined) ? "" : Number(v).toLocaleString("en-US", { maximumFractionDigits: d, minimumFractionDigits: d });
const pct = (v, d = 2) => (v === null || v === undefined) ? "" : (Number(v) * 100).toFixed(d) + "%";
const fmt = (v, unit) => unit === "USD" ? money(v) : unit === "ratio" ? pct(v, 4) : unit === "count" ? num(v) : num(v, 2);
const pill = (txt, cls) => `<span class="pill ${cls}">${esc(txt)}</span>`;
const table = (head, rows) => `<table><thead><tr>${head.map((h) => `<th>${h}</th>`).join("")}</tr></thead><tbody>${rows.join("")}</tbody></table>`;
const card = (k, v, d = "") => `<div class="card"><div class="k">${k}</div><div class="v">${v}</div><div class="d">${d}</div></div>`;

const views = {
  async overview() {
    const [dq, recon, inv, lb] = await Promise.all([get(`/api/deals/${DEAL}/dq`), get(`/api/deals/${DEAL}/recon`), get(`/api/deals/${DEAL}/investigations`), get(`/api/leaderboard`)]);
    const last = dq.periods[dq.periods.length - 1];
    const lastRows = recon.rows.filter((r) => r.period === last.period);
    const explained = inv.filter((i) => i.conclusion.startsWith("EXPLAINED")).length, partly = inv.filter((i) => i.conclusion.startsWith("PARTLY")).length;
    const best = (t) => Math.max(...lb.tasks.filter((x) => x.task === t).map((x) => x.score));
    return `<h2>${esc(dq.deal)} — ${last.period}</h2>
      <div class="cards">
        ${card("Loan records", num(last.rows), `${num(last.active_loans)} active · ${num(last.zero_balance_records)} paid off/charged off`)}
        ${card("Pool balance (tape)", money(last.total_end_balance), "Σ end balance, all records")}
        ${card("Reconciled figures", `${lastRows.filter((r) => r.status === "match").length} / ${lastRows.length} match`, "vs Monthly Servicer's Certificate (10-D EX-99.1)")}
        ${card("Breaks investigated", `${explained} explained · ${partly} partly`, `${inv.length} metrics; verified by deterministic checks`)}
        ${card("Error detection F1", best("error_detection").toFixed(3), "best baseline, 20 seeds")}
        ${card("Column mapping accuracy", best("column_mapping").toFixed(3), "messified tapes, 20 seeds")}
      </div>
      <h3>Pipeline</h3>
      <p>EX-102 XML tape → <b>Tape Cracker</b> (streamed, typed, schema-validated) → <b>Pool Analytics</b> (exact Decimal) → <b>Servicer report extraction</b> (deterministic parse + cited labels) → <b>Rule engine</b> (prospectus rules with verified quotes) → <b>Reconciler</b> → <b>Break Investigator</b> (hypotheses verified by code) → <b>Human review</b> (LangGraph interrupt) → <b>Audit log</b> (hash-chained) → Excel/PDF pack.</p>
      <p class="muted small">All figures on this page are produced by scripts in the repository on the full CarMax 2025-2 tapes (79,102 loans × 3 months) and served from <code>demo/bundle/</code>. The "Run &amp; review" tab executes the real pipeline live on the committed 203-loan sample.</p>`;
  },
  async quality() {
    const dq = await get(`/api/deals/${DEAL}/dq`);
    let h = `<h2>Tape quality</h2>${table(["Period", "Records", "Active", "Zero balance", "Credit balance", "Σ begin", "Σ end"], dq.periods.map((p) => `<tr><td>${p.period}</td><td class="num">${num(p.rows)}</td><td class="num">${num(p.active_loans)}</td><td class="num">${num(p.zero_balance_records)}</td><td class="num">${num(p.credit_balance_records)}</td><td class="num">${money(p.total_begin_balance)}</td><td class="num">${money(p.total_end_balance)}</td></tr>`))}`;
    for (const p of dq.periods.slice(-1)) {
      h += `<h3>Checks — ${p.period}</h3>` + table(["Check", "Severity", "Count", "Of", "Example loans", "Description"], p.findings.map((f) => `<tr><td><code>${f.check}</code></td><td>${pill(f.severity, f.severity === "error" ? "bad" : f.severity === "warn" ? "warn" : "info")}</td><td class="num">${num(f.count)}</td><td class="num">${num(f.denominator)}</td><td class="small">${f.examples.slice(0, 3).map(esc).join("<br>")}</td><td class="small">${esc(f.description)}</td></tr>`));
    }
    for (const t of dq.transitions) h += `<h3>Month to month ${t.prev_period} → ${t.period}</h3>` + table(["Check", "Count", "Of", "Description"], t.findings.map((f) => `<tr><td><code>${f.check}</code></td><td class="num">${num(f.count)}</td><td class="num">${num(f.denominator)}</td><td class="small">${esc(f.description)}</td></tr>`));
    return h;
  },
  async metrics() {
    const m = await get(`/api/deals/${DEAL}/metrics`);
    const periods = Object.keys(m.periods);
    const names = m.periods[periods[0]].map((x) => x);
    return `<h2>Pool metrics</h2><p class="muted">Each metric is a small tested function with a formula docstring (<code>taperecon/analytics/metrics.py</code>). 2025-03-31 is the cutoff-date pool.</p>` +
      table(["Metric", ...periods, "Formula"], names.map((mv, i) => `<tr><td><code>${mv.metric}</code>${mv.group.includes(":") ? " " + esc(mv.group.split(":")[1]) : ""}</td>${periods.map((p) => `<td class="num">${fmt(m.periods[p][i].value, mv.unit)}</td>`).join("")}<td class="small muted">${esc(mv.formula)}</td></tr>`));
  },
  async recon() {
    const r = await get(`/api/deals/${DEAL}/recon`);
    const periods = [...new Set(r.rows.map((x) => x.period))];
    let h = `<h2>Reconciliation vs servicer report</h2><p class="muted">diff = ours − reported. Tolerance = max(unit tolerance, reporting precision of the printed figure). Every reported figure cites its table/row/line.</p>`;
    for (const p of periods.reverse()) {
      const rows = r.rows.filter((x) => x.period === p);
      h += `<h3>${p} — ${rows.filter((x) => x.status === "match").length} match, ${rows.filter((x) => x.status === "break").length} break</h3>` +
        table(["Metric", "Ours", "Reported", "Diff", "Status", "Citation"], rows.map((x) => `<tr><td><code>${x.metric}</code></td><td class="num">${fmt(x.ours, x.unit)}</td><td class="num">${fmt(x.reported, x.unit)}</td><td class="num">${fmt(x.diff, x.unit)}</td><td>${x.status === "match" ? pill("match", "ok") : pill(x.severity, x.severity === "major" ? "bad" : "warn")}</td><td class="small" title="${esc(x.evidence.raw_text)}">${esc(x.evidence.location)}</td></tr>`));
    }
    h += `<h3>Servicer self-consistency</h3>` + table(["Period", "Reported begin", "Previous reported end", "Diff"], r.continuity.map((c) => `<tr><td>${c.period}</td><td class="num">${money(c.reported_begin)}</td><td class="num">${money(c.prev_reported_end)}</td><td class="num">${money(c.diff)}</td></tr>`));
    return h;
  },
  async rules() {
    const r = await get(`/api/deals/${DEAL}/rules`);
    const ev = r.extraction_eval;
    let h = `<h2>Deal rules (prospectus)</h2><div class="note">Gold set status: <b>${esc(r.status)}</b>${r.approved ? ` · approved version <code>${esc(r.approved.version)}</code> by ${esc(r.approved.reviewer)}` : ""}</div>`;
    h += table(["Rule", "Kind", "Condition", "As of", "Citation (verified quote)"], r.rules.map((x) => `<tr><td><b>${x.rule_id}</b><br><span class="small">${esc(x.description)}</span></td><td>${x.kind}</td><td><code>${esc(x.field)} ${esc(x.operator)} ${esc(JSON.stringify(x.threshold))}</code></td><td>${x.as_of}</td><td class="small">p.${x.citation.page} · “${esc(x.citation.quote)}”</td></tr>`));
    h += `<h3>Not expressible in the DSL — flagged for a human</h3>` + table(["Rule", "Why", "Quote"], r.unstructured.map((u) => `<tr><td><b>${u.rule_id}</b> ${esc(u.description)}</td><td class="small">${esc(u.reason_not_structured)}</td><td class="small">“${esc(u.citation.quote)}”</td></tr>`));
    h += `<h3>Rule engine results</h3>` + table(["Period", "Rule", "In scope", "Pass", "Fail", "Unknown", "Pool quantity", "Trigger"], r.results.map((x) => `<tr><td>${x.period}</td><td>${x.rule_id}</td><td class="num">${num(x.in_scope)}</td><td class="num">${num(x.passed)}</td><td class="num">${num(x.failed)}</td><td class="num">${num(x.unknown)}</td><td class="num">${x.quantity !== null ? pct(x.quantity, 4) : ""}</td><td>${x.met === null ? "" : x.met ? pill("MET", "bad") : pill("not met", "ok")}</td></tr>`));
    h += `<h3>Extraction quality vs gold</h3>` + table(["Extractor", "Retrieval", "k", "Precision", "Recall", "F1"], ev.map((e) => `<tr><td>${e.extractor}</td><td>${e.mode}</td><td>${e.k}</td><td class="num">${e.precision.toFixed(2)}</td><td class="num">${e.recall.toFixed(2)}</td><td class="num">${e.f1.toFixed(2)}</td></tr>`));
    return h;
  },
  async breaks() {
    const inv = await get(`/api/deals/${DEAL}/investigations`);
    return `<h2>Break investigations (Aug–Oct 2026)</h2><p class="muted">A hypothesis is <b>verified</b> only if its deterministic check passes in every period where the metric breaks. Unverified hypotheses are shown as such.</p>` +
      table(["Metric", "Conclusion", "Hypotheses (check → result per period)"], inv.map((i) => `<tr><td><code>${i.metric}</code></td><td>${i.conclusion.startsWith("EXPLAINED") ? pill("explained", "ok") : i.conclusion.startsWith("PARTLY") ? pill("partly", "warn") : pill("unexplained", "info")}<div class="small">${esc(i.conclusion)}</div></td><td class="small">${i.hypotheses.map((hh) => `<div><b>${hh.verified ? "✅" : "❌"} ${esc(hh.check.variant)}</b>: ${hh.results.map((r) => `${r.period}: residual ${num(r.residual, 4)} (${(r.explained_fraction * 100).toFixed(1)}% explained)`).join("; ")}</div>`).join("") || "—"}</td></tr>`));
  },
  async review() {
    return `<h2>Run the pipeline &amp; review</h2><p>Runs the real LangGraph pipeline on the committed 203-loan sample for 2026-10-31: crack → metrics → report labels → rules → reconcile → investigate → <b>pause for human review</b>. Breaks are expected: the sample is 0.25% of the pool, while the servicer reports the whole pool.</p>
      <div class="row"><button class="btn" id="start">Start run</button><span id="runinfo" class="muted"></span></div><div id="runout"></div>`;
  },
  async audit() {
    const a = await get(`/api/deals/${DEAL}/audit/demo`);
    return `<h2>Audit log — demo run on full data (2026-10-31)</h2><p>${a.chain_problems.length ? pill("chain broken", "bad") : pill("hash chain intact", "ok")} ${a.events.length} append-only events; each stores the previous event's hash.</p>` +
      table(["#", "Time (UTC)", "Actor", "Step", "Event", "Rule version", "Hash"], a.events.map((e) => `<tr><td>${e.seq}</td><td class="small">${esc(e.ts.slice(0, 19))}</td><td>${e.actor}</td><td><code>${esc(e.step)}</code></td><td class="small">${esc(e.event)}</td><td><code>${esc(e.rule_version || "")}</code></td><td><code>${esc(e.hash.slice(0, 12))}</code></td></tr>`));
  },
  async leaderboard() {
    const lb = await get(`/api/leaderboard`);
    const tasks = [...new Set(lb.tasks.map((t) => t.task))];
    return `<h2>Evaluation leaderboard</h2><p class="muted">Generated by <code>scripts/run_eval.py</code> (TapeReconEnv; deterministic verifiers; reward = score − 0.01×tool calls − 1e-6×tokens − hallucination penalties). LLM agents not run: no API key was configured in the build.</p>` +
      tasks.map((t) => `<h3>${t}</h3>` + table(["Agent", "Episodes", "Reward (mean ± sd)", "Score"], lb.tasks.filter((x) => x.task === t).map((x) => `<tr><td>${esc(x.agent)}</td><td class="num">${x.n}</td><td class="num">${x.reward.toFixed(3)} ± ${x.reward_sd.toFixed(3)}</td><td class="num">${x.score.toFixed(3)}</td></tr>`))).join("");
  },
};

function renderRun(res) {
  const out = document.getElementById("runout");
  const breaks = res.recon_rows.filter((r) => r.status === "break").length;
  let h = `<div class="cards">${card("Run", `<span class="small">${esc(res.run_id)}</span>`, res.status || "")}${card("Figures", `${res.recon_rows.length - breaks} match · ${breaks} break`)}${card("Audit events", res.audit_events, res.chain_problems.length ? "chain broken" : "hash chain intact")}</div>`;
  if (res.paused_for_review) {
    const p = res.paused_for_review;
    h += `<div class="note"><b>Paused for human review.</b> ${p.breaks} breaks; unexplained: ${p.unexplained.map((x) => `<code>${x}</code>`).join(" ") || "none"}${p.previous_error ? `<br>${pill("rejected", "bad")} ${esc(p.previous_error)}` : ""}</div>
      <div class="row"><select id="action"><option value="approve">approve</option><option value="override">override (comment required)</option><option value="send_back">send back</option></select><input id="reviewer" placeholder="Reviewer name" value=""></div>
      <textarea id="comment" placeholder="Comment (required for override / send back)"></textarea><div class="row"><button class="btn" id="submit">Submit review</button></div>`;
  }
  if (res.exports) h += `<div class="note">Pack exported: <a href="/api/runs/${res.run_id}/pack/xlsx">Excel</a> · <a href="/api/runs/${res.run_id}/pack/pdf">PDF</a> · <a href="/api/runs/${res.run_id}/audit" target="_blank">audit JSON</a></div>`;
  h += `<h3>Investigations</h3>` + table(["Metric", "Conclusion"], (res.investigations || []).map((i) => `<tr><td><code>${i.metric}</code></td><td class="small">${esc(i.conclusion)}</td></tr>`));
  out.innerHTML = h;
  const btn = document.getElementById("submit");
  if (btn) btn.onclick = async () => {
    btn.disabled = true;
    try { renderRun(await post(`/api/runs/${res.run_id}/review`, { action: document.getElementById("action").value, reviewer: document.getElementById("reviewer").value || "anonymous", comment: document.getElementById("comment").value })); }
    catch (e) { alert(e.message); btn.disabled = false; }
  };
}

async function show(tab) {
  document.querySelectorAll("nav button").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
  $main.innerHTML = `<p class="muted">Loading…</p>`;
  try { $main.innerHTML = await views[tab](); } catch (e) { $main.innerHTML = `<p class="bad">Error: ${esc(e.message)}</p>`; }
  if (tab === "review") document.getElementById("start").onclick = async (ev) => {
    ev.target.disabled = true; document.getElementById("runinfo").textContent = "running… (≈5 s)";
    try { renderRun(await post(`/api/runs`, { deal: DEAL, period: "2026-10-31" })); document.getElementById("runinfo").textContent = ""; }
    catch (e) { document.getElementById("runinfo").textContent = e.message; ev.target.disabled = false; }
  };
  history.replaceState(null, "", `#${tab}`);
}

document.querySelectorAll("nav button").forEach((b) => (b.onclick = () => show(b.dataset.tab)));
get("/api/deals").then((d) => (document.getElementById("deal-name").textContent = d[0]?.name || ""));
window.addEventListener("hashchange", () => { const t = location.hash.slice(1); if (views[t] && !document.querySelector(`nav button[data-tab="${t}"]`).classList.contains("active")) show(t); });
show(views[(location.hash || "#overview").slice(1)] ? (location.hash || "#overview").slice(1) : "overview");
