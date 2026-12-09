"""initial schema: resources, history, search index

Revision ID: 0001
Revises:
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

JSON = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "fhir_resource",
        sa.Column("resource_type", sa.String(64), primary_key=True),
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("version_id", sa.Integer(), nullable=False),
        sa.Column("last_updated", sa.DateTime(), nullable=False),
        sa.Column("deleted", sa.Boolean(), nullable=False),
        sa.Column("patient_id", sa.String(64), nullable=True),
        sa.Column("data", JSON, nullable=True),
    )
    op.create_index("ix_fhir_resource_patient", "fhir_resource", ["patient_id", "resource_type"])
    op.create_index("ix_fhir_resource_updated", "fhir_resource", ["resource_type", "last_updated"])

    op.create_table(
        "fhir_resource_history",
        sa.Column("resource_type", sa.String(64), primary_key=True),
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("version_id", sa.Integer(), primary_key=True),
        sa.Column("method", sa.String(8), nullable=False),
        sa.Column("last_updated", sa.DateTime(), nullable=False),
        sa.Column("data", JSON, nullable=True),
    )
    op.create_index(
        "ix_fhir_history_time", "fhir_resource_history", ["resource_type", "last_updated"]
    )

    op.create_table(
        "fhir_search_index",
        sa.Column("pk", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), primary_key=True,
                  autoincrement=True),
        sa.Column("resource_type", sa.String(64), nullable=False),
        sa.Column("resource_id", sa.String(64), nullable=False),
        sa.Column("param", sa.String(64), nullable=False),
        sa.Column("system", sa.String(256)),
        sa.Column("code", sa.String(256)),
        sa.Column("text", sa.String(1024)),
        sa.Column("text_norm", sa.String(1024)),
        sa.Column("date_low", sa.DateTime()),
        sa.Column("date_high", sa.DateTime()),
        sa.Column("num", sa.Float()),
        sa.Column("ref_type", sa.String(64)),
        sa.Column("ref_id", sa.String(64)),
    )
    op.create_index("ix_si_owner", "fhir_search_index", ["resource_type", "resource_id"])
    op.create_index("ix_si_token", "fhir_search_index", ["resource_type", "param", "code"])
    op.create_index("ix_si_string", "fhir_search_index", ["resource_type", "param", "text_norm"])
    op.create_index("ix_si_date", "fhir_search_index",
                    ["resource_type", "param", "date_low", "date_high"])
    op.create_index("ix_si_num", "fhir_search_index", ["resource_type", "param", "num"])
    op.create_index("ix_si_ref", "fhir_search_index", ["resource_type", "param", "ref_id"])
    op.create_index("ix_si_revref", "fhir_search_index", ["ref_type", "ref_id"])


def downgrade() -> None:
    op.drop_table("fhir_search_index")
    op.drop_table("fhir_resource_history")
    op.drop_table("fhir_resource")
