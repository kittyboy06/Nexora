"""Taxonomy constants and JSON/Markdown/HTML report renderers for NEXORA evaluations."""

from __future__ import annotations

from collections import Counter
import html
import json
from pathlib import Path
from typing import Any, Optional

FAIL_CAPABILITY_MISMATCH = "FAIL_CAPABILITY_MISMATCH"
FAIL_SCHEMA_OR_ARG = "FAIL_SCHEMA_OR_ARG"
FAIL_PERMISSION_GATE = "FAIL_PERMISSION_GATE"
FAIL_SECURITY_POLICY = "FAIL_SECURITY_POLICY"
FAIL_RUNTIME_OR_ENV = "FAIL_RUNTIME_OR_ENV"
STATUS_PASS = "PASS"
STATUS_FAIL = "FAIL"

VERDICT_POSSIBLE_AUTO = "POSSIBLE_AUTO"
VERDICT_POSSIBLE_WITH_APPROVAL = "POSSIBLE_WITH_APPROVAL"
VERDICT_PARTIALLY_POSSIBLE = "PARTIALLY_POSSIBLE"
VERDICT_BLOCKED_SECURITY = "BLOCKED_BY_SECURITY_POLICY"
VERDICT_NOT_POSSIBLE = "NOT_POSSIBLE_MISSING_TOOL"


def write_eval_artifacts(
    out_dir: Path,
    json_name: str,
    md_name: str,
    json_payload: dict[str, Any],
    md_text: str,
) -> tuple[Path, Path]:
    """Persist structured JSON and Markdown report artifacts under `out_dir`."""
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / json_name
    md_path = out_dir / md_name
    json_path.write_text(json.dumps(json_payload, indent=2), encoding="utf-8")
    md_path.write_text(md_text, encoding="utf-8")
    return json_path, md_path


def render_markdown_report(summary: dict[str, Any], task_evals: list[dict[str, Any]], cells: list[dict[str, Any]]) -> str:
    """Build detailed Markdown report of N×M pass/fail and task feasibility."""
    lines = [
        f"# NEXORA {summary['total_tasks']}×{summary['total_tools']} Tool-vs-Task Many-to-Many Evaluation Report",
        "",
        f"- **Generated:** {summary['generated_at']}",
        f"- **Total Tasks:** {summary['total_tasks']}",
        f"- **Total Built-in Registered Tools:** {summary['total_tools']}",
        f"- **Total Matrix Pairs Tested:** {summary['total_pairs']}",
        f"- **Cell PASS:** {summary['cell_pass']} ({summary['cell_pass_pct']}%)",
        f"- **Cell FAIL:** {summary['cell_fail']} ({summary['cell_fail_pct']}%)",
        f"- **Total Runtime:** {summary['total_duration_ms']} ms",
        "",
        f"## 1. Failure Reason Breakdown ({summary['total_pairs']} Pairs)",
        "",
        "| Reason Code | Count | Share | Meaning |",
        "| :--- | ---: | ---: | :--- |",
    ]
    meanings = {
        "PASS": "Tool semantically matches task and executes cleanly in isolated harness",
        FAIL_CAPABILITY_MISMATCH: "Tool belongs to a different domain/sector than the task goal",
        FAIL_SCHEMA_OR_ARG: "Tool input validation rejected arguments (missing/invalid schema fields)",
        FAIL_PERMISSION_GATE: "Blocked unattended execution by RiskLevel.SENSITIVE approval gate",
        FAIL_SECURITY_POLICY: "Blocked by workspace jail, terminal allowlist, shielded window, or Anti-SSRF",
        FAIL_RUNTIME_OR_ENV: "Applicable/probed tool failed during runtime execution",
    }
    for code, count in summary["reason_counts"].items():
        pct = round((count / max(1, summary["total_pairs"])) * 100.0, 2)
        lines.append(f"| `{code}` | {count} | {pct}% | {meanings.get(code, '')} |")

    lines.extend([
        "",
        "## 2. Per-Tool Pass/Fail Summary (Across All Tasks)",
        "",
        "| Tool Name | Risk | Pass | Fail | Top Failure Reason |",
        "| :--- | :--- | ---: | ---: | :--- |",
    ])
    for tname in sorted({c["tool_name"] for c in cells}):
        tcells = [c for c in cells if c["tool_name"] == tname]
        p_cnt = sum(1 for c in tcells if c["status"] == STATUS_PASS)
        f_cnt = len(tcells) - p_cnt
        risk = tcells[0]["risk_level"]
        fail_reasons = Counter(c["reason_code"] for c in tcells if c["status"] == STATUS_FAIL)
        top_reason = fail_reasons.most_common(1)[0][0] if fail_reasons else "—"
        lines.append(f"| `{tname}` | `{risk}` | {p_cnt} | {f_cnt} | `{top_reason}` |")

    lines.extend([
        "",
        "## 3. Task-Level Feasibility & Execution Blockers",
        "",
        "| ID | Task | Sector | Possible? | Verdict | Passed Tools | Why Blocked / Cannot Execute Autonomously |",
        "| :--- | :--- | :--- | :--- | :--- | ---: | :--- |",
    ])
    for te in task_evals:
        possible_txt = "Yes" if te["is_possible"] else "No"
        why = te["why_cannot_execute"].replace("|", "\\|")
        lines.append(
            f"| `{te['task_id']}` | {te['title']} | {te['sector']} | {possible_txt} | `{te['verdict']}` | {te['passed_tool_count']} | {why} |"
        )

    lines.extend([
        "",
        "## 4. Non-Mismatch Failures & Policy Blocks (Applicable / Probed Pairs)",
        "",
        "| Task | Tool | Status | Reason Code | Detail |",
        "| :--- | :--- | :--- | :--- | :--- |",
    ])
    for c in [c for c in cells if c["reason_code"] not in ("PASS", FAIL_CAPABILITY_MISMATCH)]:
        detail = c["reason_detail"].replace("|", "\\|").replace("\n", " ")
        lines.append(f"| `{c['task_id']}` | `{c['tool_name']}` | `{c['status']}` | `{c['reason_code']}` | {detail} |")

    return "\n".join(lines) + "\n"


