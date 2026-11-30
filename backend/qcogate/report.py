"""HTML + JSON report. All document-derived text is HTML-escaped, so untrusted content never renders as markup."""
from __future__ import annotations

import html
import json
from pathlib import Path

from .documents import redact_secrets

DISCLAIMER = ("QCOGate is an investigation aid, not legal advice and not customs clearance. It cannot approve or "
              "release a shipment. A qualified reviewer must confirm any assessment.")


def _e(x) -> str:
    return html.escape(str(x if x is not None else "-"))


def _r(x):
    """Free text from the email (sender display name, subject): never show a credential in the report."""
    return redact_secrets(x) if isinstance(x, str) else x


def write_report(out_dir: Path, inv_id: str, meta: dict, result: dict, actions: list[dict], usage: dict) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{inv_id}.json").write_text(json.dumps({"investigation_id": inv_id, "trigger": meta, "result": result,
                                                        "actions": actions, "usage": usage}, indent=2, default=str),
                                            encoding="utf-8")
    rows = "".join(
        f"<tr><td>{_e(f['severity'])}</td><td>{_e(f['code'])}</td><td>{_e(f['description'])}</td>"
        f"<td>{'<br>'.join(_e((ev.get('source_ref') or '') + (' p.' + str(ev['page_no']) if ev.get('page_no') else '') + ': ' + (ev.get('excerpt') or '')) for ev in f.get('evidence', []))}</td></tr>"
        for f in result["findings"])
    lines = "".join(
        f"<tr><td>{_e(l['description'])}</td><td>{_e(l['model'])}</td><td>{_e(l['status'])}</td>"
        f"<td>{_e((l['qco'] or {}).get('so_number'))} {_e((l['qco'] or {}).get('indian_standard'))}</td>"
        f"<td>{'<br>'.join(_e(c['check'] + ': ' + c['status'] + ' - ' + c['detail']) for c in l['checks'])}</td></tr>"
        for l in result["lines"])
    acts = "".join(f"<tr><td>{_e(a.get('kind'))}</td><td>{_e(a.get('status'))}</td><td>{_e(a.get('policy_rule'))}"
                   f" {_e(a.get('policy_reason'))}</td></tr>" for a in actions)
    trig = meta.get("_trigger") or "EMAIL"
    if trig == "EMAIL":
        trigger_line = f"Trigger: email from {_e(_r(meta.get('from')))}, subject \"{_e(_r(meta.get('subject')))}\"."
    else:  # re-evaluations reuse the original email folder; say what really triggered this run
        trigger_line = (f"Trigger: {_e(trig.replace('_', ' ').lower())} ({_e(_r(meta.get('_reason') or ''))}). "
                        f"Documents from the original email from {_e(_r(meta.get('from')))}.")
    replay_line = ("<p>Model responses: replayed from recorded live runs (replay mode).</p>"
                   if meta.get("_replayed") else "")
    page = f"""<!doctype html><html><head><meta charset="utf-8"><title>QCOGate report {_e(inv_id)}</title>
<style>body{{font:14px system-ui;margin:24px;max-width:1100px}}table{{border-collapse:collapse;width:100%;margin:8px 0 20px}}
td,th{{border:1px solid #ccc;padding:6px;vertical-align:top;text-align:left}}.o{{font-size:20px;font-weight:700}}</style></head><body>
<h1>QCOGate investigation {_e(inv_id)}</h1>
<p class="o">Assessment: {_e(result['outcome'])}</p>
<p>Evaluated as of {_e(result['evaluated_as_of'])}. {trigger_line}</p>
{replay_line}<h2>Products</h2><table><tr><th>Description</th><th>Model</th><th>Status</th><th>QCO</th><th>Certificate checks</th></tr>{lines}</table>
<h2>Findings</h2><table><tr><th>Severity</th><th>Code</th><th>Finding</th><th>Evidence</th></tr>{rows}</table>
<h2>Actions taken</h2><table><tr><th>Action</th><th>Status</th><th>Policy</th></tr>{acts}</table>
<h2>Regulatory notes</h2><ul>{''.join(f'<li>{_e(n)}</li>' for n in result['regulatory_notes'])}</ul>
<p>LLM calls: {_e(usage.get('calls'))}, estimated cost ${_e(usage.get('cost_usd'))}.</p>
<p><em>{_e(DISCLAIMER)}</em></p></body></html>"""
    path = out_dir / f"{inv_id}.html"
    path.write_text(page, encoding="utf-8")
    return path
