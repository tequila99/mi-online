#!/usr/bin/env bash
# Rolls the stack in /opt/mockint to an image tag: ./deploy.sh <tag>
# GitHub Actions calls it after pushing images; it also works by hand for a rollback.
set -euo pipefail

TAG="${1:?usage: deploy.sh <image tag>}"
cd "$(dirname "$0")"

[ -f .env ] || { echo ".env is missing: copy env.production.example and fill it in" >&2; exit 1; }
if grep -q '^IMAGE_TAG=' .env; then
  sed -i "s/^IMAGE_TAG=.*/IMAGE_TAG=${TAG}/" .env
else
  echo "IMAGE_TAG=${TAG}" >> .env
fi

docker compose pull --quiet
# The agent lets a running interview finish before it stops (stop_grace_period).
docker compose up -d --remove-orphans --wait --wait-timeout 300
docker image prune -f >/dev/null

domain="$(grep '^APP_DOMAIN=' .env | cut -d= -f2-)"
for _ in $(seq 1 30); do
  if curl -fsS "https://${domain}/api/health" >/dev/null 2>&1; then
    echo "deployed ${TAG}: https://${domain}"
    exit 0
  fi
  sleep 2
done
echo "https://${domain}/api/health does not answer; see: docker compose logs caddy api" >&2
exit 1
