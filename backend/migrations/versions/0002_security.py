"""Add backend access roles and security events alongside the existing schema."""

from alembic import op

revision = "0002_security"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""ALTER TABLE public.users ADD COLUMN access_role text CHECK (
        access_role IS NULL OR (role = 'ANALYST' AND access_role IN ('SUPERVISOR', 'FRAUD_ANALYST', 'AUDITOR', 'VIEWER'))
    )""")
    op.execute("""CREATE TABLE public.security_events (
        id text COLLATE "C" PRIMARY KEY, event_type text NOT NULL, occurred_at timestamptz NOT NULL,
        actor_id bigint, target_id bigint, request_id text, result text NOT NULL,
        dedupe_key text UNIQUE
    )""")
    op.execute("CREATE INDEX idx_security_events_time ON public.security_events(occurred_at DESC, id)")
    op.execute("CREATE TABLE public.security_admin_guard (id integer PRIMARY KEY CHECK (id = 1))")
    op.execute("INSERT INTO public.security_admin_guard(id) VALUES (1)")


def downgrade():
    # Fail without discarding data or letting a restricted account inherit legacy grants.
    op.execute("""DO $$
    BEGIN
        IF EXISTS (SELECT 1 FROM public.users WHERE access_role IS NOT NULL)
           OR EXISTS (SELECT 1 FROM public.security_events) THEN
            RAISE EXCEPTION 'Security roles and events require export and an approved downgrade plan';
        END IF;
    END $$""")
    op.drop_table("security_admin_guard", schema="public")
    op.drop_table("security_events", schema="public")
    op.drop_column("users", "access_role", schema="public")
