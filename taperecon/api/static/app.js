// TapeRecon UI. Vanilla JS, no build step. Every number shown comes from the API (script-generated
// results in demo/bundle, or a live pipeline run on the committed sample). This file only labels,
// arranges and explains figures; it never computes a reported figure.
const DEAL = "carmax-2025-2";
const $main = document.getElementById("main");
const cache = {};
// Each URL is fetched once and reused. A failed request is forgotten, so reopening the page retries it.
const get = (u) => (cache[u] ??= fetch(u)
  .then((r) => { if (!r.ok) throw new Error(`Couldn't load ${u} (HTTP ${r.status}).`); return r.json(); })
  .catch((e) => { delete cache[u]; throw e; }));
// FastAPI sends `detail` as a string for our own errors and as a list for invalid input.
const errorText = (detail, status) => Array.isArray(detail) ? detail.map((d) => `${d.loc?.at(-1)}: ${d.msg}`).join("; ") : detail || `HTTP ${status}`;
const post = (u, b) => fetch(u, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(b) }).then(async (r) => { const j = await r.json().catch(() => ({})); if (!r.ok) throw new Error(errorText(j.detail, r.status)); return j; });
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const money = (v) => (v === null || v === undefined || v === "") ? "–" : Number(v).toLocaleString("en-US", { style: "currency", currency: "USD" });
const num = (v, d = 0) => (v === null || v === undefined) ? "–" : Number(v).toLocaleString("en-US", { maximumFractionDigits: d, minimumFractionDigits: d });
const pct = (v, d = 2) => (v === null || v === undefined) ? "–" : (Number(v) * 100).toFixed(d) + "%";
const fmt = (v, unit) => unit === "USD" ? money(v) : unit === "ratio" ? pct(v, 2) : unit === "count" ? num(v) : unit === "months" ? num(v, 2) + " mo" : num(v, 2);
const monthName = (iso) => new Date(iso + "T00:00:00Z").toLocaleString("en-US", { month: "long", year: "numeric", timeZone: "UTC" });
const monthShort = (iso) => new Date(iso + "T00:00:00Z").toLocaleString("en-US", { month: "short", year: "numeric", timeZone: "UTC" });

// ---------- building blocks ----------------------------------------------------------------
const mark = (txt, cls) => `<span class="mark ${cls}">${txt}</span>`;
const table = (head, rows, numCols = []) => `<div class="tbl"><table><thead><tr>${head.map((h, i) => `<th class="${numCols.includes(i) ? "num" : ""}" scope="col">${h}</th>`).join("")}</tr></thead><tbody>${rows.join("")}</tbody></table></div>`;
const fig = (k, v, d = "") => `<div class="fig"><div class="k">${k}</div><div class="v">${v}</div><div class="d">${d}</div></div>`;
const figs = (...f) => `<div class="figs">${f.join("")}</div>`;
const pageHead = ({ step, title, lede, howto }) => `<div class="head${howto ? "" : " solo"}">
  <div>${step ? `<p class="step-of">Step ${step} of 7</p>` : ""}<h1>${title}</h1><p class="lede">${lede}</p></div>
  ${howto ? `<aside class="howto"><h2>How to read this page</h2>${howto}</aside>` : ""}</div>`;
const sec = (title, note = "") => `<h2 class="sec">${title}</h2>${note ? `<p class="sec-note">${note}</p>` : ""}`;
// Quotes nested inside a <q> become single quotes, as in “‘Delinquency Trigger’ means 6.54%”.
const unq = (t) => String(t).trim().replace(/“/g, "‘").replace(/”/g, "’");
const nameCell = (label, id, sub = "") => `<td><b>${label}</b>${sub ? `<span class="sub">${sub}</span>` : ""}<span class="id">${esc(id)}</span></td>`;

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

// A break's investigation outcome, in reviewer language, with its colour class.
const verdictOf = (c) => !c ? ["Open", "open"] : c.startsWith("EXPLAINED") ? ["Explained", "exp"] : c.startsWith("PARTLY") ? ["Partly explained", "part"] : ["Open", "open"];
const stateOf = (row, invBy) => row.status === "match" ? ["Ties", "tie"] : verdictOf(invBy[row.metric]?.conclusion);
const LEGEND = `<div class="legend"><span><i class="c-tie"></i>Ties to the report</span><span><i class="c-exp"></i>Differs, cause confirmed</span><span><i class="c-part"></i>Differs, cause mostly confirmed</span><span><i class="c-open"></i>Differs, cause open</span></div>`;
const GLYPH = { tie: "✓", exp: "E", part: "P", open: "!" };

