ALTER TABLE shift_handoffs
    ADD COLUMN backup_oven_code text REFERENCES ovens,
    ADD COLUMN backup_reading_id bigint REFERENCES oven_readings,
    ADD COLUMN backup_predicted_min integer CHECK (backup_predicted_min BETWEEN 1 AND 90),
    ADD COLUMN backup_available_from_min integer CHECK (backup_available_from_min BETWEEN 0 AND 1485),
    ADD COLUMN backup_calculated_start_min integer,
    ADD COLUMN backup_model_digest text,
    ADD COLUMN backup_model_features text[],
    ADD COLUMN backup_model_mae double precision CHECK (backup_model_mae >= 0),
    ADD COLUMN primary_usable boolean,
    ADD COLUMN primary_block_reason text,
    ADD COLUMN backup_usable boolean,
    ADD COLUMN backup_block_reason text,
    ADD COLUMN signed_oven_code text,
    ADD COLUMN signed_window_from_min integer CHECK (signed_window_from_min BETWEEN 0 AND 1440),
    ADD CONSTRAINT backup_oven_differs CHECK (backup_oven_code IS NULL OR backup_oven_code <> oven_code),
    ADD CONSTRAINT backup_reading_paired CHECK ((backup_oven_code IS NULL) = (backup_reading_id IS NULL)),
    ADD CONSTRAINT signed_oven_known CHECK (
        signed_oven_code IS NULL OR signed_oven_code = oven_code
        OR (backup_oven_code IS NOT NULL AND signed_oven_code = backup_oven_code)
    ),
    ADD CONSTRAINT signed_window_present CHECK (
        state <> 'signed' OR (signed_oven_code IS NOT NULL AND signed_window_from_min IS NOT NULL)
    );

-- A signed handover may move its receiving booking to the backup oven, so the
-- composite foreign keys that pinned each booking to one oven are replaced by
-- plain identity references.
DO $$
DECLARE constraint_row record;
BEGIN
    FOR constraint_row IN (
        SELECT conname FROM pg_constraint
        WHERE conrelid = 'shift_handoffs'::regclass AND contype = 'f'
          AND confrelid = 'bake_bookings'::regclass AND array_length(conkey, 1) > 1
    ) LOOP
        EXECUTE format('ALTER TABLE shift_handoffs DROP CONSTRAINT %I', constraint_row.conname);
    END LOOP;
    FOR constraint_row IN (
        SELECT conname FROM pg_constraint
        WHERE conrelid = 'bake_bookings'::regclass AND contype = 'f'
          AND confrelid = 'oven_shifts'::regclass
    ) LOOP
        EXECUTE format('ALTER TABLE bake_bookings DROP CONSTRAINT %I', constraint_row.conname);
    END LOOP;
END $$;

ALTER TABLE shift_handoffs
    ADD CONSTRAINT shift_handoffs_source_bake_fkey FOREIGN KEY (source_bake) REFERENCES bake_bookings,
    ADD CONSTRAINT shift_handoffs_destination_bake_fkey FOREIGN KEY (destination_bake) REFERENCES bake_bookings;
ALTER TABLE bake_bookings
    ADD CONSTRAINT bake_bookings_shift_id_fkey FOREIGN KEY (shift_id) REFERENCES oven_shifts;

UPDATE shift_handoffs SET primary_usable = true WHERE state IN ('ready','signed');
UPDATE shift_handoffs SET primary_usable = false, primary_block_reason = blocked_reason WHERE state = 'blocked';
UPDATE shift_handoffs h SET signed_oven_code = h.oven_code,
    signed_window_from_min = (SELECT end_min FROM bake_bookings WHERE id = h.source_bake)
WHERE h.state = 'signed';
