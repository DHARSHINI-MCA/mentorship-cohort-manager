"""Bulk nomination upload routes for trainees and mentors."""
from fastapi import APIRouter, Depends, File, UploadFile
from fastapi.responses import Response
from motor.motor_asyncio import AsyncIOMotorDatabase
from pydantic import BaseModel

from app.core.db import get_database
from app.services.bulk_upload.config import require_bulk_upload_user
from app.services.bulk_upload.service import BulkUploadService

router = APIRouter(prefix="/nominations/bulk/{kind}", tags=["Bulk Nominations"])

XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class BulkConfirmRequest(BaseModel):
    uploadId: str


@router.get("/template")
async def download_bulk_template(
    kind: str,
    current_user: dict = Depends(require_bulk_upload_user),
):
    content, filename = await BulkUploadService.get_template(kind)
    return Response(
        content=content,
        media_type=XLSX_MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/preview")
async def preview_bulk_upload(
    kind: str,
    file: UploadFile = File(...),
    db: AsyncIOMotorDatabase = Depends(get_database),
    current_user: dict = Depends(require_bulk_upload_user),
):
    return await BulkUploadService.preview(db, kind, file, current_user)


@router.post("/confirm")
async def confirm_bulk_upload(
    kind: str,
    body: BulkConfirmRequest,
    db: AsyncIOMotorDatabase = Depends(get_database),
    current_user: dict = Depends(require_bulk_upload_user),
):
    return await BulkUploadService.confirm(db, kind, body.uploadId, current_user)


@router.get("/uploads/{upload_id}/error-report")
async def download_bulk_error_report(
    kind: str,
    upload_id: str,
    db: AsyncIOMotorDatabase = Depends(get_database),
    current_user: dict = Depends(require_bulk_upload_user),
):
    content, filename = await BulkUploadService.get_error_report(
        db, kind, upload_id, current_user
    )
    return Response(
        content=content,
        media_type=XLSX_MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
