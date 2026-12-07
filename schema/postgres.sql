-- =====================================================================
-- Generic approval workflow with a cars module
-- PostgreSQL 14+ (validated against PostgreSQL 17.11)
--
-- This file is the authoritative definition of the data model.
-- The diagrams and docs/DESIGN.md describe it; this file enforces it.
--
-- Design decisions encoded here:
--   * Work in progress and submitted work live in different tables.
--     approval_drafts holds unvalidated payloads nobody has asked a
--     reviewer to look at. approval_requests holds only things that
--     were submitted, so every row there has a chain, a timestamp and
--     a rejection limit, with no "unless it's a draft" exceptions.
--   * The workflow is generic: module_id + record_id. The database
--     cannot check record_id, so the module handler in application code
--     must.
--   * Requesters may edit a pending request. Every edit and every
--     resubmission bumps request_revision_count, and a reviewer decision
--     must name the revision it is deciding on.
--   * new_data holds the full proposed record. old_data holds the full
--     record as it stood when the draft was opened.
--   * A request is one of four types: create, update, delete or restore.
--     Delete and restore go through approval like any other change, and
--     carry no edits: their payload is the record as it stands. No
--     payload may ever set deleted_at or deleted_by_id; only approving a
--     delete or a restore does.
--   * Approval of an update is conditional on
--     cars.row_version = approval_requests.base_record_version.
--   * Rejection is final once rejection_count reaches rejection_limit,
--     a number snapshotted from the module at submit.
--   * Soft-deleted records release their unique values for reuse, so
--     uniqueness is enforced by a partial index over live rows only.
--   * Partial unique indexes cover pending requests only. Nothing else
--     reserves a plate.
--   * Actors are stored as ids only. There are no *_by_name snapshot
--     columns; the current name is resolved by joining users. This is
--     safe because users are soft-deleted and so the foreign key always
--     resolves, and it means a corrected name appears everywhere at
--     once. The *_resolved views at the foot of this file do the joins.
-- =====================================================================

BEGIN;

-- ---------------------------------------------------------------------
-- Shared helpers
-- ---------------------------------------------------------------------

-- Canonical form of a Kenyan-style number plate: uppercase, with spaces
-- and hyphens removed. "KDA 123A", "kda-123a" and "KDA123A" all collapse
-- to "KDA123A". Immutable, so it can back a generated column and an index.
CREATE FUNCTION normalize_plate(plate text)
RETURNS text
LANGUAGE sql
IMMUTABLE
STRICT
AS $$
    SELECT upper(regexp_replace(plate, '[[:space:]-]', '', 'g'))
$$;

COMMENT ON FUNCTION normalize_plate(text) IS
    'Canonical number plate: uppercase, spaces and hyphens stripped. '
    'Application code must build approval_requests.unique_key for the '
    'cars module with exactly this rule.';

-- Raises on any UPDATE or DELETE. Used to keep the audit tables
-- append-only at the database level rather than by convention.
CREATE FUNCTION forbid_mutation()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION
        '% is append-only; % is not permitted',
        TG_TABLE_NAME, TG_OP
        USING ERRCODE = 'restrict_violation';
END
$$;

-- Keeps updated_on honest on approval_requests and approval_drafts even
-- if a caller forgets it.
CREATE FUNCTION touch_updated_on()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    NEW.updated_on := now();
    RETURN NEW;
END
$$;

-- ---------------------------------------------------------------------
-- USERS
-- Soft delete only. Every other table stores an actor id and resolves
-- the name by joining here, so this row must outlive the person's
-- involvement. A hard delete of a referenced user is already refused by
-- the foreign keys pointing at it.
-- ---------------------------------------------------------------------

CREATE TABLE users (
    id          bigserial    PRIMARY KEY,
    name        text         NOT NULL,
    deleted_at  timestamptz,

    CONSTRAINT users_name_ck CHECK (length(btrim(name)) > 0)
);

COMMENT ON TABLE users IS
    'Soft delete only. Audit and request screens resolve actor names '
    'through this table, so rows are retained indefinitely.';

-- ---------------------------------------------------------------------
-- MODULES
-- One row per approvable entity type. `slug` is the stable machine key
-- that maps to a handler in application code; `display_name` is for
-- screens only.
--
-- Also carries this module's policy: whether its writes need approval
-- at all, how many rejections a request survives, and how long a
-- request may wait on someone before it expires.
-- ---------------------------------------------------------------------

CREATE TABLE modules (
    id                  bigserial    PRIMARY KEY,
    slug                text         NOT NULL,
    display_name        text         NOT NULL,

    -- false means writes to this module go straight to their own table.
    -- A request row is still written, already approved, with an empty
    -- chain and a single auto_approved history event, so the audit
    -- trail and the code path stay the same as a reviewed write.
    requires_approval   boolean      NOT NULL DEFAULT true,

    -- Operational switch: false blocks new submissions but lets
    -- reviewers finish the requests already open. Reversible, and no
    -- date is kept.
    is_active           boolean      NOT NULL DEFAULT true,

    -- How many times a request may be rejected before the rejection is
    -- final. 1 means the first rejection ends it. There is no
    -- "unlimited", because that would bring back the request that
    -- stays open forever.
    max_rejections      integer      NOT NULL DEFAULT 3,

    -- false means requests waiting on someone in this module never time
    -- out. Deleting the target still closes them; that is not
    -- time-based.
    expire_pending      boolean      NOT NULL DEFAULT true,

    -- NULL inherits the system default. Applies both to pending
    -- requests (waiting on a reviewer) and to open rejected ones
    -- (waiting on the requester).
    pending_expiry_days integer,

    -- Terminal retirement, as opposed to the is_active pause. Open
    -- requests for a retired module expire.
    deleted_at          timestamptz,

    CONSTRAINT modules_slug_format_ck CHECK (slug ~ '^[a-z][a-z0-9_]*$'),
    CONSTRAINT modules_name_ck        CHECK (length(btrim(display_name)) > 0),
    CONSTRAINT modules_max_reject_ck  CHECK (max_rejections >= 1),
    CONSTRAINT modules_expiry_days_ck CHECK (
        pending_expiry_days IS NULL OR pending_expiry_days > 0
    )
);

