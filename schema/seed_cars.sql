-- Seed the cars module registry row and a default single-step chain.
-- Idempotent: safe to re-run on an empty or already-seeded database.

INSERT INTO modules (slug, display_name, requires_approval, max_rejections, pending_expiry_days)
VALUES ('cars', 'Cars', true, 3, 30)
ON CONFLICT (slug) DO NOTHING;

INSERT INTO module_approval_steps (module_id, step_number, name)
SELECT m.id, 10, 'Supervisor'
FROM modules m
WHERE m.slug = 'cars'
  AND NOT EXISTS (
      SELECT 1
      FROM module_approval_steps s
      WHERE s.module_id = m.id
  );
