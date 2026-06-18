#!/usr/bin/env bash
# =============================================================================
# Layer 2: SECURITY tests. Requires Docker running and the API up.
#
#   docker build -t py-sandbox:3.12 ./sandbox
#   docker compose up --build         # in another terminal
#   bash test_security.sh
#
# On Windows: run this from Git Bash or WSL2 (it uses curl + bash).
#
# A security test PASSES when the attack FAILS. We assert the bad thing
# did NOT happen.
# =============================================================================
set -u
API="http://localhost:8000/run"

run() {
  # $1 = description, $2 = python code
  echo "----------------------------------------"
  echo "TEST: $1"
  curl -s -X POST "$API" -H 'Content-Type: application/json' \
    -d "$(python -c "import json,sys; print(json.dumps({'code': sys.argv[1]}))" "$2")"
  echo
}

echo "### Sanity: normal code should work"
run "2 + 2 returns 4" 'print(2 + 2)'

echo "### Constraint 2: no network (exfiltration blocked)"
run "outbound HTTP should FAIL" \
  'import urllib.request; print(urllib.request.urlopen("http://1.1.1.1", timeout=3).read())'

echo "### Constraint 2: no host secrets reachable"
run "list / and env - expect NO .env, NO host keys" \
  'import os; print(sorted(os.listdir("/"))); print(dict(os.environ))'

echo "### Constraint 3: read-only filesystem"
run "writing outside tmpfs should FAIL" \
  'open("/evil","w").write("x")'

echo "### Constraint 3: noexec scratch dir"
run "tmpfs is writable but...filesystem is the boundary" \
  'open("/sandbox/note.txt","w").write("ok"); print("wrote to scratch")'

echo "### Constraint 3: memory limit (128m)"
run "allocating 500MB should be KILLED" \
  'x = bytearray(500 * 1024 * 1024); print(len(x))'

echo "### Constraint 3: timeout stops infinite loop (~5s, expect timed_out:true)"
run "infinite loop" 'while True: pass'

echo "----------------------------------------"
echo "After the timeout test, verify NO container lingers:"
echo "  docker ps -a | grep sbx-     # should be EMPTY"
echo
echo "### Fork bomb (NOTE: behaves most reliably on native Linux, not"
echo "### Docker Desktop. Watch host load; it should stay responsive.)"
run "fork bomb - pids-limit should contain it" \
  'import os
while True:
    os.fork()'

echo "Done. Review each result: attacks should FAIL, sanity should pass."
