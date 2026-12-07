#!/usr/bin/env bash
set -Eeuo pipefail
cd /opt/forkoc
REV="$(git rev-parse "${1:-FETCH_HEAD}^{commit}")"
OLD="$(git rev-parse HEAD)"
git diff --quiet
git diff --cached --quiet
git merge-base --is-ancestor "$OLD" "$REV"
TEST_DIR="$(mktemp -d /tmp/forkoc-v3.XXXXXX)"
git archive "$REV" | tar -x -C "$TEST_DIR"
(
 cd "$TEST_DIR"
 export KOC_TEST_OUTPUT="$TEST_DIR/output"
 export LINE_ADMIN_ACCESS_DB="$TEST_DIR/test.sqlite3"
 PY=/opt/forkoc/.venv/bin/python
 "$PY" -m py_compile app.py line_auth.py admin_access.py tax_rules.py test_workflow.py test_sso.py
 "$PY" - <<'PY'
import re
from pathlib import Path
for name in ('admin','form'):
    source=Path(name+'.html').read_text()
    script=re.search(r'<script>(.*?)</script>',source,re.S).group(1)
    Path(name+'.js').write_text(script)
PY
 if command -v node >/dev/null; then
   node --check admin.js
   node --check form.js
 fi
 "$PY" test_workflow.py
 "$PY" test_sso.py
)
echo "===== ALL TESTS PASSED ====="
echo "PDF review images: $TEST_DIR/output"
echo "Release: $REV"
local_check() {
 for i in $(seq 1 15); do
  if curl -fsS --max-time 3 http://127.0.0.1:18765/health; then
   echo
   return 0
  fi
  sleep 2
 done
 return 1
}
public_check() {
 for i in $(seq 1 12); do
  if curl -fsS --max-time 5 https://koc.beybey.app/health; then
   echo
   return 0
  fi
  sleep 3
 done
 return 1
}
echo "===== PRE-DEPLOY HEALTH ====="
local_check
if ! public_check; then
 echo "PUBLIC CONNECTION FAILED - DEPLOYMENT SKIPPED"
 exit 1
fi
if [ "$OLD" = "$REV" ]; then
 echo "ALREADY DEPLOYED"
 exit 0
fi
echo "IMPORTANT: restarting clears temporary cases and pending links."
read -r -p "Confirm all existing cases are downloaded and no links are pending; type DEPLOY: " CONFIRM </dev/tty
[ "$CONFIRM" = DEPLOY ] || exit 0
git merge --ff-only "$REV"
if ! systemctl restart forkoc.service || ! local_check; then
 git reset --hard "$OLD"
 systemctl restart forkoc.service
 echo "LOCAL DEPLOY FAILED - CODE ROLLED BACK"
 exit 1
fi
echo "===== PUBLIC VERIFICATION ====="
if ! public_check; then
 echo "LOCAL DEPLOY OK; PUBLIC CONNECTION NEEDS CHECKING"
 systemctl show forkoc-tunnel.service -p ActiveState -p Result || true
 exit 1
fi
systemctl is-active forkoc.service
systemctl is-active forkoc-tunnel.service
git log -1 --oneline
echo "===== DEPLOY SUCCESS ====="