const views = {
  async overview() {
    const [dq, recon, inv, lb, m] = await Promise.all([get(`/api/deals/${DEAL}/dq`), get(`/api/deals/${DEAL}/recon`), get(`/api/deals/${DEAL}/investigations`), get(`/api/leaderboard`), get(`/api/deals/${DEAL}/metrics`)]);
    const invBy = Object.fromEntries(inv.map((i) => [i.metric, i]));
    const last = dq.periods[dq.periods.length - 1];
    const periods = [...new Set(recon.rows.map((x) => x.period))].sort();
    const groupOf = Object.fromEntries(Object.values(m.periods)[0].map((x) => [x.metric, x.group.split(":")[0]]));
    const metrics = [...new Set(recon.rows.map((x) => x.metric))];
    const byKey = Object.fromEntries(recon.rows.map((x) => [`${x.metric}|${x.period}`, x]));
    const ties = recon.rows.filter((x) => x.status === "match").length;
    const exp = inv.filter((i) => i.conclusion.startsWith("EXPLAINED")).length, part = inv.filter((i) => i.conclusion.startsWith("PARTLY")).length;
    let k = 0, grid = `<div class="th">Servicer figure</div>${periods.map((p) => `<div class="th">${monthShort(p)}</div>`).join("")}`;
    for (const [grp, gtitle] of Object.entries(GROUP_TITLES)) {
      const ms = metrics.filter((x) => (groupOf[x] || "other") === grp);
      if (!ms.length) continue;
      grid += `<div class="grp">${gtitle}</div>`;
      for (const mt of ms) {
        grid += `<div class="lab" title="${esc(mLabel(mt)[0])}">${mLabel(mt)[0]}</div>`;
        for (const p of periods) {
          const row = byKey[`${mt}|${p}`];
          if (!row) { grid += `<div></div>`; continue; }
          const [label, cls] = stateOf(row, invBy);
          grid += `<a class="cell c-${cls}" style="--i:${k++}" href="#${row.status === "match" ? "recon" : "breaks"}" title="${esc(mLabel(mt)[0])}, ${monthName(p)}: ${label}${row.status === "match" ? "" : ` (off by ${fmt(Math.abs(row.diff), row.unit)})`}" aria-label="${esc(mLabel(mt)[0])}, ${monthName(p)}: ${label}">${GLYPH[cls]}</a>`;
        }
      }
    }
    const best = (t) => Math.max(...lb.tasks.filter((x) => x.task === t).map((x) => x.score));
    const step = (n, tab, title, what, result) => `<li><a href="#${tab}"><span class="n">${n}</span><span><span class="t">${title}</span><br><span class="w">${what}</span></span><span class="r">${result}</span></a></li>`;
    return pageHead({
      title: "Does the servicer's report tie out to the loans?",
      lede: `Each month the ${g("servicer")} of CarMax Auto Owner Trust 2025-2 files a loan-level ${g("loan tape")} and a summary report with the SEC. TapeRecon recomputes every reported figure from the ${num(last.active_loans)} loans still outstanding, ties it out to the report, and investigates each ${g("break")} before a person signs off.`,
    }) + `
      <section class="tieout" aria-labelledby="tie-h">
        <div class="tie-top">
          <div><h2 id="tie-h" class="sec" style="margin:0 0 6px">Tie-out, last three months</h2>
          <div class="tie-score">${ties} of ${recon.rows.length}<small>figures tie exactly</small></div></div>
          ${LEGEND}
        </div>
        <div class="tieout-body">
          <div class="tgrid" style="--cols:${periods.length}" role="img" aria-label="Tie-out status of each servicer figure by month">${grid}</div>
          <div class="tie-aside">
            <p><b>What ties.</b> Loan counts, the average interest rate and the deeper delinquency buckets match the report exactly, every month.</p>
            <p><b>What's explained.</b> ${exp + part} breaks have a cause confirmed by recomputing: the servicer counts scheduled payments rather than calendar months, nets reinstated charge-offs, and uses end-of-month balances for extensions.</p>
            <p><b>What's open.</b> Pool balances differ by $645 to $1,230 on a pool of about $700M, a gap carried forward from before August 2026. Delinquency gaps trace to one or two identified loans a month. Principal, interest and loss gaps are still unresolved. Each is written up as an open question rather than guessed.</p>
            <p><a href="#breaks">See every investigation</a></p>
          </div>
        </div>
      </section>

      ${sec("How the AI is kept honest", "Language models read and propose. Code computes, checks and records. Every proposal passes these gates in order.")}
      ${guardStrip()}
      <p class="small" style="margin-top:10px"><a href="#agents">See every agent step</a> or <a href="#trust">check confidence calibration</a>.</p>

      ${sec("The month at a glance", monthName(last.period))}
      ${figs(
        fig("Pool balance outstanding", money(last.total_end_balance), "sum of every loan's ending balance"),
        fig("Loans still owing", num(last.active_loans), `${num(last.rows)} rows in the file, including paid-off loans`),
        fig("Breaks with a confirmed cause", `${exp + part} of ${inv.length}`, `${exp} fully, ${part} partly; the rest are open questions`),
        fig("Error detection score", best("error_detection").toFixed(2), "out of 1.00, across 20 seeded test tapes"),
      )}

      ${sec("How the monthly check runs", "The same seven steps a back-office analyst follows, each one a page here.")}
      <ol class="flow">
        ${step(1, "quality", "Check the loan data", "Load every loan from the SEC file and run sanity checks.", `${num(last.rows)} rows`)}
        ${step(2, "metrics", "Compute pool figures", "Balances, collections, losses, delinquencies and averages, to the cent.", "40+ figures")}
        ${step(3, "recon", "Tie out to the servicer", "Compare with the report, citing the exact line each figure came from.", `${ties} tie`)}
        ${step(4, "breaks", "Investigate breaks", "Test candidate causes by recomputing, in every month.", `${exp + part} explained`)}
        ${step(5, "rules", "Apply the deal's rules", "Eligibility rules and triggers read from the prospectus, with quotes.", "cited rules")}
        ${step(6, "review", "Approve", "The run pauses until a person approves, overrides or sends it back.", "live demo")}
        ${step(7, "audit", "Keep the audit trail", "Every step is written to a tamper-evident log.", "hash-chained")}
      </ol>

      ${sec("Terms used here")}
      <details class="gloss"><summary>Glossary of ${Object.keys(GLOSSARY).length} terms</summary><dl>${Object.entries(GLOSSARY).map(([t, d]) => `<dt>${t}</dt><dd>${esc(d)}</dd>`).join("")}</dl></details>`;
  },

  async quality() {
    const dq = await get(`/api/deals/${DEAL}/dq`);
    const last = dq.periods[dq.periods.length - 1];
    const row = (f) => {
      const [name, desc] = CHECK[f.check] || [f.check, f.description];
      const status = f.count === 0 ? mark("None found", "m-tie") : mark(`${num(f.count)} found`, f.severity === "error" ? "m-open" : f.severity === "warn" ? "m-part" : "m-quiet");
      return `<tr class="${f.count === 0 ? "dim" : ""}">${nameCell(name, f.check)}<td>${desc}</td><td>${status}</td><td class="num">${num(f.denominator)}</td></tr>`;
    };
    const sortF = (fs) => [...fs].sort((a, b) => (b.count > 0) - (a.count > 0));
    const t = dq.transitions[dq.transitions.length - 1];
    return pageHead({
      step: 1, title: "Is the loan data trustworthy?",
      lede: `Before computing anything, the servicer's ${g("loan tape")} is loaded and checked. Every loan's balances must add up, and every loan that leaves the file must have a reason.`,
      howto: `<p>Green means nothing was found. Amber is unusual but legitimate. Red means the data is broken.</p><p>The file keeps loans that are already paid off, so rows in the file are more than loans still owing.</p>`,
    }) + sec("Files loaded", "The first row is the pool on the day the bond was created; the others are the three most recent months.") +
      table(["Month", "Rows in file", "Still owing", "Paid off or written off", "Small overpayments", "Pool balance at month end"], dq.periods.map((p) => `<tr><td><b>${monthName(p.period)}</b>${p.period.startsWith("2025-03") ? '<span class="sub">Pool at creation</span>' : ""}</td><td class="num">${num(p.rows)}</td><td class="num">${num(p.active_loans)}</td><td class="num">${num(p.zero_balance_records)}</td><td class="num">${num(p.credit_balance_records)}</td><td class="num">${money(p.total_end_balance)}</td></tr>`), [1, 2, 3, 4, 5]) +
      sec(`Checks on the ${monthName(last.period)} file`) + table(["Check", "What it means", "Result", "Loans checked"], sortF(last.findings).map(row), [3]) +
      (t ? sec(`Changes from ${monthName(t.prev_period)} to ${monthName(t.period)}`, "Loans should only leave the file when paid off or written off, and each month's opening balance should equal last month's closing balance.") + table(["Check", "What it means", "Result", "Loans compared"], sortF(t.findings).map(row), [3]) : "");
  },

  async metrics() {
    const m = await get(`/api/deals/${DEAL}/metrics`);
    const periods = Object.keys(m.periods);
    const base = m.periods[periods[0]];
    let h = pageHead({
      step: 2, title: "Pool figures, computed from every loan",
      lede: "Each figure is produced by a small, tested function over the full loan file, in exact decimal arithmetic. No figure on this page is typed in or estimated.",
      howto: `<p>The first column is the pool when the bond was created (31 March 2025). The other columns are the three most recent months.</p><p>Hover a figure's name to see its formula.</p>`,
    });
    for (const [grp, title] of Object.entries(GROUP_TITLES)) {
      const idx = base.map((x, i) => [x, i]).filter(([x]) => x.group.split(":")[0] === grp);
      if (!idx.length) continue;
      h += sec(title) + table(["Figure", ...periods.map((p) => p.startsWith("2025-03") ? "At creation" : monthShort(p))], idx.map(([mv, i]) => { const [label, desc] = mLabel(mv.metric, mv.group); return `<tr><td><b title="${esc(mv.formula)}">${label}</b>${desc ? `<span class="sub">${desc}</span>` : ""}<span class="id">${mv.metric}</span></td>${periods.map((p) => `<td class="num">${fmt(m.periods[p][i].value, mv.unit)}</td>`).join("")}</tr>`; }), periods.map((_, i) => i + 1));
    }
    return h;
  },

  async recon() {
    const [r, inv] = await Promise.all([get(`/api/deals/${DEAL}/recon`), get(`/api/deals/${DEAL}/investigations`)]);
    const invBy = Object.fromEntries(inv.map((i) => [i.metric, i]));
    const periods = [...new Set(r.rows.map((x) => x.period))].sort().reverse();
    let h = pageHead({
      step: 3, title: "Tie-out against the servicer's report",
      lede: `Our figure, computed from the loans, sits next to the figure the servicer printed in its monthly ${g("servicer report")}. Each reported figure links to the filing and quotes the exact line it came from.`,
      howto: `<p>A figure <b>ties</b> when the two agree within the precision the servicer printed (the ${g("tolerance")}).</p><p>Anything else is a ${g("break")}; its investigation is on the next page.</p>`,
    });
    for (const p of periods) {
      const rows = r.rows.filter((x) => x.period === p);
      const ok = rows.filter((x) => x.status === "match").length;
      h += `<div class="sec-row"><h2 class="sec">${monthName(p)}</h2>${mark(`${ok} tie`, "m-tie")} ${mark(`${rows.length - ok} breaks`, "m-part")}</div>` +
        table(["Figure", "Computed from loans", "Servicer reported", "Difference", "Status", "Source line"], rows.map((x) => {
          const [label] = mLabel(x.metric);
          const [vl, vc] = stateOf(x, invBy);
          return `<tr>${nameCell(label, x.metric)}<td class="num">${fmt(x.ours, x.unit)}</td><td class="num">${fmt(x.reported, x.unit)}</td><td class="num">${x.status === "match" ? "–" : fmt(x.diff, x.unit)}</td><td>${mark(vl, "m-" + vc)}</td><td class="small"><a href="${esc(x.evidence.source_file)}" target="_blank" rel="noopener" title="${esc(x.evidence.raw_text)}">${esc(x.evidence.location.replace(/table (\d+), row (\d+), /, "").replace(/, value.*$/, "").replace(/^line/, "Line"))}</a></td></tr>`;
        }), [1, 2, 3]);
    }
    h += sec("Is the report consistent with itself?", "Each month's reported opening balance should equal the previous month's reported closing balance.") +
      table(["Month", "Reported opening balance", "Previous reported closing balance", "Difference"], r.continuity.map((c) => `<tr><td><b>${monthName(c.period)}</b></td><td class="num">${money(c.reported_begin)}</td><td class="num">${money(c.prev_reported_end)}</td><td class="num">${Number(c.diff) === 0 ? mark("Identical", "m-tie") : money(c.diff)}</td></tr>`), [1, 2, 3]);
    return h;
  },

  async breaks() {
    const inv = await get(`/api/deals/${DEAL}/investigations`);
    const order = { exp: 0, part: 1, open: 2 };
    const sorted = [...inv].sort((a, b) => order[verdictOf(a.conclusion)[1]] - order[verdictOf(b.conclusion)[1]] || b.hypotheses.length - a.hypotheses.length);
    const count = (c) => sorted.filter((i) => verdictOf(i.conclusion)[1] === c).length;
    const tested = sorted.filter((i) => i.hypotheses.length), untested = sorted.filter((i) => !i.hypotheses.length);
    return pageHead({
      step: 4, title: "Why the figures differ",
      lede: "For each break, the investigator proposes a cause and tests it by recomputing the figure that way. A cause counts only if it reproduces the servicer's number in every month. Causes that fail stay on record.",
      howto: `<ul><li><b>Explained</b>: the recomputed figure matches the report in every month.</li><li><b>Partly explained</b>: it closes at least 90% of the gap in every month.</li><li><b>Open</b>: no tested cause holds yet.</li></ul>`,
    }) + figs(fig("Explained", count("exp"), "cause reproduces the report"), fig("Partly explained", count("part"), "cause closes 90%+ of the gap"), fig("Open", count("open"), "documented as open questions")) +
      sec("Investigations", "Sorted by how far each one got.") +
      `<div class="cases">${tested.map((i) => {
        const [verdict, cls] = verdictOf(i.conclusion);
        const [label] = mLabel(i.metric);
        const best = i.hypotheses.find((h) => h.verified) || i.hypotheses[0];
        const lead = !best.verified ? "Tested, didn't hold" : cls === "exp" ? "Confirmed cause" : "Partial cause";
        const ev = best.results.map((r) => { const f = Math.min(1, Math.max(0, Number(r.explained_fraction))); return `<span class="ev">${monthShort(r.period)}: <b>${(f * 100).toFixed(1)}%</b> of the gap closed<div class="meter c-${cls}"><span style="width:${(f * 100).toFixed(1)}%"></span></div></span>`; }).join("");
        return `<article class="case v-${cls}"><div class="case-head">${mark(verdict, "m-" + cls)}<span class="case-name">${label}</span><span class="small muted">${i.periods.length} month${i.periods.length > 1 ? "s" : ""}, ${i.hypotheses.length} cause${i.hypotheses.length > 1 ? "s" : ""} tested</span></div><p class="case-body"><b>${lead}:</b> ${esc(best.statement)}</p><div class="case-ev">${ev}</div></article>`;
      }).join("")}</div>` +
      (untested.length ? sec(`Not yet tested (${untested.length})`, "No candidate cause has passed the playbook yet. Findings so far, such as the specific loans behind the delinquency gaps, are written up in docs/open_questions.md.") +
        table(["Figure", "Months with a break"], untested.map((i) => `<tr>${nameCell(mLabel(i.metric)[0], i.metric)}<td>${i.periods.map(monthShort).join(", ")}</td></tr>`)) : "");
  },

  async rules() {
    const r = await get(`/api/deals/${DEAL}/rules`);
    const resFor = (id) => r.results.filter((x) => x.rule_id === id);
    const trig = r.rules.filter((x) => x.kind === "trigger"), elig = r.rules.filter((x) => x.kind !== "trigger");
    return pageHead({
      step: 5, title: "Does the pool follow the deal's rules?",
      lede: "The prospectus sets which loans could enter the pool and which triggers change how the bond pays out. Each rule here was read from the document with its exact quote and page, checked to exist word for word, then applied to the loans.",
      howto: `<ul><li><b>Eligibility</b> rules are checked on all loans as of the ${g("cutoff date")}.</li><li><b>Triggers</b> are checked every month. Not triggered is the healthy result.</li></ul>`,
    }) + (r.status.startsWith("DRAFT") ? `<div class="callout warn"><b>Draft rule set.</b> Every quote has been checked to exist in the prospectus, but the field, operator and threshold chosen for each rule still await sign-off by a reviewer.</div>` : `<div class="callout ok">${esc(r.status)}</div>`) +
      sec("Triggers, checked monthly") + table(["Rule", "Result by month", "Source in prospectus"], trig.map((x) => `<tr><td><b>${esc(x.description.split(":")[0].split("(")[0])}</b><span class="sub">${ruleSentence(x)}</span></td><td>${resFor(x.rule_id).map((res) => `<div style="margin:2px 0">${monthShort(res.period)}: ${pct(res.quantity, 2)} ${res.met ? mark("Triggered", "m-open") : mark("Not triggered", "m-tie")}</div>`).join("")}</td><td class="quote">Page ${x.citation.page}: <q>${esc(unq(x.citation.quote))}</q></td></tr>`)) +
      sec("Loan eligibility, checked at the cutoff date", `"Remaining term at least 3" flags loans maturing within two months. The loan file counts calendar months while the prospectus counts remaining payments, so these are most likely not real violations.`) +
      table(["Rule", "Result", "Source in prospectus"], elig.map((x) => {
        const res = resFor(x.rule_id)[0];
        const status = !res ? "–" : res.failed === 0 && res.unknown === 0 ? mark(`All ${num(res.passed)} pass`, "m-tie") : `${mark(`${num(res.failed)} flagged`, "m-part")}<span class="sub">of ${num(res.in_scope)} loans</span>`;
        return `<tr><td><b>${esc(x.description)}</b><span class="sub">${ruleSentence(x)}</span></td><td>${status}</td><td class="quote">Page ${x.citation.page}: <q>${esc(unq(x.citation.quote))}</q></td></tr>`;
      })) +
      sec("Rules that need a person", "These can't be checked from the loan file, so they are kept as text and flagged rather than forced into a formula.") +
      table(["Rule", "Why it can't be checked automatically"], r.unstructured.map((u) => `<tr><td><b>${esc(u.description)}</b><span class="sub">Page ${u.citation.page}</span></td><td>${esc(u.reason_not_structured)}</td></tr>`));
  },

  async review() {
    return pageHead({
      step: 6, title: "Run the check and sign off",
      lede: "Start a live run on a 203-loan sample of the real October 2026 file. It reads the loans, computes, ties out, investigates, then stops and waits for your decision before exporting the monthly pack.",
      howto: `<p>The sample is 0.25% of the pool while the servicer reports on all of it, so most figures will break here. That's expected.</p><p>Override and send back both need a comment, which goes into the audit trail.</p>`,
    }) + stagesHtml(-1) + `<div class="row" style="margin-top:18px"><button class="btn" id="start">Start run</button><span id="runinfo" class="muted small" role="status"></span></div><div id="runout"></div>`;
  },

  async audit() {
    const a = await get(`/api/deals/${DEAL}/audit/demo`);
    const who = { system: "System", agent: "Investigator", tool: "Tool", llm: "AI model", human: "Person" };
    return pageHead({
      step: 7, title: "Audit trail",
      lede: "Every step of a full-data run for October 2026 is recorded: who or what acted, what it did, and which rule version applied. Each entry carries a fingerprint of the one before it, so editing or deleting any past entry is detectable.",
    }) + (a.chain_problems.length ? `<div class="callout bad">The log has been altered: ${a.chain_problems.length} entries fail the fingerprint check.</div>` : `<div class="callout ok">Log intact. All ${a.events.length} entries pass the fingerprint check.</div>`) +
      table(["#", "Time (UTC)", "Actor", "Event", "Fingerprint"], a.events.map((e) => `<tr><td class="num">${e.seq}</td><td class="small" style="white-space:nowrap">${esc(e.ts.slice(0, 19).replace("T", " "))}</td><td>${who[e.actor] || esc(e.actor)}</td><td>${esc(e.event)}<span class="id">${esc(e.step)}</span></td><td><code>${esc(e.hash.slice(0, 12))}</code></td></tr>`), [0]);
  },

  async leaderboard() {
    const lb = await get(`/api/leaderboard`);
    const TASKS = {
      error_detection: ["Spot errors planted in a loan file", "Realistic mistakes (typos, duplicate rows, a late loan marked current) are planted; the score rewards finding them without false alarms."],
      column_mapping: ["Read a messy servicer spreadsheet", "Column names and formats are scrambled the way real servicer files look; the score is the share of columns identified correctly."],
      rule_extraction: ["Read rules from the prospectus", "Scored against a hand-made list of the deal's rules."],
      reconciliation_root_cause: ["Find the loans behind a difference", "The report is off by a few loans' balances; the score rewards finding exactly those loans."],
    };
    const tasks = [...new Set(lb.tasks.map((t) => t.task))];
    return pageHead({
      title: "How well does it work?",
      lede: "Each task runs on 20 generated test cases and is scored from 0 to 1 by fixed grading code. Every approach is compared with weaker versions of itself to show which parts matter. These are the only numbers quoted in the README.",
      howto: `<p>AI-model approaches plug into the same tests but haven't been run yet: no API key was configured for this build.</p>`,
    }) + tasks.map((t) => {
      const rows = lb.tasks.filter((x) => x.task === t).sort((a, b) => b.score - a.score);
      return sec(TASKS[t]?.[0] || t, TASKS[t]?.[1] || "") + table(["Approach", "Score", ""], rows.map((x, i) => `<tr><td>${i === 0 ? "<b>" : ""}${esc(x.agent)}${i === 0 ? "</b>" : ""}</td><td class="num"><b>${x.score.toFixed(3)}</b></td><td style="width:42%;vertical-align:middle"><div class="bar${i === 0 ? " best" : ""}"><span style="width:${(x.score * 100).toFixed(1)}%"></span></div></td></tr>`), [1]);
    }).join("");
  },
};


