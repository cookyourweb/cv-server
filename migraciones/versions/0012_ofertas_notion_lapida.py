"""Let a personal row that the Notion bridge points at be deleted (D21).

0011 declares `ON DELETE SET NULL` on `ofertas_notion` but its CHECK demanded that a NULL row be
marked ambiguous, so deleting a copied offer (or the account owning it) was rejected. The mapping
now stays as a tombstone: page id kept, user and row NULL, `ambigua` false. Old email links get
the same 404 as an unknown id, and a re-run of the copy knows the page was already handled.

Revision ID: 0012_ofertas_notion_lapida
Revises: 0011_catalogo_y_capa_usuaria
"""
from alembic import op
from sqlalchemy import text

revision = "0012_ofertas_notion_lapida"
down_revision = "0011_catalogo_y_capa_usuaria"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE ofertas_notion "
               "DROP CONSTRAINT ofertas_notion_check, "
               "ADD CONSTRAINT ofertas_notion_ambigua_sin_fila "
               "CHECK (NOT ambigua OR oferta_usuaria_id IS NULL)")


def downgrade() -> None:
    # The old CHECK cannot hold a tombstone, and marking it ambiguous or dropping it would lose data.
    lapidas = op.get_bind().execute(text(
        "SELECT count(*) FROM ofertas_notion WHERE oferta_usuaria_id IS NULL AND NOT ambigua")).scalar_one()
    if lapidas:
        raise RuntimeError(f"ofertas_notion has {lapidas} page(s) whose personal row was deleted; "
                           "downgrade would lose data")
    op.execute("ALTER TABLE ofertas_notion "
               "DROP CONSTRAINT ofertas_notion_ambigua_sin_fila, "
               "ADD CONSTRAINT ofertas_notion_check CHECK ((oferta_usuaria_id IS NULL) = ambigua)")
