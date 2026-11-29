"""Safe .xlsx parsing with zip-bomb and XML-bomb protection."""
import io
import zipfile
from dataclasses import dataclass
from typing import Any, List, Optional, Tuple

import defusedxml.ElementTree as DefusedET
import openpyxl
from fastapi import status
from starlette.concurrency import run_in_threadpool

from app.services.bulk_upload.config import (
    BulkKindConfig,
    MAX_DATA_ROWS,
    MAX_FILE_BYTES,
    MAX_UNCOMPRESSED_BYTES,
    MAX_ZIP_ENTRIES,
    BulkUploadError,
)

MAX_PHYSICAL_ROWS_SCAN = 2000


@dataclass
class ParsedRow:
    row_number: int
    name: str
    email: str
    employee_id: str
    location: str
    timezone: str
    employee_id_was_numeric: bool = False


@dataclass
class ParseResult:
    rows: List[ParsedRow]
    blank_skipped: int


def _cell_to_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value).strip()
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value))
        return str(value).strip()
    return str(value).strip()


def _employee_id_to_text(value: Any) -> Tuple[str, bool]:
    if value is None:
        return "", False
    if isinstance(value, bool):
        return str(value).strip(), False
    if isinstance(value, int):
        return str(value), True
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value)), True
        return str(value).strip(), False
    return str(value).strip(), False