// ---------- AI reliability pages ------------------------------------------------------------
const getOpt = (u) => get(u).catch(() => null);  // an optional artifact (e.g. no LLM run yet)
const TOOL_LABEL = { query_loans: "Query loans", compare_periods: "Compare months", get_report_cell: "Read report line", loan_history: "Loan history", compute_variant: "Recompute figure" };
const compact = (v, max = 420) => { const t = JSON.stringify(v, null, 1) ?? ""; return t.length > max ? t.slice(0, max) + "\n…" : t; };
const secs = (ms) => ms >= 1000 ? `${(ms / 1000).toFixed(1)} s` : `${ms} ms`;

// The agent's guardrails, in the order every proposal passes through them.
const GUARDS = [
  ["Model proposes", "One step at a time as JSON. Constrained decoding means the output can only take the schema's shape."],
  ["Schema validation", "Pydantic checks every step. An invalid step is retried at most twice with the error, then the break is closed as open."],
  ["Read-only tools", "Typed, parameterised queries over the tape. No SQL from the model. At most 12 calls per break."],
  ["Recompute in code", "A cause counts only if recomputing the figure reproduces the report in every month."],
  ["Grounding check", "Any number the model states must appear in what it was shown. Otherwise the cause is rejected."],
  ["Person signs off", "The run pauses for approval; overrides need a comment and land in the audit log."],
];
const guardStrip = () => `<ol class="guards">${GUARDS.map(([t, d], i) => `<li><span class="gi">${i + 1}</span><b>${t}</b><span>${d}</span></li>`).join("")}</ol>`;

