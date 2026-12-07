-- =====================================================================
-- Optional: convert approval_history to monthly partitions
-- PostgreSQL 14+ (validated against PostgreSQL 17.11)
--
-- Apply after schema/postgres.sql. Optional, but much cheaper to do
-- while the table is small.
--
-- Why: approval_history is the largest table and append-only, so it
-- only grows. Retention by row-level DELETE is slow, bloats the table
-- and is blocked by the append-only trigger. Dropping a partition is
-- instant.
--
-- DECIDE EARLY. Converting a populated table copies every row and holds
-- an ACCESS EXCLUSIVE lock throughout. At a few million rows that is a
-- maintenance window.
--
-- Sizing, to judge whether you need it at all: a history row is roughly
-- 150 bytes plus the data_snapshot JSON, and the snapshot is nearly all
-- of it. A request generates about 4 to 8 events. At 1,000 requests a
-- month with 2 KB snapshots that is roughly 100 MB a year, so a small
-- deployment can ignore partitioning for years.
--
-- NOTE ON WHY approval_step_decisions IS NOT PARTITIONED. Two reasons.
-- A unique index on a partitioned table must contain the partition key,
-- so (approval_request_id, step_number, request_revision_count) could not be
-- enforced here. And step decisions are the part of the trail that has
-- to outlive retention: who signed off, and when. They
-- are small and carry no JSON, so there is nothing to gain by pruning
-- them. The foreign key from history to decisions also means a decision
-- cannot be dropped while an event still refers to it.
--
-- NOTE ON THE AUDIT GUARANTEE. The append-only triggers stop the
-- application rewriting history. Dropping a partition is DDL and
-- bypasses them by design. Retention is therefore privileged: grant it
-- to a maintenance role, never the application role, and log each run.
-- =====================================================================

BEGIN;

-- ---------------------------------------------------------------------
-- 1. Convert the table
--
-- The view is dropped first. A view follows its table through a rename,
-- so leaving it in place would make the old table undroppable.
-- ---------------------------------------------------------------------

DROP VIEW approval_history_resolved;

ALTER TABLE approval_history RENAME TO approval_history_unpartitioned;

-- Renaming a table leaves its indexes named as they were, and index
-- names are schema-scoped, so they would collide with the new table's.
ALTER INDEX approval_history_pkey
    RENAME TO approval_history_unpartitioned_pkey;
ALTER INDEX approval_history_request_idx
    RENAME TO approval_history_unpartitioned_request_idx;

-- The partition key must be part of the primary key, so the key becomes
-- (id, acted_on). id stays unique in practice: it still comes from the
-- original sequence, which is reattached below.
CREATE TABLE approval_history (
    id                bigint       NOT NULL
                                   DEFAULT nextval('approval_history_id_seq'),
    approval_request_id bigint       NOT NULL REFERENCES approval_requests (id),

    action            text         NOT NULL,
    from_status       text,
    to_status         text         NOT NULL,
    reason            text,
    request_revision_count  integer      NOT NULL,
    step_decision_id  bigint       REFERENCES approval_step_decisions (id),
    data_snapshot     jsonb,

    acted_by_id       bigint       REFERENCES users (id),
    acted_on          timestamptz  NOT NULL DEFAULT now(),

    PRIMARY KEY (id, acted_on),

    CONSTRAINT approval_history_action_ck CHECK (
        action IN ('submitted', 'edited', 'withdrawn', 'conflicted',
                   'step_approved', 'approved', 'auto_approved', 'rejected',
                   'rejected_final', 'resubmitted', 'discarded', 'expired')
    ),
    CONSTRAINT approval_history_from_status_ck CHECK (
        from_status IS NULL
        OR from_status IN ('pending', 'approved', 'rejected', 'discarded',
                           'expired', 'withdrawn', 'conflicted')
    ),
    CONSTRAINT approval_history_to_status_ck CHECK (
        to_status IN ('pending', 'approved', 'rejected', 'discarded',
                      'expired', 'withdrawn', 'conflicted')
    ),
    CONSTRAINT approval_history_origin_ck CHECK (
        (from_status IS NULL) = (action IN ('submitted', 'auto_approved'))
    ),
    CONSTRAINT approval_history_revision_ck CHECK (request_revision_count >= 1),
    CONSTRAINT approval_history_step_link_ck CHECK (
        (step_decision_id IS NOT NULL)
        = (action IN ('step_approved', 'approved', 'rejected', 'rejected_final'))
    ),
    CONSTRAINT approval_history_system_actor_ck CHECK (
        acted_by_id IS NOT NULL OR action = 'expired'
    )
) PARTITION BY RANGE (acted_on);

-- Reuse the original sequence so ids continue rather than restart.
ALTER SEQUENCE approval_history_id_seq OWNED BY approval_history.id;

CREATE INDEX approval_history_request_idx
    ON approval_history (approval_request_id, acted_on, id);

-- A BEFORE row trigger on a partitioned table propagates to every
-- partition, including ones created later.
CREATE TRIGGER approval_history_append_only
    BEFORE UPDATE OR DELETE ON approval_history
    FOR EACH ROW EXECUTE FUNCTION forbid_mutation();

-- ---------------------------------------------------------------------
-- 2. Partition management
-- ---------------------------------------------------------------------

