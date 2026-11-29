"""Tests for bulk trainee cohort assignment via POST /api/cohorts/{cohort_id}/trainees/allocate."""
from unittest.mock import patch

import pytest
from bson import ObjectId


async def _create_cohort(client, admin_headers, name="Cohort One", status_val="draft", test_db=None):
    res = await client.post(
        "/api/cohorts",
        json={"name": name, "startDate": "2026-06-01", "endDate": "2026-06-30"},
        headers=admin_headers,
    )
    assert res.status_code == 200, res.text
    cohort_id = res.json()["id"]
    if status_val == "closed":
        patch_res = await client.patch(
            f"/api/cohorts/{cohort_id}/status",
            json={"status": "closed"},
            headers=admin_headers,
        )
        assert patch_res.status_code == 200, patch_res.text
    elif status_val == "active":
        assert test_db is not None
        await test_db.cohorts.update_one({"_id": ObjectId(cohort_id)}, {"$set": {"status": "active"}})
    return cohort_id


async def _create_trainee(client, admin_headers, idx: int):
    res = await client.post(
        "/api/nominations/trainees",
        json={
            "name": f"Trainee {idx}",
            "email": f"trainee.{idx}@mphasis.com",
            "employeeId": f"{1000000 + idx}",
            "location": "Pune, India",
            "timezone": "Asia/Kolkata",
        },
        headers=admin_headers,
    )
    assert res.status_code == 200, res.text
    return res.json()["id"]


@pytest.mark.asyncio
async def test_single_and_multiple_trainees_assigned_and_dedup(
    client, admin_headers, test_db
):
    cohort_id = await _create_cohort(client, admin_headers, "Alpha Cohort", "active", test_db=test_db)
    t1 = await _create_trainee(client, admin_headers, 1)
    t2 = await _create_trainee(client, admin_headers, 2)
    t3 = await _create_trainee(client, admin_headers, 3)

    # Single trainee
    res_single = await client.post(
        f"/api/cohorts/{cohort_id}/trainees/allocate",
        json={"ids": [t1]},
        headers=admin_headers,
    )
    assert res_single.status_code == 200
    d1 = res_single.json()
    assert d1["allocated"] == 1
    assert d1["cohortId"] == cohort_id
    assert d1["cohortName"] == "Alpha Cohort"
    assert d1["batchId"]
    assert d1["skipped"] == []
    assert d1["failed"] == []
    assert d1["summary"] == {"requested": 1, "assigned": 1, "skipped": 0, "failed": 0}
    assert d1["assigned"] == [{"id": t1, "name": "Trainee 1", "employeeId": "1000001"}]

    # Multiple trainees with duplicate IDs -> deduplicated preserving order
    res_multi = await client.post(
        f"/api/cohorts/{cohort_id}/trainees/allocate",
        json={"ids": [t2, t3, t2]},
        headers=admin_headers,
    )
    assert res_multi.status_code == 200
    d2 = res_multi.json()
    assert d2["allocated"] == 2
    assert [item["id"] for item in d2["assigned"]] == [t2, t3]
    assert d2["summary"] == {"requested": 2, "assigned": 2, "skipped": 0, "failed": 0}

    for tid in (t1, t2, t3):
        doc = await test_db.trainees.find_one({"_id": ObjectId(tid)})
        assert doc["cohortId"] == cohort_id
        assert doc["mentorId"] is None


@pytest.mark.asyncio
async def test_empty_and_over_200_ids_rejected(client, admin_headers):
    cohort_id = await _create_cohort(client, admin_headers, "Limit Cohort", "draft")

    res_empty = await client.post(
        f"/api/cohorts/{cohort_id}/trainees/allocate",
        json={"ids": []},
        headers=admin_headers,
    )
    assert res_empty.status_code == 400
    assert res_empty.json()["code"] == "NO_SELECTION"

    too_many = [str(ObjectId()) for _ in range(201)]
    res_over = await client.post(
        f"/api/cohorts/{cohort_id}/trainees/allocate",
        json={"ids": too_many},
        headers=admin_headers,
    )
    assert res_over.status_code == 422
    assert res_over.json()["code"] == "TOO_MANY_IDS"