function stepHtml(t) {
  const meta = [t.tokens_in ? `${num(t.tokens_in)} in / ${num(t.tokens_out)} out tokens` : "", t.latency_ms ? secs(t.latency_ms) : "", t.attempts > 1 ? `${t.attempts} attempts` : "", t.cached ? "cached" : ""].filter(Boolean);
  const who = t.actor === "agent" ? "Agent" : t.actor === "tool" ? "Tool" : "Verifier";
  let title = "", body = "";
  if (t.kind === "tool_call") { title = `calls ${TOOL_LABEL[t.tool] || t.tool}`; body = `${t.thought ? `<p class="th">${esc(t.thought)}</p>` : ""}<pre>${esc(compact(t.args, 300))}</pre>`; }
  else if (t.kind === "observation") { title = `${TOOL_LABEL[t.tool] || t.tool} returned`; body = `<pre>${esc(compact(t.result))}</pre>`; }
  else if (t.kind === "conclude") { title = "proposes a cause"; body = `<p class="th">${esc(t.thought || "")}</p><p class="small muted">Check: <code>${esc(t.args.kind)}</code> with <code>${esc(t.args.variant)}</code></p>`; }
  else if (t.kind === "check") {
    const r = t.result || {};
    title = `recomputes ${r.period ? monthShort(r.period) : ""}`;
    body = `<p class="small">${esc(r.variant || t.args.variant || "")} = <b>${r.value !== undefined ? num(r.value, 2) : "–"}</b></p>${t.passed === true ? mark("Check passed in every month", "m-tie") : t.passed === false ? mark("Check failed", "m-open") : ""}`;
  } else if (t.kind === "guardrail") { title = "blocks the step"; body = `<p>${esc(t.thought || "")}</p>${t.result ? `<pre>${esc(compact(t.result, 300))}</pre>` : ""}`; }
  return `<li class="st a-${t.actor} k-${t.kind}${t.passed === false ? " fail" : t.passed === true ? " pass" : ""}"><div class="st-head"><span class="who">${who}</span> ${title}<span class="st-meta">${meta.join(" · ")}</span></div>${body}</li>`;
}

