"""LangGraph orchestration of one monthly reconciliation run.

    load_tapes -> metrics -> label_report --(invalid LLM labels)--> label_report_curated
                                    \\------------------------------/
                 -> apply_rules -> reconcile --(breaks?)--> investigate -> human_review
                                            \\--(none)----------------------^
    human_review --approve/override--> export -> END
                 --send_back---------> investigate (reviewer note recorded) -> human_review

State is plain JSON (Pydantic models dumped with mode="json") so the SQLite checkpointer can
persist it between the pause at ``human_review`` (a LangGraph ``interrupt``) and the resume.
Every node appends to the audit log.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from taperecon.analytics.metrics import compute_pool_metrics, pool_balance_end
from taperecon.audit.log import AuditLog, sha
from taperecon.config import Settings
from taperecon.deals import get_deal
from taperecon.ingest.dq import validate_schema
from taperecon.ingest.store import find_documents, find_tapes, load_processed_tapes
from taperecon.ingest.xml_cracker import crack_tape
from taperecon.llm.client import LLMClient
from taperecon.recon.investigator import LLMInvestigator, PlaybookInvestigator, group_breaks
from taperecon.recon.reconcile import ReconRow, reconcile
from taperecon.recon.tools import InvestigationTools
from taperecon.reports.export import export_excel, export_pdf
from taperecon.reports.labels import apply_labels, curated_labels, llm_labels, validate_labels
from taperecon.reports.servicer import ReportLine, parse_certificate
from taperecon.rules.engine import apply_rules
from taperecon.rules.registry import load_ruleset


class RunState(TypedDict, total=False):
    run_id: str
    deal: str
    deal_name: str
    period: str
    use_sample: bool
    labeler: str
    investigator: str
    metrics: list[dict[str, Any]]
    report_lines: list[dict[str, Any]]
    labels: list[dict[str, Any]]
    label_errors: list[str]
    figures: list[dict[str, Any]]
    rule_version: str
    rule_results: list[dict[str, Any]]
    recon_rows: list[dict[str, Any]]
    investigations: list[dict[str, Any]]
    review: dict[str, Any]
    review_history: list[dict[str, Any]]
    exports: dict[str, str]
    status: str


class ReviewDecision(TypedDict, total=False):
    action: Literal["approve", "override", "send_back"]
    reviewer: str
    comment: str


class Pipeline:
    """Holds the non-serializable resources (tapes, LLM client, audit log) used by the nodes."""

    def __init__(
        self,
        audit: AuditLog,
        llm: LLMClient | None = None,
        rules_dir: Path | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.s = settings or Settings()
        self.audit = audit
        self.llm = llm
        self.rules_dir = rules_dir or Path(__file__).resolve().parents[2] / "data" / "rules"
        self._tapes: dict[str, dict[date, Any]] = {}

    # -- helpers ------------------------------------------------------------------------------
    def _log(self, st: RunState, actor: Any, step: str, event: str, **kw: Any) -> None:
        self.audit.append(
            st["run_id"], actor, step, event, rule_version=st.get("rule_version"), **kw
        )

    def tapes(self, st: RunState) -> dict[date, Any]:
        key = f"{st['deal']}{'-sample' if st['use_sample'] else ''}"
        if key not in self._tapes:
            deal = get_deal(st["deal"])
            loaded = load_processed_tapes(self.s.processed_dir, key)
            if not loaded:  # crack on the fly (e.g. fresh clone with only the sample)
                for t in find_tapes(
                    self.s.data_dir, deal.slug, deal.cik, st["use_sample"], deal.excluded_accessions
                ):
                    df = crack_tape(t.path, t.source).to_pandas()
                    validate_schema(df)
                    loaded[t.period] = df
            self._tapes[key] = loaded
        return self._tapes[key]

    def _period(self, st: RunState) -> date:
        return date.fromisoformat(st["period"])

    def _lines(self, st: RunState) -> list[ReportLine]:
        return [ReportLine.model_validate(x) for x in st["report_lines"]]

    # -- nodes --------------------------------------------------------------------------------
    def load_tapes(self, st: RunState) -> RunState:
        tapes = self.tapes(st)
        p = self._period(st)
        if p not in tapes:
            raise ValueError(f"no tape for period {p}; available: {sorted(tapes)}")
        self._log(
            st,
            "system",
            "load_tapes",
            f"loaded {len(tapes)} periods; {len(tapes[p]):,} records for {p}",
            input_hash=sha(sorted(str(k) for k in tapes)),
        )
        return {"status": "loaded"}

    def metrics(self, st: RunState) -> RunState:
        m = [
            x.model_dump(mode="json")
            for x in compute_pool_metrics(self.tapes(st)[self._period(st)])
        ]
        self._log(st, "system", "metrics", f"computed {len(m)} metrics", output_hash=sha(m))
        return {"metrics": m}

    def label_report(self, st: RunState) -> RunState:
        deal = get_deal(st["deal"])
        docs = {
            d.period: d
            for d in find_documents(
                self.s.data_dir,
                deal.slug,
                deal.cik,
                st["use_sample"],
                "EX-99",
                deal.excluded_accessions,
            )
        }
        doc = docs.get(self._period(st))
        if doc is None:
            raise ValueError(f"no servicer report for {st['period']}")
        lines = parse_certificate(doc.path)
        metric_names = {m["metric"]: m["formula"] for m in st["metrics"]}
        errors: list[str] = []
        labels = []
        if st["labeler"] == "llm" and self.llm is not None:
            try:
                ls, usage = llm_labels(self.llm, lines, metric_names)
                labels = [x.model_dump() for x in ls]
                self._log(
                    st,
                    "llm",
                    "label_report",
                    f"LLM proposed {len(labels)} labels",
                    model=usage.model,
                    prompt_hash=usage.prompt_hash,
                    payload={
                        "attempts": usage.attempts,
                        "tokens": [usage.input_tokens, usage.output_tokens],
                        "cached": usage.cached,
                    },
                )
            except Exception as e:  # validation failed after retries -> curated fallback
                errors = [str(e)]
                self._log(
                    st,
                    "llm",
                    "label_report",
                    "LLM labels invalid after retries; falling back",
                    payload={"error": str(e)[:500]},
                )
        else:
            labels = [x.model_dump() for x in curated_labels("carmax")]
            self._log(st, "system", "label_report", f"curated labels ({len(labels)})")
        return {
            "report_lines": [x.model_dump(mode="json") for x in lines],
            "labels": labels,
            "label_errors": errors,
            "figures": [],
            "status": f"report:{doc.source}",
        }

    def label_report_curated(self, st: RunState) -> RunState:
        labels = [x.model_dump() for x in curated_labels("carmax")]
        self._log(st, "system", "label_report_curated", "fallback to curated label map")
        return {"labels": labels, "label_errors": []}

    def apply_rules_node(self, st: RunState) -> RunState:
        deal = get_deal(st["deal"])
        rs, version = load_ruleset(self.rules_dir, st["deal"])
        tapes = self.tapes(st)
        cpb = pool_balance_end(tapes[deal.cutoff_date]) if deal.cutoff_date in tapes else None
        res, fails = apply_rules(rs.rules, tapes[self._period(st)], st["period"], False, cpb)
        out = [r.model_dump(mode="json") for r in res]
        self.audit.append(
            st["run_id"],
            "system",
            "apply_rules",
            f"applied {len(rs.rules)} rules ({sum(1 for r in res if r.met)} triggers met, {len(fails)} loan exceptions)",
            rule_version=version,
            output_hash=sha(out),
        )
        return {"rule_version": version, "rule_results": out}

    def reconcile_node(self, st: RunState) -> RunState:
        from taperecon.analytics.metrics import MetricValue
        from taperecon.reports.labels import LineLabel

        lines = self._lines(st)
        labels = [LineLabel.model_validate(x) for x in st["labels"]]
        problems = validate_labels(labels, lines, {m["metric"] for m in st["metrics"]})
        if problems:
            raise ValueError(f"invalid labels: {problems}")
        figs = apply_labels(labels, lines, self._period(st), st["status"].removeprefix("report:"))
        rows = reconcile(
            [MetricValue.model_validate(m) for m in st["metrics"]],
            figs,
            {lab.metric: Decimal(lab.scale) for lab in labels},
        )
        out = [r.model_dump(mode="json") for r in rows]
        n_break = sum(r.status == "break" for r in rows)
        self._log(
            st,
            "system",
            "reconcile",
            f"{len(rows)} figures, {n_break} breaks",
            output_hash=sha(out),
        )
        return {"figures": [f.model_dump(mode="json") for f in figs], "recon_rows": out}

    def investigate(self, st: RunState) -> RunState:
        rows = [ReconRow.model_validate(r) for r in st["recon_rows"]]
        # investigate across all reconciled periods available for context: here, this period
        agent = (
            LLMInvestigator(self.llm)
            if st["investigator"] == "llm" and self.llm is not None
            else PlaybookInvestigator()
        )
        rs, _ = load_ruleset(self.rules_dir, st["deal"])
        invs = []
        for metric, br in group_breaks(rows).items():
            tools = InvestigationTools(
                self.tapes(st),
                rows,
                {self._period(st): self._lines(st)},
                rs,
                self.audit,
                st["run_id"],
                max_calls=12,
            )
            inv = agent.investigate(metric, br, tools)
            invs.append(inv.model_dump(mode="json"))
            self._log(
                st,
                "agent",
                "investigate",
                f"{metric}: {inv.conclusion[:120]}",
                payload={
                    "agent": agent.name,
                    "tool_calls": inv.tool_calls,
                    "verified": [h.verified for h in inv.hypotheses],
                },
            )
        note = (
            (st.get("review") or {}).get("comment")
            if (st.get("review") or {}).get("action") == "send_back"
            else None
        )
        if note:
            self._log(
                st,
                "agent",
                "investigate",
                "re-investigated after send-back",
                payload={"reviewer_note": note},
            )
        return {"investigations": invs, "status": "awaiting_review"}

    def human_review(self, st: RunState) -> RunState:
        breaks = [r for r in st["recon_rows"] if r["status"] == "break"]
        decision: ReviewDecision = interrupt(
            {
                "run_id": st["run_id"],
                "period": st["period"],
                "breaks": len(breaks),
                "unexplained": [
                    i["metric"]
                    for i in st.get("investigations", [])
                    if i["conclusion"].startswith("UNEXPLAINED")
                ],
                "question": "approve | override (comment required) | send_back",
                "previous_error": (st.get("review") or {}).get("error"),
            }
        )
        action = decision.get("action")
        comment = (decision.get("comment") or "").strip()
        error = None
        if action not in ("approve", "override", "send_back"):
            error = f"invalid review action {action!r}"
        elif action in ("override", "send_back") and not comment:
            error = f"{action} requires a comment"
        if error:  # logged and re-asked (routing back here), never silently accepted
            self._log(
                st, "human", "review", f"rejected review input: {error}", payload=dict(decision)
            )
            return {
                "review": {
                    "action": "invalid",
                    "error": error,
                    "reviewer": decision.get("reviewer", "unknown"),
                }
            }
        review = {
            "action": action,
            "reviewer": decision.get("reviewer", "unknown"),
            "comment": comment,
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        self._log(st, "human", "review", f"{action} by {review['reviewer']}", payload=review)
        return {"review": review, "review_history": [*st.get("review_history", []), review]}

    def export(self, st: RunState) -> RunState:
        out_dir = (
            self.s.processed_dir / (st["deal"] + ("-sample" if st["use_sample"] else "")) / "packs"
        )
        stem = f"{st['period']}_{st['run_id']}"
        self._log(st, "system", "export", "exporting reconciliation pack")
        events = [e.model_dump(mode="json") for e in self.audit.events(st["run_id"])]
        xlsx = export_excel(dict(st), events, out_dir / f"{stem}.xlsx")
        pdf = export_pdf(dict(st), out_dir / f"{stem}.pdf")
        return {
            "exports": {"xlsx": str(xlsx), "pdf": str(pdf)},
            "status": f"done:{st['review']['action']}",
        }

    # -- graph --------------------------------------------------------------------------------
    def build(self, checkpointer: Any) -> Any:
        g = StateGraph(RunState)
        # LangGraph's add_node overloads don't accept bound methods typed with a total=False
        # TypedDict; the node table is typed as Any on purpose.
        nodes: dict[str, Any] = {
            "load_tapes": self.load_tapes,
            "metrics": self.metrics,
            "label_report": self.label_report,
            "label_report_curated": self.label_report_curated,
            "apply_rules": self.apply_rules_node,
            "reconcile": self.reconcile_node,
            "investigate": self.investigate,
            "human_review": self.human_review,
            "export": self.export,
        }
        for name, fn in nodes.items():
            g.add_node(name, fn)
        g.add_edge(START, "load_tapes")
        g.add_edge("load_tapes", "metrics")
        g.add_edge("metrics", "label_report")
        g.add_conditional_edges(
            "label_report",
            lambda s: "label_report_curated" if s.get("label_errors") else "apply_rules",
            ["label_report_curated", "apply_rules"],
        )
        g.add_edge("label_report_curated", "apply_rules")
        g.add_edge("apply_rules", "reconcile")
        g.add_conditional_edges(
            "reconcile",
            lambda s: (
                "investigate"
                if any(r["status"] == "break" for r in s["recon_rows"])
                else "human_review"
            ),
            ["investigate", "human_review"],
        )
        g.add_edge("investigate", "human_review")
        g.add_conditional_edges(
            "human_review",
            lambda s: {"send_back": "investigate", "invalid": "human_review"}.get(
                s["review"]["action"], "export"
            ),
            ["investigate", "human_review", "export"],
        )
        g.add_edge("export", END)
        return g.compile(checkpointer=checkpointer)


def new_run(
    deal: str,
    period: str,
    use_sample: bool,
    labeler: str = "curated",
    investigator: str = "playbook",
) -> tuple[str, RunState]:
    run_id = f"run-{datetime.now(UTC).strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:6]}"
    return run_id, RunState(
        run_id=run_id,
        deal=deal,
        deal_name=get_deal(deal).name,
        period=period,
        use_sample=use_sample,
        labeler=labeler,
        investigator=investigator,
        review_history=[],
    )