@pytest.mark.asyncio
async def test_already_assigned_trainees_skipped_and_never_moved(
    client, admin_headers, test_db
):
    cohort_a = await _create_cohort(client, admin_headers, "Cohort A", "active", test_db=test_db)
    cohort_b = await _create_cohort(client, admin_headers, "Cohort B", "active", test_db=test_db)
    t_same = await _create_trainee(client, admin_headers, 10)
    t_other = await _create_trainee(client, admin_headers, 11)
    t_free = await _create_trainee(client, admin_headers, 12)

    await client.post(
        f"/api/cohorts/{cohort_a}/trainees/allocate",
        json={"ids": [t_same]},
        headers=admin_headers,
    )
    await client.post(
        f"/api/cohorts/{cohort_b}/trainees/allocate",
        json={"ids": [t_other]},
        headers=admin_headers,
    )

    res = await client.post(
        f"/api/cohorts/{cohort_a}/trainees/allocate",
        json={"ids": [t_same, t_other, t_free]},
        headers=admin_headers,
    )
    assert res.status_code == 200
    body = res.json()
    assert body["allocated"] == 1
    assert [a["id"] for a in body["assigned"]] == [t_free]
    assert body["summary"] == {"requested": 3, "assigned": 1, "skipped": 2, "failed": 0}

    by_id = {item["id"]: item for item in body["skipped"]}
    assert by_id[t_same]["code"] == "ALREADY_IN_THIS_COHORT"
    assert by_id[t_same]["currentCohortId"] == cohort_a
    assert by_id[t_same]["currentCohortName"] == "Cohort A"

    assert by_id[t_other]["code"] == "ASSIGNED_TO_OTHER_COHORT"
    assert by_id[t_other]["currentCohortId"] == cohort_b
    assert by_id[t_other]["currentCohortName"] == "Cohort B"

    # Verify t_other was NOT moved and has no extra history entry
    other_doc = await test_db.trainees.find_one({"_id": ObjectId(t_other)})
    assert other_doc["cohortId"] == cohort_b
    assert len(other_doc["cohortAssignmentHistory"]) == 1

    same_doc = await test_db.trainees.find_one({"_id": ObjectId(t_same)})
    assert len(same_doc["cohortAssignmentHistory"]) == 1


@pytest.mark.asyncio
async def test_closed_unknown_draft_and_active_cohorts(
    client, admin_headers, test_db
):
    t1 = await _create_trainee(client, admin_headers, 20)
    t2 = await _create_trainee(client, admin_headers, 21)

    # Unknown cohort -> 404
    res_404 = await client.post(
        f"/api/cohorts/{ObjectId()}/trainees/allocate",
        json={"ids": [t1]},
        headers=admin_headers,
    )
    assert res_404.status_code == 404

    # Closed cohort -> 409 and nothing changed
    closed_id = await _create_cohort(client, admin_headers, "Closed Cohort", "closed")
    res_closed = await client.post(
        f"/api/cohorts/{closed_id}/trainees/allocate",
        json={"ids": [t1]},
        headers=admin_headers,
    )
    assert res_closed.status_code == 409
    assert res_closed.json()["code"] == "COHORT_CLOSED"
    assert (await test_db.trainees.find_one({"_id": ObjectId(t1)}))["cohortId"] is None

    # Draft cohort accepted
    draft_id = await _create_cohort(client, admin_headers, "Draft Cohort", "draft")
    res_draft = await client.post(
        f"/api/cohorts/{draft_id}/trainees/allocate",
        json={"ids": [t1]},
        headers=admin_headers,
    )
    assert res_draft.status_code == 200
    assert res_draft.json()["allocated"] == 1

    # Active cohort accepted
    active_id = await _create_cohort(client, admin_headers, "Active Cohort", "active", test_db=test_db)
    res_active = await client.post(
        f"/api/cohorts/{active_id}/trainees/allocate",
        json={"ids": [t2]},
        headers=admin_headers,
    )
    assert res_active.status_code == 200
    assert res_active.json()["allocated"] == 1


@pytest.mark.asyncio
async def test_partial_success_with_invalid_and_unknown_ids(client, admin_headers):
    cohort_id = await _create_cohort(client, admin_headers, "Partial Cohort", "draft")
    t1 = await _create_trainee(client, admin_headers, 30)
    t2 = await _create_trainee(client, admin_headers, 31)
    missing_oid = str(ObjectId())

    res = await client.post(
        f"/api/cohorts/{cohort_id}/trainees/allocate",
        json={"ids": ["not-an-object-id", t1, missing_oid, t2]},
        headers=admin_headers,
    )
    assert res.status_code == 200
    body = res.json()
    assert body["allocated"] == 2
    assert [a["id"] for a in body["assigned"]] == [t1, t2]
    assert body["summary"] == {"requested": 4, "assigned": 2, "skipped": 0, "failed": 2}
    failed_by_id = {f["id"]: f for f in body["failed"]}
    assert failed_by_id["not-an-object-id"]["code"] == "INVALID_ID"
    assert failed_by_id[missing_oid]["code"] == "NOT_FOUND"


