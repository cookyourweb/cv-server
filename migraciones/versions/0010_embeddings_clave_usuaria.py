"""Embeddings keyed by (usuario_id, notion_page_id), not by notion_page_id alone.

With `notion_page_id` as the primary key, the upsert `ON CONFLICT (notion_page_id)` let one
user overwrite another user's embedding row and take it over. Each user now owns her own row
per page. Existing rows are unique by page, so they are unique by (user, page) too.

Revision ID: 0010_embeddings_clave_usuaria
Revises: 0009_trabajos_cv
"""
from alembic import op
from sqlalchemy import text

revision = "0010_embeddings_clave_usuaria"
down_revision = "0009_trabajos_cv"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE embeddings_oferta DROP CONSTRAINT embeddings_oferta_pkey")
    op.execute("ALTER TABLE embeddings_oferta ADD PRIMARY KEY (usuario_id, notion_page_id)")


def downgrade() -> None:
    # Going back to one row per page is only possible while no page has rows for two users:
    # refuse instead of silently deleting someone's data.
    duplicadas = op.get_bind().execute(text(
        "SELECT count(*) FROM (SELECT notion_page_id FROM embeddings_oferta "
        "GROUP BY notion_page_id HAVING count(*) > 1) d")).scalar_one()
    if duplicadas:
        raise RuntimeError(f"{duplicadas} pages have embeddings for more than one user; "
                           "downgrade would lose data")
    op.execute("ALTER TABLE embeddings_oferta DROP CONSTRAINT embeddings_oferta_pkey")
    op.execute("ALTER TABLE embeddings_oferta ADD PRIMARY KEY (notion_page_id)")