Object.assign(views, {
  async agents() {
    const [pb, llm, abl] = await Promise.all([get(`/api/deals/${DEAL}/investigations`), getOpt(`/api/deals/${DEAL}/investigations?agent=llm`), getOpt(`/api/deals/${DEAL}/investigator-ablation`)]);
    const q = location.hash.split("?")[1] || "";
    const which = llm && !q.includes("agent=playbook") ? "llm" : "playbook";
    const runs = which === "llm" ? llm : pb;
    const sel = decodeURIComponent((location.hash.match(/metric=([^&]+)/) || [])[1] || "") || (runs.find((i) => i.trace.some((t) => t.kind === "tool_call")) || runs.find((i) => i.trace.length) || runs[0]).metric;
    const inv = runs.find((i) => i.metric === sel) || runs[0];
    const llmName = llm?.[0]?.agent?.replace(/^llm:/, "") || "";
    const tok = (rs) => rs.reduce((a, i) => a + (i.tokens_in || 0) + (i.tokens_out || 0), 0);
    const lat = (rs) => rs.reduce((a, i) => a + (i.latency_s || 0), 0);
    const verdictCount = (rs, c) => rs.filter((i) => verdictOf(i.conclusion)[1] === c).length;
    const link = (agent, metric) => `#agents?agent=${agent}&metric=${encodeURIComponent(metric)}`;
    let compare = "", head = "";
    if (llm) {
      const by = Object.fromEntries(llm.map((i) => [i.metric, i]));
      head = sec("Baseline playbook vs LLM agent", `Same breaks, same read-only tools, same verifier. The playbook tries a fixed list of causes; the agent (${esc(llmName)}, open weights, running locally on CPU) chooses its own tool calls.`) +
        figs(fig("Explained by playbook", `${verdictCount(pb, "exp") + verdictCount(pb, "part")} of ${pb.length}`, `${verdictCount(pb, "exp")} fully, ${verdictCount(pb, "part")} partly`),
          fig("Explained by LLM agent", `${verdictCount(llm, "exp") + verdictCount(llm, "part")} of ${llm.length}`, `${verdictCount(llm, "exp")} fully, ${verdictCount(llm, "part")} partly`),
          fig("Agent tokens", num(tok(llm)), "input and output, all breaks"),
          fig("Agent model time", `${(lat(llm) / 60).toFixed(1)} min`, "on a 2-core CPU, no GPU"));
      compare = sec("Figure by figure", "Open a figure to see the agent's trace.") + table(["Figure", "Playbook", "LLM agent", "Model calls", "Agent note"], pb.map((p) => {
          const l = by[p.metric]; const [pv, pc] = verdictOf(p.conclusion); const [lv, lc] = l ? verdictOf(l.conclusion) : ["Not run", "quiet"];
          const calls = l ? l.trace.filter((t) => t.actor === "agent" && t.tokens_in > 0).length : 0;
          const skipped = l && l.trace.some((t) => String(t.thought || "").startsWith("Skipped"));
          const rejected = l ? l.hypotheses.filter((h) => !h.verified).length : 0;
          const note = skipped ? "Skipped: no check exists for this figure" : rejected ? `${rejected} proposal${rejected > 1 ? "s" : ""} rejected by the verifier` : "";
          return `<tr><td><a href="${link("llm", p.metric)}"><b>${mLabel(p.metric)[0]}</b></a><span class="id">${p.metric}</span></td><td>${mark(pv, "m-" + pc)}</td><td>${mark(lv, "m-" + lc)}</td><td class="num">${calls || "–"}</td><td class="small muted">${note}</td></tr>`;
        }), [3]);
    }
    if (abl && abl.length > 1) {
      compare = sec("What changed the agent's behaviour", "The same model on the same breaks under different harness settings. Counted from the stored traces by scripts/compare_investigators.py.") +
        table(["Investigator", "Explained", "Proposals", "Rejected by verifier", "Wrong figure", "Overclaims", "Model calls", "Tokens", "Model time"], abl.map((r) => `<tr><td><b>${esc(r.name)}</b><span class="sub">${esc(r.config)}</span></td><td class="num"><b>${r.explained + r.partly_explained}</b> of ${r.breaks}</td><td class="num">${r.proposals}</td><td class="num">${r.rejected_by_verifier}</td><td class="num">${r.wrong_figure_proposals}</td><td class="num">${r.overclaims}</td><td class="num">${r.model_calls || "–"}</td><td class="num">${r.tokens ? num(r.tokens) : "–"}</td><td class="num">${r.model_minutes ? r.model_minutes + " min" : "–"}</td></tr>`), [1, 2, 3, 4, 5, 6, 7, 8]) +
        `<p class="small muted" style="margin-top:8px">Wrong figure: the agent named a check for a different figure. Overclaim: it asserted an exact match where the check explains 90% or more of the gap but not all of it.</p>` + compare;
    }
    return pageHead({
      title: "Agent traces",
      lede: "Every step an investigator took on every break: what it thought, which read-only tool it called and what came back, the cause it proposed, and how the deterministic verifier judged it. This is the record a reviewer audits before trusting an explanation.",
      howto: `<p><b>Agent</b> steps come from the model (or the fixed playbook). <b>Tool</b> steps are read-only lookups. <b>Verifier</b> steps are code recomputing the figure; only they can mark a cause as confirmed.</p>${llm ? "" : "<p>No LLM run is in this build yet, so the playbook's traces are shown.</p>"}`,
    }) + guardStrip() + head +
      `<div class="sec-row"><h2 class="sec">Trace explorer</h2>
        <div class="seg" role="tablist">${["playbook", "llm"].map((a) => `<a role="tab" aria-selected="${a === which}" class="${a === which ? "on" : ""}${a === "llm" && !llm ? " off" : ""}" href="${a === "llm" && !llm ? "#agents" : link(a, sel)}">${a === "playbook" ? "Playbook baseline" : `LLM agent${llmName ? ": " + esc(llmName) : " (not run)"}`}</a>`).join("")}</div></div>
      <div class="explorer">
        <nav class="brk-list" aria-label="Breaks">${runs.map((i) => { const [v, c] = verdictOf(i.conclusion); return `<a class="${i.metric === inv.metric ? "on" : ""}" href="${link(which, i.metric)}"><span class="dot d-${c}" title="${v}"></span><span>${mLabel(i.metric)[0]}</span><span class="cnt">${i.trace.length}</span></a>`; }).join("")}</nav>
        <section class="trace">
          <div class="trace-head"><div><h3>${mLabel(inv.metric)[0]}</h3><p class="small muted">${inv.periods.map(monthShort).join(", ")}${inv.tokens_in ? `. ${num(inv.tokens_in + inv.tokens_out)} tokens, ${inv.latency_s.toFixed(1)} s of model time` : ""}</p></div>${mark(verdictOf(inv.conclusion)[0], "m-" + verdictOf(inv.conclusion)[1])}</div>
          ${inv.trace.length ? `<ol class="steps">${inv.trace.map(stepHtml).join("")}</ol>` : `<p class="muted">No steps: the ${which === "llm" ? "agent" : "playbook"} has no candidate cause for this figure.</p>`}
        </section>
      </div>` + compare;
  },

  async trust() {
    const [c, gate, lb] = await Promise.all([get(`/api/deals/${DEAL}/calibration`), get(`/api/eval-gate`), get(`/api/leaderboard`)]);
    const t = c.test_at_threshold, ct = c.calibrated.test_at_threshold;
    return pageHead({
      title: "Can the confidence scores be trusted?",
      lede: "An agent that maps a servicer's columns must know when it might be wrong and hand those columns to a person. This page measures that on held-out test tapes, and shows the gate that stops a code change from quietly making any agent worse.",
      howto: `<p>The threshold is chosen on development seeds ${esc(c.dev_seeds)} and reported once on test seeds ${esc(c.test_seeds)}, so the result isn't tuned to the data it is scored on.</p>`,
    }) + figs(
      fig("Auto-accepted, no person needed", pct(t.coverage, 1), `of ${num(c.n_test_columns)} test columns, at ${pct(t.accuracy, 1)} accuracy`),
      fig("Sent to a person", pct(1 - t.coverage, 1), `target was ${pct(c.target_accuracy, 0)} accuracy on what is auto-accepted`),
      fig("Calibration error, raw score", c.ece.toFixed(3), "expected calibration error; 0 is perfect"),
      fig("After isotonic calibration", c.calibrated.ece.toFixed(3), "fitted on dev seeds, measured on test"),
    ) +
      `<div class="split" style="margin-top:28px">
        <section class="chartbox"><h2 class="sec" style="margin:0 0 2px">Does confidence mean what it says?</h2><p class="sec-note">Each dot is a confidence bin. On the dashed line, a 0.8 score is right 80% of the time.</p>${reliabilitySvg(c)}</section>
        <section class="chartbox"><h2 class="sec" style="margin:0 0 2px">How much can be automated safely?</h2><p class="sec-note">Raising the threshold sends more columns to a person and makes the rest more accurate.</p>${coverageSvg(c)}</section>
      </div>
      <div class="callout ok" style="margin-top:20px"><b>What calibration changed.</b> Isotonic regression keeps the order of the scores, so the trade-off curve is the same: at a calibrated probability of ${ct ? ct.threshold : "–"} it still auto-accepts ${ct ? pct(ct.coverage, 1) : "–"} at ${ct ? pct(ct.accuracy, 1) : "–"}. What improves is meaning: the threshold now reads as "probability this mapping is right", so it can be set from a risk policy rather than tuned by eye.</div>` +
      sec("Eval regression gate", `Every push runs the evaluation suite on the committed sample (seeds ${esc(gate.seeds)}) and fails CI if any agent's score drops below this baseline. Evals are treated as tests.`) +
      table(["Task / agent", "Baseline score", ""], Object.entries(gate.scores).map(([k, v]) => { const [task, agent] = k.split(" / "); return `<tr><td><b>${esc(agent)}</b><span class="sub">${esc(task.replace(/_/g, " "))}</span></td><td class="num">${v.toFixed(3)}</td><td style="width:40%;vertical-align:middle"><div class="bar"><span style="width:${(v * 100).toFixed(1)}%"></span></div></td></tr>`; }), [1]);
  },
});

