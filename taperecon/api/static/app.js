// TapeRecon UI — vanilla JS, no build step. Every number comes from the API (script-generated
// results in demo/bundle, or a live pipeline run on the committed sample). Text here only
// labels and explains; it never computes a reported figure.
const DEAL = "carmax-2025-2";
const $main = document.getElementById("main");
const cache = {};
const get = (u) => (cache[u] ??= fetch(u).then((r) => { if (!r.ok) throw new Error(`${u}: ${r.status}`); return r.json(); }));
const post = (u, b) => fetch(u, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(b) }).then(async (r) => { const j = await r.json(); if (!r.ok) throw new Error(j.detail || r.status); return j; });
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const money = (v) => (v === null || v === undefined || v === "") ? "—" : Number(v).toLocaleString("en-US", { style: "currency", currency: "USD" });
const num = (v, d = 0) => (v === null || v === undefined) ? "—" : Number(v).toLocaleString("en-US", { maximumFractionDigits: d, minimumFractionDigits: d });
const pct = (v, d = 2) => (v === null || v === undefined) ? "—" : (Number(v) * 100).toFixed(d) + "%";
const fmt = (v, unit) => unit === "USD" ? money(v) : unit === "ratio" ? pct(v, 2) : unit === "count" ? num(v) : unit === "months" ? num(v, 2) + " mo" : num(v, 1);
const pill = (txt, cls) => `<span class="pill ${cls}">${txt}</span>`;
const table = (head, rows, numCols = []) => `<table><thead><tr>${head.map((h, i) => `<th class="${numCols.includes(i) ? "num" : ""}">${h}</th>`).join("")}</tr></thead><tbody>${rows.join("")}</tbody></table>`;
const card = (k, v, d = "") => `<div class="card"><div class="k">${k}</div><div class="v">${v}</div><div class="d">${d}</div></div>`;
const explain = (title, html) => `<div class="explain"><b class="t">${title}</b>${html}</div>`;
const monthName = (iso) => new Date(iso + "T00:00:00Z").toLocaleString("en-US", { month: "long", year: "numeric", timeZone: "UTC" });

// ---------- plain-language vocabulary -------------------------------------------------------
const GLOSSARY = {
  "servicer": "The company that collects payments on the loans and reports on them every month (here: CarMax Business Services).",
  "loan tape": "A file with one row per loan: balance, rate, days late, and so on. Filed monthly with the SEC as exhibit EX-102.",
  "servicer report": "The servicer's own monthly summary of the pool (10-D exhibit EX-99.1). This is what we check against.",
  "pool": "All the loans backing the bond.",
  "break": "A number where our calculation from the loan tape differs from the servicer's report.",
  "charge-off": "A loan the servicer has written off as uncollectible.",
  "WAC": "Weighted average coupon: the average interest rate, weighted by each loan's balance.",
  "WAM": "Weighted average remaining term: average months left until loans are paid off, weighted by balance.",
  "DPD": "Days past due: how many days late a borrower is.",
  "cutoff date": "The date the pool of loans was fixed when the bond was created (31 March 2025).",
  "tolerance": "How close two numbers must be to count as matching. A figure printed as 9.52% can only be checked to ±0.005%.",
};
const g = (term, text = term) => `<abbr title="${esc(GLOSSARY[term] || "")}">${text}</abbr>`;

