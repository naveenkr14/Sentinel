"""Add durable background jobs, item progress, and the publication outbox."""

from alembic import op

from app.job_schema import CREATE_JOB_TABLES

revision = "0004_jobs"
down_revision = "0003_ingestion"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL search_path = public, pg_catalog, pg_temp")
    for statement in CREATE_JOB_TABLES:
        op.execute(statement)


def downgrade():
    op.execute("""DO $$
    BEGIN
        IF EXISTS (SELECT 1 FROM public.background_jobs) THEN
            RAISE EXCEPTION 'Background jobs require export and an approved downgrade plan';
        END IF;
    END $$""")
    op.drop_table("background_outbox", schema="public")
    op.drop_table("background_job_items", schema="public")
    op.drop_table("background_jobs", schema="public")