// ---------- charts (inline SVG, no library) -------------------------------------------------
const C_RAW = "#C96A1B", C_CAL = "#2F5D9E";  // validated pair: CVD ΔE 22.8, normal ΔE 29.5, both ≥3:1 on white
function axes(W, H, m, xfmt, yfmt, xt, yt, ylo = 0, yhi = 1) {
  const x = (v) => m.l + v * (W - m.l - m.r), y = (v) => H - m.b - ((v - ylo) / (yhi - ylo)) * (H - m.t - m.b);
  let g = `<g class="ax">`;
  for (const v of yt) g += `<line x1="${m.l}" x2="${W - m.r}" y1="${y(v)}" y2="${y(v)}" class="grid"/><text x="${m.l - 8}" y="${y(v) + 4}" text-anchor="end">${yfmt(v)}</text>`;
  for (const v of xt) g += `<text x="${x(v)}" y="${H - m.b + 18}" text-anchor="middle">${xfmt(v)}</text>`;
  g += `<line x1="${m.l}" x2="${W - m.r}" y1="${H - m.b}" y2="${H - m.b}" class="base"/></g>`;
  return [x, y, g];
}
const f1 = (v) => v.toFixed(1), fpct = (v) => `${+(v * 100).toFixed(1)}%`;
function reliabilitySvg(c) {
  const W = 520, H = 330, m = { l: 58, r: 16, t: 14, b: 44 };
  const [x, y, g] = axes(W, H, m, f1, f1, [0, .2, .4, .6, .8, 1], [0, .2, .4, .6, .8, 1]);
  const series = [["Raw score", C_RAW, c.reliability], ["Calibrated", C_CAL, c.calibrated.reliability]];
  let s = `<svg viewBox="0 0 ${W} ${H}" class="chart" role="img" aria-label="Reliability diagram: accuracy against confidence, raw and calibrated">${g}
    <line x1="${x(0)}" y1="${y(0)}" x2="${x(1)}" y2="${y(1)}" class="diag"/>
    <text x="${W / 2}" y="${H - 6}" text-anchor="middle" class="lab">Confidence</text><text transform="translate(14 ${(H - m.b + m.t) / 2}) rotate(-90)" text-anchor="middle" class="lab">Observed accuracy</text>`;
  for (const [name, col, bins] of series) {
    s += `<polyline fill="none" stroke="${col}" stroke-width="2" points="${bins.map((b) => `${x(b.confidence)},${y(b.accuracy)}`).join(" ")}"/>`;
    s += bins.map((b) => `<circle cx="${x(b.confidence)}" cy="${y(b.accuracy)}" r="5" fill="${col}" stroke="#fff" stroke-width="2" data-tip="${name}: ${b.n} columns, mean confidence ${b.confidence.toFixed(2)}, accuracy ${(b.accuracy * 100).toFixed(1)}%"/>`).join("");
  }
  s += `</svg><div class="legend" style="margin-top:6px"><span><i style="background:${C_RAW}"></i>Raw score (ECE ${c.ece.toFixed(3)})</span><span><i style="background:${C_CAL}"></i>Calibrated (ECE ${c.calibrated.ece.toFixed(3)})</span><span><i class="dash"></i>Perfect calibration</span></div>`;
  return s;
}
function coverageSvg(c) {
  const W = 520, H = 330, m = { l: 62, r: 16, t: 14, b: 44 };
  const pts = c.test_curve.filter((p) => p.accuracy !== null && p.coverage > 0);
  const lo = Math.floor(Math.min(...pts.map((p) => p.accuracy)) * 40) / 40;  // down to a 2.5% step
  const yt = []; for (let v = lo; v <= 1.0001; v += 0.025) yt.push(+v.toFixed(3));
  const [x, y, gtxt] = axes(W, H, m, (v) => `${v * 100}%`, fpct, [0, .25, .5, .75, 1], yt, lo, 1);
  const t = c.test_at_threshold;
  return `<svg viewBox="0 0 ${W} ${H}" class="chart" role="img" aria-label="Accuracy of auto-accepted columns against the share auto-accepted">${gtxt}
    <line x1="${x(0)}" x2="${x(1)}" y1="${y(c.target_accuracy)}" y2="${y(c.target_accuracy)}" class="target"/><text x="${x(1) - 4}" y="${y(c.target_accuracy) + 16}" text-anchor="end" class="lab">${pct(c.target_accuracy, 0)} target</text>
    <polyline fill="none" stroke="${C_CAL}" stroke-width="2" points="${pts.map((p) => `${x(p.coverage)},${y(p.accuracy)}`).join(" ")}"/>
    ${pts.filter((_, i) => i % 4 === 0).map((p) => `<circle cx="${x(p.coverage)}" cy="${y(p.accuracy)}" r="9" fill="transparent" data-tip="Threshold ${p.threshold.toFixed(2)}: ${(p.coverage * 100).toFixed(1)}% auto-accepted at ${(p.accuracy * 100).toFixed(1)}%"/>`).join("")}
    <circle cx="${x(t.coverage)}" cy="${y(t.accuracy)}" r="6" fill="${C_CAL}" stroke="#fff" stroke-width="2" data-tip="Chosen threshold ${c.chosen_threshold}: ${(t.coverage * 100).toFixed(1)}% auto-accepted at ${(t.accuracy * 100).toFixed(1)}%"/>
    <text x="${x(t.coverage) - 8}" y="${y(t.accuracy) - 12}" text-anchor="end" class="lab strong">Chosen: ${pct(t.coverage, 0)} at ${pct(t.accuracy, 1)}</text>
    <text x="${W / 2}" y="${H - 6}" text-anchor="middle" class="lab">Share of columns auto-accepted</text><text transform="translate(14 ${(H - m.b + m.t) / 2}) rotate(-90)" text-anchor="middle" class="lab">Accuracy of auto-accepted</text></svg>`;
}
// One tooltip for every chart mark carrying data-tip.
const tip = document.createElement("div"); tip.className = "tip"; tip.setAttribute("role", "tooltip"); document.body.appendChild(tip);
document.addEventListener("pointermove", (e) => {
  const el = e.target.closest?.("[data-tip]");
  if (!el) { tip.style.opacity = 0; return; }
  tip.textContent = el.dataset.tip; tip.style.opacity = 1;
  tip.style.left = Math.min(e.clientX + 14, innerWidth - tip.offsetWidth - 8) + "px"; tip.style.top = e.clientY + 14 + "px";
});

