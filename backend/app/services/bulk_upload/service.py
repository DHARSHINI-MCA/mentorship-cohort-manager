"""Orchestration service for bulk nominee template, preview, confirm, and error reports."""
import hashlib
from datetime import datetime, timedelta, timezone
from typing import Tuple

from bson import ObjectId
from fastapi import HTTPException, UploadFile, status
from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo import ReturnDocument
from starlette.concurrency import run_in_threadpool

from app.services.bulk_upload.config import (
    BulkUploadError,
    MAX_FILE_BYTES,
    PREVIEW_TTL_HOURS,
    get_bulk_config,
)
from app.services.bulk_upload.error_report import build_error_report_bytes
from app.services.bulk_upload.parser import parse_workbook
from app.services.bulk_upload.template import build_template_bytes
from app.services.bulk_upload.validator import revalidate_staged_rows, validate_parsed_rows
from app.services.identity_service import (
    backfill_existing_person_identity_claims,
    claim_person_identities_bulk,
    release_person_identities_bulk,
)
from app.services.nomination_service import NominationService


def _summarize_rows(rows: list[dict], blank_skipped: int) -> dict:
    total = len(rows)
    valid = sum(1 for r in rows if r.get("status") == "valid")
    return {
        "total": total,
        "valid": valid,
        "invalid": total - valid,
        "blankSkipped": blank_skipped,
    }


def _format_preview(
    upload_id: str,
    file_name: str,
    expires_at: datetime,
    summary: dict,
    rows: list[dict],
) -> dict:
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    return {
        "uploadId": upload_id,
        "fileName": file_name,
        "expiresAt": expires_at.isoformat(),
        "summary": summary,
        "rows": rows,
    }


