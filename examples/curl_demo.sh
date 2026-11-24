#!/usr/bin/env bash
# Drive the API from the command line. Start the server first: python -m leadflow serve
set -euo pipefail
BASE=${BASE:-http://127.0.0.1:8000}
DIR=$(cd "$(dirname "$0")" && pwd)

echo "== 1. valid customs enquiry"
curl -s -X POST "$BASE/api/enquiries" -H 'Content-Type: application/json' -H 'Idempotency-Key: demo-1' \
  --data @"$DIR/payloads/customs_valid.json"; echo

echo "== 4. same submission again (duplicate, no new record)"
curl -s -X POST "$BASE/api/enquiries" -H 'Content-Type: application/json' -H 'Idempotency-Key: demo-1' \
  --data @"$DIR/payloads/customs_valid.json"; echo

echo "== 3. missing information (HTTP 422 with next actions)"
curl -s -X POST "$BASE/api/enquiries" -H 'Content-Type: application/json' \
  --data @"$DIR/payloads/missing_info.json"; echo

echo "== queue counts"
curl -s "$BASE/api/summary"; echo
