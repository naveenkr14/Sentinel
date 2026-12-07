"""Add isolated service credentials, webhook receipts, and ingestion audit fields."""

from alembic import op

revision = "0003_ingestion"
down_revision = "0002_security"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""CREATE TABLE public.service_credentials (
        id text COLLATE "C" PRIMARY KEY, label text NOT NULL, secret_hash text NOT NULL,
        scopes text NOT NULL, created_at bigint NOT NULL, expires_at bigint NOT NULL,
        revoked_at bigint, CHECK (expires_at > created_at)
    )""")
    op.execute("""CREATE TABLE public.webhook_receipts (
        source_id text COLLATE "C" NOT NULL, event_id text COLLATE "C" NOT NULL, body_hash text NOT NULL,
        transaction_id text NOT NULL REFERENCES public.transactions(transaction_id) DEFERRABLE INITIALLY DEFERRED,
        received_at bigint NOT NULL,
        PRIMARY KEY (source_id, event_id)
    )""")
    op.execute("CREATE INDEX idx_webhook_receipts_transaction ON public.webhook_receipts(transaction_id)")
    op.execute("ALTER TABLE public.security_events ADD COLUMN service_id text")
    op.execute("ALTER TABLE public.security_events ADD COLUMN details text")


def downgrade():
    op.execute("""DO $$
    BEGIN
        IF EXISTS (SELECT 1 FROM public.service_credentials)
           OR EXISTS (SELECT 1 FROM public.webhook_receipts)
           OR EXISTS (SELECT 1 FROM public.security_events WHERE service_id IS NOT NULL OR details IS NOT NULL) THEN
            RAISE EXCEPTION 'Ingestion state requires export and an approved downgrade plan';
        END IF;
    END $$""")
    op.drop_column("security_events", "details", schema="public")
    op.drop_column("security_events", "service_id", schema="public")
    op.drop_table("webhook_receipts", schema="public")
    op.drop_table("service_credentials", schema="public")