-- Slugs are never reused, including by retired modules, because
-- historical requests resolve their handler through this value.
CREATE UNIQUE INDEX modules_slug_uk ON modules (slug);

COMMENT ON COLUMN modules.slug IS
    'Stable machine key. Never interpolated into SQL. Application code '
    'maps it to a handler through a fixed registry.';

COMMENT ON COLUMN modules.requires_approval IS
    'false auto-approves on submit. Separation of duties does not apply '
    'to such a module, because requester and approver are the same '
    'person by design.';

COMMENT ON COLUMN modules.is_active IS
    'Pause switch. false blocks new submissions; open requests continue. '
    'Use deleted_at to retire a module permanently.';

COMMENT ON COLUMN modules.max_rejections IS
    'Copied onto each request at submit as rejection_limit, so changing '
    'it never alters a request already in flight.';

COMMENT ON COLUMN modules.pending_expiry_days IS
    'Days a request may wait on someone before the expiry job closes it. '
    'NULL inherits the default the job passes to expirable_requests().';

-- ---------------------------------------------------------------------
-- MODULE_APPROVAL_STEPS
-- An ordered approval chain per module. Zero rows means one implicit
-- step, so the no-configuration case keeps working unchanged.
--
-- A step is a position in the chain with a display name. Who may approve
-- it is decided by application code, not by the database.
-- ---------------------------------------------------------------------

CREATE TABLE module_approval_steps (
    id            bigserial PRIMARY KEY,
    module_id     bigint    NOT NULL REFERENCES modules (id),

    -- Ordering only. Gaps are fine: the plan snapshot renumbers
    -- contiguously, so deactivating a middle step does not strand the
    -- ones after it.
    step_number   integer   NOT NULL,

    name          text      NOT NULL,
    is_active     boolean   NOT NULL DEFAULT true,

    CONSTRAINT module_steps_number_ck CHECK (step_number > 0),
    CONSTRAINT module_steps_name_ck   CHECK (length(btrim(name)) > 0)
);

CREATE UNIQUE INDEX module_steps_order_uk
    ON module_approval_steps (module_id, step_number);

-- The plan a request will follow, resolved at submit time.
--
-- Returns a JSON array of {step, name}, renumbered from
-- 1. An empty array means no review is required. A module with no
-- configured steps gets a single generic step, so single-reviewer
-- modules need no configuration at all.
CREATE FUNCTION resolve_step_plan(p_module_id bigint)
RETURNS jsonb
LANGUAGE sql
STABLE
AS $$
    SELECT CASE
        WHEN NOT (SELECT requires_approval FROM modules WHERE id = p_module_id)
            THEN '[]'::jsonb
        ELSE COALESCE(
            (SELECT jsonb_agg(
                        jsonb_build_object('step', t.rn, 'name', t.nm)
                        ORDER BY t.rn)
               FROM (
                   SELECT row_number() OVER (ORDER BY s.step_number) AS rn,
                          s.name          AS nm
                     FROM module_approval_steps s
                    WHERE s.module_id = p_module_id
                      AND s.is_active
               ) t),
            jsonb_build_array(
                jsonb_build_object('step', 1, 'name', 'Review'))
        )
    END
$$;

COMMENT ON FUNCTION resolve_step_plan(bigint) IS
    'Snapshotted onto the request at submit time, so changing a '
    'module''s chain never alters a request already in flight.';

-- ---------------------------------------------------------------------
-- CARS
-- The first module. Every approvable module needs the same three
-- things: a row_version column, a unique_key rule, and a JSON schema.
-- ---------------------------------------------------------------------

CREATE TABLE cars (
    id                      bigserial    PRIMARY KEY,

    number_plate            text         NOT NULL,
    normalized_number_plate text         NOT NULL
                                         GENERATED ALWAYS AS
                                         (upper(regexp_replace(number_plate, '[[:space:]-]', '', 'g')))
                                         STORED,
    manufacturer            text         NOT NULL,
    make                    text         NOT NULL,

    -- Business state. Independent of deleted_at: an inactive car is
    -- still present, a deleted car is gone.
    status                  text         NOT NULL DEFAULT 'active',

    -- Optimistic concurrency token. Every write that changes this row
    -- must increment it, including soft delete and restore.
    row_version             integer      NOT NULL DEFAULT 1,

    created_by_id           bigint       NOT NULL REFERENCES users (id),
    created_on              timestamptz  NOT NULL DEFAULT now(),

    updated_by_id           bigint       REFERENCES users (id),
    updated_on              timestamptz,

    -- Most recent approval that wrote this row, not the original one.
    -- For a module that does not require approval this is the person
    -- who submitted the change.
    approved_by_id          bigint       NOT NULL REFERENCES users (id),
    approved_on             timestamptz  NOT NULL,

    deleted_at              timestamptz,
    deleted_by_id           bigint       REFERENCES users (id),

    CONSTRAINT cars_status_ck      CHECK (status IN ('active', 'inactive')),
    CONSTRAINT cars_row_version_ck CHECK (row_version >= 1),
    CONSTRAINT cars_plate_ck       CHECK (length(btrim(number_plate)) > 0),
    CONSTRAINT cars_deleted_ck     CHECK ((deleted_at IS NULL) = (deleted_by_id IS NULL)),
    CONSTRAINT cars_updated_ck     CHECK ((updated_by_id IS NULL) = (updated_on IS NULL))
);