class BulkUploadService:
    @staticmethod
    async def get_template(kind: str) -> Tuple[bytes, str]:
        config = get_bulk_config(kind)
        content = await run_in_threadpool(build_template_bytes, config)
        return content, config.template_filename

    @staticmethod
    async def preview(
        db: AsyncIOMotorDatabase,
        kind: str,
        file: UploadFile,
        user: dict,
    ) -> dict:
        config = get_bulk_config(kind)
        raw_bytes = await file.read(MAX_FILE_BYTES + 1)
        parse_result = await parse_workbook(file.filename, raw_bytes, config)
        validated_rows = await validate_parsed_rows(db, config, parse_result.rows)

        summary = _summarize_rows(validated_rows, parse_result.blank_skipped)
        now = datetime.now(timezone.utc)
        expires_at = now + timedelta(hours=PREVIEW_TTL_HOURS)
        file_name = file.filename or "upload.xlsx"

        upload_doc = {
            "kind": config.url_kind,
            "uploadedBy": user["id"],
            "uploadedByRole": user.get("role"),
            "fileName": file_name,
            "fileSha256": hashlib.sha256(raw_bytes).hexdigest(),
            "sizeBytes": len(raw_bytes),
            "status": "previewed",
            "counts": summary,
            "rows": validated_rows,
            "createdIds": [],
            "createdAt": now,
            "expiresAt": expires_at,
            "confirmedAt": None,
        }
        res = await db.bulkUploads.insert_one(upload_doc)
        return _format_preview(str(res.inserted_id), file_name, expires_at, summary, validated_rows)

    @staticmethod
    async def confirm(
        db: AsyncIOMotorDatabase,
        kind: str,
        upload_id: str,
        user: dict,
    ) -> dict:
        config = get_bulk_config(kind)
        try:
            oid = ObjectId(upload_id)
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Bulk upload not found.",
                headers={"code": "NOT_FOUND"},
            )

        upload = await db.bulkUploads.find_one_and_update(
            {
                "_id": oid,
                "kind": config.url_kind,
                "uploadedBy": user["id"],
                "status": "previewed",
            },
            {"$set": {"status": "processing"}},
            return_document=ReturnDocument.AFTER,
        )

        if upload is None:
            existing = await db.bulkUploads.find_one(
                {"_id": oid, "kind": config.url_kind, "uploadedBy": user["id"]},
                {"status": 1},
            )
            if existing is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="This bulk upload has already been processed.",
                    headers={"code": "BULK_ALREADY_PROCESSED"},
                )
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Bulk upload not found.",
                headers={"code": "NOT_FOUND"},
            )

        expires_at = upload.get("expiresAt")
        if expires_at is not None:
            exp_aware = expires_at if expires_at.tzinfo else expires_at.replace(tzinfo=timezone.utc)
            if exp_aware < datetime.now(timezone.utc):
                await db.bulkUploads.update_one({"_id": oid}, {"$set": {"status": "expired"}})
                raise HTTPException(
                    status_code=status.HTTP_410_GONE,
                    detail="This upload preview has expired. Please upload the file again.",
                    headers={"code": "UPLOAD_EXPIRED"},
                )

        staged_rows = upload.get("rows", [])
        prior_valid_rows = {r["rowNumber"] for r in staged_rows if r.get("status") == "valid"}
        if not prior_valid_rows:
            await db.bulkUploads.update_one({"_id": oid}, {"$set": {"status": "previewed"}})
            raise BulkUploadError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="There are no valid rows to import.",
                code="NO_VALID_ROWS",
            )

        refreshed_rows = await revalidate_staged_rows(db, staged_rows)
        became_invalid = any(
            r["rowNumber"] in prior_valid_rows and r.get("status") != "valid"
            for r in refreshed_rows
        )
        blank_skipped = (upload.get("counts") or {}).get("blankSkipped", 0)
        if became_invalid:
            refreshed_summary = _summarize_rows(refreshed_rows, blank_skipped)
            await db.bulkUploads.update_one(
                {"_id": oid},
                {"$set": {"status": "previewed", "rows": refreshed_rows, "counts": refreshed_summary}},
            )
            raise BulkUploadError(
                status_code=status.HTTP_409_CONFLICT,
                detail="Some rows are no longer valid because matching records were added after preview.",
                code="BULK_REVALIDATION_FAILED",
                extra={
                    "preview": _format_preview(
                        upload_id,
                        upload.get("fileName", "upload.xlsx"),
                        expires_at or datetime.now(timezone.utc),
                        refreshed_summary,
                        refreshed_rows,
                    )
                },
            )

        valid_rows = [r for r in refreshed_rows if r.get("status") == "valid"]
        skipped_count = len(refreshed_rows) - len(valid_rows)

        now = datetime.now(timezone.utc)
        docs = []
        claim_items = []
        for row in valid_rows:
            nominee_oid = ObjectId()
            payload = config.schema(
                name=row["name"],
                email=row["email"],
                employeeId=row["employeeId"],
                location=row.get("location"),
                timezone=row.get("timezone"),
            )
            doc = NominationService._build_nominee_doc(
                config.nominee_kind,
                payload,
                user,
                cohort_id=None,
                profile_id=nominee_oid,
                now=now,
                bulk_upload_id=upload_id,
            )
            docs.append(doc)
            claim_items.append({
                "owner_type": config.nominee_kind,
                "owner_id": str(nominee_oid),
                "email": doc["email"],
                "employee_id": doc["employeeId"],
            })

        owner_ids = [item["owner_id"] for item in claim_items]
        try:
            await backfill_existing_person_identity_claims(db)
            await claim_person_identities_bulk(db, claim_items)
            await db[config.collection].insert_many(docs)
        except HTTPException as exc:
            await db[config.collection].delete_many({"bulkUploadId": upload_id})
            await release_person_identities_bulk(db, owner_ids)
            await db.bulkUploads.update_one(
                {"_id": oid},
                {"$set": {"status": "failed", "error": exc.detail}},
            )
            raise
        except Exception as exc:
            await db[config.collection].delete_many({"bulkUploadId": upload_id})
            await release_person_identities_bulk(db, owner_ids)
            await db.bulkUploads.update_one(
                {"_id": oid},
                {"$set": {"status": "failed", "error": str(exc)}},
            )
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Bulk import failed and partial changes were rolled back.",
                headers={"code": "BULK_IMPORT_FAILED"},
            )

        created_ids = [str(d["_id"]) for d in docs]
        confirmed_at = datetime.now(timezone.utc)
        await db.bulkUploads.update_one(
            {"_id": oid},
            {
                "$set": {
                    "status": "confirmed",
                    "createdIds": created_ids,
                    "confirmedAt": confirmed_at,
                }
            },
        )
        return {
            "imported": len(created_ids),
            "skipped": skipped_count,
            "uploadId": upload_id,
        }

    @staticmethod
    async def get_error_report(
        db: AsyncIOMotorDatabase,
        kind: str,
        upload_id: str,
        user: dict,
    ) -> Tuple[bytes, str]:
        config = get_bulk_config(kind)
        try:
            oid = ObjectId(upload_id)
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Bulk upload not found.",
                headers={"code": "NOT_FOUND"},
            )

        upload = await db.bulkUploads.find_one(
            {"_id": oid, "kind": config.url_kind, "uploadedBy": user["id"]}
        )
        if not upload:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Bulk upload not found.",
                headers={"code": "NOT_FOUND"},
            )

        content = await run_in_threadpool(
            build_error_report_bytes, config, upload.get("rows", [])
        )
        return content, f"{config.url_kind}_error_report_{upload_id}.xlsx"
