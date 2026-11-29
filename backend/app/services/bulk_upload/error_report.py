"""Excel error report generation for invalid bulk upload rows."""
import io
from typing import Any, List

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from app.services.bulk_upload.config import BulkKindConfig, FORMULA_PREFIXES

HEADER_FILL = PatternFill(start_color="991B1B", end_color="991B1B", fill_type="solid")
HEADER_FONT = Font(color="FFFFFF", bold=True, size=11)


def _neutralize_cell(value: Any) -> str:
    if value is None:
        return ""
    text = str(value)
    if text.lstrip().startswith(FORMULA_PREFIXES):
        return "'" + text
    return text


def build_error_report_bytes(config: BulkKindConfig, rows: List[dict]) -> bytes:
    """Create an .xlsx workbook listing invalid rows and their error messages."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Errors"
    ws.freeze_panes = "A2"

    headers = ["Row #", *config.headers, "Errors"]
    widths = [10, 30, 34, 18, 24, 22, 60]
    for col_idx, (header, width) in enumerate(zip(headers, widths), start=1):
        cell = ws.cell(row=1, column=col_idx, value=header)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(horizontal="left", vertical="center")
        col_letter = ws.cell(row=1, column=col_idx).column_letter
        ws.column_dimensions[col_letter].width = width
    ws.row_dimensions[1].height = 24

    invalid_rows = [r for r in rows if r.get("status") == "invalid"]
    for row_idx, item in enumerate(invalid_rows, start=2):
        error_text = "; ".join(
            err.get("message", "") for err in item.get("errors", []) if err.get("message")
        )
        values = [
            item.get("rowNumber"),
            _neutralize_cell(item.get("name")),
            _neutralize_cell(item.get("email")),
            _neutralize_cell(item.get("employeeId")),
            _neutralize_cell(item.get("location")),
            _neutralize_cell(item.get("timezone")),
            _neutralize_cell(error_text),
        ]
        for col_idx, val in enumerate(values, start=1):
            cell = ws.cell(row=row_idx, column=col_idx, value=val)
            if col_idx == 4:
                cell.number_format = "@"
            if col_idx == 7:
                cell.alignment = Alignment(wrap_text=True, vertical="top")

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