const METRIC = {
  pool_balance_begin: ["Pool balance at start of month", "Total amount still owed by all borrowers on day 1."],
  pool_balance_end: ["Pool balance at end of month", "Total amount still owed at month end."],
  pool_balance_end_positive: ["Pool balance at end (excl. overpayments)", "Same, ignoring a few tiny negative balances from overpayments."],
  loan_count_active_begin: ["Loans outstanding at start", "Loans with money still owed on day 1."],
  loan_count_active_end: ["Loans outstanding at end", "Loans with money still owed at month end."],
  principal_collected: ["Principal collected", "Loan principal paid back by borrowers this month."],
  scheduled_principal: ["Principal that was due", "What borrowers were scheduled to repay."],
  unscheduled_principal: ["Extra principal (prepayments)", "Repaid beyond the schedule, e.g. early payoffs."],
  interest_collected: ["Interest collected", "Interest paid by borrowers this month."],
  other_collected: ["Fees & other collections", "Late fees and other non-loan payments."],
  other_principal_adjustments: ["Balance adjustments", "Increases to balances, e.g. bounced payments or reinstated loans (shown as negative)."],
  charged_off_principal: ["Written off (charge-offs)", "Principal written off as uncollectible this month."],
  charged_off_count: ["Loans written off", "Number of loans charged off this month."],
  recoveries: ["Recovered after write-off", "Money collected this month on loans written off earlier."],
  recoveries_count: ["Loans with recoveries", "Number of written-off loans that paid something this month."],
  repossession_proceeds: ["Repossession sale proceeds", "Net money from selling repossessed cars."],
  net_losses: ["Net losses", "Write-offs minus recoveries."],
  net_loss_ratio_begin: ["Net losses as % of pool", "Net losses divided by the starting pool balance."],
  dpd_31_60_count: ["31–60 days late (loans)", ""], dpd_31_60_balance: ["31–60 days late (balance)", ""],
  dpd_61_90_count: ["61–90 days late (loans)", ""], dpd_61_90_balance: ["61–90 days late (balance)", ""],
  dpd_91_120_count: ["91–120 days late (loans)", ""], dpd_91_120_balance: ["91–120 days late (balance)", ""],
  dpd_121_plus_count: ["121+ days late (loans)", ""], dpd_121_plus_balance: ["121+ days late (balance)", ""],
  dpd_total_count: ["All late loans (31+ days)", ""], dpd_total_balance: ["All late balance (31+ days)", ""],
  dpd_total_pct_of_pool_end: ["Late balance as % of pool", "Share of the pool that is 31+ days late."],
  wac: ["Average interest rate (WAC)", GLOSSARY.WAC],
  wa_original_term: ["Average original loan length", "Weighted average of each loan's original term, in months."],
  wa_remaining_term: ["Average months remaining (WAM)", GLOSSARY.WAM],
  wa_credit_score: ["Average credit score", "Balance-weighted credit (FICO) score at origination."],
  extended_count: ["Loans given payment extensions", "Borrowers allowed to defer payments this month."],
  extended_balance: ["Balance of extended loans", ""],
  largest_loan_share: ["Largest single loan's share", "How concentrated the pool is in one loan."],
};
const mLabel = (name, group = "") => {
  const m = name.match(/^state_top(\d)_share$/);
  if (m) return [`State #${m[1]} by balance: ${group.split(":")[1] || ""}`, "Share of the pool owed by borrowers in this state."];
  return METRIC[name] || [name, ""];
};
const GROUP_TITLES = { balance: "Size of the pool", collections: "Money collected this month", losses: "Losses", delinquency: "Late payments", weighted_averages: "Averages", servicing: "Servicing", concentration: "Concentration (diversification)" };

const CHECK = {
  duplicate_asset_number: ["Duplicate loans", "The same loan ID appears twice."],
  balance_identity: ["Balances add up", "Start balance − principal − write-offs − adjustments should equal end balance, for every loan."],
  zero_end_without_zb_code: ["Paid off but not labelled", "Balance is zero but no payoff/write-off code was given (usually labelled the next month)."],
  credit_balance: ["Small overpayments", "Negative balances, usually a borrower paying a few cents too much at the end."],
  nonzero_end_with_zb_code: ["Labelled paid off but still owes", "A payoff code with money still owed — contradictory."],
  rate_outside_0_1: ["Implausible interest rate", "Rate outside 0–100% (e.g. 6.49 typed instead of 0.0649)."],
  negative_original_amount: ["Negative loan amount", "Original loan amount below zero."],
  end_above_original: ["Owes more than it borrowed", "End balance above the original loan amount."],
  remaining_term_above_original: ["Time left > original term", "Remaining months exceed the original term."],
  credit_score_non_numeric: ["Missing credit score", "Score recorded as text such as \"NONE\"."],
  credit_score_outside_300_900: ["Implausible credit score", "Score outside 300–900."],
  pti_outside_0_1: ["Implausible payment-to-income", "Monthly payment vs income outside 0–100%."],
  negative_days_delinquent: ["Negative days late", "Days past due below zero."],
  active_missing_delinquency: ["Days-late missing", "An outstanding loan without a days-late value."],
  disappeared: ["Loans that vanished", "In last month's file but not this month's."],
  disappeared_with_balance: ["Vanished while still owing", "Disappeared without being paid off or written off — a red flag."],
  appeared: ["Loans that appeared", "In this month's file but not last month's."],
  roll_forward: ["Month-to-month continuity", "This month's start balance should equal last month's end balance."],
  reactivated: ["Reinstated loans", "Zero balance last month, money owed again this month (e.g. a written-off loan reinstated)."],
  zb_code_reported_next_month: ["Payoff label arrives late", "Paid off last month, labelled this month."],
  newly_zero_balance: ["Paid off or written off this month", "Owed money last month, nothing now."],
};

