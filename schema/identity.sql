CREATE TABLE roles (
    id bigserial PRIMARY KEY,
    code text NOT NULL UNIQUE,
    grant_version bigint NOT NULL DEFAULT 1
);

CREATE TABLE permissions (
    code text PRIMARY KEY
);

CREATE TABLE access_rights (
    role_id bigint NOT NULL REFERENCES roles(id),
    permission_code text NOT NULL REFERENCES permissions(code),
    PRIMARY KEY (role_id, permission_code)
);

ALTER TABLE users
    ADD COLUMN username text UNIQUE,
    ADD COLUMN email text UNIQUE,
    ADD COLUMN password_hash text,
    ADD COLUMN role_id bigint REFERENCES roles(id),
    ADD COLUMN is_enabled boolean NOT NULL DEFAULT false,
    ADD CONSTRAINT users_username_canonical_ck CHECK (username ~ '^[a-z0-9][a-z0-9_.-]{2,63}$'),
    ADD CONSTRAINT users_email_canonical_ck CHECK (email = lower(email) AND position('@' IN email) > 1),
    ADD CONSTRAINT users_enabled_credentials_ck CHECK (
        NOT is_enabled OR (username IS NOT NULL AND password_hash IS NOT NULL AND role_id IS NOT NULL)
    );

CREATE TABLE user_sessions (
    id uuid PRIMARY KEY,
    user_id bigint NOT NULL REFERENCES users(id),
    idle_expires_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz
);
CREATE INDEX user_sessions_user_idx ON user_sessions(user_id);

CREATE TABLE refresh_tokens (
    token_hash text PRIMARY KEY,
    session_id uuid NOT NULL REFERENCES user_sessions(id) ON DELETE CASCADE,
    consumed_at timestamptz
);
CREATE INDEX refresh_tokens_session_idx ON refresh_tokens(session_id);

CREATE TABLE credential_tokens (
    token_hash text PRIMARY KEY,
    user_id bigint NOT NULL REFERENCES users(id),
    purpose text NOT NULL CHECK (purpose IN ('activate', 'reset')),
    expires_at timestamptz NOT NULL,
    consumed_at timestamptz
);
CREATE INDEX credential_tokens_user_idx ON credential_tokens(user_id, purpose);

CREATE TABLE auth_rate_limits (
    bucket text PRIMARY KEY,
    reset_at timestamptz NOT NULL,
    attempts integer NOT NULL
);
CREATE INDEX auth_rate_limits_expiry_idx ON auth_rate_limits(reset_at);

CREATE TABLE identity_audit (
    id bigserial PRIMARY KEY,
    event text NOT NULL,
    user_id bigint REFERENCES users(id),
    actor_id bigint REFERENCES users(id),
    detail text,
    occurred_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER identity_audit_append_only BEFORE UPDATE OR DELETE ON identity_audit
    FOR EACH ROW EXECUTE FUNCTION forbid_mutation();

INSERT INTO permissions(code) VALUES
    ('draft.manage'), ('request.submit'), ('request.view'), ('request.view.all'),
    ('request.decide'), ('request.edit'), ('request.withdraw'), ('request.resubmit'),
    ('request.discard'), ('comment.view'), ('comment.create'), ('module.configure'),
    ('jobs.run'), ('identity.manage');

INSERT INTO roles(code) VALUES ('identity-admin');
INSERT INTO access_rights(role_id, permission_code)
    SELECT id, 'identity.manage' FROM roles WHERE code = 'identity-admin';

ALTER TABLE module_approval_steps ADD COLUMN permission_key text;
UPDATE module_approval_steps
    SET permission_key = 'step_' || step_number;
ALTER TABLE module_approval_steps
    ALTER COLUMN permission_key SET NOT NULL,
    ADD CONSTRAINT module_step_permission_key_ck
        CHECK (permission_key ~ '^[a-z][a-z0-9_]{0,79}$' AND permission_key <> 'review'),
    ADD CONSTRAINT module_step_permission_key_uk UNIQUE (module_id, permission_key);

-- Catalog legacy keys separately so already-submitted chains can still be granted.
INSERT INTO permissions(code)
SELECT 'request.decide.' || m.slug || '.legacy_' || md5(step.value->>'name')
FROM approval_requests r
JOIN modules m ON m.id = r.module_id
CROSS JOIN LATERAL jsonb_array_elements(r.step_plan) step
WHERE jsonb_typeof(step.value->'name') = 'string'
ON CONFLICT DO NOTHING;

INSERT INTO permissions(code)
SELECT 'request.decide.' || m.slug || '.' || s.permission_key
FROM module_approval_steps s JOIN modules m ON m.id = s.module_id
ON CONFLICT DO NOTHING;

INSERT INTO permissions(code)
SELECT prefix || m.slug || suffix FROM modules m
CROSS JOIN (VALUES
    ('request.decide.', '.review'), ('request.submit.', '.delete'),
    ('request.submit.', '.restore'), ('request.view.', '')
) AS codes(prefix, suffix)
ON CONFLICT DO NOTHING;

CREATE OR REPLACE FUNCTION resolve_step_plan(p_module_id bigint)
RETURNS jsonb LANGUAGE sql STABLE AS $$
    SELECT CASE
        WHEN NOT (SELECT requires_approval FROM modules WHERE id = p_module_id)
            THEN '[]'::jsonb
        ELSE COALESCE(
            (SELECT jsonb_agg(jsonb_build_object(
                'step', t.rn, 'name', t.name, 'permission_key', t.permission_key
            ) ORDER BY t.rn) FROM (
                SELECT row_number() OVER (ORDER BY step_number) AS rn, name,
                       COALESCE(permission_key, 'step_' || step_number) AS permission_key
                FROM module_approval_steps WHERE module_id = p_module_id AND is_active
            ) t),
            jsonb_build_array(jsonb_build_object(
                'step', 1, 'name', 'Review', 'permission_key', 'review'
            ))
        )
    END
$$;

REVOKE UPDATE, DELETE ON identity_audit FROM approval_app;
REVOKE ALL ON roles, permissions, access_rights, user_sessions, refresh_tokens,
    credential_tokens, auth_rate_limits, identity_audit FROM approval_maint;

CREATE FUNCTION register_module_step_permission() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    NEW.permission_key := COALESCE(NEW.permission_key, 'step_' || NEW.step_number);
    INSERT INTO permissions(code)
        SELECT 'request.decide.' || slug || '.' || NEW.permission_key
        FROM modules WHERE id = NEW.module_id
        ON CONFLICT DO NOTHING;
    RETURN NEW;
END
$$;

CREATE TRIGGER module_step_permission_catalog
    BEFORE INSERT OR UPDATE OF permission_key ON module_approval_steps
    FOR EACH ROW EXECUTE FUNCTION register_module_step_permission();

CREATE FUNCTION register_module_permissions() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO permissions(code) VALUES
        ('request.decide.' || NEW.slug || '.review'),
        ('request.submit.' || NEW.slug || '.delete'),
        ('request.submit.' || NEW.slug || '.restore'),
        ('request.view.' || NEW.slug)
        ON CONFLICT DO NOTHING;
    RETURN NEW;
END
$$;

CREATE TRIGGER module_permission_catalog AFTER INSERT ON modules
    FOR EACH ROW EXECUTE FUNCTION register_module_permissions();