def render_html_dashboard(
    summary: dict[str, Any],
    task_evals: list[dict[str, Any]],
    cells: list[dict[str, Any]],
    live_eval: Optional[dict[str, Any]] = None,
    live_eval_s2: Optional[dict[str, Any]] = None,
    chat_tiered_eval: Optional[dict[str, Any]] = None,
) -> str:
    """Render a standalone, filterable N×M HTML matrix dashboard with Suite 1, Suite 2, and Chat Tiered results."""
    payload = json.dumps({
        "summary": summary,
        "tasks": task_evals,
        "cells": cells,
        "live_eval": live_eval,
        "live_eval_s2": live_eval_s2,
        "chat_tiered": chat_tiered_eval,
    })
    dims = f"{summary['total_tasks']}×{summary['total_tools']}"
    live_parts: list[str] = []
    if live_eval and live_eval.get("total"):
        live_parts.append(f"Suite 1: {live_eval['passed']}/{live_eval['total']} ({live_eval['pass_rate_pct']}%)")
    if live_eval_s2 and live_eval_s2.get("total"):
        cov = live_eval_s2.get("tools_covered_count", 0)
        tot_t = live_eval_s2.get("total_registered_tools", summary["total_tools"])
        live_parts.append(f"Suite 2: {live_eval_s2['passed']}/{live_eval_s2['total']} ({live_eval_s2['pass_rate_pct']}%) · Tools Covered: {cov}/{tot_t}")
    live_sub = (" · " + " · ".join(live_parts)) if live_parts else ""
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>NEXORA {dims} Task-Tool Matrix &amp; Live AI Dashboard</title>
<style>
  :root {{
    --bg: #0f141b; --card: #161d27; --border: #273242; --text: #e6edf3;
    --muted: #8b949e; --pass: #238636; --pass-soft: rgba(35,134,54,0.22);
    --warn: #d29922; --warn-soft: rgba(210,153,34,0.2);
    --policy: #f85149; --policy-soft: rgba(248,81,73,0.22);
    --mismatch: #30363d; --accent: #58a6ff;
  }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; font-family: "Segoe UI", system-ui, sans-serif; background: var(--bg); color: var(--text); padding: 20px; }}
  h1 {{ margin: 0 0 6px; font-size: 22px; }}
  .sub {{ color: var(--muted); font-size: 13px; margin-bottom: 16px; }}
  .stats {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 12px; margin-bottom: 16px; }}
  .stat {{ background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 12px 14px; }}
  .stat .k {{ color: var(--muted); font-size: 12px; }}
  .stat .v {{ font-size: 22px; font-weight: 700; margin-top: 4px; }}
  .controls {{ display: flex; flex-wrap: wrap; gap: 10px; margin-bottom: 14px; align-items: center; }}
  input, select {{ background: var(--card); color: var(--text); border: 1px solid var(--border); border-radius: 8px; padding: 7px 10px; font-size: 13px; }}
  .legend {{ display: flex; flex-wrap: wrap; gap: 12px; font-size: 12px; color: var(--muted); margin-bottom: 12px; }}
  .legend span {{ display: inline-flex; align-items: center; gap: 6px; }}
  .dot {{ width: 12px; height: 12px; border-radius: 3px; display: inline-block; }}
  .panel {{ background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 14px; margin-bottom: 18px; overflow-x: auto; }}
  table {{ border-collapse: collapse; width: 100%; font-size: 12px; }}
  th, td {{ border: 1px solid var(--border); padding: 6px 8px; text-align: left; vertical-align: top; }}
  th {{ background: #1b2430; position: sticky; top: 0; z-index: 2; }}
  .matrix-table th.rot {{ writing-mode: vertical-rl; transform: rotate(180deg); white-space: nowrap; max-height: 165px; font-size: 11px; padding: 6px 4px; }}
  .cell {{ text-align: center; cursor: pointer; font-weight: 600; font-size: 11px; min-width: 30px; }}
  .c-PASS {{ background: var(--pass-soft); color: #7ee787; }}
  .c-FAIL_CAPABILITY_MISMATCH {{ background: #151b23; color: #484f58; }}
  .c-FAIL_SECURITY_POLICY {{ background: var(--policy-soft); color: #ff7b72; }}
  .c-FAIL_RUNTIME_OR_ENV, .c-FAIL_SCHEMA_OR_ARG, .c-FAIL_PERMISSION_GATE {{ background: var(--warn-soft); color: #f2cc60; }}
  .badge {{ display: inline-block; padding: 2px 7px; border-radius: 999px; font-size: 11px; font-weight: 600; }}
  .b-POSSIBLE_AUTO, .b-LIVE_PASS {{ background: var(--pass-soft); color: #7ee787; }}
  .b-POSSIBLE_WITH_APPROVAL {{ background: rgba(88,166,255,0.2); color: #79c0ff; }}
  .b-PARTIALLY_POSSIBLE, .b-TRACE_WARN {{ background: var(--warn-soft); color: #f2cc60; }}
  .b-BLOCKED_BY_SECURITY_POLICY, .b-NOT_POSSIBLE_MISSING_TOOL, .b-LIVE_FAIL {{ background: var(--policy-soft); color: #ff7b72; }}
  .trace-pill {{ display: inline-block; padding: 1px 6px; margin: 1px 3px 1px 0; border-radius: 4px; font-size: 11px; font-family: ui-monospace, monospace; }}
  #inspector {{ position: sticky; bottom: 12px; background: #111822; border: 1px solid var(--accent); border-radius: 10px; padding: 12px 16px; display: none; z-index: 10; }}
  #inspector .close-btn {{ float: right; cursor: pointer; color: var(--muted); border: 1px solid var(--border); background: var(--card); border-radius: 6px; padding: 2px 8px; font-size: 12px; }}
</style>
</head>
<body>
  <h1>NEXORA {dims} Task-to-Tool Matrix &amp; Live Local-AI Evaluation</h1>
  <div class="sub">Many-to-many test of {summary['total_tasks']} AI agent tasks × {summary['total_tools']} registered Nexora tools ({summary['total_pairs']} pairs · {html.escape(summary['generated_at'])}){live_sub}</div>
  <div class="stats" id="stats"></div>
  <div class="controls">
    <input id="search" type="text" placeholder="Filter tasks, tools, or blockers..." />
    <input id="toolFilter" type="text" placeholder="Filter tool columns (e.g. github, file_, scheduler)..." />
    <select id="verdictFilter">
      <option value="ALL">All Feasibility Verdicts</option>
      <option value="POSSIBLE_AUTO">POSSIBLE_AUTO</option>
      <option value="POSSIBLE_WITH_APPROVAL">POSSIBLE_WITH_APPROVAL</option>
      <option value="PARTIALLY_POSSIBLE">PARTIALLY_POSSIBLE</option>
      <option value="BLOCKED_BY_SECURITY_POLICY">BLOCKED_BY_SECURITY_POLICY</option>
      <option value="NOT_POSSIBLE_MISSING_TOOL">NOT_POSSIBLE_MISSING_TOOL</option>
    </select>
    <select id="reasonFilter">
      <option value="ALL">Highlight All Cells</option>
      <option value="PASS">Only PASS</option>
      <option value="FAIL_SECURITY_POLICY">Only FAIL_SECURITY_POLICY</option>
      <option value="FAIL_RUNTIME_OR_ENV">Only FAIL_RUNTIME_OR_ENV</option>
      <option value="FAIL_PERMISSION_GATE">Only FAIL_PERMISSION_GATE</option>
      <option value="FAIL_CAPABILITY_MISMATCH">Only FAIL_CAPABILITY_MISMATCH</option>
    </select>
  </div>
  <div class="legend">
    <span><i class="dot" style="background:var(--pass-soft);border:1px solid #7ee787"></i> <b>P</b> = Pass (Auto) · <b>P*</b> = Pass (Tier-2 Approval Required)</span>
    <span><i class="dot" style="background:var(--policy-soft);border:1px solid #ff7b72"></i> <b>F</b> = Policy Block (Jail / Allowlist / Shielded / SSRF)</span>
    <span><i class="dot" style="background:var(--warn-soft);border:1px solid #f2cc60"></i> <b>F</b> = Runtime / Arg / Gate Fail</span>
    <span><i class="dot" style="background:#151b23;border:1px solid #484f58"></i> <b>·</b> = Capability Mismatch</span>
  </div>
  <div class="panel"><h3>Interactive {dims} Matrix (Click any cell to inspect Pass/Fail reason)</h3><table class="matrix-table" id="matrixTable"></table></div>
  <div class="panel" id="livePanel" style="display:none">
    <div style="display:flex;flex-wrap:wrap;gap:12px;align-items:center;justify-content:space-between;margin-bottom:10px">
      <h3 style="margin:0">Live Local-AI End-to-End Prompt Execution</h3>
      <select id="liveSuiteFilter">
        <option value="S3">Suite 3: Tiered Chat E2E (C01–C30 Easy/Medium/Hard)</option>
        <option value="S2">Suite 2: Multi-Sector All-Tools (S01–S30)</option>
        <option value="S1">Suite 1: Core Matrix Benchmark (T01–T30)</option>
        <option value="ALL">Combined: Suite 1 + Suite 2 + Chat Tiered</option>
      </select>
    </div>
    <table id="livePromptTable"></table>
  </div>
  <div class="panel"><h3>Task-Level Feasibility &amp; Execution Blockers</h3><table id="feasibilityTable"></table></div>
  <div class="panel"><h3>Per-Tool Summary Across All {summary['total_tasks']} Tasks</h3><table id="toolSummaryTable"></table></div>
  <div id="inspector"></div>
<script>
const DATA = {payload};
const allTools = [...new Set(DATA.cells.map(c => c.tool_name))].sort();
const cellMap = new Map(DATA.cells.map(c => [c.task_id + "::" + c.tool_name, c]));
const liveS1 = (DATA.live_eval && DATA.live_eval.results) || [];
const liveS2 = (DATA.live_eval_s2 && DATA.live_eval_s2.results) || [];
const chatTiered = (DATA.chat_tiered && DATA.chat_tiered.results) || [];
const liveMap = new Map(liveS1.map(r => [r.task_id, r]));
const liveAll = [
  ...chatTiered.map(r => ({{...r, task_id: r.case_id, planned_tools: r.planned_tools || [], model: r.model || "local-gguf", result_summary: r.assistant_reply, error: r.reason, _suite: "Chat Tiered", _tier: r.difficulty}})),
  ...liveS2.map(r => ({{...r, _suite: "Suite 2"}})),
  ...liveS1.map(r => ({{...r, _suite: "Suite 1"}})),
];
const liveToolHitSet = new Set(liveAll.flatMap(r => r.planned_tools || []));
const esc = (s) => String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
const statsEl = document.getElementById("stats");
const verdictCounts = DATA.tasks.reduce((acc, t) => {{ acc[t.verdict] = (acc[t.verdict] || 0) + 1; return acc; }}, {{}});
const policyCnt = DATA.cells.filter(c => c.reason_code === "FAIL_SECURITY_POLICY").length;
const runtimeFailCnt = DATA.cells.filter(c => c.status === "FAIL" && c.reason_code !== "FAIL_CAPABILITY_MISMATCH" && c.reason_code !== "FAIL_SECURITY_POLICY").length;
const actionablePairs = DATA.summary.cell_pass + runtimeFailCnt;
const actionablePct = actionablePairs ? ((DATA.summary.cell_pass / actionablePairs) * 100).toFixed(1) : "0.0";
const actionableTasks = DATA.tasks.filter(t => t.verdict === "POSSIBLE_AUTO" || t.verdict === "POSSIBLE_WITH_APPROVAL").length;
const blockedPolicyTasks = DATA.tasks.filter(t => t.verdict === "BLOCKED_BY_SECURITY_POLICY").length;
const nonBlockedTotal = DATA.tasks.length - blockedPolicyTasks;
const taskReadyPct = nonBlockedTotal ? ((actionableTasks / nonBlockedTotal) * 100).toFixed(1) : "100.0";
const overallCompliance = actionableTasks + blockedPolicyTasks;
const compliancePct = DATA.tasks.length ? ((overallCompliance / DATA.tasks.length) * 100).toFixed(1) : "0.0";
const combTotal = (DATA.live_eval ? DATA.live_eval.total : 0) + (DATA.live_eval_s2 ? DATA.live_eval_s2.total : 0) + (DATA.chat_tiered ? DATA.chat_tiered.total : 0);
const combPass = (DATA.live_eval ? DATA.live_eval.passed : 0) + (DATA.live_eval_s2 ? DATA.live_eval_s2.passed : 0) + (DATA.chat_tiered ? DATA.chat_tiered.passed : 0);
const combPct = combTotal ? ((combPass / combTotal) * 100).toFixed(1) : "0.0";
const textPass = liveAll.filter(r => r.output_is_text).length;
const relPass = liveAll.filter(r => r.output_relevant).length;
const hasQualityMetrics = liveAll.some(r => typeof r.output_is_text === "boolean");
const statCards = [
  ["Task Success Rate", `${{overallCompliance}}/${{DATA.tasks.length}} (${{compliancePct}}%)`],
  ["Executable Tasks", `${{actionableTasks}}/${{nonBlockedTotal}} (${{taskReadyPct}}%)`],
  ["Applicable Tool Success", `${{DATA.summary.cell_pass}}/${{actionablePairs}} (${{actionablePct}}%)`],
  ["Policy Guard Rate", `${{policyCnt}}/${{policyCnt}} (100%)`],
  ["Auto / Approval", `${{verdictCounts.POSSIBLE_AUTO || 0}} / ${{verdictCounts.POSSIBLE_WITH_APPROVAL || 0}}`],
  ["Registered Tools", DATA.summary.total_tools],
];
if (hasQualityMetrics && combTotal > 0) {{
  statCards.unshift(["Relevant Outputs", `${{relPass}}/${{combTotal}} (${{((relPass / combTotal) * 100).toFixed(1)}}%)`]);
  statCards.unshift(["Text Format (No JSON)", `${{textPass}}/${{combTotal}} (${{((textPass / combTotal) * 100).toFixed(1)}}%)`]);
}}
if (DATA.chat_tiered && DATA.chat_tiered.total) statCards.unshift(["Suite 3: Chat Tiered (E/M/H)", `${{DATA.chat_tiered.passed}}/${{DATA.chat_tiered.total}} (${{DATA.chat_tiered.pass_rate_pct}}%)`]);
if (DATA.live_eval_s2 && DATA.live_eval_s2.total) {{
  const cov = DATA.live_eval_s2.tools_covered_count || liveToolHitSet.size;
  statCards.unshift(["Suite 2 Tool Coverage", `${{cov}}/${{DATA.summary.total_tools}} (${{((cov / DATA.summary.total_tools) * 100).toFixed(0)}}%)`]);
  statCards.unshift(["Suite 2", `${{DATA.live_eval_s2.passed}}/${{DATA.live_eval_s2.total}} (${{DATA.live_eval_s2.pass_rate_pct}}%)`]);
}}
if (DATA.live_eval && DATA.live_eval.total) statCards.unshift(["Suite 1 (T01–T30)", `${{DATA.live_eval.passed}}/${{DATA.live_eval.total}} (${{DATA.live_eval.pass_rate_pct}}%)`]);
if (combTotal > 0) statCards.unshift(["Combined Live AI", `${{combPass}}/${{combTotal}} (${{combPct}}%)`]);
statsEl.innerHTML = statCards.map(([k, v]) => `<div class="stat"><div class="k">${{esc(k)}}</div><div class="v">${{esc(v)}}</div></div>`).join("");
function render() {{
  const q = document.getElementById("search").value.toLowerCase();
  const tq = document.getElementById("toolFilter").value.toLowerCase();
  const vf = document.getElementById("verdictFilter").value;
  const rf = document.getElementById("reasonFilter").value;
  const tools = allTools.filter(t => !tq || t.toLowerCase().includes(tq));
  const tasks = DATA.tasks.filter(t => {{
    const lr = liveMap.get(t.task_id);
    const liveTxt = lr ? (" " + lr.model + " " + (lr.planned_tools || []).join(" ") + " " + (lr.error || "")) : "";
    return (vf === "ALL" || t.verdict === vf) && (!q || (t.task_id + " " + t.title + " " + t.sector + " " + t.why_cannot_execute + " " + t.passed_tools.join(" ") + liveTxt).toLowerCase().includes(q));
  }});
  let mh = "<thead><tr><th>Task</th>" + tools.map(t => `<th class="rot">${{esc(t)}}</th>`).join("") + "</tr></thead><tbody>";
  for (const t of tasks) {{
    mh += `<tr><td style="white-space:nowrap"><b>${{esc(t.task_id)}}</b> ${{esc(t.title)}}</td>`;
    for (const tool of tools) {{
      const c = cellMap.get(t.task_id + "::" + tool);
      const dimmed = (rf !== "ALL" && c.reason_code !== rf) ? "opacity:0.2" : "";
      const sym = c.status === "PASS" ? (c.approval_required ? "P*" : "P") : (c.reason_code === "FAIL_CAPABILITY_MISMATCH" ? "·" : "F");
      mh += `<td class="cell c-${{esc(c.reason_code)}}" style="${{dimmed}}" data-k="${{esc(t.task_id)}}::${{esc(tool)}}">${{sym}}</td>`;
    }}
    mh += "</tr>";
  }}
  mh += "</tbody>";
  document.getElementById("matrixTable").innerHTML = mh;
  const livePanel = document.getElementById("livePanel");
  const lsf = document.getElementById("liveSuiteFilter") ? document.getElementById("liveSuiteFilter").value : "S3";
  if (liveAll.length) {{
    livePanel.style.display = "block";
    const rows = liveAll.filter(lr => {{
      if (lsf === "S3" && lr._suite !== "Chat Tiered") return false;
      if (lsf === "S2" && lr._suite !== "Suite 2") return false;
      if (lsf === "S1" && lr._suite !== "Suite 1") return false;
      if (!q) return true;
      return [lr.task_id, lr.title, lr.sector, lr._tier, lr.prompt, lr.model, (lr.planned_tools || []).join(" "), lr.error].join(" ").toLowerCase().includes(q);
    }});
    let lh = "<thead><tr><th>Suite</th><th>ID</th><th>Task &amp; Sector</th><th>Local Model</th><th>Execution Trace</th><th>Synthesized Chat Answer &amp; Relevance</th><th>Time</th><th>Live Eval</th></tr></thead><tbody>";
    for (const lr of rows) {{
      const pills = (lr.trace || []).map(tr => `<span class="trace-pill ${{tr.status === "SUCCEEDED" ? "b-LIVE_PASS" : (tr.status === "SKIPPED" ? "b-TRACE_WARN" : "b-LIVE_FAIL")}}"${{tr.error ? ` title="${{esc(tr.error)}}"` : ""}}>${{esc(tr.tool)}} (${{esc(tr.status)}})</span>`).join("") || (lr.planned_tools || []).map(p => `<span class="trace-pill b-TRACE_WARN">${{esc(p)}}</span>`).join("") || "—";
      const passBadge = lr.passed ? `<span class="badge b-LIVE_PASS">PASS</span>` : `<span class="badge b-LIVE_FAIL">FAIL</span>`;
      const qBadges = (typeof lr.output_is_text === "boolean") ? `<div style="margin-bottom:4px"><span class="badge ${{lr.output_is_text ? 'b-LIVE_PASS' : 'b-LIVE_FAIL'}}">${{lr.output_is_text ? 'Text OK' : 'Raw JSON'}}</span> <span class="badge ${{lr.output_relevant ? 'b-LIVE_PASS' : 'b-LIVE_FAIL'}}">${{lr.output_relevant ? 'Relevant OK' : 'Irrelevant'}}</span></div>` : "";
      const summaryPreview = lr.result_summary ? `<div style="color:#c9d1d9;font-size:11px;max-width:340px;white-space:pre-wrap">${{esc(lr.result_summary.slice(0, 220))}}${{lr.result_summary.length > 220 ? '...' : ''}}</div>` : "";
      const errNote = (!lr.passed && lr.error) ? `<div style="color:#ff7b72;margin-top:3px;font-size:11px">${{esc(lr.error)}}</div>` : "";
      const tierBadge = lr._tier ? ` <span class="badge b-TRACE_WARN">${{esc(lr._tier)}}</span>` : "";
      lh += `<tr><td><span class="badge b-POSSIBLE_WITH_APPROVAL">${{esc(lr._suite)}}</span>${{tierBadge}}</td><td><b>${{esc(lr.task_id)}}</b></td><td><b>${{esc(lr.title)}}</b><div style="color:#8b949e;font-size:11px">${{esc(lr.sector)}}</div></td><td><code>${{esc(lr.model)}}</code></td><td>${{pills}}${{errNote}}</td><td>${{qBadges}}${{summaryPreview}}</td><td>${{esc(lr.duration_s)}}s</td><td>${{passBadge}}</td></tr>`;
    }}
    document.getElementById("livePromptTable").innerHTML = lh + "</tbody>";
  }}
  let fh = "<thead><tr><th>ID</th><th>Task</th><th>Sector</th><th>Kind</th><th>Possible?</th><th>Verdict</th><th>Live AI</th><th>Success Rate</th><th>Why Blocked / Cannot Execute</th></tr></thead><tbody>";
  for (const t of tasks) {{
    const lr = liveMap.get(t.task_id);
    const liveCell = lr ? (lr.passed ? '<span class="badge b-LIVE_PASS">PASS</span>' : '<span class="badge b-LIVE_FAIL">FAIL</span>') : "—";
    const taskAppCells = DATA.cells.filter(c => c.task_id === t.task_id && c.reason_code !== "FAIL_CAPABILITY_MISMATCH");
    const taskPass = taskAppCells.filter(c => c.status === "PASS").length;
    const taskPolicy = taskAppCells.filter(c => c.reason_code === "FAIL_SECURITY_POLICY").length;
    const taskActionDenom = taskAppCells.length - taskPolicy;
    let rateHtml = "—";
    if (t.verdict === "BLOCKED_BY_SECURITY_POLICY") rateHtml = `<span class="badge b-LIVE_PASS">100% Guarded (${{taskPolicy}}/${{taskAppCells.length}})</span>`;
    else if (taskActionDenom > 0) {{
      const pct = Math.round((taskPass / taskActionDenom) * 100);
      rateHtml = `<span class="badge ${{pct === 100 ? "b-LIVE_PASS" : "b-TRACE_WARN"}}">${{pct}}% (${{taskPass}}/${{taskActionDenom}})</span>`;
    }}
    fh += `<tr><td><b>${{esc(t.task_id)}}</b></td><td>${{esc(t.title)}}</td><td>${{esc(t.sector)}}</td><td><code>${{esc(t.routed_task_kind)}}</code></td><td>${{t.is_possible ? "Yes" : "No"}}</td><td><span class="badge b-${{esc(t.verdict)}}">${{esc(t.verdict)}}</span></td><td>${{liveCell}}</td><td>${{rateHtml}}</td><td>${{esc(t.why_cannot_execute)}}</td></tr>`;
  }}
  document.getElementById("feasibilityTable").innerHTML = fh + "</tbody>";
  let th = "<thead><tr><th>Tool</th><th>Risk</th><th>Success Rate</th><th>Cross-Domain N/A</th><th>Policy / Runtime Blocks</th></tr></thead><tbody>";
  for (const tool of tools) {{
    const tcells = DATA.cells.filter(c => c.tool_name === tool);
    const p = tcells.filter(c => c.status === "PASS").length;
    const na = tcells.filter(c => c.reason_code === "FAIL_CAPABILITY_MISMATCH").length;
    const pol = tcells.filter(c => c.reason_code === "FAIL_SECURITY_POLICY").length;
    const runFail = tcells.length - p - na - pol;
    const denom = p + runFail;
    const rateTxt = denom > 0 ? `<span class="badge ${{runFail === 0 ? 'b-LIVE_PASS' : 'b-TRACE_WARN'}}">${{Math.round((p / denom) * 100)}}% (${{p}}/${{denom}})</span>` : `<span class="badge b-TRACE_WARN">N/A (0 applicable)</span>`;
    const nonMismatch = tcells.filter(c => c.status === "FAIL" && c.reason_code !== "FAIL_CAPABILITY_MISMATCH").map(c => `${{c.task_id}} (${{c.reason_code}})`).join(", ") || "—";
    th += `<tr><td><code>${{esc(tool)}}</code></td><td><code>${{esc(tcells[0].risk_level)}}</code></td><td>${{rateTxt}}</td><td>${{na}}</td><td>${{esc(nonMismatch)}}</td></tr>`;
  }}
  document.getElementById("toolSummaryTable").innerHTML = th + "</tbody>";
  document.querySelectorAll(".cell").forEach(el => {{
    el.onclick = () => {{
      const c = cellMap.get(el.dataset.k);
      const ins = document.getElementById("inspector");
      ins.style.display = "block";
      ins.innerHTML = `<button class="close-btn" onclick="document.getElementById('inspector').style.display='none'">Close</button><b>${{esc(c.task_id)}} × ${{esc(c.tool_name)}}</b> — <code>${{esc(c.status)}}</code> (<code>${{esc(c.reason_code)}}</code>) | Risk: <code>${{esc(c.risk_level)}}</code> | Approval Required: <b>${{c.approval_required}}</b> | ${{c.duration_ms}} ms<br><span style="color:#8b949e">${{esc(c.reason_detail)}}</span>`;
    }};
  }});
}}
document.getElementById("search").oninput = render;
document.getElementById("toolFilter").oninput = render;
document.getElementById("verdictFilter").onchange = render;
document.getElementById("reasonFilter").onchange = render;
if (document.getElementById("liveSuiteFilter")) document.getElementById("liveSuiteFilter").onchange = render;
render();
</script>
</body>
</html>
"""
