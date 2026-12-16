"""Retire stored daily energy totals. Hourly facts remain the source of truth."""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "9b6a2c83f105"
down_revision: Union[str, None] = "5e49a21bd063"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Block concurrent imports between the empty-table check and the drop.
    op.execute("LOCK TABLE fact_energy_daily IN ACCESS EXCLUSIVE MODE NOWAIT")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM fact_energy_daily) THEN
                RAISE EXCEPTION 'fact_energy_daily is not empty. Back up and reconcile daily rows before upgrading.';
            END IF;
        END $$;
    """)
    op.drop_table("fact_energy_daily")


def downgrade() -> None:
    op.create_table(
        "fact_energy_daily",
        sa.Column("energy_id", sa.Integer(), primary_key=True),
        sa.Column("ts", sa.Date(), nullable=False),
        sa.Column("energy_kwh", sa.Float(), nullable=False),
        sa.Column("source_type", sa.String(32), nullable=False),
        sa.Column("source_batch_id", sa.UUID(), sa.ForeignKey("ingest_batch.batch_id")),
        sa.Column("source_api_endpoint", sa.Text()),
        sa.Column("source_device_id", sa.String(64)),
        sa.Column("ingested_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("datasource_id", sa.Integer(), sa.ForeignKey("datasource.id", name="fk_energy_daily_datasource")),
        sa.UniqueConstraint("source_batch_id", "ts", name="uq_energy_daily_batch_ts"),
        sa.UniqueConstraint("datasource_id", "ts", name="uq_energy_daily_datasource_ts"),
    )
    op.create_index("idx_energy_daily_batch", "fact_energy_daily", ["source_batch_id"])
    op.create_index("idx_energy_daily_source", "fact_energy_daily", ["source_type", "source_device_id"])
    op.create_index("idx_energy_daily_ts", "fact_energy_daily", ["ts"])
    op.create_index("idx_energy_daily_datasource", "fact_energy_daily", ["datasource_id"])