@pytest.mark.asyncio
async def test_per_record_db_failure_continues_batch(client, admin_headers, test_db):
    cohort_id = await _create_cohort(client, admin_headers, "Failure Tolerance", "active", test_db=test_db)
    t1 = await _create_trainee(client, admin_headers, 40)
    t2 = await _create_trainee(client, admin_headers, 41)

    coll_cls = test_db.trainees.__class__
    real_update_one = coll_cls.update_one
    calls = {"count": 0}

    async def flaky_update_one(self, filter_doc, *args, **kwargs):
        if self.name == "trainees":
            calls["count"] += 1
            if calls["count"] == 1:
                raise RuntimeError("Simulated per-record DB failure")
        return await real_update_one(self, filter_doc, *args, **kwargs)

    with patch.object(coll_cls, "update_one", new=flaky_update_one):
        res = await client.post(
            f"/api/cohorts/{cohort_id}/trainees/allocate",
            json={"ids": [t1, t2]},
            headers=admin_headers,
        )

    assert res.status_code == 200
    body = res.json()
    assert body["allocated"] == 1
    assert [a["id"] for a in body["assigned"]] == [t2]
    assert len(body["failed"]) == 1
    assert body["failed"][0]["id"] == t1
    assert body["failed"][0]["code"] == "UPDATE_FAILED"


@pytest.mark.asyncio
async def test_idempotency_same_request_twice(client, admin_headers, test_db):
    cohort_id = await _create_cohort(client, admin_headers, "Idempotent Cohort", "active", test_db=test_db)
    t1 = await _create_trainee(client, admin_headers, 50)
    t2 = await _create_trainee(client, admin_headers, 51)

    first = await client.post(
        f"/api/cohorts/{cohort_id}/trainees/allocate",
        json={"ids": [t1, t2]},
        headers=admin_headers,
    )
    assert first.status_code == 200
    assert first.json()["allocated"] == 2

    second = await client.post(
        f"/api/cohorts/{cohort_id}/trainees/allocate",
        json={"ids": [t1, t2]},
        headers=admin_headers,
    )
    assert second.status_code == 200
    sbody = second.json()
    assert sbody["allocated"] == 0
    assert len(sbody["skipped"]) == 2
    assert all(s["code"] == "ALREADY_IN_THIS_COHORT" for s in sbody["skipped"])

    for tid in (t1, t2):
        doc = await test_db.trainees.find_one({"_id": ObjectId(tid)})
        assert len(doc["cohortAssignmentHistory"]) == 1


@pytest.mark.asyncio
async def test_race_condition_trainee_assigned_elsewhere_not_counted_assigned(
    client, admin_headers, test_db
):
    cohort_target = await _create_cohort(client, admin_headers, "Target Cohort", "active", test_db=test_db)
    cohort_racer = await _create_cohort(client, admin_headers, "Racer Cohort", "active", test_db=test_db)
    t1 = await _create_trainee(client, admin_headers, 60)

    coll_cls = test_db.trainees.__class__
    real_update_one = coll_cls.update_one
    race_injected = {"done": False}

    async def racing_update_one(self, filter_doc, *args, **kwargs):
        if self.name == "trainees" and not race_injected["done"] and filter_doc.get("cohortId") is None:
            race_injected["done"] = True
            # Simulate concurrent assignment to cohort_racer before our conditional update runs
            await real_update_one(
                self,
                {"_id": filter_doc["_id"]},
                {"$set": {"cohortId": cohort_racer}},
            )
        return await real_update_one(self, filter_doc, *args, **kwargs)

    with patch.object(coll_cls, "update_one", new=racing_update_one):
        res = await client.post(
            f"/api/cohorts/{cohort_target}/trainees/allocate",
            json={"ids": [t1]},
            headers=admin_headers,
        )

    assert res.status_code == 200
    body = res.json()
    assert body["allocated"] == 0
    assert body["assigned"] == []
    assert len(body["skipped"]) == 1
    assert body["skipped"][0]["code"] == "ASSIGNED_TO_OTHER_COHORT"
    assert body["skipped"][0]["currentCohortId"] == cohort_racer
    assert body["skipped"][0]["currentCohortName"] == "Racer Cohort"


