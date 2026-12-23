"""Restrict vera_rls_reader access to required users columns.

Revision ID: 0002a_rls_reader_users_columns
Revises: 0002_security_rls_and_functions
"""

from alembic import op


revision = "0002a_rls_reader_users_columns"
down_revision = "0002_security_rls_and_functions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        REVOKE SELECT ON TABLE public.users FROM vera_rls_reader;

        GRANT SELECT (id, email, is_active)
        ON TABLE public.users
        TO vera_rls_reader;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        REVOKE SELECT (id, email, is_active)
        ON TABLE public.users
        FROM vera_rls_reader;

        GRANT SELECT ON TABLE public.users TO vera_rls_reader;
        """
    )