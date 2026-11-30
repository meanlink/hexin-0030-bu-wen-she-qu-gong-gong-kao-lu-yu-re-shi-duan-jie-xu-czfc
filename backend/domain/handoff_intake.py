from core.errors import DomainError
from core.jobs import enqueue
from domain import calendar, handoff_store, measurements, registry, windows
from domain.contracts import HandoffIn


def backup_intake_failure(conn, source, destination, backup_oven, backup_reading_id):
    if backup_oven == source["oven_code"]:
        return "backup_oven_must_differ_from_source_oven"
    registry.oven(conn, backup_oven)
    reading = measurements.reading(conn, backup_reading_id)
    bake = calendar.booking(conn, reading["bake_id"])
    if bake["oven_code"] != backup_oven:
        return "backup_reading_must_belong_to_backup_oven"
    if bake["work_day"] != source["work_day"]:
        return "backup_reading_must_share_the_workday"
    if bake["state"] != "completed":
        return "backup_reading_bake_must_be_completed"
    if reading["observed_min"] >= destination["start_min"]:
        return "backup_reading_must_precede_destination"
    if windows.oven_conflict(conn, backup_oven, source["work_day"], bake["end_min"], destination["start_min"]):
        return "another_bake_intervenes_before_destination_on_backup_oven"
    return None


def submit(conn, body: HandoffIn, user_id):
    source = calendar.booking(conn, body.source_bake)
    registry.oven(conn, source["oven_code"], lock=True)
    source, destination, reading = handoff_store.related(
        conn, body.source_bake, body.destination_bake, body.reading_id,
    )
    reason = windows.pairing_failure(conn, source, destination, reading)
    if reason:
        raise DomainError(409, reason)
    if body.backup_oven is not None:
        reason = backup_intake_failure(conn, source, destination, body.backup_oven, body.backup_reading_id)
        if reason:
            raise DomainError(409, reason)
    result = conn.execute(
        "INSERT INTO shift_handoffs(oven_code,work_day,source_bake,destination_bake,reading_id,requested_by,"
        "backup_oven_code,backup_reading_id) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id,state",
        (source["oven_code"], source["work_day"], source["id"], destination["id"], reading["id"], user_id,
         body.backup_oven, body.backup_reading_id),
    ).fetchone()
    job = enqueue(conn, "fit_preheat_handover", {"id": result["id"]})
    conn.execute("UPDATE shift_handoffs SET job_id=%s WHERE id=%s", (job["id"], result["id"]))
    return {**result, "job_id": job["id"]}


def usable_ovens(conn, plan, source, destination):
    candidates, rejected = [], []
    primary_fits = (
        plan["predicted_min"] is not None
        and plan["calculated_start_min"] >= plan["available_from_min"]
    )
    if primary_fits:
        intervention = windows.intervention_failure(conn, source, destination)
        if intervention:
            rejected.append(intervention)
        else:
            candidates.append({
                "oven_code": plan["oven_code"],
                "calculated_start_min": plan["calculated_start_min"],
                "window_from_min": source["end_min"],
            })
    else:
        rejected.append(plan["primary_block_reason"] or "cleanup_and_preheat_do_not_fit")
    backup_fits = (
        plan["backup_oven_code"] is not None
        and plan["backup_predicted_min"] is not None
        and plan["backup_calculated_start_min"] >= plan["backup_available_from_min"]
    )
    if plan["backup_oven_code"] is not None:
        if backup_fits:
            backup_reading = measurements.reading(conn, plan["backup_reading_id"])
            backup_source = calendar.booking(conn, backup_reading["bake_id"])
            if windows.oven_conflict(
                conn, plan["backup_oven_code"], plan["work_day"],
                backup_source["end_min"], destination["end_min"],
            ):
                rejected.append("destination_slot_unavailable_on_backup_oven")
            else:
                candidates.append({
                    "oven_code": plan["backup_oven_code"],
                    "calculated_start_min": plan["backup_calculated_start_min"],
                    "window_from_min": backup_source["end_min"],
                })
        else:
            rejected.append(plan["backup_block_reason"] or "cleanup_and_preheat_do_not_fit")
    return candidates, rejected


def sign(conn, item_id, note, signer):
    initial = handoff_store.handoff(conn, item_id)
    if initial["state"] == "signed":
        return handoff_store.detail(conn, item_id)
    oven_codes = {initial["oven_code"], initial["backup_oven_code"]}
    oven_codes.discard(None)
    for code in sorted(oven_codes):
        registry.oven(conn, code, lock=True)
    plan = handoff_store.handoff(conn, item_id)
    if plan["state"] == "signed":
        return handoff_store.detail(conn, item_id)
    if plan["state"] != "ready":
        raise DomainError(409, "Only a feasible preheat handover can be signed")
    if signer == plan["requested_by"]:
        raise DomainError(409, "The requester and handover signer must differ")
    source, destination, reading = handoff_store.related(
        conn, plan["source_bake"], plan["destination_bake"], plan["reading_id"],
    )
    reason = windows.structural_failure(source, destination, reading)
    if reason:
        raise DomainError(409, reason)
    candidates, rejected = usable_ovens(conn, plan, source, destination)
    if not candidates:
        detail = rejected[0] if plan["backup_oven_code"] is None else "neither_oven_fits"
        raise DomainError(409, detail)
    chosen = max(
        candidates,
        key=lambda candidate: (candidate["calculated_start_min"], candidate["oven_code"] == plan["oven_code"]),
    )
    if chosen["oven_code"] != plan["oven_code"]:
        conn.execute(
            "UPDATE bake_bookings SET oven_code=%s WHERE id=%s",
            (chosen["oven_code"], destination["id"]),
        )
    conn.execute(
        "UPDATE shift_handoffs SET state='signed',signed_by=%s,signed_at=now(),sign_note=%s,"
        "signed_oven_code=%s,signed_window_from_min=%s WHERE id=%s",
        (signer, note, chosen["oven_code"], chosen["window_from_min"], item_id),
    )
    return handoff_store.detail(conn, item_id)
