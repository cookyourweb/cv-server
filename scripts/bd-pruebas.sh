#!/usr/bin/env bash
# Levanta/apaga la base de pruebas LOCAL y la deja migrada a `head`.
#   scripts/bd-pruebas.sh up     arranca (Docker si hay daemon; si no, Postgres.app)
#   scripts/bd-pruebas.sh down   apaga y borra todo
# Despues:  export DATABASE_URL_PRUEBAS="$(scripts/bd-pruebas.sh url)"
set -euo pipefail

RAIZ="$(cd "$(dirname "$0")/.." && pwd)"
PUERTO=54329
URL="postgresql://pruebas:pruebas@127.0.0.1:${PUERTO}/pruebas?sslmode=disable"
DATOS="${RAIZ}/.bd-pruebas"            # solo en el modo Postgres.app (esta en .gitignore)
PGAPP="/Applications/Postgres.app/Contents/Versions/latest/bin"
PY="${RAIZ}/.venv/bin/python"; [ -x "$PY" ] || PY="python3"

hay_docker() { command -v docker >/dev/null && docker info >/dev/null 2>&1; }

migrar() {
  (cd "$RAIZ" && DATABASE_URL="$URL" "$PY" -m alembic upgrade head)
}

up() {
  if hay_docker; then
    docker compose -f "${RAIZ}/docker-compose.pruebas.yml" up -d --wait
  elif [ -x "${PGAPP}/initdb" ]; then
    if [ ! -d "$DATOS" ]; then
      pwfile="$(mktemp)"; echo pruebas > "$pwfile"
      "${PGAPP}/initdb" -D "$DATOS" -U pruebas --pwfile="$pwfile" -A scram-sha-256 >/dev/null
      rm -f "$pwfile"
    fi
    "${PGAPP}/pg_ctl" -D "$DATOS" -l "${DATOS}/log.txt" -w \
      -o "-p ${PUERTO} -h 127.0.0.1 -c unix_socket_directories='' -c fsync=off -c synchronous_commit=off -c full_page_writes=off -c shared_buffers=32MB" start >/dev/null
    PGPASSWORD=pruebas "${PGAPP}/psql" -h 127.0.0.1 -p "$PUERTO" -U pruebas -d postgres -tAc \
      "SELECT 1 FROM pg_database WHERE datname='pruebas'" | grep -q 1 ||
      PGPASSWORD=pruebas "${PGAPP}/createdb" -h 127.0.0.1 -p "$PUERTO" -U pruebas pruebas
  else
    echo "No hay Docker en marcha ni Postgres.app. Arranca Docker/colima o instala Postgres.app (con pgvector)." >&2
    exit 1
  fi
  migrar
  echo "Lista. export DATABASE_URL_PRUEBAS=\"${URL}\""
}

down() {
  if hay_docker; then
    docker compose -f "${RAIZ}/docker-compose.pruebas.yml" down -v
  fi
  if [ -d "$DATOS" ]; then
    "${PGAPP}/pg_ctl" -D "$DATOS" -m fast stop >/dev/null 2>&1 || true
    rm -rf "$DATOS"
  fi
}

case "${1:-}" in
  up) up ;;
  down) down ;;
  url) echo "$URL" ;;
  *) echo "Uso: $0 up|down|url" >&2; exit 2 ;;
esac