-- A soft-deleted car releases its plate. Only live rows are constrained.
CREATE UNIQUE INDEX cars_active_plate_uk
    ON cars (normalized_number_plate)
    WHERE deleted_at IS NULL;

CREATE INDEX cars_live_idx ON cars (status) WHERE deleted_at IS NULL;

COMMENT ON COLUMN cars.row_version IS
    'Incremented by every write, including soft delete and restore. '
    'Approval of an update is conditional on this matching '
    'approval_requests.base_record_version.';

COMMENT ON COLUMN cars.approved_by_id IS
    'Approver of the most recent change to this row.';

-- ---------------------------------------------------------------------
-- APPROVAL_REQUESTS
-- One row per submitted request, across all modules. Mutable while it
-- is open; the immutable record of what happened lives in
-- approval_history and approval_step_decisions.
--
-- A request exists only once it has been submitted. Work in progress
-- lives in approval_drafts.
-- ---------------------------------------------------------------------

CREATE TABLE approval_requests (
    id                     bigserial    PRIMARY KEY,

    module_id              bigint       NOT NULL REFERENCES modules (id),

    -- Target record in the module's own table. NULL for a create until
    -- the moment it is approved, then set to the row that was created.
    -- No foreign key is possible: the target table varies by module.
    record_id              bigint,

    request_type           text         NOT NULL,

    -- Full records, not patches. old_data is the target as it stood
    -- when the draft was opened; new_data is the complete proposed
    -- record.
    old_data               jsonb,
    new_data               jsonb        NOT NULL,
    payload_schema_version integer      NOT NULL,

    -- The target's row_version when the draft was opened, i.e. the
    -- version the requester was looking at while editing. Approval
    -- refuses to write if the target has moved on since.
    base_record_version    integer,

    -- Module-specific natural key derived from new_data. For cars this
    -- is normalize_plate(new_data->>'number_plate').
    unique_key             text         NOT NULL,

    request_reason         text,
    decision_reason        text,

    status                 text         NOT NULL DEFAULT 'pending',

    -- Reviewer rejections so far, against a limit snapshotted from the
    -- module at first submit. Reaching the limit makes the rejection
    -- final: the request stays 'rejected' but can no longer be
    -- resubmitted. See is_resubmittable.
    rejection_count        integer      NOT NULL DEFAULT 0,
    rejection_limit        integer      NOT NULL,

    -- Starts at 1 at first submit. Bumped by every edit and by every
    -- resubmission. A reviewer decision names the revision it applies
    -- to, so an edit cannot slip past a reviewer, and approvals given
    -- before an edit stop counting.
    request_revision_count integer      NOT NULL DEFAULT 1,

    -- Multi-step approval. step_plan is the chain snapshotted from the
    -- module at submit, so editing a module's chain never alters a
    -- request already in flight. An empty array means no review was
    -- required, which is how requires_approval = false records itself.
    --
    -- current_step is the step awaiting a decision. It stops at the
    -- last step rather than running past it, so status says whether
    -- the chain finished. is_last_step says whether this is the step
    -- whose approval finishes it.
    current_step           integer      NOT NULL DEFAULT 1,
    step_plan              jsonb        NOT NULL,

    -- First submission, and the most recent one. They differ once a
    -- rejected request has been resubmitted.
    created_on             timestamptz  NOT NULL DEFAULT now(),
    submitted_on           timestamptz  NOT NULL DEFAULT now(),
    updated_on             timestamptz  NOT NULL DEFAULT now(),

    requested_by_id        bigint       NOT NULL REFERENCES users (id),

    -- Cache of the latest decision at any step. approval_history and
    -- approval_step_decisions are authoritative.
    reviewed_by_id         bigint       REFERENCES users (id),
    reviewed_on            timestamptz,

    -- Rejected, with attempts left: the requester may edit and
    -- resubmit. Every query for "is this still open" uses this one
    -- definition rather than re-deriving it.
    is_resubmittable       boolean      GENERATED ALWAYS AS
                                        (status = 'rejected'
                                         AND rejection_count < rejection_limit)
                                        STORED,

    -- True when approving the current step finishes the chain. False
    -- for an empty chain, where there is nothing to approve.
    is_last_step           boolean      GENERATED ALWAYS AS (
                                            CASE WHEN jsonb_typeof(step_plan) = 'array'
                                                 THEN jsonb_array_length(step_plan) > 0
                                                      AND current_step = jsonb_array_length(step_plan)
                                                 ELSE false
                                            END
                                        ) STORED,

    CONSTRAINT approval_requests_request_type_ck CHECK (
        request_type IN ('create', 'update', 'delete', 'restore')
    ),

    -- Draft is not a status. Drafts are a different table.
    --
    --   open:      pending, rejected (while attempts remain)
    --   closed:    approved, discarded, expired, withdrawn, conflicted,
    --              and rejected once the limit is reached
    --
    -- withdrawn and conflicted are closed on purpose: the payload is
    -- copied into a new draft, and approval_drafts.source_request_id
    -- records where it came from.
    CONSTRAINT approval_requests_status_ck CHECK (
        status IN ('pending', 'approved', 'rejected', 'discarded',
                   'expired', 'withdrawn', 'conflicted')
    ),

    CONSTRAINT approval_requests_revision_ck   CHECK (request_revision_count >= 1),
    CONSTRAINT approval_requests_rejections_ck CHECK (rejection_count >= 0),
    CONSTRAINT approval_requests_limit_ck      CHECK (rejection_limit >= 1),
    CONSTRAINT approval_requests_schema_ck     CHECK (payload_schema_version >= 1),

    -- Never past the limit, and never rejected without a rejection.
    CONSTRAINT approval_requests_within_limit_ck CHECK (
        rejection_count <= rejection_limit
    ),
    CONSTRAINT approval_requests_rejected_ck CHECK (
        status <> 'rejected' OR rejection_count >= 1
    ),

    -- unique_key is normalized by the module handler before it is
    -- stored. The database can only check it is trimmed and non-empty.
    CONSTRAINT approval_requests_unique_key_ck CHECK (
        unique_key = btrim(unique_key) AND length(unique_key) > 0
    ),

    -- A create carries no baseline, and gains its record_id only on
    -- approval.
    CONSTRAINT approval_requests_create_shape_ck CHECK (
        request_type <> 'create'
        OR (
            old_data IS NULL
            AND base_record_version IS NULL
            AND (record_id IS NOT NULL) = (status = 'approved')
        )
    ),

    -- Everything but a create must name its target and its baseline.
    CONSTRAINT approval_requests_target_shape_ck CHECK (
        request_type NOT IN ('update', 'delete', 'restore')
        OR (
            record_id IS NOT NULL
            AND old_data IS NOT NULL
            AND base_record_version IS NOT NULL
        )
    ),

    -- Delete and restore carry no edits: what is shown to the reviewer is
    -- the record as it stands, and approving changes only whether it is
    -- deleted.
    CONSTRAINT approval_requests_no_edits_ck CHECK (
        request_type NOT IN ('delete', 'restore')
        OR new_data = old_data
    ),

    -- deleted_at and deleted_by_id are never payload. Only approving a
    -- delete sets them and only approving a restore clears them, so a
    -- payload that carries them is refused, whatever the request type.
    CONSTRAINT approval_requests_reserved_keys_ck CHECK (
        NOT (new_data ?| ARRAY['deleted_at', 'deleted_by_id'])
        AND (old_data IS NULL
             OR NOT (old_data ?| ARRAY['deleted_at', 'deleted_by_id']))
    ),

    -- A reviewer decision requires an identified reviewer and a time.
    CONSTRAINT approval_requests_decision_ck CHECK (
        status NOT IN ('approved', 'rejected')
        OR (reviewed_by_id IS NOT NULL AND reviewed_on IS NOT NULL)
    ),

    CONSTRAINT approval_requests_reviewer_ck CHECK (
        (reviewed_by_id IS NULL) = (reviewed_on IS NULL)
    ),

    CONSTRAINT approval_requests_step_plan_type_ck CHECK (
        jsonb_typeof(step_plan) = 'array'
    ),
    CONSTRAINT approval_requests_current_step_ck CHECK (
        current_step >= 1
        AND CASE WHEN jsonb_typeof(step_plan) = 'array'
                 THEN jsonb_array_length(step_plan) = 0
                      OR current_step <= jsonb_array_length(step_plan)
                 ELSE false
            END
    )
);

