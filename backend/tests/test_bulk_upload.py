"""Tests for bulk trainee and mentor Excel upload (templates, validation, preview, confirm, error reports)."""
import io
import json
import re
from pathlib import Path
from unittest.mock import AsyncMock, patch

import openpyxl
import pytest
from bson import ObjectId

from app.core.locations import CITIES, all_location_labels, get_timezone, location_label
from app.core.security import create_access_token, get_password_hash


def _make_xlsx(sheet_name: str, headers: list[str], rows: list[list], extra_sheets: dict | None = None) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet_name
    ws.append(headers)
    for row in rows:
        ws.append(row)
    if extra_sheets:
        for name, srows in extra_sheets.items():
            ews = wb.create_sheet(title=name)
            for r in srows:
                ews.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


TRAINEE_HEADERS = ["Full Name *", "Email *", "Employee ID *", "Location *", "Time Zone (auto)"]
MENTOR_HEADERS = ["Full Name *", "Email *", "Employee ID *", "Location", "Time Zone (auto)"]


@pytest.fixture
async def ensure_claim_index(test_db):
    await test_db.personIdentityClaims.create_index([("claim", 1)], unique=True)
    await test_db.personIdentityClaims.create_index([("ownerType", 1), ("ownerId", 1)])


@pytest.fixture
async def second_admin_headers(test_db):
    res = await test_db.users.insert_one({
        "name": "Second Admin",
        "email": "admin2@mphasis.com",
        "passwordHash": get_password_hash("Admin@123"),
        "role": "admin",
        "isActive": True,
    })
    token = create_access_token(subject=str(res.inserted_id), role="admin")
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
async def second_nominator_headers(test_db):
    res = await test_db.users.insert_one({
        "name": "Second Nominator",
        "email": "nominator2@mphasis.com",
        "passwordHash": get_password_hash("Nom@123"),
        "role": "nominator",
        "isActive": True,
    })
    token = create_access_token(subject=str(res.inserted_id), role="nominator")
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------------------
# Phase 1: Locations parity with frontend/src/data/cities.js
# ---------------------------------------------------------------------------

def test_locations_parity_with_frontend_cities_js():
    cities_js_path = (
        Path(__file__).resolve().parents[2] / "frontend" / "src" / "data" / "cities.js"
    )
    content = cities_js_path.read_text(encoding="utf-8")
    match = re.search(r"export const cities\s*=\s*(\[.*?\]);", content, re.DOTALL)
    assert match, "Could not locate `export const cities = [...]` in cities.js"

    raw_array = match.group(1)
    # Convert JS object literal to JSON for exact parsing
    json_like = re.sub(r"(\bcity\b|\bcountry\b|\btimezone\b)\s*:", r'"\1":', raw_array)
    json_like = json_like.replace("'", '"')
    json_like = re.sub(r",\s*([}\]])", r"\1", json_like)
    js_cities = json.loads(json_like)

    assert len(js_cities) == len(CITIES) == 20
    assert [(c["city"], c["country"], c["timezone"]) for c in js_cities] == [
        (c["city"], c["country"], c["timezone"]) for c in CITIES
    ]
    js_labels = [f"{c['city']}, {c['country']}" for c in js_cities]
    assert all_location_labels() == js_labels
    for item in js_cities:
        lbl = location_label(item["city"], item["country"])
        assert get_timezone(lbl) == item["timezone"]