const FIELD = {
  obligorCreditScore: "credit score", vehicleNewUsedCode: "vehicle condition code", reportingPeriodActualEndBalanceAmount: "remaining balance",
  remainingTermToMaturityNumber: "months remaining", interestCalculationTypeCode: "interest type code", originalInterestRateTypeCode: "rate type code",
  originalInterestRatePercentage: "contract interest rate", paymentTypeCode: "payment frequency code", currentDelinquencyStatus: "days past due",
  repossessedIndicator: "repossessed flag", dpd_61_plus_balance_pct_of_pool: "share of the pool 61+ days late", pool_balance_pct_of_cutoff: "pool balance vs its starting size",
};
const OPS = { ">=": "at least", "<=": "at most", ">": "more than", "<": "less than", "==": "equal to", in: "one of", not_in: "not one of", between: "between" };
const isPctField = (f) => /Percentage|pct|_pct_/.test(f);
const thr = (r) => Array.isArray(r.threshold) ? r.threshold.join(" or ") : isPctField(r.field) ? pct(r.threshold, 2) : (r.field.includes("Balance") ? money(r.threshold) : r.threshold);
const ruleSentence = (r) => r.kind === "trigger" ? `Triggered when the ${FIELD[r.field] || r.field} is ${OPS[r.operator]} ${thr(r)}.` : `Each loan's ${FIELD[r.field] || r.field} must be ${OPS[r.operator]} ${thr(r)}${r.as_of === "cutoff" ? " (checked on the cutoff date)" : ""}.`;

const verdictOf = (c) => c.startsWith("EXPLAINED") ? ["Explained", "ok"] : c.startsWith("PARTLY") ? ["Mostly explained", "warn"] : ["Not yet explained", "info"];

