"""Configuration and shared error types for bulk nominee uploads."""
from dataclasses import dataclass
from typing import Dict, Optional, Tuple, Type

from fastapi import HTTPException, status
from pydantic import BaseModel

from app.core.deps import require_nominator
from app.schemas.nominees import MentorNomineeCreate, TraineeNomineeCreate

MAX_FILE_BYTES = 2 * 1024 * 1024  # 2 MB
MAX_UNCOMPRESSED_BYTES = 20 * 1024 * 1024  # 20 MB
MAX_ZIP_ENTRIES = 200
MAX_DATA_ROWS = 500
PREVIEW_TTL_HOURS = 1

FORMULA_PREFIXES = ("=", "+", "-", "@")

# Single place to configure bulk upload access (admin + nominator).
BULK_UPLOAD_ROLES = ["admin", "nominator"]
require_bulk_upload_user = require_nominator

EXAMPLE_EMAILS = {
    "example.trainee@mphasis.com",
    "example.mentor@mphasis.com",
}


class BulkUploadError(Exception):
    """Structured error supporting optional extra fields alongside {detail, code}."""

    def __init__(
        self,
        status_code: int,
        detail: str,
        code: str,
        extra: Optional[dict] = None,
    ) -> None:
        self.status_code = status_code
        self.detail = detail
        self.code = code
        self.extra = extra or {}
        super().__init__(detail)


@dataclass(frozen=True)
class BulkKindConfig:
    url_kind: str
    nominee_kind: str
    sheet_name: str
    collection: str
    schema: Type[BaseModel]
    location_required: bool
    headers: Tuple[str, ...]
    example_row: Tuple[str, str, str, str]
    template_filename: str


BULK_KINDS: Dict[str, BulkKindConfig] = {
    "trainees": BulkKindConfig(
        url_kind="trainees",
        nominee_kind="trainee",
        sheet_name="Trainees",
        collection="trainees",
        schema=TraineeNomineeCreate,
        location_required=True,
        headers=(
            "Full Name *",
            "Email *",
            "Employee ID *",
            "Location *",
            "Time Zone (auto)",
        ),
        example_row=(
            "Example Trainee (Replace or Delete)",
            "example.trainee@mphasis.com",
            "1000001",
            "Pune, India",
        ),
        template_filename="trainees_bulk_upload_template.xlsx",
    ),
    "mentors": BulkKindConfig(
        url_kind="mentors",
        nominee_kind="mentor",
        sheet_name="Mentors",
        collection="mentors",
        schema=MentorNomineeCreate,
        location_required=False,
        headers=(
            "Full Name *",
            "Email *",
            "Employee ID *",
            "Location",
            "Time Zone (auto)",
        ),
        example_row=(
            "Example Mentor (Replace or Delete)",
            "example.mentor@mphasis.com",
            "1000002",
            "Bengaluru, India",
        ),
        template_filename="mentors_bulk_upload_template.xlsx",
    ),
}


def get_bulk_config(kind: str) -> BulkKindConfig:
    cfg = BULK_KINDS.get(kind)
    if cfg is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Unsupported bulk upload type: {kind}",
            headers={"code": "NOT_FOUND"},
        )
    return cfg