# ---------------------------------------------------------------------------
# Phase 2: Trainee bulk upload
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_unknown_kind_returns_404(client, admin_headers):
    res = await client.get("/api/nominations/bulk/unknown/template", headers=admin_headers)
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_trainee_template_structure_and_protection(client, admin_headers):
    res = await client.get("/api/nominations/bulk/trainees/template", headers=admin_headers)
    assert res.status_code == 200
    assert "spreadsheetml" in res.headers["content-type"]

    wb = openpyxl.load_workbook(io.BytesIO(res.content), data_only=False)
    assert "Instructions" in wb.sheetnames
    assert "Trainees" in wb.sheetnames
    assert "Lists" in wb.sheetnames
    assert wb["Lists"].sheet_state == "veryHidden"

    ws = wb["Trainees"]
    assert [ws.cell(1, c).value for c in range(1, 6)] == TRAINEE_HEADERS
    assert ws.freeze_panes == "A2"
    assert ws.protection.sheet is True
    assert ws.column_dimensions["C"].number_format == "@"
    assert ws.cell(2, 3).number_format == "@"

    # Rows 2..501: A-D unlocked, E locked with VLOOKUP formula
    assert ws.cell(2, 1).protection.locked is False
    assert ws.cell(2, 4).protection.locked is False
    assert ws.cell(2, 5).protection.locked is True
    assert str(ws.cell(2, 5).value).startswith("=IFERROR(VLOOKUP(D2,Lists!$A:$B,2,FALSE)")
    assert ws.cell(501, 4).protection.locked is False
    assert ws.cell(501, 5).protection.locked is True

    # Data validation on column D pointing at Lists
    dvs = list(ws.data_validations.dataValidation)
    assert len(dvs) == 1
    assert dvs[0].type == "list"
    assert "Lists!$A$1:$A$20" in dvs[0].formula1
    assert dvs[0].allow_blank is False

    # Example row exists and is rejected if uploaded untouched
    assert ws.cell(2, 2).value == "example.trainee@mphasis.com"
    wb.close()

    preview = await client.post(
        "/api/nominations/bulk/trainees/preview",
        files={"file": ("template.xlsx", res.content, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        headers=admin_headers,
    )
    assert preview.status_code == 200
    body = preview.json()
    assert body["summary"]["total"] == 1
    assert body["summary"]["invalid"] == 1
    assert body["summary"]["valid"] == 0
    assert body["rows"][0]["errors"][0]["code"] == "EXAMPLE_ROW"


@pytest.mark.asyncio
async def test_file_level_rejections(client, admin_headers):
    # Wrong extension
    res = await client.post(
        "/api/nominations/bulk/trainees/preview",
        files={"file": ("trainees.csv", b"a,b,c\n", "text/csv")},
        headers=admin_headers,
    )
    assert res.status_code == 422
    assert res.json()["code"] == "INVALID_FILE_TYPE"

    # Wrong magic bytes with .xlsx extension
    res = await client.post(
        "/api/nominations/bulk/trainees/preview",
        files={"file": ("fake.xlsx", b"not-a-zip-file", "application/octet-stream")},
        headers=admin_headers,
    )
    assert res.status_code == 422
    assert res.json()["code"] == "INVALID_FILE_FORMAT"

    # Missing expected sheet
    wrong_sheet = _make_xlsx("Sheet1", TRAINEE_HEADERS, [])
    res = await client.post(
        "/api/nominations/bulk/trainees/preview",
        files={"file": ("bad_sheet.xlsx", wrong_sheet, "application/octet-stream")},
        headers=admin_headers,
    )
    assert res.status_code == 422
    assert res.json()["code"] == "MISSING_SHEET"

    # Bad headers
    bad_headers = _make_xlsx("Trainees", ["Name", "Email", "ID", "Location", "TZ"], [])
    res = await client.post(
        "/api/nominations/bulk/trainees/preview",
        files={"file": ("bad_headers.xlsx", bad_headers, "application/octet-stream")},
        headers=admin_headers,
    )
    assert res.status_code == 422
    assert res.json()["code"] == "INVALID_HEADERS"

    # > 500 data rows
    too_many_rows = [
        [f"User {i}", f"user{i}@mphasis.com", f"{1000000 + i}", "Pune, India", "Asia/Kolkata"]
        for i in range(501)
    ]
    over_limit = _make_xlsx("Trainees", TRAINEE_HEADERS, too_many_rows)
    res = await client.post(
        "/api/nominations/bulk/trainees/preview",
        files={"file": ("too_many.xlsx", over_limit, "application/octet-stream")},
        headers=admin_headers,
    )
    assert res.status_code == 422
    assert res.json()["code"] == "TOO_MANY_ROWS"


@pytest.mark.asyncio
async def test_xml_bomb_rejected(client, admin_headers):
    import zipfile

    base_xlsx = _make_xlsx("Trainees", TRAINEE_HEADERS, [["A", "a@mphasis.com", "1234567", "Pune, India", ""]])
    in_buf = io.BytesIO(base_xlsx)
    out_buf = io.BytesIO()
    with zipfile.ZipFile(in_buf, "r") as zin, zipfile.ZipFile(out_buf, "w") as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "[Content_Types].xml":
                data = b'<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol">]><Types/>'
            zout.writestr(item, data)

    res = await client.post(
        "/api/nominations/bulk/trainees/preview",
        files={"file": ("bomb.xlsx", out_buf.getvalue(), "application/octet-stream")},
        headers=admin_headers,
    )
    assert res.status_code == 422
    assert res.json()["code"] == "UNSAFE_XML"


@pytest.mark.asyncio
async def test_trainee_row_validations_blank_rows_and_error_report(client, admin_headers, test_db):
    # Pre-seed a mentor in DB to verify cross-collection DB duplicate check
    await test_db.mentors.insert_one({
        "name": "Existing Mentor",
        "email": "existing.mentor@mphasis.com",
        "employeeId": "7777777",
        "cohortId": None,
        "cohortIds": [],
    })

    rows = [
        # Row 2: Valid with empty timezone (derived server-side) and leading-zero string ID
        ["Alice One", "alice.one@mphasis.com", "0123456", "Pune, India", ""],
        # Row 3: Fully blank row (skipped & counted)
        [None, None, None, None, ""],
        # Row 4: Numeric employee ID with lost leading zeros (< 7 digits as int)
        ["Bob Two", "bob.two@mphasis.com", 12345, "Boston, USA", "America/New_York"],
        # Row 5: Formula injection in name + bad email
        ["=CMD|'/C calc'!A0", "bad@gmail.com", "2345678", "Pune, India", ""],
        # Row 6: Formula injection via '+' in email
        ["Carl Plus", "+carl@mphasis.com", "3456789", "Pune, India", ""],
        # Row 7: In-file duplicate email (case-insensitive) & duplicate employeeId of Row 2
        ["Alice Dup", "ALICE.ONE@mphasis.com", "0123456", "Chennai, India", ""],
        # Row 8: DB duplicate against existing mentor email & employeeId
        ["DB Dup", "existing.mentor@mphasis.com", "7777777", "Mumbai, India", ""],
        # Row 9: Mismatched uploaded timezone
        ["Tz Mismatch", "tz.mismatch@mphasis.com", "4567890", "Pune, India", "America/New_York"],
        # Row 10: Valid USA city
        ["Dana USA", "dana.usa@mphasis.com", "5678901", "Seattle, USA", ""],
    ]
    xlsx = _make_xlsx("Trainees", TRAINEE_HEADERS, rows)

    res = await client.post(
        "/api/nominations/bulk/trainees/preview",
        files={"file": ("trainees.xlsx", xlsx, "application/octet-stream")},
        headers=admin_headers,
    )
    assert res.status_code == 200, res.text
    data = res.json()

    assert data["summary"] == {"total": 8, "valid": 2, "invalid": 6, "blankSkipped": 1}
    # Preview must NOT write to trainees/mentors/claims
    assert await test_db.trainees.count_documents({}) == 0
    assert await test_db.personIdentityClaims.count_documents({}) == 0

    by_row = {r["rowNumber"]: r for r in data["rows"]}
    assert by_row[2]["status"] == "valid"
    assert by_row[2]["employeeId"] == "0123456"
    assert by_row[2]["timezone"] == "Asia/Kolkata"

    assert by_row[4]["status"] == "invalid"
    assert any(e["code"] == "EMPLOYEE_ID_LEADING_ZEROS" for e in by_row[4]["errors"])

    assert by_row[5]["status"] == "invalid"
    assert any(e["code"] == "FORMULA_INJECTION" and e["field"] == "name" for e in by_row[5]["errors"])
    assert any(e["code"] == "INVALID_EMAIL" for e in by_row[5]["errors"])

    assert by_row[6]["status"] == "invalid"
    assert any(e["code"] == "FORMULA_INJECTION" and e["field"] == "email" for e in by_row[6]["errors"])

    assert by_row[7]["status"] == "invalid"
    dup_msgs = " ".join(e["message"].lower() for e in by_row[7]["errors"])
    assert "duplicate" in dup_msgs and "row 2" in dup_msgs

    assert by_row[8]["status"] == "invalid"
    assert {e["code"] for e in by_row[8]["errors"]} == {"EMAIL_EXISTS", "EMPLOYEE_ID_EXISTS"}

    assert by_row[9]["status"] == "invalid"
    assert any(e["code"] == "TIMEZONE_MISMATCH" and "Asia/Kolkata" in e["message"] for e in by_row[9]["errors"])

    assert by_row[10]["status"] == "valid"
    assert by_row[10]["timezone"] == "America/Los_Angeles"

    # Download error report and verify neutralization & row filtering
    rep = await client.get(
        f"/api/nominations/bulk/trainees/uploads/{data['uploadId']}/error-report",
        headers=admin_headers,
    )
    assert rep.status_code == 200
    rep_wb = openpyxl.load_workbook(io.BytesIO(rep.content))
    rep_ws = rep_wb["Errors"]
    assert [rep_ws.cell(1, c).value for c in range(1, 8)] == ["Row #", *TRAINEE_HEADERS, "Errors"]
    # 6 invalid rows -> rows 2..7
    assert rep_ws.max_row == 7
    row_nums = [rep_ws.cell(r, 1).value for r in range(2, 8)]
    assert row_nums == [4, 5, 6, 7, 8, 9]
    # Formula-injection cells must be neutralized with leading '
    assert str(rep_ws.cell(3, 2).value).startswith("'=")
    assert str(rep_ws.cell(4, 3).value).startswith("'+")
    rep_wb.close()


@pytest.mark.asyncio
async def test_trainee_confirm_double_confirm_and_cohort_allocation(
    client, admin_headers, admin_user, test_db, ensure_claim_index
):
    rows = [
        ["Valid Trainee", "valid.trainee@mphasis.com", "1111111", "Pune, India", "Asia/Kolkata"],
        ["Invalid Trainee", "bad@gmail.com", "2222222", "Pune, India", ""],
    ]
    xlsx = _make_xlsx("Trainees", TRAINEE_HEADERS, rows)

    preview = await client.post(
        "/api/nominations/bulk/trainees/preview",
        files={"file": ("trainees.xlsx", xlsx, "application/octet-stream")},
        headers=admin_headers,
    )
    assert preview.status_code == 200
    upload_id = preview.json()["uploadId"]

    confirm = await client.post(
        "/api/nominations/bulk/trainees/confirm",
        json={"uploadId": upload_id},
        headers=admin_headers,
    )
    assert confirm.status_code == 200, confirm.text
    assert confirm.json() == {"imported": 1, "skipped": 1, "uploadId": upload_id}

    # Verify inserted trainee document matches single-nomination shape
    doc = await test_db.trainees.find_one({"email": "valid.trainee@mphasis.com"})
    assert doc is not None
    assert doc["cohortId"] is None
    assert doc["mentorId"] is None
    assert doc["nominatedBy"] == admin_user["id"]
    assert doc["department"] == ""
    assert doc["skills"] == []
    assert doc["experience"] is None
    assert doc["timezone"] == "Asia/Kolkata"
    assert doc["bulkUploadId"] == upload_id

    # Double confirm -> 409
    again = await client.post(
        "/api/nominations/bulk/trainees/confirm",
        json={"uploadId": upload_id},
        headers=admin_headers,
    )
    assert again.status_code == 409
    assert again.json()["code"] == "BULK_ALREADY_PROCESSED"

    # Existing allocate endpoint works on the bulk-imported trainee
    cohort_res = await client.post(
        "/api/cohorts",
        json={"name": "Bulk Cohort", "startDate": "2026-06-01", "endDate": "2026-06-30"},
        headers=admin_headers,
    )
    assert cohort_res.status_code == 200
    cohort_id = cohort_res.json()["id"]

    alloc_res = await client.post(
        f"/api/cohorts/{cohort_id}/trainees/allocate",
        json={"ids": [str(doc["_id"])]},
        headers=admin_headers,
    )
    assert alloc_res.status_code == 200
    assert alloc_res.json()["allocated"] == 1


@pytest.mark.asyncio
async def test_trainee_conflict_between_preview_and_confirm_returns_409(
    client, admin_headers, nominator_headers, test_db, ensure_claim_index
):
    rows = [
        ["Race Trainee", "race.trainee@mphasis.com", "3333333", "Pune, India", ""],
    ]
    xlsx = _make_xlsx("Trainees", TRAINEE_HEADERS, rows)

    preview = await client.post(
        "/api/nominations/bulk/trainees/preview",
        files={"file": ("race.xlsx", xlsx, "application/octet-stream")},
        headers=admin_headers,
    )
    assert preview.status_code == 200
    upload_id = preview.json()["uploadId"]

    # Someone else nominates the same email before confirm
    single = await client.post(
        "/api/nominations/trainees",
        json={
            "name": "First Winner",
            "email": "race.trainee@mphasis.com",
            "employeeId": "4444444",
            "location": "Pune, India",
            "timezone": "Asia/Kolkata",
        },
        headers=nominator_headers,
    )
    assert single.status_code == 200

    confirm = await client.post(
        "/api/nominations/bulk/trainees/confirm",
        json={"uploadId": upload_id},
        headers=admin_headers,
    )
    assert confirm.status_code == 409
    body = confirm.json()
    assert body["code"] == "BULK_REVALIDATION_FAILED"
    assert body["preview"]["summary"]["invalid"] == 1
    assert body["preview"]["summary"]["valid"] == 0
    # Nothing extra was written
    assert await test_db.trainees.count_documents({}) == 1


@pytest.mark.asyncio
async def test_trainee_forced_insert_failure_rolls_back_docs_and_claims(
    client, admin_headers, test_db, ensure_claim_index
):
    rows = [
        ["Rollback One", "rb1@mphasis.com", "5555551", "Pune, India", ""],
        ["Rollback Two", "rb2@mphasis.com", "5555552", "Delhi, India", ""],
    ]
    xlsx = _make_xlsx("Trainees", TRAINEE_HEADERS, rows)

    preview = await client.post(
        "/api/nominations/bulk/trainees/preview",
        files={"file": ("rb.xlsx", xlsx, "application/octet-stream")},
        headers=admin_headers,
    )
    assert preview.status_code == 200
    upload_id = preview.json()["uploadId"]

    with patch.object(
        test_db.trainees.__class__,
        "insert_many",
        new=AsyncMock(side_effect=RuntimeError("Simulated Mongo failure")),
    ):
        confirm = await client.post(
            "/api/nominations/bulk/trainees/confirm",
            json={"uploadId": upload_id},
            headers=admin_headers,
        )
    assert confirm.status_code == 500
    assert confirm.json()["code"] == "BULK_IMPORT_FAILED"
    assert await test_db.trainees.count_documents({}) == 0
    assert await test_db.personIdentityClaims.count_documents({}) == 0
    upload_doc = await test_db.bulkUploads.find_one({"_id": ObjectId(upload_id)})
    assert upload_doc["status"] == "failed"


@pytest.mark.asyncio
async def test_bulk_authorization_and_owner_scoping(
    client, admin_headers, second_admin_headers, nominator_headers, second_nominator_headers, mentor_headers
):
    # Roles other than admin/nominator (mentor) get 403 on all four bulk endpoints
    assert (await client.get("/api/nominations/bulk/trainees/template", headers=mentor_headers)).status_code == 403
    assert (await client.get("/api/nominations/bulk/mentors/template", headers=mentor_headers)).status_code == 403

    xlsx = _make_xlsx("Trainees", TRAINEE_HEADERS, [["User", "u1@mphasis.com", "6666661", "Pune, India", ""]])
    assert (
        await client.post(
            "/api/nominations/bulk/trainees/preview",
            files={"file": ("t.xlsx", xlsx, "application/octet-stream")},
            headers=mentor_headers,
        )
    ).status_code == 403
    assert (
        await client.post(
            "/api/nominations/bulk/trainees/confirm",
            json={"uploadId": str(ObjectId())},
            headers=mentor_headers,
        )
    ).status_code == 403
    assert (
        await client.get(
            f"/api/nominations/bulk/trainees/uploads/{ObjectId()}/error-report",
            headers=mentor_headers,
        )
    ).status_code == 403

    # Admin A uploads; Admin B and Nominator cannot confirm or download error report for Admin A's upload (404)
    preview = await client.post(
        "/api/nominations/bulk/trainees/preview",
        files={"file": ("t.xlsx", xlsx, "application/octet-stream")},
        headers=admin_headers,
    )
    assert preview.status_code == 200
    admin_upload_id = preview.json()["uploadId"]

    for other_headers in (second_admin_headers, nominator_headers):
        res_confirm = await client.post(
            "/api/nominations/bulk/trainees/confirm",
            json={"uploadId": admin_upload_id},
            headers=other_headers,
        )
        assert res_confirm.status_code == 404

        res_report = await client.get(
            f"/api/nominations/bulk/trainees/uploads/{admin_upload_id}/error-report",
            headers=other_headers,
        )
        assert res_report.status_code == 404

    # Nominator A uploads; Nominator B and Admin cannot confirm or download error report for Nominator A's upload (404)
    xlsx_nom = _make_xlsx("Trainees", TRAINEE_HEADERS, [["User2", "u2@mphasis.com", "6666662", "Pune, India", ""]])
    nom_preview = await client.post(
        "/api/nominations/bulk/trainees/preview",
        files={"file": ("t2.xlsx", xlsx_nom, "application/octet-stream")},
        headers=nominator_headers,
    )
    assert nom_preview.status_code == 200
    nom_upload_id = nom_preview.json()["uploadId"]

    for other_headers in (second_nominator_headers, admin_headers):
        assert (
            await client.post(
                "/api/nominations/bulk/trainees/confirm",
                json={"uploadId": nom_upload_id},
                headers=other_headers,
            )
        ).status_code == 404
        assert (
            await client.get(
                f"/api/nominations/bulk/trainees/uploads/{nom_upload_id}/error-report",
                headers=other_headers,
            )
        ).status_code == 404


# ---------------------------------------------------------------------------
# Phase 4: Mentor bulk upload
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_mentor_template_and_optional_location_rules(client, admin_headers, admin_user, test_db, ensure_claim_index):
    tpl = await client.get("/api/nominations/bulk/mentors/template", headers=admin_headers)
    assert tpl.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(tpl.content), data_only=False)
    ws = wb["Mentors"]
    assert [ws.cell(1, c).value for c in range(1, 6)] == MENTOR_HEADERS
    dvs = list(ws.data_validations.dataValidation)
    assert dvs[0].allow_blank is True
    wb.close()

    # Pre-seed trainee to test DB conflict for mentor
    await test_db.trainees.insert_one({
        "name": "Existing Trainee",
        "email": "existing.trainee@mphasis.com",
        "employeeId": "8888888",
        "cohortId": None,
        "mentorId": None,
    })

    rows = [
        # Blank location & blank timezone -> valid for mentors
        ["Mentor BlankLoc", "mentor.blank@mphasis.com", "9100001", "", ""],
        # Location provided, timezone empty -> valid & derived
        ["Mentor WithLoc", "mentor.loc@mphasis.com", "9100002", "Austin, USA", ""],
        # Timezone without location -> invalid
        ["Mentor BadTz", "mentor.badtz@mphasis.com", "9100003", "", "Asia/Kolkata"],
        # DB duplicate against trainee
        ["Mentor Dup", "existing.trainee@mphasis.com", "8888888", "", ""],
    ]
    xlsx = _make_xlsx("Mentors", MENTOR_HEADERS, rows)

    preview = await client.post(
        "/api/nominations/bulk/mentors/preview",
        files={"file": ("mentors.xlsx", xlsx, "application/octet-stream")},
        headers=admin_headers,
    )
    assert preview.status_code == 200, preview.text
    pdata = preview.json()
    assert pdata["summary"] == {"total": 4, "valid": 2, "invalid": 2, "blankSkipped": 0}
    by_row = {r["rowNumber"]: r for r in pdata["rows"]}
    assert by_row[2]["status"] == "valid" and by_row[2]["location"] is None and by_row[2]["timezone"] is None
    assert by_row[3]["status"] == "valid" and by_row[3]["timezone"] == "America/Chicago"
    assert by_row[4]["errors"][0]["code"] == "TIMEZONE_WITHOUT_LOCATION"
    assert {e["code"] for e in by_row[5]["errors"]} == {"EMAIL_EXISTS", "EMPLOYEE_ID_EXISTS"}

    upload_id = pdata["uploadId"]
    confirm = await client.post(
        "/api/nominations/bulk/mentors/confirm",
        json={"uploadId": upload_id},
        headers=admin_headers,
    )
    assert confirm.status_code == 200
    assert confirm.json() == {"imported": 2, "skipped": 2, "uploadId": upload_id}

    m1 = await test_db.mentors.find_one({"email": "mentor.blank@mphasis.com"})
    m2 = await test_db.mentors.find_one({"email": "mentor.loc@mphasis.com"})
    assert m1["cohortId"] is None and m1["cohortIds"] == [] and m1["userId"] is None
    assert m1["location"] is None and m1["timezone"] is None and m1["bulkUploadId"] == upload_id
    assert m2["timezone"] == "America/Chicago"
    # No trainee assignments created
    assert await test_db.trainees.count_documents({"mentorId": {"$ne": None}}) == 0

    # Double confirm -> 409
    again = await client.post(
        "/api/nominations/bulk/mentors/confirm",
        json={"uploadId": upload_id},
        headers=admin_headers,
    )
    assert again.status_code == 409


@pytest.mark.asyncio
async def test_mentor_conflict_between_preview_and_confirm_and_rollback(
    client, admin_headers, nominator_headers, test_db, ensure_claim_index
):
    rows = [["Mentor Race", "m.race@mphasis.com", "9200001", "", ""]]
    xlsx = _make_xlsx("Mentors", MENTOR_HEADERS, rows)
    preview = await client.post(
        "/api/nominations/bulk/mentors/preview",
        files={"file": ("m_race.xlsx", xlsx, "application/octet-stream")},
        headers=admin_headers,
    )
    upload_id = preview.json()["uploadId"]

    await client.post(
        "/api/nominations/mentors",
        json={"name": "First", "email": "m.race@mphasis.com", "employeeId": "9200002"},
        headers=nominator_headers,
    )
    confirm = await client.post(
        "/api/nominations/bulk/mentors/confirm",
        json={"uploadId": upload_id},
        headers=admin_headers,
    )
    assert confirm.status_code == 409
    assert confirm.json()["code"] == "BULK_REVALIDATION_FAILED"

    # Rollback on forced insert failure
    rows2 = [["Mentor RB", "m.rb@mphasis.com", "9200003", "", ""]]
    xlsx2 = _make_xlsx("Mentors", MENTOR_HEADERS, rows2)
    preview2 = await client.post(
        "/api/nominations/bulk/mentors/preview",
        files={"file": ("m_rb.xlsx", xlsx2, "application/octet-stream")},
        headers=admin_headers,
    )
    upload_id2 = preview2.json()["uploadId"]
    with patch.object(
        test_db.mentors.__class__,
        "insert_many",
        new=AsyncMock(side_effect=RuntimeError("Simulated mentor insert failure")),
    ):
        fail_res = await client.post(
            "/api/nominations/bulk/mentors/confirm",
            json={"uploadId": upload_id2},
            headers=admin_headers,
        )
    assert fail_res.status_code == 500
    assert await test_db.mentors.count_documents({"email": "m.rb@mphasis.com"}) == 0
    assert await test_db.personIdentityClaims.count_documents({"claim": "email:m.rb@mphasis.com"}) == 0


@pytest.mark.asyncio
async def test_downloaded_template_edited_and_single_doc_parity(
    client, admin_headers, admin_user, test_db, ensure_claim_index
):
    # 1. Single trainee nomination for field parity comparison
    single_res = await client.post(
        "/api/nominations/trainees",
        json={
            "name": "Single Trainee",
            "email": "single.trainee@mphasis.com",
            "employeeId": "9300001",
            "location": "Pune, India",
            "timezone": "Asia/Kolkata",
        },
        headers=admin_headers,
    )
    assert single_res.status_code == 200
    single_doc = await test_db.trainees.find_one({"email": "single.trainee@mphasis.com"})

    # 2. Download actual trainee template, replace row 2 example, add row 3, leave rows 4..501 blank
    tpl = await client.get("/api/nominations/bulk/trainees/template", headers=admin_headers)
    wb = openpyxl.load_workbook(io.BytesIO(tpl.content))
    ws = wb["Trainees"]
    ws.cell(2, 1, "Bulk One")
    ws.cell(2, 2, "bulk.one@mphasis.com")
    ws.cell(2, 3, "9300002")
    ws.cell(2, 4, "Pune, India")
    ws.cell(3, 1, "Bulk Two")
    ws.cell(3, 2, "bulk.two@mphasis.com")
    ws.cell(3, 3, "9300003")
    ws.cell(3, 4, "Boston, USA")
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()

    preview = await client.post(
        "/api/nominations/bulk/trainees/preview",
        files={"file": ("filled_template.xlsx", buf.getvalue(), "application/octet-stream")},
        headers=admin_headers,
    )
    assert preview.status_code == 200, preview.text
    pdata = preview.json()
    assert pdata["summary"]["total"] == 2
    assert pdata["summary"]["valid"] == 2
    assert pdata["summary"]["invalid"] == 0
    assert pdata["summary"]["blankSkipped"] == 498

    confirm = await client.post(
        "/api/nominations/bulk/trainees/confirm",
        json={"uploadId": pdata["uploadId"]},
        headers=admin_headers,
    )
    assert confirm.status_code == 200
    bulk_doc = await test_db.trainees.find_one({"email": "bulk.one@mphasis.com"})
    assert set(bulk_doc.keys()) == set(single_doc.keys()) | {"bulkUploadId"}
    assert bulk_doc["cohortId"] == single_doc["cohortId"] is None
    assert bulk_doc["mentorId"] == single_doc["mentorId"] is None
    assert bulk_doc["department"] == single_doc["department"] == ""
    assert bulk_doc["skills"] == single_doc["skills"] == []
    assert bulk_doc["experience"] == single_doc["experience"] is None
    assert bulk_doc["nominatedBy"] == single_doc["nominatedBy"] == admin_user["id"]


@pytest.mark.asyncio
async def test_mentor_allocation_after_bulk_import_and_ttl_index(
    client, admin_headers, test_db, ensure_claim_index
):
    from app.core.db import ensure_bulk_upload_indexes

    await ensure_bulk_upload_indexes(test_db)
    indexes = await test_db.bulkUploads.index_information()
    ttl_indexes = [
        spec for spec in indexes.values()
        if spec.get("expireAfterSeconds") == 0
        and spec.get("partialFilterExpression") == {"status": "previewed"}
    ]
    assert len(ttl_indexes) == 1

    rows = [["Mentor Pool", "mentor.pool@mphasis.com", "9400001", "", ""]]
    xlsx = _make_xlsx("Mentors", MENTOR_HEADERS, rows)
    preview = await client.post(
        "/api/nominations/bulk/mentors/preview",
        files={"file": ("m.xlsx", xlsx, "application/octet-stream")},
        headers=admin_headers,
    )
    assert preview.status_code == 200
    confirm = await client.post(
        "/api/nominations/bulk/mentors/confirm",
        json={"uploadId": preview.json()["uploadId"]},
        headers=admin_headers,
    )
    assert confirm.status_code == 200

    mentor_doc = await test_db.mentors.find_one({"email": "mentor.pool@mphasis.com"})
    cohort_res = await client.post(
        "/api/cohorts",
        json={"name": "Mentor Bulk Cohort", "startDate": "2026-07-01", "endDate": "2026-07-31"},
        headers=admin_headers,
    )
    cohort_id = cohort_res.json()["id"]
    alloc = await client.post(
        f"/api/cohorts/{cohort_id}/mentors/allocate",
        json={"ids": [str(mentor_doc["_id"])]},
        headers=admin_headers,
    )
    assert alloc.status_code == 200
    assert alloc.json()["allocated"] == 1


# ---------------------------------------------------------------------------
# Phase 5: Nominator bulk upload
# ---------------------------------------------------------------------------

def _assert_no_cohort_or_other_nominator_leak(payload_obj):
    serialized = json.dumps(payload_obj).lower()
    for forbidden in ("cohortid", "cohortids", "mentorid", "nominatedby", "nominator"):
        assert forbidden not in serialized, f"Unexpected field {forbidden} in nominator response"


@pytest.mark.asyncio
async def test_nominator_bulk_trainee_and_mentor_flow_and_dashboard_counts(
    client, nominator_headers, nominator_user, test_db, ensure_claim_index
):
    # 1. Nominator downloads both templates
    t_tpl = await client.get("/api/nominations/bulk/trainees/template", headers=nominator_headers)
    m_tpl = await client.get("/api/nominations/bulk/mentors/template", headers=nominator_headers)
    assert t_tpl.status_code == 200
    assert m_tpl.status_code == 200

    # 2. Pre-seed an existing person in an admin cohort to verify generic conflict message
    await test_db.mentors.insert_one({
        "name": "Cohort Mentor",
        "email": "secret.cohort.mentor@mphasis.com",
        "employeeId": "9500099",
        "cohortId": str(ObjectId()),
        "cohortIds": [str(ObjectId())],
        "nominatedBy": "some-other-nominator",
    })

    # 3. Preview + confirm Trainees as nominator (2 valid, 1 DB-conflict invalid)
    trainee_rows = [
        ["Nom Trainee 1", "nom.t1@mphasis.com", "9500001", "Pune, India", ""],
        ["Nom Trainee 2", "nom.t2@mphasis.com", "9500002", "Boston, USA", ""],
        ["Conflict Row", "secret.cohort.mentor@mphasis.com", "9500099", "Delhi, India", ""],
    ]
    t_xlsx = _make_xlsx("Trainees", TRAINEE_HEADERS, trainee_rows)
    t_preview = await client.post(
        "/api/nominations/bulk/trainees/preview",
        files={"file": ("nom_trainees.xlsx", t_xlsx, "application/octet-stream")},
        headers=nominator_headers,
    )
    assert t_preview.status_code == 200, t_preview.text
    t_pdata = t_preview.json()
    assert t_pdata["summary"] == {"total": 3, "valid": 2, "invalid": 1, "blankSkipped": 0}
    _assert_no_cohort_or_other_nominator_leak(t_pdata)

    conflict_errors = t_pdata["rows"][2]["errors"]
    assert len(conflict_errors) == 2
    for err in conflict_errors:
        assert "already used by another person" in err["message"].lower()
        assert "cohort" not in err["message"].lower()
        assert "mentor" not in err["message"].lower()

    # Download error report as nominator
    t_report = await client.get(
        f"/api/nominations/bulk/trainees/uploads/{t_pdata['uploadId']}/error-report",
        headers=nominator_headers,
    )
    assert t_report.status_code == 200

    t_confirm = await client.post(
        "/api/nominations/bulk/trainees/confirm",
        json={"uploadId": t_pdata["uploadId"]},
        headers=nominator_headers,
    )
    assert t_confirm.status_code == 200
    assert t_confirm.json() == {"imported": 2, "skipped": 1, "uploadId": t_pdata["uploadId"]}
    _assert_no_cohort_or_other_nominator_leak(t_confirm.json())

    # Double confirm -> 409
    t_again = await client.post(
        "/api/nominations/bulk/trainees/confirm",
        json={"uploadId": t_pdata["uploadId"]},
        headers=nominator_headers,
    )
    assert t_again.status_code == 409
    assert t_again.json()["code"] == "BULK_ALREADY_PROCESSED"

    # 4. Preview + confirm Mentors as nominator (optional location supported)
    mentor_rows = [
        ["Nom Mentor 1", "nom.m1@mphasis.com", "9600001", "", ""],
        ["Nom Mentor 2", "nom.m2@mphasis.com", "9600002", "Bengaluru, India", ""],
    ]
    m_xlsx = _make_xlsx("Mentors", MENTOR_HEADERS, mentor_rows)
    m_preview = await client.post(
        "/api/nominations/bulk/mentors/preview",
        files={"file": ("nom_mentors.xlsx", m_xlsx, "application/octet-stream")},
        headers=nominator_headers,
    )
    assert m_preview.status_code == 200
    _assert_no_cohort_or_other_nominator_leak(m_preview.json())

    m_confirm = await client.post(
        "/api/nominations/bulk/mentors/confirm",
        json={"uploadId": m_preview.json()["uploadId"]},
        headers=nominator_headers,
    )
    assert m_confirm.status_code == 200
    assert m_confirm.json()["imported"] == 2
    _assert_no_cohort_or_other_nominator_leak(m_confirm.json())

    # 5. Verify DB documents match individual nominator nominations
    for email in ("nom.t1@mphasis.com", "nom.t2@mphasis.com"):
        doc = await test_db.trainees.find_one({"email": email})
        assert doc["nominatedBy"] == nominator_user["id"]
        assert doc["cohortId"] is None
        assert doc["mentorId"] is None

    for email in ("nom.m1@mphasis.com", "nom.m2@mphasis.com"):
        doc = await test_db.mentors.find_one({"email": email})
        assert doc["nominatedBy"] == nominator_user["id"]
        assert doc["cohortId"] is None
        assert doc["cohortIds"] == []
        assert doc["userId"] is None

    # 6. Verify records appear in GET /nominations/mine/{kind}s and /nominator/dashboard
    mine_t = await client.get("/api/nominations/mine/trainees", headers=nominator_headers)
    assert mine_t.status_code == 200
    assert mine_t.json()["total"] == 2
    assert {i["email"] for i in mine_t.json()["items"]} == {"nom.t1@mphasis.com", "nom.t2@mphasis.com"}

    mine_m = await client.get("/api/nominations/mine/mentors", headers=nominator_headers)
    assert mine_m.status_code == 200
    assert mine_m.json()["total"] == 2
    assert {i["email"] for i in mine_m.json()["items"]} == {"nom.m1@mphasis.com", "nom.m2@mphasis.com"}

    dash = await client.get("/api/nominator/dashboard", headers=nominator_headers)
    assert dash.status_code == 200
    assert dash.json()["totalTraineesNominated"] == 2
    assert dash.json()["totalMentorsNominated"] == 2
    assert dash.json()["totalNominated"] == 4


@pytest.mark.asyncio
async def test_nominator_conflict_between_preview_and_confirm_returns_409(
    client, nominator_headers, admin_headers, test_db, ensure_claim_index
):
    rows = [["Nom Race", "nom.race@mphasis.com", "9700001", "Pune, India", ""]]
    xlsx = _make_xlsx("Trainees", TRAINEE_HEADERS, rows)

    preview = await client.post(
        "/api/nominations/bulk/trainees/preview",
        files={"file": ("race.xlsx", xlsx, "application/octet-stream")},
        headers=nominator_headers,
    )
    assert preview.status_code == 200
    upload_id = preview.json()["uploadId"]

    # Admin nominates the same email before the nominator confirms
    res = await client.post(
        "/api/nominations/trainees",
        json={
            "name": "Admin Winner",
            "email": "nom.race@mphasis.com",
            "employeeId": "9700002",
            "location": "Pune, India",
            "timezone": "Asia/Kolkata",
        },
        headers=admin_headers,
    )
    assert res.status_code == 200

    confirm = await client.post(
        "/api/nominations/bulk/trainees/confirm",
        json={"uploadId": upload_id},
        headers=nominator_headers,
    )
    assert confirm.status_code == 409
    body = confirm.json()
    assert body["code"] == "BULK_REVALIDATION_FAILED"
    _assert_no_cohort_or_other_nominator_leak(body)
    assert await test_db.trainees.count_documents({}) == 1


