#!/usr/bin/env bash
# Walks through the presentation steps against a running stack:
#   docker compose up --build -d   (then)   ./scripts/demo.sh
# Needs only bash and curl.
set -euo pipefail

API="${API:-http://localhost:${API_PORT:-8000}}"

step() { printf '\n\033[1;32m== %s\033[0m\n' "$1"; }
call() {  # call METHOD PATH [JSON] [extra curl args...]
  local method=$1 path=$2 body=${3:-}
  shift $(( $# < 3 ? $# : 3 ))
  printf '\033[0;36m$ %s %s %s\033[0m\n' "$method" "$path" "$body"
  if [[ -n $body ]]; then
    curl -sS -X "$method" "$API$path" -H 'Content-Type: application/json' -d "$body" \
      -w '\n-> HTTP %{http_code}\n' "$@"
  else
    curl -sS -X "$method" "$API$path" -w '\n-> HTTP %{http_code}\n' "$@"
  fi
}

step "Health check"
call GET /health

step "Create a transfer: customer 1 sends 117.50 to their recipient 1 (fee 3% = 3.53)"
created=$(curl -sS -X POST "$API/transfers" -H 'Content-Type: application/json' \
  -d '{"customerId": 1, "recipientId": 1, "amount": "117.50"}')
echo "$created"
id=$(sed -E 's/.*"id":([0-9]+).*/\1/' <<<"$created")

step "Invalid: amount below the 10.00 minimum"
call POST /transfers '{"customerId": 1, "recipientId": 1, "amount": "5.00"}'

step "Invalid: recipient 3 belongs to a different customer"
call POST /transfers '{"customerId": 1, "recipientId": 3, "amount": "100.00"}'

step "Fetch the new transfer"
call GET "/transfers/$id"

step "Cancel it"
call PATCH "/transfers/$id/cancel"

step "Cancel it again: 409, it is no longer PENDING"
call PATCH "/transfers/$id/cancel"

step "Retry-safe create: the same Idempotency-Key twice makes one transfer"
call POST /transfers '{"customerId": 2, "recipientId": 3, "amount": 50}' -H 'Idempotency-Key: demo-key-1' -D - -o /dev/null
call POST /transfers '{"customerId": 2, "recipientId": 3, "amount": 50}' -H 'Idempotency-Key: demo-key-1' -D - -o /dev/null

step "Customer 1's PENDING transfers, newest first"
call GET "/customers/1/transfers?status=PENDING"

step "The three queries (db/queries.sql)"
docker compose exec -T db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -f /queries/queries.sql'