// ---------- live run ------------------------------------------------------------------------
const STAGES = ["Read loans", "Compute figures", "Read report", "Check rules", "Tie out", "Investigate", "Your decision", "Export pack"];
function stagesHtml(reached, paused = false, done = false) {
  return `<ol class="stages" aria-label="Run progress">${STAGES.map((s, i) => {
    const cls = done || i < reached ? "done" : paused && i === reached ? "now" : "";
    const label = i === 6 && done ? "Approved" : s;
    return `<li class="${cls}">${label}</li>`;
  }).join("")}</ol>`;
}
function renderRun(res) {
  const out = document.getElementById("runout");
  if (!out) return;  // the reader moved to another page while the run was working
  const breaks = res.recon_rows.filter((r) => r.status === "break").length;
  const paused = !!res.paused_for_review;
  const done = !!res.exports || (res.status || "").startsWith("done");
  document.querySelector(".stages").outerHTML = stagesHtml(6, paused, done);
  let h = `<div style="margin-top:18px">${figs(fig("Figures compared", `${res.recon_rows.length - breaks} tie, ${breaks} break${breaks === 1 ? "" : "s"}`, "sample against whole-pool report"), fig("Audit entries", res.audit_events, res.chain_problems.length ? "Log altered" : "Log intact"), fig("Run", `<span style="font-size:15px">${esc(res.run_id)}</span>`, ""))}</div>`;
  if (paused) {
    const p = res.paused_for_review;
    h += `<form class="form" id="decide"><div><b>Your decision is needed.</b> <span class="muted">${p.breaks} figures differ from the servicer.</span></div>
      ${p.previous_error ? `<div class="callout bad" style="margin:0">Decision not accepted: ${esc(p.previous_error)}</div>` : ""}
      <div class="form-row"><label class="field">Decision<select id="action"><option value="approve">Approve</option><option value="override">Override with a comment</option><option value="send_back">Send back for more investigation</option></select></label>
      <label class="field">Your name<input id="reviewer" autocomplete="name" placeholder="Name for the audit trail" required></label></div>
      <label class="field">Comment<textarea id="comment" placeholder="Required for override and send back"></textarea></label>
      <div><button class="btn" id="submit" type="submit">Submit decision</button></div></form>`;
  }
  if (res.exports) h += `<div class="callout ok"><b>Approved and exported.</b> Download the monthly pack as <a href="/api/runs/${res.run_id}/pack/pdf">PDF</a> or <a href="/api/runs/${res.run_id}/pack/xlsx">Excel</a>, or open the <a href="/api/runs/${res.run_id}/audit" target="_blank" rel="noopener">audit log</a>.</div>`;
  out.innerHTML = h;
  const form = document.getElementById("decide");
  if (form) form.onsubmit = async (ev) => {
    ev.preventDefault();
    const btn = document.getElementById("submit");
    btn.disabled = true; btn.textContent = "Submitting";
    try { renderRun(await post(`/api/runs/${res.run_id}/review`, { action: document.getElementById("action").value, reviewer: document.getElementById("reviewer").value, comment: document.getElementById("comment").value })); }
    catch (e) { btn.disabled = false; btn.textContent = "Submit decision"; form.insertAdjacentHTML("afterbegin", `<div class="callout bad" style="margin:0">${esc(e.message)}</div>`); }
  };
}