-- Only one pending request may hold a given natural key per module.
-- Open rejected requests and every closed one deliberately reserve
-- nothing, and drafts have no key at all.
CREATE UNIQUE INDEX approval_requests_pending_unique_key_uk
    ON approval_requests (module_id, unique_key)
    WHERE status = 'pending';

-- Only one pending update, delete or restore per target record. They
-- share one index on purpose: a record that is being deleted cannot also
-- be updated, and a deleted one cannot be restored twice.
CREATE UNIQUE INDEX approval_requests_pending_record_uk
    ON approval_requests (module_id, record_id)
    WHERE status = 'pending'
      AND request_type IN ('update', 'delete', 'restore');

-- Reviewer queue, requester's own list, per-record history, and the
-- two expiry scans: pending requests waiting on a reviewer, and open
-- rejected ones waiting on the requester.
CREATE INDEX approval_requests_review_idx
    ON approval_requests (module_id, status, submitted_on);
CREATE INDEX approval_requests_requester_idx
    ON approval_requests (requested_by_id, status, updated_on DESC);
CREATE INDEX approval_requests_record_idx
    ON approval_requests (module_id, record_id)
    WHERE record_id IS NOT NULL;
CREATE INDEX approval_requests_expiry_pending_idx
    ON approval_requests (submitted_on)
    WHERE status = 'pending';
CREATE INDEX approval_requests_expiry_rejected_idx
    ON approval_requests (reviewed_on)
    WHERE is_resubmittable;

CREATE TRIGGER approval_requests_touch
    BEFORE UPDATE ON approval_requests
    FOR EACH ROW EXECUTE FUNCTION touch_updated_on();

COMMENT ON COLUMN approval_requests.record_id IS
    'Target row in the module table. No FK is possible across modules, '
    'so the handler must confirm the row exists, belongs to this module '
    'and is not soft-deleted.';

COMMENT ON COLUMN approval_requests.request_revision_count IS
    'Starts at 1 at first submit. Bumped by every edit and every '
    'resubmission. Approval and rejection must match the revision the '
    'reviewer was shown.';

