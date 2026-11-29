"""Per-row and batch validation for bulk nominee uploads."""
import re
from typing import Dict, List, Optional

from motor.motor_asyncio import AsyncIOMotorDatabase
from pydantic import EmailStr, TypeAdapter, ValidationError

from app.core.locations import get_timezone
from app.schemas.identity_validation import (
    validate_employee_id_format,
    validate_mphasis_email_format,
)
from app.services.bulk_upload.config import (
    BulkKindConfig,
    EXAMPLE_EMAILS,
    FORMULA_PREFIXES,
)
from app.services.bulk_upload.parser import ParsedRow
from app.services.identity_service import find_identity_conflicts

_EMAIL_ADAPTER = TypeAdapter(EmailStr)


def _err(field: str, code: str, message: str) -> dict:
    return {"field": field, "code": code, "message": message}


def _starts_with_formula(value: str) -> bool:
    return bool(value) and value.lstrip().startswith(FORMULA_PREFIXES)


def _validate_row_fields(row: ParsedRow, config: BulkKindConfig) -> dict:
    errors: List[dict] = []

    raw_fields = (
        ("name", row.name),
        ("email", row.email),
        ("employeeId", row.employee_id),
        ("location", row.location),
        ("timezone", row.timezone),
    )
    formula_fields = set()
    for field_name, val in raw_fields:
        if _starts_with_formula(val):
            formula_fields.add(field_name)
            errors.append(_err(field_name, "FORMULA_INJECTION", "Cell cannot start with =, +, -, or @"))

    # Name
    name = row.name.strip()
    if "name" not in formula_fields:
        if not name:
            errors.append(_err("name", "REQUIRED", "Full Name is required"))
        elif len(name) > 100:
            errors.append(_err("name", "MAX_LENGTH", "Full Name must be 100 characters or fewer"))

    # Email
    email_norm = row.email.strip().lower()
    if "email" not in formula_fields:
        if not email_norm:
            errors.append(_err("email", "REQUIRED", "Email is required"))
        elif email_norm in EXAMPLE_EMAILS:
            errors.append(
                _err("email", "EXAMPLE_ROW", "Example row must be replaced or deleted before importing")
            )
        else:
            try:
                validate_mphasis_email_format(email_norm)
                _EMAIL_ADAPTER.validate_python(email_norm)
            except ValueError as exc:
                errors.append(_err("email", "INVALID_EMAIL", str(exc)))
            except ValidationError:
                errors.append(_err("email", "INVALID_EMAIL", "Enter a valid @mphasis.com email address"))

    # Employee ID
    emp_id = row.employee_id.strip()
    if "employeeId" not in formula_fields:
        if not emp_id:
            errors.append(_err("employeeId", "REQUIRED", "Employee ID is required"))
        elif row.employee_id_was_numeric and re.fullmatch(r"\d{1,6}", emp_id):
            errors.append(
                _err(
                    "employeeId",
                    "EMPLOYEE_ID_LEADING_ZEROS",
                    "Employee ID must be 7 digits; Excel may have dropped leading zeros. Format the cell as Text and re-enter it.",
                )
            )
        else:
            try:
                emp_id = validate_employee_id_format(emp_id)
            except ValueError as exc:
                errors.append(_err("employeeId", "INVALID_EMPLOYEE_ID", str(exc)))

    # Location and derived Time Zone
    location_val: Optional[str] = row.location.strip() or None
    uploaded_tz = row.timezone.strip()
    resolved_tz: Optional[str] = None

    if "location" not in formula_fields:
        if config.location_required and not location_val:
            errors.append(_err("location", "REQUIRED", "Location is required"))
        elif location_val:
            derived_tz = get_timezone(location_val)
            if derived_tz is None:
                errors.append(
                    _err("location", "INVALID_LOCATION", f'Location "{location_val}" is not in the supported list')
                )
            else:
                resolved_tz = derived_tz
                if "timezone" not in formula_fields and uploaded_tz and uploaded_tz != derived_tz:
                    errors.append(
                        _err(
                            "timezone",
                            "TIMEZONE_MISMATCH",
                            f'Time Zone "{uploaded_tz}" does not match {location_val} (expected {derived_tz})',
                        )
                    )
        else:
            # Blank location (only possible for mentors)
            location_val = None
            if "timezone" not in formula_fields and uploaded_tz:
                errors.append(
                    _err(
                        "timezone",
                        "TIMEZONE_WITHOUT_LOCATION",
                        "Time Zone cannot be provided when Location is blank",
                    )
                )

    return {
        "rowNumber": row.row_number,
        "name": name,
        "email": email_norm if email_norm else "",
        "employeeId": emp_id,
        "location": location_val,
        "timezone": resolved_tz if location_val and resolved_tz else (uploaded_tz or None if not location_val and uploaded_tz else None),
        "errors": errors,
    }