@pytest.mark.asyncio
async def test_audit_document_and_trainee_history_fields(
    client, admin_headers, admin_user, test_db
):
    cohort_id = await _create_cohort(client, admin_headers, "Audit Cohort", "active", test_db=test_db)
    t1 = await _create_trainee(client, admin_headers, 70)

    res = await client.post(
        f"/api/cohorts/{cohort_id}/trainees/allocate",
        json={"ids": [t1, "bad-id"]},
        headers=admin_headers,
    )
    assert res.status_code == 200
    body = res.json()
    batch_id = body["batchId"]

    audit = await test_db.cohortBulkAssignments.find_one({"_id": ObjectId(batch_id)})
    assert audit is not None
    assert audit["cohortId"] == cohort_id
    assert audit["cohortName"] == "Audit Cohort"
    assert audit["performedBy"] == admin_user["id"]
    assert audit["performedByName"] == admin_user["name"]
    assert audit["requestedIds"] == [t1, "bad-id"]
    assert audit["summary"] == {"requested": 2, "assigned": 1, "skipped": 0, "failed": 1}
    assert len(audit["assigned"]) == 1
    assert len(audit["failed"]) == 1
    assert audit["createdAt"] is not None

    trainee_doc = await test_db.trainees.find_one({"_id": ObjectId(t1)})
    hist = trainee_doc["cohortAssignmentHistory"][-1]
    assert hist["fromCohortId"] is None
    assert hist["toCohortId"] == cohort_id
    assert hist["assignedBy"] == admin_user["id"]
    assert hist["bulkAssignmentId"] == batch_id
    assert hist["at"] is not None


@pytest.mark.asyncio
async def test_non_admin_allocate_forbidden(client, nominator_headers, mentor_headers):
    cohort_id = str(ObjectId())
    for headers in (nominator_headers, mentor_headers):
        res = await client.post(
            f"/api/cohorts/{cohort_id}/trainees/allocate",
            json={"ids": [str(ObjectId())]},
            headers=headers,
        )
        assert res.status_code == 403


@pytest.mark.asyncio
async def test_regressions_individual_cohort_edit_and_mentor_allocate(
    client, admin_headers, test_db
):
    c1 = await _create_cohort(client, admin_headers, "Reg Cohort 1", "active", test_db=test_db)
    c2 = await _create_cohort(client, admin_headers, "Reg Cohort 2", "active", test_db=test_db)
    t_ind = await _create_trainee(client, admin_headers, 80)

    # Individual assign -> change -> remove
    r1 = await client.put(
        f"/api/nominations/trainees/{t_ind}/cohort",
        json={"cohortId": c1},
        headers=admin_headers,
    )
    assert r1.status_code == 200 and r1.json()["cohortId"] == c1

    r2 = await client.put(
        f"/api/nominations/trainees/{t_ind}/cohort",
        json={"cohortId": c2},
        headers=admin_headers,
    )
    assert r2.status_code == 200 and r2.json()["cohortId"] == c2

    r3 = await client.put(
        f"/api/nominations/trainees/{t_ind}/cohort",
        json={"cohortId": None},
        headers=admin_headers,
    )
    assert r3.status_code == 200 and r3.json()["cohortId"] is None

    ind_doc = await test_db.trainees.find_one({"_id": ObjectId(t_ind)})
    # Individual flow keeps original history shape without bulkAssignmentId
    for entry in ind_doc["cohortAssignmentHistory"]:
        assert "bulkAssignmentId" not in entry

    # Mentor allocate unchanged
    m_res = await client.post(
        "/api/nominations/mentors",
        json={"name": "Reg Mentor", "email": "reg.mentor@mphasis.com", "employeeId": "8800001"},
        headers=admin_headers,
    )
    assert m_res.status_code == 200
    mentor_id = m_res.json()["id"]
    m_alloc = await client.post(
        f"/api/cohorts/{c1}/mentors/allocate",
        json={"ids": [mentor_id]},
        headers=admin_headers,
    )
    assert m_alloc.status_code == 200
    assert m_alloc.json() == {"allocated": 1, "skipped": [], "cohortId": c1}