// ---------- pages ---------------------------------------------------------------------------
const views = {
  async overview() {
    const [dq, recon, inv, lb] = await Promise.all([get(`/api/deals/${DEAL}/dq`), get(`/api/deals/${DEAL}/recon`), get(`/api/deals/${DEAL}/investigations`), get(`/api/leaderboard`)]);
    const last = dq.periods[dq.periods.length - 1];
    const rows = recon.rows.filter((r) => r.period === last.period);
    const matches = rows.filter((r) => r.status === "match").length;
    const explained = inv.filter((i) => i.conclusion.startsWith("EXPLAINED")).length, partly = inv.filter((i) => i.conclusion.startsWith("PARTLY")).length;
    const best = (t) => Math.max(...lb.tasks.filter((x) => x.task === t).map((x) => x.score));
    const step = (n, tab, title, what) => `<div class="step" data-go="${tab}"><div class="num">STEP ${n}</div><div class="title">${title}</div><div class="what">${what}</div></div>`;
    return `<h2>What is this?</h2>
      <p class="lead">Every month, a company that services car loans (the ${g("servicer")}) reports how the loans backing a bond are doing: how much is still owed, who is late, what was written off. Investors and back offices have to <b>check those numbers</b> against the raw ${g("loan tape")}, loan by loan. TapeRecon does that check automatically — and shows its work.</p>
      ${explain("The month at a glance — " + monthName(last.period), `<p>CarMax Auto Owner Trust 2025-2 · real data filed with the SEC.</p>`)}
      <div class="cards">
        ${card("Loans in the file", num(last.rows), `${num(last.active_loans)} still owe money · ${num(last.zero_balance_records)} already paid off or written off`)}
        ${card("Total still owed", money(last.total_end_balance), "computed from every loan's balance")}
        ${card("Servicer's figures we checked", `${matches} of ${rows.length} match`, `the rest are ${g("break", "breaks")} — see step 4`)}
        ${card("Breaks explained", `${explained} fully · ${partly} mostly`, `${inv.length} differing figures investigated`)}
      </div>
      <h3>How it works — click a step</h3>
      <div class="steps">
        ${step(1, "quality", "Read and check the loan data", "Load ~79,000 loans per month from the SEC file and run sanity checks.")}
        ${step(2, "metrics", "Compute the pool's numbers", "Balances, collections, losses, late payments, averages — exact to the cent.")}
        ${step(3, "recon", "Compare with the servicer", "Line up our numbers against the servicer's report, with the exact cell cited.")}
        ${step(4, "breaks", "Explain the differences", "Test possible reasons; only reasons confirmed by recalculation count.")}
        ${step(5, "rules", "Check the deal's rules", "Rules read from the bond prospectus, each with a verified quote.")}
        ${step(6, "review", "A human approves", "The process pauses until a person approves, overrides or sends it back.")}
        ${step(7, "audit", "Keep an audit trail", "Every step is logged in a tamper-evident log.")}
        ${step(8, "leaderboard", "Measure how well it works", `Error detection ${best("error_detection").toFixed(2)}, column mapping ${best("column_mapping").toFixed(2)} (out of 1.0).`)}
      </div>
      <details><summary>Glossary</summary>${table(["Term", "Meaning"], Object.entries(GLOSSARY).map(([k, v]) => `<tr><td><b>${k}</b></td><td>${esc(v)}</td></tr>`))}</details>
      <p class="muted small">Design principle: AI is only used to read documents; every number on these pages is computed by tested code and produced by scripts in the repository.</p>`;
  },

  async quality() {
    const dq = await get(`/api/deals/${DEAL}/dq`);
    const last = dq.periods[dq.periods.length - 1];
    const row = (f) => {
      const [name, desc] = CHECK[f.check] || [f.check, f.description];
      const status = f.count === 0 ? pill("✓ none found", "ok") : f.severity === "error" ? pill(`${num(f.count)} found`, "bad") : pill(`${num(f.count)} found`, f.severity === "warn" ? "warn" : "info");
      return `<tr class="${f.count === 0 ? "dim" : ""}"><td><b>${name}</b><span class="tech">${f.check}</span></td><td>${desc}</td><td>${status}</td><td class="num">${num(f.denominator)}</td></tr>`;
    };
    const sortF = (fs) => [...fs].sort((a, b) => (b.count > 0) - (a.count > 0));
    let h = `<h2>Step 1 · Is the loan data trustworthy?</h2>
      ${explain("What you're looking at", `<p>Before computing anything, we load the servicer's ${g("loan tape")} (one row per loan) and run sanity checks. Green = nothing wrong. Amber = unusual but legitimate. Red = something is broken.</p>
      <ul><li>The file keeps loans that are already paid off (balance 0), so <b>rows ≠ loans owed</b>.</li><li>Every loan's balances add up exactly (start − payments − write-offs − adjustments = end).</li></ul>`)}
      ${table(["Month", "Loan rows", "Still owing", "Paid off / written off", "Overpaid (tiny negative)", "Total owed at end"], dq.periods.map((p) => `<tr><td>${monthName(p.period)}${p.period.startsWith("2025-03") ? ' <span class="muted small">(pool at creation)</span>' : ""}</td><td class="num">${num(p.rows)}</td><td class="num">${num(p.active_loans)}</td><td class="num">${num(p.zero_balance_records)}</td><td class="num">${num(p.credit_balance_records)}</td><td class="num">${money(p.total_end_balance)}</td></tr>`), [1, 2, 3, 4, 5])}
      <h3>Checks on ${monthName(last.period)}</h3>
      ${table(["Check", "What it means", "Result", "Loans checked"], sortF(last.findings).map(row), [3])}`;
    const t = dq.transitions[dq.transitions.length - 1];
    if (t) h += `<h3>Changes from ${monthName(t.prev_period)} to ${monthName(t.period)}</h3>${table(["Check", "What it means", "Result", "Loans compared"], sortF(t.findings).map(row), [3])}`;
    return h;
  },

  async metrics() {
    const m = await get(`/api/deals/${DEAL}/metrics`);
    const periods = Object.keys(m.periods);
    const base = m.periods[periods[0]];
    let h = `<h2>Step 2 · The pool's numbers</h2>
      ${explain("What you're looking at", `<p>Each figure is computed from all ~79,000 loans by a small, tested function (exact to the cent). The first column is the pool on its creation date; the other three are recent months. Hover a name for what it means.</p>`)}`;
    for (const [grp, title] of Object.entries(GROUP_TITLES)) {
      const idx = base.map((x, i) => [x, i]).filter(([x]) => x.group.split(":")[0] === grp);
      if (!idx.length) continue;
      h += `<h3>${title}</h3>` + table(["", ...periods.map((p) => monthName(p))], idx.map(([mv, i]) => { const [label, desc] = mLabel(mv.metric, mv.group); return `<tr><td><span title="${esc(desc || mv.formula)}"><b>${label}</b></span><span class="tech">${mv.metric}</span></td>${periods.map((p) => `<td class="num">${fmt(m.periods[p][i].value, mv.unit)}</td>`).join("")}</tr>`; }), periods.map((_, i) => i + 1));
    }
    return h;
  },

  async recon() {
    const [r, inv] = await Promise.all([get(`/api/deals/${DEAL}/recon`), get(`/api/deals/${DEAL}/investigations`)]);
    const invBy = Object.fromEntries(inv.map((i) => [i.metric, i]));
    const periods = [...new Set(r.rows.map((x) => x.period))].reverse();
    let h = `<h2>Step 3 · Our numbers vs the servicer's report</h2>
      ${explain("What you're looking at", `<p>Left: what we computed from the loans. Right: what the servicer printed in its monthly ${g("servicer report")}. A figure <b>matches</b> if the two agree within the precision the servicer printed (${g("tolerance")}). Otherwise it's a ${g("break")}, investigated in step 4. Hover a source to see the exact line from the report.</p>`)}`;
    for (const p of periods) {
      const rows = r.rows.filter((x) => x.period === p);
      const ok = rows.filter((x) => x.status === "match").length;
      h += `<h3>${monthName(p)} — ${pill(`${ok} match`, "ok")} ${pill(`${rows.length - ok} differ`, "warn")}</h3>` +
        table(["Figure", "We computed", "Servicer reported", "Result", "Source in servicer report"], rows.map((x) => {
          const [label] = mLabel(x.metric);
          const res = x.status === "match" ? pill("✓ Matches", "ok") : `${pill("Differs by " + fmt(Math.abs(x.diff), x.unit), x.severity === "minor" ? "info" : "warn")}${invBy[x.metric] ? `<div class="small muted">${verdictOf(invBy[x.metric].conclusion)[0]}</div>` : ""}`;
          return `<tr><td><b>${label}</b><span class="tech">${x.metric}</span></td><td class="num">${fmt(x.ours, x.unit)}</td><td class="num">${fmt(x.reported, x.unit)}</td><td>${res}</td><td class="small"><span title="${esc(x.evidence.raw_text)}">${esc(x.evidence.location.replace(/table (\d+), row (\d+), /, ""))}</span></td></tr>`;
        }), [1, 2]);
    }
    h += `<h3>Is the servicer consistent with itself?</h3><p class="muted small">Each month's reported starting balance should equal the previous month's reported ending balance.</p>` +
      table(["Month", "Reported start balance", "Previous month's reported end", "Difference"], r.continuity.map((c) => `<tr><td>${monthName(c.period)}</td><td class="num">${money(c.reported_begin)}</td><td class="num">${money(c.prev_reported_end)}</td><td class="num">${Number(c.diff) === 0 ? pill("✓ identical", "ok") : money(c.diff)}</td></tr>`), [1, 2, 3]);
    return h;
  },

  async breaks() {
    const inv = await get(`/api/deals/${DEAL}/investigations`);
    const order = { ok: 0, warn: 1, info: 2 };
    const sorted = [...inv].sort((a, b) => order[verdictOf(a.conclusion)[1]] - order[verdictOf(b.conclusion)[1]] || b.hypotheses.length - a.hypotheses.length);
    const counts = sorted.reduce((acc, i) => ((acc[verdictOf(i.conclusion)[0]] = (acc[verdictOf(i.conclusion)[0]] || 0) + 1), acc), {});
    return `<h2>Step 4 · Why do the numbers differ?</h2>
      ${explain("What you're looking at", `<p>For each figure that differs, an investigator proposes possible reasons — for example "the servicer counts payments, not calendar months". A reason only counts as <b>explained</b> if recomputing the figure that way reproduces the servicer's number <b>in every month</b>. Ideas that fail are kept and shown, not hidden.</p>`)}
      <div class="cards">${Object.entries(counts).map(([k, v]) => card(k, v, "figures")).join("")}</div>
      ${sorted.map((i) => {
        const [verdict, cls] = verdictOf(i.conclusion);
        const [label] = mLabel(i.metric);
        const best = i.hypotheses.find((h) => h.verified) || i.hypotheses[0];
        const body = best ? `<b>${best.verified ? "Confirmed reason" : "Idea tested (didn't hold)"}:</b> ${esc(best.statement)}` : "No candidate reason tested yet — an open question.";
        const ev = best ? best.results.map((r) => `${monthName(r.period)}: ${(Number(r.explained_fraction) * 100).toFixed(1)}% of the gap explained`).join(" · ") : "";
        return `<div class="verdict ${cls}"><div class="head">${pill(verdict, cls)}<span class="name">${label}</span><span class="tech">${i.metric}</span></div><div class="body">${body}</div>${ev ? `<div class="evidence">${ev}</div>` : ""}${i.hypotheses.length > 1 ? `<div class="evidence">${i.hypotheses.length} ideas tested in total.</div>` : ""}</div>`;
      }).join("")}`;
  },

  async rules() {
    const r = await get(`/api/deals/${DEAL}/rules`);
    const resFor = (id) => r.results.filter((x) => x.rule_id === id);
    let h = `<h2>Step 5 · Does the pool follow the deal's rules?</h2>
      ${explain("What you're looking at", `<p>The bond's prospectus (a ~140-page legal document) sets rules: which loans were allowed in, and "triggers" that change how the bond works if the pool deteriorates. Rules are read from the document — each with the <b>exact quote and page</b>, machine-checked to exist — then applied to every loan.</p>
      <ul><li><b>Eligibility</b> rules are checked on all 79,102 loans on the ${g("cutoff date")}.</li><li><b>Triggers</b> are checked every month. "Not triggered" is good.</li></ul>`)}
      <div class="note small">Rule list status: ${esc(r.status)}</div>`;
    const trig = r.rules.filter((x) => x.kind === "trigger"), elig = r.rules.filter((x) => x.kind !== "trigger");
    h += `<h3>Triggers (checked monthly)</h3>` + table(["Rule", "Result by month", "Source"], trig.map((x) => `<tr><td><b>${esc(x.description.split(":")[0].split("(")[0])}</b><div class="small">${ruleSentence(x)}</div></td><td>${resFor(x.rule_id).map((res) => `<div>${monthName(res.period)}: ${pct(res.quantity, 2)} → ${res.met ? pill("TRIGGERED", "bad") : pill("not triggered", "ok")}</div>`).join("")}</td><td class="small">p. ${x.citation.page}: “${esc(x.citation.quote)}”</td></tr>`));
    h += `<h3>Loan eligibility (checked on the cutoff date)</h3>` + table(["Rule", "Loans passing", "Source"], elig.map((x) => {
      const res = resFor(x.rule_id)[0];
      const status = !res ? "—" : res.failed === 0 && res.unknown === 0 ? pill(`✓ all ${num(res.passed)}`, "ok") : `${pill(`${num(res.failed)} flagged`, "warn")} <span class="small muted">of ${num(res.in_scope)}</span>`;
      return `<tr><td><b>${esc(x.description)}</b><div class="small">${ruleSentence(x)}</div></td><td>${status}</td><td class="small">p. ${x.citation.page}: “${esc(x.citation.quote)}”</td></tr>`;
    }));
    h += `<p class="small muted">"Remaining term ≥ 3" flags 50 loans maturing within 2 months: the loan file counts calendar months while the prospectus counts remaining payments, so these are most likely not real violations.</p>`;
    h += `<h3>Rules a computer can't check (flagged for a human)</h3>` + table(["Rule", "Why it can't be checked from the loan file"], r.unstructured.map((u) => `<tr><td><b>${esc(u.description)}</b><div class="small muted">p. ${u.citation.page}</div></td><td>${esc(u.reason_not_structured)}</td></tr>`));
    return h;
  },

  async review() {
    return `<h2>Step 6 · Run it and approve</h2>
      ${explain("What happens when you click Start", `<p>The full process runs live on a small sample (203 loans) of the real data, in a few seconds:</p>
      <div class="progress"><span>Read loans</span><span>Compute numbers</span><span>Read servicer report</span><span>Check rules</span><span>Compare</span><span>Investigate</span><span class="now">⏸ Wait for you</span><span>Export report</span></div>
      <p>It then <b>stops and waits for a person</b>. You can approve, override (a comment is required), or send it back for more investigation. Because the sample is only 0.25% of the loans while the servicer reports on all of them, most figures will differ here — that's expected.</p>`)}
      <div class="row"><button class="btn" id="start">▶ Start run</button><span id="runinfo" class="muted"></span></div><div id="runout"></div>`;
  },

  async audit() {
    const a = await get(`/api/deals/${DEAL}/audit/demo`);
    const who = { system: "⚙️ System", agent: "🔎 Investigator", tool: "🧰 Tool", llm: "🤖 AI model", human: "👤 Person" };
    return `<h2>Step 7 · Audit trail</h2>
      ${explain("What you're looking at", `<p>Every step of a run on the full data (October 2026) is recorded: who or what acted, what it did, and which version of the rules was used. Each entry includes a fingerprint of the previous one, so changing or deleting any past entry would be detected.</p>`)}
      <div class="${a.chain_problems.length ? "note" : "good"}">${a.chain_problems.length ? "⚠ The log has been tampered with." : `✓ Log intact — ${a.events.length} entries, none altered.`}</div>` +
      table(["#", "Time (UTC)", "Who", "What happened", "Fingerprint"], a.events.map((e) => `<tr><td>${e.seq}</td><td class="small">${esc(e.ts.slice(0, 19).replace("T", " "))}</td><td>${who[e.actor] || e.actor}</td><td>${esc(e.event)}<span class="tech">${esc(e.step)}</span></td><td><code>${esc(e.hash.slice(0, 10))}…</code></td></tr>`));
  },

  async leaderboard() {
    const lb = await get(`/api/leaderboard`);
    const TASKS = {
      error_detection: ["Spot errors planted in a loan file", "We plant realistic mistakes (typos, duplicate rows, a late loan marked as current…) and score how many are found without false alarms."],
      column_mapping: ["Understand a messy spreadsheet", "We scramble column names and formats the way real servicer files look, and score how many columns are correctly identified."],
      rule_extraction: ["Read rules from the prospectus", "Score against a hand-made list of the deal's rules."],
      reconciliation_root_cause: ["Find the loans behind a difference", "The servicer's total is off by a few loans' balances; score whether exactly those loans are found."],
    };
    const tasks = [...new Set(lb.tasks.map((t) => t.task))];
    return `<h2>Step 8 · How well does it work?</h2>
      ${explain("What you're looking at", `<p>Each task is repeated on 20 different generated test cases and scored from 0 (useless) to 1 (perfect) by fixed, automatic grading rules. Each approach is compared with weaker versions of itself to show which parts matter. AI-model versions plug into the same tests but haven't been run yet (no API key was configured).</p>`)}` +
      tasks.map((t) => `<h3>${TASKS[t]?.[0] || t}</h3><p class="small muted">${TASKS[t]?.[1] || ""}</p>` + table(["Approach", "Score", ""], lb.tasks.filter((x) => x.task === t).sort((a, b) => b.score - a.score).map((x) => `<tr><td>${esc(x.agent)}</td><td class="num"><b>${x.score.toFixed(3)}</b></td><td style="width:40%"><div class="bar"><span style="width:${(x.score * 100).toFixed(1)}%"></span></div></td></tr>`), [1])).join("");
  },
};

// ---------- live run ------------------------------------------------------------------------
function renderRun(res) {
  const out = document.getElementById("runout");
  const breaks = res.recon_rows.filter((r) => r.status === "break").length;
  const paused = !!res.paused_for_review;
  const done = (res.status || "").startsWith("done");
  const stages = ["Read loans", "Compute numbers", "Read servicer report", "Check rules", "Compare", "Investigate", paused ? "⏸ Waiting for you" : "Approved", "Export report"];
  let h = `<div class="progress">${stages.map((s, i) => `<span class="${i < 6 || done ? "done" : paused && i === 6 ? "now" : ""}">${i < 6 || done ? "✓ " : ""}${s}</span>`).join("")}</div>
    <div class="cards">${card("Figures compared", `${res.recon_rows.length - breaks} match · ${breaks} differ`, "sample vs whole-pool report, so differences are expected")}${card("Audit entries", res.audit_events, res.chain_problems.length ? "⚠ log altered" : "✓ log intact")}</div>`;
  if (paused) {
    const p = res.paused_for_review;
    h += `<div class="note"><b>Your decision is needed.</b> ${p.breaks} figures differ from the servicer.${p.previous_error ? `<br>${pill("Not accepted", "bad")} ${esc(p.previous_error)} — please try again.` : ""}</div>
      <div class="row"><label>Decision <select id="action"><option value="approve">Approve</option><option value="override">Override (explain why)</option><option value="send_back">Send back for more investigation</option></select></label><label>Your name <input id="reviewer" placeholder="e.g. Keshav"></label></div>
      <textarea id="comment" placeholder="Comment — required for Override and Send back"></textarea><div class="row"><button class="btn" id="submit">Submit decision</button></div>`;
  }
  if (res.exports) h += `<div class="good"><b>✓ Approved and exported.</b> Download the monthly pack: <a href="/api/runs/${res.run_id}/pack/pdf">PDF</a> · <a href="/api/runs/${res.run_id}/pack/xlsx">Excel</a> · <a href="/api/runs/${res.run_id}/audit" target="_blank">audit log</a></div>`;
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
  document.querySelectorAll("[data-go]").forEach((el) => (el.onclick = () => show(el.dataset.go)));
  if (tab === "review") document.getElementById("start").onclick = async (ev) => {
    ev.target.disabled = true; document.getElementById("runinfo").textContent = "Running… (a few seconds)";
    try { renderRun(await post(`/api/runs`, { deal: DEAL, period: "2026-10-31" })); document.getElementById("runinfo").textContent = ""; }
    catch (e) { document.getElementById("runinfo").textContent = e.message; ev.target.disabled = false; }
  };
  if (location.hash.slice(1) !== tab) history.replaceState(null, "", `#${tab}`);
  window.scrollTo(0, 0);
}

document.querySelectorAll("nav button").forEach((b) => (b.onclick = () => show(b.dataset.tab)));
window.addEventListener("hashchange", () => { const t = location.hash.slice(1); if (views[t]) show(t); });
get("/api/deals").then((d) => (document.getElementById("deal-name").textContent = d[0]?.name || ""));
const startTab = location.hash.slice(1);
show(views[startTab] ? startTab : "overview");
// warm the cache so later pages open instantly
["dq", "recon", "investigations", "metrics", "rules"].forEach((k) => get(`/api/deals/${DEAL}/${k}`).catch(() => {}));
get("/api/leaderboard").catch(() => {});
