#!/usr/bin/env bash
# Single entry point for the whole orchestration: build, start the stack,
# create the stage database, migrate both databases, run the suite, enforce both budgets and
# tear the stack down. It mirrors .github/workflows/e2e.yml step by step, so a
# local run and the CI run execute the same commands in the same order.
#
# Secrets are minted for this run only when they are absent from the
# environment; nothing is written to the repository and no value is printed.
set -euo pipefail

: "${POSTGRES_USER:?set POSTGRES_USER}"
: "${POSTGRES_DB:?set POSTGRES_DB}"
: "${POSTGRES_STAGE_DB:?set POSTGRES_STAGE_DB}"
: "${S3_BUCKET:?set S3_BUCKET}"
: "${E2E_SUITE_BUDGET_SECONDS:=900}"

if [[ -z "${POSTGRES_PASSWORD:-}" ]]; then POSTGRES_PASSWORD=$(openssl rand -hex 24); fi
# Object store credentials: 3-20 characters for the access key, 8-40 for the
# secret key. These are service limits, so they are minted shorter than the
# database password and the suite token.
if [[ -z "${S3_ACCESS_KEY:-}" ]]; then S3_ACCESS_KEY=$(openssl rand -hex 8); fi
if [[ -z "${S3_SECRET_KEY:-}" ]]; then S3_SECRET_KEY=$(openssl rand -hex 16); fi
if [[ -z "${ACTOR_TOKEN:-}" ]]; then ACTOR_TOKEN=$(openssl rand -hex 24); fi
export POSTGRES_PASSWORD S3_ACCESS_KEY S3_SECRET_KEY ACTOR_TOKEN
# The compose path never needs this: the app container leaves table creation to
# the migration. It is exported here only so a shell that follows these steps
# and then runs the application in process (python -m pytest, serve_app.py)
# finds the same convenience behaviour the README documents.
export APP_CREATE_ALL=1

mkdir -p evidence/screenshots
STACK_START=$(date +%s)

echo '== build the images =='
docker compose build

echo '== start the dependencies =='
docker compose up -d --wait --wait-timeout 240 \
  db redis s3-store-stub site-stub model-gateway-stub crm-stub notifier-stub app
docker compose ps

echo '== create the dedicated schema database =='
docker compose exec -T db psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
  -c "drop database if exists $POSTGRES_STAGE_DB" \
  -c "create database $POSTGRES_STAGE_DB"

echo '== apply the migration =='
docker compose run --rm e2e-tests python scripts/e2e_stages.py schema

echo '== apply the application migration =='
# The application no longer creates tables at boot: its database is brought to
# the same revision the suite database reaches in the previous step.
docker compose run --rm --no-deps app alembic upgrade head

echo '== run the end to end suite =='
docker compose run --rm e2e-tests python scripts/e2e_stages.py suite

echo '== enforce the budget on the suite =='
docker compose run --rm e2e-tests python scripts/e2e_stages.py budget --limit "$E2E_SUITE_BUDGET_SECONDS"

END=$(date +%s)
TOTAL=$((END - STACK_START))
echo "stack elapsed seconds: $TOTAL"
mkdir -p evidence
echo "stack elapsed seconds: $TOTAL" > evidence/stack-duration.txt
cat evidence/stages.jsonl

echo '== enforce the budget on the whole orchestration =='
docker compose run --rm e2e-tests python scripts/e2e_stages.py stack-budget --limit "$E2E_SUITE_BUDGET_SECONDS"

echo '== stop the stack =='
docker compose down -v