COMMENT ON COLUMN approval_requests.base_record_version IS
    'Target row_version when the draft was opened, which is the version '
    'the requester was looking at while editing. Not refreshed at '
    'submit: refreshing it there would stamp a payload built from an '
    'old version as if it were built from the current one, and approval '
    'would overwrite the newer changes.';

COMMENT ON COLUMN approval_requests.is_resubmittable IS
    'status = rejected and rejection_count < rejection_limit. The single '
    'definition of an open rejected request.';

COMMENT ON COLUMN approval_requests.is_last_step IS
    'True when approving the current step finishes the chain. The '
    'approval transaction reads this to decide between advancing '
    'current_step and writing the record.';

-- ---------------------------------------------------------------------
-- APPROVAL_DRAFTS
-- Work in progress: payloads nobody has asked a reviewer to look at.
-- Private to the owner, mutable, hard-deleted, never audited.
--
-- One table for every module, with the payload as unvalidated JSON.
-- Validation happens at submit, against the module's current schema. A
-- draft written under an older schema is either migrated by the module
-- handler or refused with field-level errors and left editable, which
-- is why payload_schema_version is kept.
--
-- Nothing here reserves anything. There is no unique_key, because the
-- key is derived at submit and only a pending request holds it.
-- ---------------------------------------------------------------------

CREATE TABLE approval_drafts (
    id                     bigserial    PRIMARY KEY,

    module_id              bigint       NOT NULL REFERENCES modules (id),
    owner_id               bigint       NOT NULL REFERENCES users (id),

    request_type           text         NOT NULL,

    -- Target of an update. NULL for a create.
    record_id              bigint,

    -- Captured when the draft is opened, from the record the user is
    -- looking at, and carried unchanged onto the request. Submit
    -- compares it with the target's current row_version and refuses on
    -- a mismatch, so a stale draft cannot overwrite newer changes. A
    -- draft that sat for a month failing here is the intended outcome.
    base_record_version    integer,
    old_data               jsonb,

    -- Unvalidated. The only database-level requirement is that it is a
    -- JSON object.
    new_data               jsonb        NOT NULL DEFAULT '{}'::jsonb,
    payload_schema_version integer      NOT NULL,
    request_reason         text,

    -- Set when the system created this draft from a request that was
    -- withdrawn or ended in a conflict, so the lineage is traceable.
    source_request_id      bigint       REFERENCES approval_requests (id),

    created_on             timestamptz  NOT NULL DEFAULT now(),
    updated_on             timestamptz  NOT NULL DEFAULT now(),

    CONSTRAINT approval_drafts_request_type_ck CHECK (
        request_type IN ('create', 'update', 'delete', 'restore')
    ),
    CONSTRAINT approval_drafts_schema_ck CHECK (payload_schema_version >= 1),
    CONSTRAINT approval_drafts_payload_ck CHECK (
        jsonb_typeof(new_data) = 'object'
    ),

    -- Shape only, not payload validation: everything but a create names
    -- its target and the baseline it started from, and a create has
    -- neither.
    CONSTRAINT approval_drafts_create_shape_ck CHECK (
        request_type <> 'create'
        OR (record_id IS NULL
            AND base_record_version IS NULL
            AND old_data IS NULL)
    ),
    CONSTRAINT approval_drafts_target_shape_ck CHECK (
        request_type NOT IN ('update', 'delete', 'restore')
        OR (record_id IS NOT NULL
            AND base_record_version IS NOT NULL
            AND old_data IS NOT NULL)
    ),
    CONSTRAINT approval_drafts_no_edits_ck CHECK (
        request_type NOT IN ('delete', 'restore')
        OR new_data = old_data
    ),
    CONSTRAINT approval_drafts_reserved_keys_ck CHECK (
        NOT (new_data ?| ARRAY['deleted_at', 'deleted_by_id'])
        AND (old_data IS NULL
             OR NOT (old_data ?| ARRAY['deleted_at', 'deleted_by_id']))
    )
);

CREATE INDEX approval_drafts_owner_idx
    ON approval_drafts (owner_id, module_id, updated_on DESC);
CREATE INDEX approval_drafts_idle_idx
    ON approval_drafts (updated_on);

CREATE TRIGGER approval_drafts_touch
    BEFORE UPDATE ON approval_drafts
    FOR EACH ROW EXECUTE FUNCTION touch_updated_on();

-- ---------------------------------------------------------------------
-- APPROVAL_STEP_DECISIONS
-- One row per step decision, append-only. The record of who signed off
-- on what.
--
-- request_revision_count is part of the key, and that is the whole
-- point: an edit bumps it, so decisions taken on an earlier revision
-- no longer satisfy the chain. Without that, somebody could get step
-- one signed off on a harmless payload and then change it.
-- Resubmitting a rejected request also bumps it, so the same step can
-- be decided again on the next attempt.
--
-- This table, not approval_history, owns the step facts: which step,
-- which revision, what was decided, by whom. History
-- carries the narrative and points here through step_decision_id.
--
-- Deliberately never partitioned. It is small, it holds no JSON, and it
-- is the part of the audit trail that has to outlive history retention.
-- ---------------------------------------------------------------------

CREATE TABLE approval_step_decisions (
    id                     bigserial    PRIMARY KEY,
    approval_request_id    bigint       NOT NULL REFERENCES approval_requests (id),

    step_number            integer      NOT NULL,
    request_revision_count integer      NOT NULL,

    decision               text         NOT NULL,
    reason                 text,

    decided_by_id          bigint       NOT NULL REFERENCES users (id),
    decided_on             timestamptz  NOT NULL DEFAULT now(),

    CONSTRAINT step_decisions_decision_ck CHECK (
        decision IN ('approved', 'rejected')
    ),
    CONSTRAINT step_decisions_step_ck     CHECK (step_number >= 1),
    CONSTRAINT step_decisions_revision_ck CHECK (request_revision_count >= 1)
);