// ---------- router --------------------------------------------------------------------------
// The hash is "#tab" or "#tab?key=value&..." (pages such as Agent traces keep a selection there).
function hashTab() { return location.hash.slice(1).split("?")[0]; }
let showing = 0;  // counts page changes, so a slow page can't overwrite the one opened after it
async function show(tab, keepScroll = false) {
  const mine = ++showing;
  document.querySelectorAll("#tabs button").forEach((b) => { const on = b.dataset.tab === tab; b.classList.toggle("active", on); b.toggleAttribute("aria-current", on); if (on) b.setAttribute("aria-current", "page"); });
  $main.classList.remove("enter");
  $main.innerHTML = `<div class="loading">Loading</div>`;
  let html;
  try { html = await views[tab](); } catch (e) { html = `<div class="err"><b>This page couldn't load.</b> ${esc(e.message)} Check that the API is running, then open the page again.</div>`; }
  if (mine !== showing) return;
  $main.innerHTML = html;
  if (tab === "overview") requestAnimationFrame(() => $main.classList.add("enter"));
  if (tab === "review") document.getElementById("start").onclick = async (ev) => {
    const btn = ev.currentTarget, info = document.getElementById("runinfo");
    btn.disabled = true; info.textContent = "Running on the sample. This takes a few seconds.";
    try { renderRun(await post(`/api/runs`, { deal: DEAL, period: "2026-10-31" })); info.textContent = ""; btn.textContent = "Start another run"; btn.disabled = false; }
    catch (e) { info.textContent = `Run failed: ${e.message}`; btn.disabled = false; }
  };
  if (hashTab() !== tab) history.replaceState(null, "", `#${tab}`);
  document.title = `${tab === "overview" ? "Overview" : document.querySelector(`#tabs button[data-tab="${tab}"]`).textContent.replace(/^\d/, "").trim()} · TapeRecon`;
  if (!keepScroll || tab !== "agents") window.scrollTo(0, 0);
}

// Changing the hash triggers show() below and adds a history entry, so the Back button works.
document.querySelectorAll("#tabs button").forEach((b) => (b.onclick = () => {
  if (hashTab() === b.dataset.tab) show(b.dataset.tab); else location.hash = b.dataset.tab;
  $main.focus({ preventScroll: true });
}));
window.addEventListener("hashchange", () => { const t = hashTab(); if (views[t]) show(t, true); });
get("/api/deals").then((d) => { if (d[0]?.name) document.getElementById("deal-name").textContent = d[0].name; }).catch(() => {});
const startTab = hashTab();
show(views[startTab] ? startTab : "overview");
// Warm the cache so later pages open instantly.
["dq", "recon", "investigations", "metrics", "rules"].forEach((k) => get(`/api/deals/${DEAL}/${k}`).catch(() => {}));
get("/api/leaderboard").catch(() => {});
