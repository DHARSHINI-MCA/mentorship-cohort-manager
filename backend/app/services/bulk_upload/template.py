"""Excel template generation for bulk trainee and mentor uploads."""
import io
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.styles.protection import Protection
from openpyxl.worksheet.datavalidation import DataValidation

from app.core.locations import CITIES, location_label
from app.services.bulk_upload.config import BulkKindConfig, MAX_DATA_ROWS

HEADER_FILL = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
HEADER_FONT = Font(color="FFFFFF", bold=True, size=11)
EXAMPLE_FILL = PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid")
TITLE_FONT = Font(bold=True, size=14, color="0F172A")
SECTION_FONT = Font(bold=True, size=11, color="047857")


def build_template_bytes(config: BulkKindConfig) -> bytes:
    """Build an .xlsx bulk upload template for the given kind."""
    wb = Workbook()

    # 1. Instructions sheet
    instructions_ws = wb.active
    instructions_ws.title = "Instructions"
    instructions_ws.column_dimensions["A"].width = 28
    instructions_ws.column_dimensions["B"].width = 88

    label = config.sheet_name
    location_note = (
        "Required. Choose a city from the dropdown (do not type custom locations)."
        if config.location_required
        else "Optional for mentors. If provided, choose a city from the dropdown."
    )
    rules = [
        (f"{label} Bulk Upload Template", ""),
        ("", ""),
        ("Sheet to fill", f'Enter records in the "{config.sheet_name}" tab starting at row 2.'),
        ("Example row", "Row 2 is an example row. Replace or delete it before uploading (example emails are rejected)."),
        ("Maximum rows", f"Up to {MAX_DATA_ROWS} non-empty data rows per file. Maximum file size is 2 MB."),
        ("Full Name *", "Required. 1 to 100 characters."),
        ("Email *", "Required. Must be a valid @mphasis.com email address and unique across the platform."),
        ("Employee ID *", "Required. Exactly 7 digits (formatted as Text so leading zeros are preserved)."),
        ("Location" + (" *" if config.location_required else ""), location_note),
        ("Time Zone (auto)", "Automatically populated from Location and locked. Do not edit manually."),
        ("Security note", "Cells starting with =, +, -, or @ are rejected."),
    ]
    for idx, (col_a, col_b) in enumerate(rules, start=1):
        cell_a = instructions_ws.cell(row=idx, column=1, value=col_a)
        cell_b = instructions_ws.cell(row=idx, column=2, value=col_b)
        if idx == 1:
            cell_a.font = TITLE_FONT
        elif col_a:
            cell_a.font = SECTION_FONT
        cell_b.alignment = Alignment(wrap_text=True, vertical="top")

    # 2. Data sheet ("Trainees" or "Mentors")
    data_ws = wb.create_sheet(title=config.sheet_name)
    data_ws.freeze_panes = "A2"

    col_widths = [32, 34, 18, 24, 24]
    col_letters = ["A", "B", "C", "D", "E"]
    for idx, (header, width, letter) in enumerate(zip(config.headers, col_widths, col_letters), start=1):
        cell = data_ws.cell(row=1, column=idx, value=header)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(horizontal="left", vertical="center")
        cell.protection = Protection(locked=True)
        data_ws.column_dimensions[letter].width = width
    data_ws.row_dimensions[1].height = 24

    # Keep Employee ID column formatted as Text so Excel preserves leading zeros.
    data_ws.column_dimensions["C"].number_format = "@"

    last_data_row = MAX_DATA_ROWS + 1  # rows 2..501
    for row_num in range(2, last_data_row + 1):
        for col_idx in range(1, 5):
            cell = data_ws.cell(row=row_num, column=col_idx)
            cell.protection = Protection(locked=False)
            if col_idx == 3:
                cell.number_format = "@"

        tz_cell = data_ws.cell(
            row=row_num,
            column=5,
            value=f'=IFERROR(VLOOKUP(D{row_num},Lists!$A:$B,2,FALSE),"")',
        )
        tz_cell.protection = Protection(locked=True)

    # Populate example row (row 2)
    for col_idx, val in enumerate(config.example_row, start=1):
        cell = data_ws.cell(row=2, column=col_idx, value=val)
        cell.fill = EXAMPLE_FILL
        if col_idx == 3:
            cell.number_format = "@"
    data_ws.cell(row=2, column=5).fill = EXAMPLE_FILL

    # 3. Very-hidden Lists sheet with canonical location -> timezone table
    lists_ws = wb.create_sheet(title="Lists")
    lists_ws.sheet_state = "veryHidden"
    for row_idx, item in enumerate(CITIES, start=1):
        lists_ws.cell(row=row_idx, column=1, value=location_label(item["city"], item["country"]))
        lists_ws.cell(row=row_idx, column=2, value=item["timezone"])

    # Location dropdown validation pointing at Lists!$A$1:$A$20
    dv = DataValidation(
        type="list",
        formula1=f"=Lists!$A$1:$A${len(CITIES)}",
        allow_blank=not config.location_required,
    )
    dv.errorStyle = "stop"
    dv.errorTitle = "Invalid Location"
    dv.error = "Select a valid location from the dropdown list."
    data_ws.add_data_validation(dv)
    dv.add(f"D2:D{last_data_row}")

    # Protect data sheet (no password) so header and Time Zone formula stay locked
    data_ws.protection.sheet = True
    data_ws.protection.enable()

    # Open directly on the data sheet for convenience
    wb.active = data_ws

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
