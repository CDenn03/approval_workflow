REVOKE INSERT, UPDATE, DELETE ON public.modules FROM approval_app, approval_maint;
GRANT UPDATE (requires_approval, max_rejections, expire_pending, pending_expiry_days)
    ON public.modules TO approval_app;

REVOKE EXECUTE ON FUNCTION public.expire_open_requests_for_module(bigint)
    FROM PUBLIC, approval_app, approval_maint;

CREATE OR REPLACE FUNCTION public.ensure_history_partition(p_month date)
RETURNS text
LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    month_start date := date_trunc('month', p_month)::date;
    part_name text := 'approval_history_' || to_char(month_start, 'YYYY_MM');
BEGIN
    EXECUTE format(
        'CREATE TABLE IF NOT EXISTS public.%I PARTITION OF public.approval_history '
        'FOR VALUES FROM (%L) TO (%L)',
        part_name, month_start, (month_start + interval '1 month')::date
    );
    RETURN part_name;
END
$$;

REVOKE EXECUTE ON FUNCTION public.ensure_history_partition(date)
    FROM PUBLIC, approval_app, approval_maint;

CREATE OR REPLACE FUNCTION public.ensure_history_partitions(p_months_ahead integer DEFAULT 3)
RETURNS SETOF text
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    IF p_months_ahead < 0 THEN
        RAISE EXCEPTION 'p_months_ahead must not be negative';
    END IF;
    FOR i IN 0..p_months_ahead LOOP
        RETURN NEXT public.ensure_history_partition(
            (date_trunc('month', now()) + make_interval(months => i))::date
        );
    END LOOP;
END
$$;

REVOKE EXECUTE ON FUNCTION public.ensure_history_partitions(integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.ensure_history_partitions(integer)
    TO approval_app, approval_maint;

CREATE FUNCTION public.preview_history_prune(p_retention_months integer)
RETURNS TABLE (partition_name text, upper_bound date, dropped boolean)
LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    IF p_retention_months IS NULL OR p_retention_months < 1 THEN
        RAISE EXCEPTION 'p_retention_months must be at least 1; refusing to prune';
    END IF;

    RETURN QUERY
        SELECT child.relname::text, bounds.upper_date, false
        FROM pg_inherits AS inheritance
        JOIN pg_class AS child ON child.oid = inheritance.inhrelid
        CROSS JOIN LATERAL (
            SELECT pg_get_expr(child.relpartbound, child.oid) AS expression
        ) AS definition
        CROSS JOIN LATERAL (
            SELECT (regexp_match(
                definition.expression, 'TO \(''([0-9]{4}-[0-9]{2}-[0-9]{2})'
            ))[1]::date AS upper_date
        ) AS bounds
        WHERE inheritance.inhparent = 'public.approval_history'::regclass
          AND child.relnamespace = 'public'::regnamespace
          AND definition.expression NOT LIKE '%MINVALUE%'
          AND bounds.upper_date <= (
              date_trunc('month', now()) - make_interval(months => p_retention_months)
          )::date
        ORDER BY bounds.upper_date;
END
$$;

REVOKE EXECUTE ON FUNCTION public.preview_history_prune(integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.preview_history_prune(integer)
    TO approval_app, approval_maint;

CREATE OR REPLACE FUNCTION public.prune_history_partitions(
    p_retention_months integer,
    p_execute boolean DEFAULT false
)
RETURNS TABLE (partition_name text, upper_bound date, dropped boolean)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    candidate record;
BEGIN
    FOR candidate IN SELECT * FROM public.preview_history_prune(p_retention_months)
    LOOP
        IF p_execute THEN
            EXECUTE format('DROP TABLE public.%I', candidate.partition_name);
        END IF;
        RETURN QUERY SELECT candidate.partition_name, candidate.upper_bound, p_execute;
    END LOOP;
END
$$;

REVOKE EXECUTE ON FUNCTION public.prune_history_partitions(integer, boolean)
    FROM PUBLIC, approval_app;
GRANT EXECUTE ON FUNCTION public.prune_history_partitions(integer, boolean)
    TO approval_maint;
