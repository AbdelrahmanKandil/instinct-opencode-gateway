#!/usr/bin/env bash
# Fail if credentials or session files are tracked, or secrets appear in code.
set -euo pipefail
cd "$(dirname "$0")/.."

fail=0

sensitive=$(git ls-files | grep -E '(^|/)\.env($|\.)|\.session(-journal)?$|(^|/)otp\.txt$|(^|/)password\.txt$|(^|/)last_request\.json$' | grep -v '^\.env\.example$' || true)
if [ -n "$sensitive" ]; then
  echo "ERROR: sensitive files are tracked:"
  echo "$sensitive"
  fail=1
fi

patterns='sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{10,}|-----BEGIN [A-Z ]*PRIVATE KEY-----|TG_API_HASH=[A-Za-z0-9]{8,}'
if git grep -nE "$patterns" -- ':!tests/*' ':!.env.example'; then
  echo "ERROR: possible secret found in tracked files (above)"
  fail=1
fi

if [ "$fail" -eq 0 ]; then
  echo "secret scan: clean"
fi
exit "$fail"
