from domain import calendar, handoff_store, measurements, registry, regression, windows

BLANK_PLAN = {
    "predicted_min": None, "available_from_min": None, "calculated_start_min": None,
    "model_digest": None, "model_features": None, "model_mae": None,
    "training_rows": None, "usable": None, "reason": None,
}


def evaluate_oven(conn, oven, source_like, destination, reading, receiving_shift, work_day, occupied_reason=None):
    plan = {**BLANK_PLAN, "usable": False}
    history = measurements.model_history(conn, oven["code"], work_day)
    plan["training_rows"] = len(history)
    try:
        model = regression.calculate(history, windows.scenario(source_like, destination, reading))
    except regression.HistoryGap as gap:
        plan["reason"] = str(gap)
        return plan
    first_usable = windows.earliest_start(oven, source_like, receiving_shift, reading)
    calculated_start = destination["start_min"] - model["predicted_min"]
    plan.update(
        predicted_min=model["predicted_min"], available_from_min=first_usable,
        calculated_start_min=calculated_start, model_digest=model["digest"],
        model_features=model["features"], model_mae=model["mae"],
    )
    if occupied_reason:
        plan["reason"] = occupied_reason
    elif calculated_start < first_usable:
        plan["reason"] = "cleanup_and_preheat_do_not_fit"
    else:
        plan["usable"] = True
    return plan


def calculate(conn, item_id):
    first = handoff_store.handoff(conn, item_id)
    oven = registry.oven(conn, first["oven_code"], lock=True)
    row = handoff_store.handoff(conn, item_id)
    if row["state"] != "queued":
        return {"id": item_id, "state": row["state"], "processed": False}
    source, destination, reading = handoff_store.related(
        conn, row["source_bake"], row["destination_bake"], row["reading_id"],
    )
    failure = windows.structural_failure(source, destination, reading)
    if failure:
        return block(conn, item_id, failure, bool(row["backup_oven_code"]))

    receiving_shift = registry.shift(conn, destination["shift_id"])
    primary = evaluate_oven(
        conn, oven, source, destination, reading, receiving_shift, row["work_day"],
        occupied_reason=windows.intervention_failure(conn, source, destination),
    )
    backup = None
    if row["backup_oven_code"]:
        backup_reading = measurements.reading(conn, row["backup_reading_id"])
        backup_source = calendar.booking(conn, backup_reading["bake_id"])
        backup_oven = registry.oven(conn, row["backup_oven_code"])
        occupied = windows.oven_conflict(
            conn, row["backup_oven_code"], row["work_day"],
            backup_source["end_min"], destination["end_min"],
        )
        backup = evaluate_oven(
            conn, backup_oven, backup_source, destination, backup_reading, receiving_shift,
            row["work_day"],
            occupied_reason="destination_slot_unavailable_on_backup_oven" if occupied else None,
        )
    stored = backup or BLANK_PLAN
    usable = [plan for plan in (primary, backup) if plan and plan["usable"]]
    status = "ready" if usable else "blocked"
    reason = None if usable else ("neither_oven_fits" if backup else primary["reason"])
    conn.execute(
        "UPDATE shift_handoffs SET state=%s,blocked_reason=%s,available_from_min=%s,calculated_start_min=%s,"
        "predicted_min=%s,model_digest=%s,model_features=%s,model_mae=%s,"
        "primary_usable=%s,primary_block_reason=%s,"
        "backup_available_from_min=%s,backup_calculated_start_min=%s,backup_predicted_min=%s,"
        "backup_model_digest=%s,backup_model_features=%s,backup_model_mae=%s,"
        "backup_usable=%s,backup_block_reason=%s WHERE id=%s",
        (status, reason, primary["available_from_min"], primary["calculated_start_min"],
         primary["predicted_min"], primary["model_digest"], primary["model_features"], primary["model_mae"],
         primary["usable"], primary["reason"],
         stored["available_from_min"], stored["calculated_start_min"], stored["predicted_min"],
         stored["model_digest"], stored["model_features"], stored["model_mae"],
         stored["usable"], stored["reason"], item_id),
    )
    result = {
        "id": item_id, "state": status, "block": reason,
        "predicted_min": primary["predicted_min"],
        "available_from_min": primary["available_from_min"],
        "calculated_start_min": primary["calculated_start_min"],
        "training_rows": primary["training_rows"],
        "selected_features": primary["model_features"],
        "validation_mae": primary["model_mae"],
        "model_digest": primary["model_digest"],
        "primary_usable": primary["usable"],
        "primary_block_reason": primary["reason"],
    }
    if backup is not None:
        result["backup"] = {
            "oven_code": row["backup_oven_code"],
            "predicted_min": backup["predicted_min"],
            "available_from_min": backup["available_from_min"],
            "calculated_start_min": backup["calculated_start_min"],
            "training_rows": backup["training_rows"],
            "selected_features": backup["model_features"],
            "validation_mae": backup["model_mae"],
            "model_digest": backup["model_digest"],
            "usable": backup["usable"],
            "block_reason": backup["reason"],
        }
    return result


def block(conn, item_id, reason, has_backup=False):
    if has_backup:
        conn.execute(
            "UPDATE shift_handoffs SET state='blocked',blocked_reason=%s,primary_usable=false,"
            "primary_block_reason=%s,backup_usable=false WHERE id=%s",
            (reason, reason, item_id),
        )
    else:
        conn.execute(
            "UPDATE shift_handoffs SET state='blocked',blocked_reason=%s,primary_usable=false,"
            "primary_block_reason=%s WHERE id=%s",
            (reason, reason, item_id),
        )
    return {"id": item_id, "state": "blocked", "block": reason}
