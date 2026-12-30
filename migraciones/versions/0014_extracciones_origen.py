"""Who paid each extraction (migracion-notion-neon, D38).

`origen`: `bienvenida` (the one the owner pays, one per user and inside the cap), `propia` (her
own key) or `exenta` (an owner account). Existing rows, and rows written by the previous code
while a deploy is in progress, are `bienvenida`. The one-attempt index now covers only those.

Revision ID: 0014_extracciones_origen
Revises: 0013_ficha_usuaria
"""
from alembic import op
from sqlalchemy import text

revision = "0014_extracciones_origen"
down_revision = "0013_ficha_usuaria"
branch_labels = None
depends_on = None

_INDICE = ("CREATE UNIQUE INDEX extracciones_un_intento_por_usuaria ON extracciones (usuario_id) "
           "WHERE usuario_id IS NOT NULL AND estado <> 'fallida'")


def upgrade() -> None:
    op.execute("ALTER TABLE extracciones ADD COLUMN origen text NOT NULL DEFAULT 'bienvenida' "
               "CONSTRAINT extracciones_origen_valido CHECK (origen IN ('bienvenida', 'propia', 'exenta'))")
    op.execute("DROP INDEX extracciones_un_intento_por_usuaria")
    op.execute(_INDICE + " AND origen = 'bienvenida'")


def downgrade() -> None:
    # Without the column those rows would count against the cap and break the one-attempt index.
    otras = op.get_bind().execute(
        text("SELECT count(*) FROM extracciones WHERE origen <> 'bienvenida'")).scalar_one()
    if otras:
        raise RuntimeError(f"extracciones has {otras} rows whose origen is not 'bienvenida'; "
                           "downgrade would lose who paid them")
    op.execute("DROP INDEX extracciones_un_intento_por_usuaria")
    op.execute("ALTER TABLE extracciones DROP COLUMN origen")
    op.execute(_INDICE)