def _validate_zip_and_xml(raw_bytes: bytes) -> None:
    """Verify ZIP structure, uncompressed size cap, and XML safety via defusedxml."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw_bytes))
    except zipfile.BadZipFile:
        raise BulkUploadError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Uploaded file is not a valid .xlsx workbook.",
            code="INVALID_FILE_FORMAT",
        )

    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_ZIP_ENTRIES:
            raise BulkUploadError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Workbook archive contains too many entries.",
                code="INVALID_FILE_FORMAT",
            )

        total_uncompressed = 0
        for info in infos:
            if info.file_size < 0:
                raise BulkUploadError(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="Invalid workbook archive entry.",
                    code="INVALID_FILE_FORMAT",
                )
            total_uncompressed += info.file_size
            if total_uncompressed > MAX_UNCOMPRESSED_BYTES:
                raise BulkUploadError(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="Workbook uncompressed content exceeds the safety limit.",
                    code="FILE_TOO_LARGE",
                )

            lower_name = info.filename.lower()
            if lower_name.endswith((".xml", ".rels")):
                try:
                    with zf.open(info, "r") as member:
                        xml_bytes = member.read(MAX_UNCOMPRESSED_BYTES + 1)
                    if len(xml_bytes) > MAX_UNCOMPRESSED_BYTES:
                        raise BulkUploadError(
                            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail="Workbook XML entry exceeds the safety limit.",
                            code="FILE_TOO_LARGE",
                        )
                    DefusedET.fromstring(xml_bytes)
                except BulkUploadError:
                    raise
                except Exception:
                    raise BulkUploadError(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        detail="Workbook contains unsafe or malformed XML.",
                        code="UNSAFE_XML",
                    )


def validate_file_envelope(filename: Optional[str], raw_bytes: bytes) -> None:
    """Validate extension, size, PK signature, and XML/zip safety."""
    if not filename or not filename.lower().endswith(".xlsx"):
        raise BulkUploadError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Only .xlsx files are supported.",
            code="INVALID_FILE_TYPE",
        )
    if not raw_bytes:
        raise BulkUploadError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Uploaded file is empty.",
            code="EMPTY_FILE",
        )
    if len(raw_bytes) > MAX_FILE_BYTES:
        raise BulkUploadError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="File size exceeds the 2 MB maximum limit.",
            code="FILE_TOO_LARGE",
        )
    if raw_bytes[:2] != b"PK":
        raise BulkUploadError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Uploaded file is not a valid .xlsx workbook.",
            code="INVALID_FILE_FORMAT",
        )
    _validate_zip_and_xml(raw_bytes)


def _parse_workbook_sync(raw_bytes: bytes, config: BulkKindConfig) -> ParseResult:
    wb_values = None
    wb_formulas = None
    try:
        wb_values = openpyxl.load_workbook(
            io.BytesIO(raw_bytes),
            read_only=True,
            data_only=True,
            keep_vba=False,
        )
        if config.sheet_name not in wb_values.sheetnames:
            raise BulkUploadError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f'Expected worksheet "{config.sheet_name}" was not found.',
                code="MISSING_SHEET",
            )

        ws = wb_values[config.sheet_name]
        header_iter = ws.iter_rows(min_row=1, max_row=1, max_col=len(config.headers) + 1, values_only=True)
        first_row = next(header_iter, None)
        if not first_row:
            raise BulkUploadError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Header row is missing.",
                code="INVALID_HEADERS",
            )

        trimmed_headers = [str(v).strip() if v is not None else "" for v in first_row]
        while trimmed_headers and trimmed_headers[-1] == "":
            trimmed_headers.pop()
        if tuple(trimmed_headers) != config.headers:
            raise BulkUploadError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f'Headers do not match the expected template: {", ".join(config.headers)}.',
                code="INVALID_HEADERS",
            )

        # Read formula view on user-input columns A-D so unevaluated "=..." formulas
        # in those columns are still detected and rejected as formula injection.
        wb_formulas = openpyxl.load_workbook(
            io.BytesIO(raw_bytes),
            read_only=True,
            data_only=False,
            keep_vba=False,
        )
        ws_formulas = wb_formulas[config.sheet_name]
        formula_rows_iter = ws_formulas.iter_rows(
            min_row=2,
            max_col=4,
            values_only=True,
        )

        rows: List[ParsedRow] = []
        blank_skipped = 0
        for row_num, values in enumerate(
            ws.iter_rows(min_row=2, max_col=len(config.headers), values_only=True),
            start=2,
        ):
            if row_num > MAX_PHYSICAL_ROWS_SCAN:
                break

            formula_vals = next(formula_rows_iter, (None, None, None, None))
            raw_cells = list(values) + [None] * (len(config.headers) - len(values))

            # If a user-input cell (A-D) contains an unevaluated formula ("=..."), surface it.
            merged_cells = list(raw_cells)
            for idx in range(4):
                f_val = formula_vals[idx] if idx < len(formula_vals) else None
                if isinstance(f_val, str) and f_val.lstrip().startswith("="):
                    merged_cells[idx] = f_val

            name_text = _cell_to_text(merged_cells[0])
            email_text = _cell_to_text(merged_cells[1])
            emp_text, emp_was_numeric = _employee_id_to_text(merged_cells[2])
            loc_text = _cell_to_text(merged_cells[3])
            tz_text = _cell_to_text(merged_cells[4])

            if not any((name_text, email_text, emp_text, loc_text, tz_text)):
                blank_skipped += 1
                continue

            if len(rows) >= MAX_DATA_ROWS:
                raise BulkUploadError(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"File exceeds the maximum of {MAX_DATA_ROWS} data rows.",
                    code="TOO_MANY_ROWS",
                )

            rows.append(
                ParsedRow(
                    row_number=row_num,
                    name=name_text,
                    email=email_text,
                    employee_id=emp_text,
                    location=loc_text,
                    timezone=tz_text,
                    employee_id_was_numeric=emp_was_numeric,
                )
            )

        return ParseResult(rows=rows, blank_skipped=blank_skipped)
    except BulkUploadError:
        raise
    except Exception:
        raise BulkUploadError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Could not read the uploaded .xlsx workbook.",
            code="INVALID_FILE_FORMAT",
        )
    finally:
        if wb_values is not None:
            wb_values.close()
        if wb_formulas is not None:
            wb_formulas.close()


async def parse_workbook(filename: Optional[str], raw_bytes: bytes, config: BulkKindConfig) -> ParseResult:
    """Validate file envelope and parse rows in a worker thread."""
    validate_file_envelope(filename, raw_bytes)
    return await run_in_threadpool(_parse_workbook_sync, raw_bytes, config)