-- A step may be decided once per revision. A reviewer who wants to
-- change their mind needs the requester to produce a new revision.
CREATE UNIQUE INDEX step_decisions_once_uk
    ON approval_step_decisions (approval_request_id, step_number,
                                request_revision_count);

CREATE INDEX step_decisions_request_idx
    ON approval_step_decisions (approval_request_id, decided_on, id);

CREATE TRIGGER step_decisions_append_only
    BEFORE UPDATE OR DELETE ON approval_step_decisions
    FOR EACH ROW EXECUTE FUNCTION forbid_mutation();

-- ---------------------------------------------------------------------
-- APPROVAL_HISTORY
-- Append-only. The authoritative account of every state change of a
-- submitted request, including edits, which the mutable request row
-- cannot preserve.
--
-- Drafts leave no trace here. A request's first event is always
-- submitted (or auto_approved).
-- ---------------------------------------------------------------------

CREATE TABLE approval_history (
    id                     bigserial    PRIMARY KEY,
    approval_request_id    bigint       NOT NULL REFERENCES approval_requests (id),

    action                 text         NOT NULL,
    from_status            text,
    to_status              text         NOT NULL,

    -- Why, for actions that are not step decisions: a withdrawal, a
    -- conflict, a discard. A step decision's reason lives on the
    -- decision row, which outlives history retention.
    reason                 text,

    -- Revision the action applied to.
    request_revision_count integer      NOT NULL,

    -- The step decision this event records, for the four actions that
    -- are one. NULL for everything else. The step number and the
    -- decider live on that row, so they cannot drift from it.
    step_decision_id       bigint       REFERENCES approval_step_decisions (id),

    -- new_data as it stood immediately after this event.
    data_snapshot          jsonb,

    -- NULL actor means the system acted, as it does on expiry.
    acted_by_id            bigint       REFERENCES users (id),
    acted_on               timestamptz  NOT NULL DEFAULT now(),

    CONSTRAINT approval_history_action_ck CHECK (
        action IN (
            'submitted',      -- (nothing) -> pending
            'edited',         -- payload changed, revision bumped
            'withdrawn',      -- pending -> withdrawn; payload copied to a draft
            'conflicted',     -- pending/rejected -> conflicted; copied to a draft
            'step_approved',  -- one step cleared, chain continues
            'approved',       -- last step cleared, record written
            'auto_approved',  -- (nothing) -> approved; module needs no review
            'rejected',       -- pending -> rejected, attempts remain
            'rejected_final', -- pending -> rejected, limit reached
            'resubmitted',    -- rejected -> pending, back to step 1
            'discarded',      -- rejected -> discarded
            'expired'         -- pending/rejected -> expired
        )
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

    -- Only an opening event has no prior status. A request that never
    -- went through review opens and closes in one event.
    CONSTRAINT approval_history_origin_ck CHECK (
        (from_status IS NULL) = (action IN ('submitted', 'auto_approved'))
    ),

    CONSTRAINT approval_history_revision_ck CHECK (request_revision_count >= 1),

    -- A step decision event points at its decision, and only those
    -- four actions do. auto_approved is excluded: an empty chain has
    -- no steps to decide.
    CONSTRAINT approval_history_step_link_ck CHECK (
        (step_decision_id IS NOT NULL)
        = (action IN ('step_approved', 'approved', 'rejected', 'rejected_final'))
    ),

    -- Only the system may act without an actor, and only on expiry.
    CONSTRAINT approval_history_system_actor_ck CHECK (
        acted_by_id IS NOT NULL OR action = 'expired'
    )
);

CREATE INDEX approval_history_request_idx
    ON approval_history (approval_request_id, acted_on, id);

CREATE TRIGGER approval_history_append_only
    BEFORE UPDATE OR DELETE ON approval_history
    FOR EACH ROW EXECUTE FUNCTION forbid_mutation();

-- ---------------------------------------------------------------------
-- COMMENTS
-- Append-only discussion on a request, pinned to the revision that was
-- on screen when the comment was written.
-- ---------------------------------------------------------------------

CREATE TABLE comments (
    id                     bigserial    PRIMARY KEY,
    approval_request_id    bigint       NOT NULL REFERENCES approval_requests (id),

    -- Keeps "the plate looks wrong" attached to the revision that had
    -- the wrong plate, after the requester has edited it away.
    request_revision_count integer      NOT NULL,

    comment                text         NOT NULL,

    created_by_id          bigint       NOT NULL REFERENCES users (id),
    created_on             timestamptz  NOT NULL DEFAULT now(),

    CONSTRAINT comments_body_ck     CHECK (length(btrim(comment)) > 0),
    CONSTRAINT comments_revision_ck CHECK (request_revision_count >= 1)
);

CREATE INDEX comments_request_idx
    ON comments (approval_request_id, created_on, id);

CREATE TRIGGER comments_append_only
    BEFORE UPDATE OR DELETE ON comments
    FOR EACH ROW EXECUTE FUNCTION forbid_mutation();

-- ---------------------------------------------------------------------
-- Read views
--
-- Actor names live only in users. These views resolve them so that no
-- caller has to remember the join, and so a renamed user is shown
-- correctly on every screen at once.
--
-- Joins are inner where the actor column is NOT NULL and outer where it
-- is nullable. The *_is_deleted flags let the UI mark a former user.
-- ---------------------------------------------------------------------

CREATE VIEW cars_resolved AS
SELECT
    c.id,
    c.number_plate,
    c.normalized_number_plate,
    c.manufacturer,
    c.make,
    c.status,
    c.row_version,
    c.created_by_id,
    cu.name                        AS created_by_name,
    c.created_on,
    c.updated_by_id,
    uu.name                        AS updated_by_name,
    c.updated_on,
    c.approved_by_id,
    au.name                        AS approved_by_name,
    c.approved_on,
    c.deleted_at,
    c.deleted_by_id,
    du.name                        AS deleted_by_name
FROM cars c
JOIN      users cu ON cu.id = c.created_by_id
JOIN      users au ON au.id = c.approved_by_id
LEFT JOIN users uu ON uu.id = c.updated_by_id
LEFT JOIN users du ON du.id = c.deleted_by_id;

CREATE VIEW approval_requests_resolved AS
SELECT
    q.id,
    q.module_id,
    m.slug                         AS module_slug,
    m.display_name                 AS module_name,
    m.requires_approval,
    q.record_id,
    q.request_type,
    q.old_data,
    q.new_data,
    q.payload_schema_version,
    q.base_record_version,
    q.unique_key,
    q.request_reason,
    q.decision_reason,
    q.status,
    q.rejection_count,
    q.rejection_limit,
    q.is_resubmittable,
    q.request_revision_count,

    -- Where the request is in its chain. total_steps is 0 when no
    -- review was required. The step name is shown only while
    -- someone is actually waiting on a step; on a finished request
    -- current_step just records where it ended.
    q.current_step,
    q.is_last_step,
    q.step_plan,
    COALESCE(jsonb_array_length(q.step_plan), 0) AS total_steps,
    CASE WHEN q.status = 'pending'
         THEN q.step_plan -> (q.current_step - 1) ->> 'name' END          AS current_step_name,

    q.created_on,
    q.submitted_on,
    q.updated_on,
    q.requested_by_id,
    ru.name                        AS requested_by_name,
    (ru.deleted_at IS NOT NULL)    AS requested_by_is_deleted,
    q.reviewed_by_id,
    vu.name                        AS reviewed_by_name,
    (vu.deleted_at IS NOT NULL)    AS reviewed_by_is_deleted,
    q.reviewed_on
FROM approval_requests q
JOIN      modules m  ON m.id  = q.module_id
JOIN      users   ru ON ru.id = q.requested_by_id
LEFT JOIN users   vu ON vu.id = q.reviewed_by_id;

-- "The queue" is a query, not a table: requests currently waiting on a
-- reviewer.
CREATE VIEW pending_requests AS
SELECT *
FROM approval_requests_resolved
WHERE status = 'pending';

CREATE VIEW approval_drafts_resolved AS
SELECT
    d.id,
    d.module_id,
    m.slug                         AS module_slug,
    m.display_name                 AS module_name,
    d.owner_id,
    ou.name                        AS owner_name,
    (ou.deleted_at IS NOT NULL)    AS owner_is_deleted,
    d.request_type,
    d.record_id,
    d.base_record_version,
    d.old_data,
    d.new_data,
    d.payload_schema_version,
    d.request_reason,
    d.source_request_id,
    d.created_on,
    d.updated_on
FROM approval_drafts d
JOIN modules m ON m.id  = d.module_id
JOIN users   ou ON ou.id = d.owner_id;

-- The timeline as a reader wants it: every event, with the step facts
-- folded in from the decision it points at. This is the join that
-- answers "what happened to this request", and the reason neither table
-- duplicates the other.
CREATE VIEW approval_history_resolved AS
SELECT
    h.id,
    h.approval_request_id,
    h.action,
    h.from_status,
    h.to_status,

    -- A step decision's reason lives on the decision row; every other
    -- action's lives on the history row.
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

CREATE VIEW step_decisions_resolved AS
SELECT
    d.id,
    d.approval_request_id,
    d.step_number,
    d.request_revision_count,
    d.decision,
    d.reason,
    d.decided_by_id,
    du.name                        AS decided_by_name,
    (du.deleted_at IS NOT NULL)    AS decided_by_is_deleted,
    d.decided_on,
    -- Whether this decision still counts, or was superseded by an edit
    -- or a resubmission.
    (d.request_revision_count = q.request_revision_count) AS is_current
FROM approval_step_decisions d
JOIN approval_requests q ON q.id = d.approval_request_id
JOIN users du            ON du.id = d.decided_by_id;

CREATE VIEW comments_resolved AS
SELECT
    c.id,
    c.approval_request_id,
    c.request_revision_count,
    c.comment,
    c.created_by_id,
    cu.name                        AS created_by_name,
    (cu.deleted_at IS NOT NULL)    AS created_by_is_deleted,
    c.created_on
FROM comments c
JOIN users cu ON cu.id = c.created_by_id;

-- ---------------------------------------------------------------------
-- Expiry
--
-- Time-based expiry only. Closing open requests because their target
-- record or module was deleted is event-driven and handled in the
-- delete transaction, not here.
--
-- Two kinds of request are waiting on someone, and both can go stale:
--   pending     waiting on a reviewer, measured from submitted_on
--   rejected    waiting on the requester to fix and resubmit, measured
--               from reviewed_on, and only while is_resubmittable. A
--               final rejection is already closed and is left alone.
--
-- p_default_days is the system default, supplied by the job from
-- configuration. Passing NULL with no per-module override disables
-- time-based expiry, which is a legitimate configuration.
-- ---------------------------------------------------------------------

CREATE FUNCTION expirable_requests(p_default_days integer)
RETURNS TABLE (
    request_id      bigint,
    module_slug     text,
    status          text,
    waiting_since   timestamptz,
    threshold_days  integer,
    waiting_days    integer,
    current_step    integer
)
LANGUAGE sql
STABLE
AS $$
    SELECT
        q.id,
        m.slug,
        q.status,
        w.since,
        COALESCE(m.pending_expiry_days, p_default_days),
        (now()::date - w.since::date),
        q.current_step
    FROM approval_requests q
    JOIN modules m ON m.id = q.module_id
    CROSS JOIN LATERAL (
        SELECT CASE WHEN q.status = 'pending'
                    THEN q.submitted_on
                    ELSE q.reviewed_on END AS since
    ) w
    WHERE (q.status = 'pending' OR q.is_resubmittable)
      AND m.expire_pending
      AND COALESCE(m.pending_expiry_days, p_default_days) IS NOT NULL
      AND w.since < now() - make_interval(
              days => COALESCE(m.pending_expiry_days, p_default_days))
    ORDER BY w.since;
$$;

COMMENT ON FUNCTION expirable_requests(integer) IS
    'Requests past their module threshold while waiting on someone. The '
    'caller passes the configured system default; a per-module '
    'pending_expiry_days wins. Read-only: the job expires each id and '
    'writes its history row in one transaction, so a lowered threshold '
    'can be rolled out in batches.';

-- ---------------------------------------------------------------------
-- Closing requests whose target has changed under them
--
-- What counts as "the target no longer fits" depends on the request type:
--
--   update, delete   need a LIVE target, so they expire when it is deleted
--   restore          needs a DELETED target, so it does NOT expire when the
--                    target is deleted (that is its starting point); it
--                    expires when the target is no longer deleted
--   create           has no target
--
-- Both functions are event-driven, called by the transaction that
-- approves a delete, approves a restore, or retires a module. They close
-- the requests and write the history rows in that same transaction, and
-- return the ids they closed.
-- ---------------------------------------------------------------------

CREATE FUNCTION expire_open_requests_for_target(
    p_module_id         bigint,
    p_record_id         bigint,
    p_target_is_deleted boolean,
    p_except_request_id bigint DEFAULT NULL
) RETURNS SETOF bigint
LANGUAGE plpgsql
AS $$
DECLARE
    r record;
BEGIN
    FOR r IN
        SELECT q.id, q.status, q.request_revision_count
          FROM approval_requests q
         WHERE q.module_id = p_module_id
           AND q.record_id = p_record_id
           AND (q.status = 'pending' OR q.is_resubmittable)
           AND q.id IS DISTINCT FROM p_except_request_id
           AND q.request_type = ANY (
                   CASE WHEN p_target_is_deleted
                        THEN ARRAY['update', 'delete']
                        ELSE ARRAY['restore'] END)
         ORDER BY q.id
           FOR UPDATE
    LOOP
        UPDATE approval_requests SET status = 'expired' WHERE id = r.id;

        INSERT INTO approval_history (approval_request_id, action, from_status,
                                      to_status, reason, request_revision_count)
        VALUES (r.id, 'expired', r.status, 'expired',
                CASE WHEN p_target_is_deleted THEN 'target was deleted'
                     ELSE 'target is no longer deleted' END,
                r.request_revision_count);

        RETURN NEXT r.id;
    END LOOP;
END
$$;

COMMENT ON FUNCTION expire_open_requests_for_target(bigint, bigint, boolean, bigint) IS
    'Call in the transaction that deletes (true) or restores (false) a '
    'record. Expires the open requests that need the opposite state, '
    'leaving the ones that need the state the record is now in.';

CREATE FUNCTION expire_open_requests_for_module(p_module_id bigint)
RETURNS SETOF bigint
LANGUAGE plpgsql
AS $$
DECLARE
    r record;
BEGIN
    FOR r IN
        SELECT q.id, q.status, q.request_revision_count
          FROM approval_requests q
         WHERE q.module_id = p_module_id
           AND (q.status = 'pending' OR q.is_resubmittable)
         ORDER BY q.id
           FOR UPDATE
    LOOP
        UPDATE approval_requests SET status = 'expired' WHERE id = r.id;

        INSERT INTO approval_history (approval_request_id, action, from_status,
                                      to_status, reason, request_revision_count)
        VALUES (r.id, 'expired', r.status, 'expired', 'module was retired',
                r.request_revision_count);

        RETURN NEXT r.id;
    END LOOP;
END
$$;

COMMENT ON FUNCTION expire_open_requests_for_module(bigint) IS
    'Call in the transaction that retires a module. Every open request, '
    'of every type including restore, expires.';

-- Drafts nobody has touched for p_days. Read-only, like the above: the
-- cleanup job deletes them. Drafts have no history to write, so
-- deletion is all there is.
CREATE FUNCTION stale_drafts(p_days integer)
RETURNS TABLE (
    draft_id    bigint,
    module_slug text,
    owner_id    bigint,
    updated_on  timestamptz,
    idle_days   integer
)
LANGUAGE sql
STABLE
AS $$
    SELECT
        d.id,
        m.slug,
        d.owner_id,
        d.updated_on,
        (now()::date - d.updated_on::date)
    FROM approval_drafts d
    JOIN modules m ON m.id = d.module_id
    WHERE p_days IS NOT NULL
      AND d.updated_on < now() - make_interval(days => p_days)
    ORDER BY d.updated_on;
$$;

COMMENT ON FUNCTION stale_drafts(integer) IS
    'Drafts idle for at least p_days. NULL disables cleanup.';

COMMIT;