-- Creates the partition for a given month. Idempotent.
CREATE FUNCTION ensure_history_partition(p_month date)
RETURNS text
LANGUAGE plpgsql
AS $$
DECLARE
    month_start date := date_trunc('month', p_month)::date;
    part_name   text := 'approval_history_' || to_char(month_start, 'YYYY_MM');
BEGIN
    EXECUTE format(
        'CREATE TABLE IF NOT EXISTS %I PARTITION OF approval_history '
        'FOR VALUES FROM (%L) TO (%L)',
        part_name,
        month_start,
        (month_start + interval '1 month')::date
    );
    RETURN part_name;
END
$$;

-- Creates this month's partition and the next p_months_ahead.
-- Idempotent, so it is safe on every deploy and from a scheduled job.
-- Run it far enough ahead that a missed run cannot make an insert fail
-- for want of a partition. Monthly, three months ahead, is a reasonable
-- default.
CREATE FUNCTION ensure_history_partitions(p_months_ahead integer DEFAULT 3)
RETURNS SETOF text
LANGUAGE plpgsql
AS $$
DECLARE
    i integer;
BEGIN
    IF p_months_ahead < 0 THEN
        RAISE EXCEPTION 'p_months_ahead must not be negative';
    END IF;

    FOR i IN 0..p_months_ahead LOOP
        RETURN NEXT ensure_history_partition(
            (date_trunc('month', now()) + make_interval(months => i))::date
        );
    END LOOP;
END
$$;

-- Applies the retention policy by dropping whole partitions.
--
-- Dry run by default; pass p_execute => true to actually drop. Returns
-- what was dropped, or what would be.
--
-- p_retention_months comes from configuration. See docs/CONFIGURATION.md.
CREATE FUNCTION prune_history_partitions(
    p_retention_months integer,
    p_execute          boolean DEFAULT false
)
RETURNS TABLE (partition_name text, upper_bound date, dropped boolean)
LANGUAGE plpgsql
AS $$
DECLARE
    cutoff date;
    r      record;
BEGIN
    IF p_retention_months IS NULL OR p_retention_months < 1 THEN
        RAISE EXCEPTION
            'p_retention_months must be at least 1; refusing to prune';
    END IF;

    cutoff := (date_trunc('month', now())
               - make_interval(months => p_retention_months))::date;

    FOR r IN
        SELECT c.relname::text AS name,
               pg_get_expr(c.relpartbound, c.oid) AS bound,
               -- Bounds render as TO ('2026-12-01 00:00:00+00'), so match
               -- the date prefix rather than the whole literal.
               (regexp_match(
                   pg_get_expr(c.relpartbound, c.oid),
                   'TO \(''([0-9]{4}-[0-9]{2}-[0-9]{2})'
               ))[1]::date AS ub
        FROM pg_class c
        JOIN pg_inherits i ON i.inhrelid = c.oid
        JOIN pg_class p    ON p.oid = i.inhparent
        WHERE p.relname = 'approval_history'
        ORDER BY 3
    LOOP
        CONTINUE WHEN r.ub IS NULL;             -- unparsable or DEFAULT
        CONTINUE WHEN r.bound LIKE '%MINVALUE%';  -- open-ended catch-all
        CONTINUE WHEN r.ub > cutoff;

        IF p_execute THEN
            EXECUTE format('DROP TABLE %I', r.name);
        END IF;

        RETURN QUERY SELECT r.name, r.ub, p_execute;
    END LOOP;
END
$$;

COMMENT ON FUNCTION prune_history_partitions(integer, boolean) IS
    'Drops approval_history partitions entirely older than the retention '
    'window. Dry run unless p_execute is true. This is DDL and bypasses '
    'the append-only trigger by design, so grant it to a maintenance '
    'role only and log every run.';

-- ---------------------------------------------------------------------
-- 3. Move the data across
--
-- Partitions are needed for every month already present, not just the
-- current one.
-- ---------------------------------------------------------------------

SELECT ensure_history_partitions(3);

DO $$
DECLARE
    m date;
BEGIN
    FOR m IN
        SELECT DISTINCT date_trunc('month', acted_on)::date
        FROM approval_history_unpartitioned
        ORDER BY 1
    LOOP
        PERFORM ensure_history_partition(m);
    END LOOP;
END
$$;

INSERT INTO approval_history (
    id, approval_request_id, action, from_status, to_status, reason,
    request_revision_count, step_decision_id, data_snapshot, acted_by_id, acted_on
)
SELECT
    id, approval_request_id, action, from_status, to_status, reason,
    request_revision_count, step_decision_id, data_snapshot, acted_by_id, acted_on
FROM approval_history_unpartitioned;

DROP TABLE approval_history_unpartitioned;

-- ---------------------------------------------------------------------
-- 4. Rebuild the view, unchanged
-- ---------------------------------------------------------------------

CREATE VIEW approval_history_resolved AS
SELECT
    h.id,
    h.approval_request_id,
    h.action,
    h.from_status,
    h.to_status,
    COALESCE(h.reason, d.reason)   AS reason,
    h.request_revision_count,
    h.step_decision_id,
    d.step_number,
    d.decision                     AS step_decision,
    h.data_snapshot,
    h.acted_by_id,
    COALESCE(au.name, 'System')    AS acted_by_name,
    (au.deleted_at IS NOT NULL)    AS acted_by_is_deleted,
    h.acted_on
FROM approval_history h
LEFT JOIN approval_step_decisions d ON d.id = h.step_decision_id
LEFT JOIN users au                  ON au.id = h.acted_by_id;

COMMIT;
