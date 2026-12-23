"""Safe, zero-PII CSV and Excel export formatters for authenticated `/api/v1/runs/<id>/export` payloads.

Reuses the existing zero-PII payload produced by `export_run_results_checked()`
without modifying B01's `app/reporting/export.py`. All untrusted string cells
are neutralized against spreadsheet formula injection.
"""

from __future__ import annotations

import csv
import io
from typing import Any, Dict, List

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")

AUTH_RANKING_COLUMNS = [
    "Rank",
    "Candidate",
    "Status",
    "Score",
    "Verdict",
    "Must-have coverage",
    "Nice-to-have coverage",
    "Experience fit",
    "External evidence",
    "Flags",
    "Error code",
    "Application ID",
]

AUTH_REQUIREMENT_COLUMNS = [
    "Rank",
    "Candidate",
    "Requirement ID",
    "Skill",
    "Strength",
    "Source",
    "Verified",
    "Years claimed",
]

AUTH_RUN_COLUMNS = ["Field", "Value"]


def sanitize_spreadsheet_cell(value: Any) -> Any:
    """Neutralize spreadsheet formula injection in untrusted string cells."""
    if value is None or isinstance(value, (bool, int, float)):
        return value
    text = str(value)
    if not text:
        return ""
    stripped = text.lstrip()
    if text[0] in _FORMULA_PREFIXES or (stripped and stripped[0] in _FORMULA_PREFIXES):
        return "'" + text
    return text


def build_authenticated_ranking_rows(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for cand in payload.get("candidates") or []:
        breakdown = cand.get("breakdown") or {}
        flags = cand.get("flag_kinds") or []
        rows.append(
            {
                "Rank": cand.get("rank") if cand.get("rank") is not None else "",
                "Candidate": cand.get("candidate_label") or "",
                "Status": cand.get("status") or "",
                "Score": cand.get("score") if cand.get("score") is not None else "",
                "Verdict": cand.get("verdict") or "",
                "Must-have coverage": breakdown.get("must_have_coverage", ""),
                "Nice-to-have coverage": breakdown.get("nice_to_have_coverage", ""),
                "Experience fit": breakdown.get("experience_fit", ""),
                "External evidence": breakdown.get("external_evidence", ""),
                "Flags": ", ".join(str(f) for f in flags),
                "Error code": cand.get("error_code") or "",
                "Application ID": cand.get("application_id") or "",
            }
        )
    return rows


def build_authenticated_requirement_rows(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for cand in payload.get("candidates") or []:
        rank = cand.get("rank") if cand.get("rank") is not None else ""
        label = cand.get("candidate_label") or ""
        for match in cand.get("matches") or []:
            rows.append(
                {
                    "Rank": rank,
                    "Candidate": label,
                    "Requirement ID": match.get("requirement_id") or "",
                    "Skill": match.get("skill") or "",
                    "Strength": match.get("strength") or "",
                    "Source": match.get("source") or "",
                    "Verified": "Yes" if match.get("verified") else "No",
                    "Years claimed": match.get("years_claimed") if match.get("years_claimed") is not None else "",
                }
            )
    return rows


def build_authenticated_run_rows(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [
        {"Field": "Run ID", "Value": payload.get("run_id") or ""},
        {"Field": "Job ID", "Value": payload.get("job_id") or ""},
        {"Field": "Job version ID", "Value": payload.get("job_version_id") or ""},
        {"Field": "Status", "Value": payload.get("status") or ""},
        {"Field": "Provider", "Value": payload.get("provider") or ""},
        {"Field": "Model", "Value": payload.get("model") or ""},
        {"Field": "Total submitted", "Value": payload.get("total_submitted", 0)},
        {"Field": "Total reviewed", "Value": payload.get("total_reviewed", 0)},
        {"Field": "Failed count", "Value": payload.get("failed_count", 0)},
        {"Field": "Top N", "Value": payload.get("top_n") if payload.get("top_n") is not None else ""},
    ]


def run_export_to_csv(payload: Dict[str, Any]) -> str:
    """Render authenticated zero-PII ranking rows as UTF-8 CSV with headers even when empty."""
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=AUTH_RANKING_COLUMNS, extrasaction="ignore")
    writer.writeheader()
    for row in build_authenticated_ranking_rows(payload):
        writer.writerow({col: sanitize_spreadsheet_cell(row.get(col, "")) for col in AUTH_RANKING_COLUMNS})
    return buf.getvalue()


def run_export_to_excel(payload: Dict[str, Any]) -> bytes:
    """Render authenticated zero-PII evaluation results as a 3-sheet .xlsx workbook."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    header_font = Font(name="Arial", bold=True, color="FFFFFF", size=10)
    header_fill = PatternFill("solid", fgColor="1F3A5F")
    body_font = Font(name="Arial", size=10)
    wrap = Alignment(wrap_text=True, vertical="top")

    wb = Workbook()

    def write_sheet(
        title: str,
        columns: List[str],
        rows: List[Dict[str, Any]],
        widths: List[int],
    ) -> None:
        ws = wb.create_sheet(title)
        ws.append(columns)
        for cell in ws[1]:
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(vertical="center")
        for row in rows:
            sanitized_row = [sanitize_spreadsheet_cell(row.get(c, "")) for c in columns]
            ws.append(sanitized_row)
            row_idx = ws.max_row
            for col_idx, val in enumerate(sanitized_row, start=1):
                cell = ws.cell(row=row_idx, column=col_idx)
                cell.font = body_font
                cell.alignment = wrap
                if isinstance(val, str):
                    cell.data_type = "s"
        for i, width in enumerate(widths, start=1):
            ws.column_dimensions[get_column_letter(i)].width = width
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions

    wb.remove(wb.active)
    write_sheet(
        "Ranking",
        AUTH_RANKING_COLUMNS,
        build_authenticated_ranking_rows(payload),
        [8, 22, 16, 10, 28, 18, 20, 14, 18, 26, 20, 38],
    )
    write_sheet(
        "Requirements",
        AUTH_REQUIREMENT_COLUMNS,
        build_authenticated_requirement_rows(payload),
        [8, 22, 18, 28, 24, 14, 10, 14],
    )
    write_sheet(
        "Run",
        AUTH_RUN_COLUMNS,
        build_authenticated_run_rows(payload),
        [20, 42],
    )

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