def apply_duplicate_checks(
    staged_rows: List[dict],
    conflicting_emails: set[str],
    conflicting_ids: set[str],
    *,
    preserve_existing_errors: bool = True,
) -> List[dict]:
    """Apply in-file and database duplicate checks onto staged rows."""
    seen_emails: Dict[str, int] = {}
    seen_ids: Dict[str, int] = {}
    output: List[dict] = []

    for row in staged_rows:
        errors = list(row.get("errors", [])) if preserve_existing_errors else []
        # Strip prior duplicate errors if recomputing on confirm
        if not preserve_existing_errors:
            errors = [
                e for e in row.get("errors", [])
                if e.get("code") not in ("DUPLICATE_IN_FILE", "EMAIL_EXISTS", "EMPLOYEE_ID_EXISTS")
            ]

        row_num = row["rowNumber"]
        email_key = (row.get("email") or "").strip().casefold()
        emp_key = (row.get("employeeId") or "").strip().casefold()

        if email_key and email_key not in EXAMPLE_EMAILS:
            if email_key in seen_emails:
                errors.append(
                    _err(
                        "email",
                        "DUPLICATE_IN_FILE",
                        f"Duplicate email of row {seen_emails[email_key]}",
                    )
                )
            else:
                seen_emails[email_key] = row_num
                if email_key in conflicting_emails:
                    errors.append(
                        _err("email", "EMAIL_EXISTS", "This email is already used by another person")
                    )

        if emp_key:
            if emp_key in seen_ids:
                errors.append(
                    _err(
                        "employeeId",
                        "DUPLICATE_IN_FILE",
                        f"Duplicate employee ID of row {seen_ids[emp_key]}",
                    )
                )
            else:
                seen_ids[emp_key] = row_num
                if emp_key in conflicting_ids:
                    errors.append(
                        _err("employeeId", "EMPLOYEE_ID_EXISTS", "This employee ID is already used by another person")
                    )

        status_val = "valid" if not errors else "invalid"
        output.append({
            "rowNumber": row_num,
            "name": row["name"],
            "email": row["email"],
            "employeeId": row["employeeId"],
            "location": row["location"],
            "timezone": row["timezone"],
            "status": status_val,
            "errors": errors,
        })

    return output


async def validate_parsed_rows(
    db: AsyncIOMotorDatabase,
    config: BulkKindConfig,
    parsed_rows: List[ParsedRow],
) -> List[dict]:
    """Validate all parsed rows including one batched database conflict lookup."""
    staged = [_validate_row_fields(row, config) for row in parsed_rows]

    candidate_emails = [
        r["email"] for r in staged if r["email"] and r["email"].casefold() not in EXAMPLE_EMAILS
    ]
    candidate_ids = [r["employeeId"] for r in staged if r["employeeId"]]

    conflicting_emails, conflicting_ids = await find_identity_conflicts(
        db, candidate_emails, candidate_ids
    )
    return apply_duplicate_checks(staged, conflicting_emails, conflicting_ids)


async def revalidate_staged_rows(
    db: AsyncIOMotorDatabase,
    staged_rows: List[dict],
) -> List[dict]:
    """Re-run in-file and database duplicate checks against current database state."""
    candidate_emails = [
        r["email"] for r in staged_rows if r.get("email") and r["email"].casefold() not in EXAMPLE_EMAILS
    ]
    candidate_ids = [r["employeeId"] for r in staged_rows if r.get("employeeId")]

    conflicting_emails, conflicting_ids = await find_identity_conflicts(
        db, candidate_emails, candidate_ids
    )
    return apply_duplicate_checks(
        staged_rows,
        conflicting_emails,
        conflicting_ids,
        preserve_existing_errors=False,
    )
