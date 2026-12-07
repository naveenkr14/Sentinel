"""Add investigation cases with preserved evidence, reviews and business history."""

from alembic import op

from app.investigation_schema import APPEND_ONLY_TABLES, CASE_TABLES, CREATE_CASE_TABLES, REVIEW_CAN_BE_DECIDED

revision = "0005_cases"
down_revision = "0004_jobs"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL search_path = public, pg_catalog, pg_temp")
    for statement in CREATE_CASE_TABLES:
        op.execute(statement)
    op.execute("""CREATE FUNCTION public.reject_investigation_history_change() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'Investigation history is append-only'; END;
        $$""")
    for table in APPEND_ONLY_TABLES:
        op.execute(f"""CREATE TRIGGER investigation_append_only BEFORE UPDATE OR DELETE ON public.{table}
            FOR EACH ROW EXECUTE FUNCTION public.reject_investigation_history_change()""")
    op.execute(f"""CREATE FUNCTION public.guard_investigation_review() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'UPDATE' AND ({REVIEW_CAN_BE_DECIDED}) THEN RETURN NEW; END IF;
            RAISE EXCEPTION 'Investigation review history is append-only';
        END;
        $$""")
    op.execute("""CREATE TRIGGER investigation_review_guard BEFORE UPDATE OR DELETE ON public.investigation_reviews
        FOR EACH ROW EXECUTE FUNCTION public.guard_investigation_review()""")


def downgrade():
    op.execute("""DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM public.investigation_cases) THEN
            RAISE EXCEPTION 'Investigation history requires export and an approved downgrade plan';
        END IF;
    END $$""")
    for table in reversed(CASE_TABLES):
        op.drop_table(table, schema="public")
    op.execute("DROP FUNCTION public.reject_investigation_history_change()")
    op.execute("DROP FUNCTION public.guard_investigation_review()")
