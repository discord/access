"""pending app group deletion

Revision ID: 008e270bf098
Revises: 7ed9cde00dae
Create Date: 2026-12-16 16:09:58.400364

"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = "008e270bf098"
down_revision = "7ed9cde00dae"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "pending_app_group_deletion",
        sa.Column("group_id", sa.Unicode(length=50), nullable=False),
        sa.Column("plugin_id", sa.Unicode(length=255), nullable=False),
        sa.Column(
            "member_ids",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["group_id"], ["okta_group.id"], name=op.f("fk_pending_app_group_deletion_group_id_okta_group")
        ),
        sa.PrimaryKeyConstraint("group_id", name=op.f("pk_pending_app_group_deletion")),
    )


def downgrade():
    op.drop_table("pending_app_group_deletion")
