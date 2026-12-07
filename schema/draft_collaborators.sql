-- Draft sharing (S1): owner plus an explicit collaborator list.
-- Only the owner discards or submits; collaborators may view and edit.
-- Apply after schema/postgres.sql.

CREATE TABLE approval_draft_collaborators (
    draft_id    bigint       NOT NULL REFERENCES approval_drafts (id) ON DELETE CASCADE,
    user_id     bigint       NOT NULL REFERENCES users (id),
    added_by_id bigint       NOT NULL REFERENCES users (id),
    added_on    timestamptz  NOT NULL DEFAULT now(),

    PRIMARY KEY (draft_id, user_id)
);

CREATE INDEX approval_draft_collaborators_user_idx
    ON approval_draft_collaborators (user_id);

COMMENT ON TABLE approval_draft_collaborators IS
    'Users invited onto a draft. Owner remains on approval_drafts.owner_id; '
    'only the owner may discard or submit. Collaborators may view and edit.';
