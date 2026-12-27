"""Store final grades separately from AI assessments."""

from alembic import op
import sqlalchemy as sa


revision = "0004_final_grades"
down_revision = "0003_ml_processing"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table, condition in (("attempts", "status = 'accepted'"), ("review_history", "decision = 'accept'")):
        op.add_column(table, sa.Column("final_score", sa.Float()))
        op.add_column(table, sa.Column("final_max_score", sa.Float()))
        op.execute(
            f"UPDATE {table} SET final_score = ai_score, final_max_score = ai_max_score "
            f"WHERE {condition}"
        )


def downgrade() -> None:
    for table in ("review_history", "attempts"):
        op.drop_column(table, "final_max_score")
        op.drop_column(table, "final_score")
