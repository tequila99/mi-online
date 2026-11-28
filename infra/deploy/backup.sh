#!/usr/bin/env bash
# Nightly backup (cron from bootstrap.sh): database dump and session audio into /opt/mockint/backups.
# Keeps KEEP_DAYS of history. Copy the directory off the server: see docs/deploy.md.
set -euo pipefail

cd "$(dirname "$0")"
KEEP_DAYS="${KEEP_DAYS:-14}"
stamp="$(date +%Y%m%d-%H%M%S)"
mkdir -p backups

# The credentials come from the container's own environment, so .env is never sourced here.
docker compose exec -T postgres sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom' \
  > "backups/db-${stamp}.dump"
docker run --rm -v mockint_blobs:/data:ro -v "$PWD/backups:/out" alpine \
  tar -czf "/out/blobs-${stamp}.tar.gz" -C /data .

find backups -type f -mtime "+${KEEP_DAYS}" -delete
echo "backup ${stamp}: $(du -sh backups | cut -f1) in backups/"
