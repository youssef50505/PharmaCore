#!/usr/bin/env bash
# Refuses to tag a release unless Main validation on the exact sha concluded success.
# A cancelled or missing Main validation means that head has no verdict: wait for one that does.
# Pre-tag gate for a PharmaCore release.
#
# The rule this enforces: a release is cut only from a commit whose Main validation
# run passed. A green pull request is a statement about that pull request; a green CI
# run on main is not a verdict on main either. Main validation is, and it has no tip
# guard, so it is the only run that answers "is this head green".
#
# A head whose Main validation was cancelled (a newer push landed while it was pending)
# has no verdict. The answer is to wait for a head that has one, never to tag the head
# you happen to have.
#
# Usage:
#   release-gate.sh [--sha <sha>]        check only, exit 0 only when every gate passes
#   release-gate.sh --tag [--sha <sha>]  check, then create and push the annotated tag
#
# Token: point TOKEN_FILE at a file holding a GitHub token with repo access.
set -uo pipefail
REPO=youssef50505/PharmaCore
TOKEN_FILE=${TOKEN_FILE:?set TOKEN_FILE to a file holding a GitHub token with repo access}
API=https://api.github.com/repos/$REPO
TOKEN=$(cat "$TOKEN_FILE")
H=(-H "Authorization: Bearer $TOKEN" -H "Accept: application/vnd.github+json")

do_tag=0; sha=""
while [ $# -gt 0 ]; do
  case "$1" in
    --tag) do_tag=1; shift ;;
    --sha) sha="$2"; shift 2 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

fail() { echo "STOP: $*"; exit 1; }

[ -n "$sha" ] || sha=$(curl -sS -m 20 "${H[@]}" "$API/commits/main" | jq -r '.sha // empty')
[ -n "$sha" ] || fail "could not read main head"
echo "head under test: $sha"

# 1. The version the tag would carry, read from the commit itself, not from a branch name.
v_desktop=$(curl -sS -m 20 "${H[@]}" "https://raw.githubusercontent.com/$REPO/$sha/desktop/package.json" | jq -r '.version // empty')
v_frontend=$(curl -sS -m 20 "${H[@]}" "https://raw.githubusercontent.com/$REPO/$sha/frontend/package.json" | jq -r '.version // empty')
v_lock_desktop=$(curl -sS -m 20 "${H[@]}" "https://raw.githubusercontent.com/$REPO/$sha/desktop/package-lock.json" | jq -r '.version // empty')
v_lock_frontend=$(curl -sS -m 20 "${H[@]}" "https://raw.githubusercontent.com/$REPO/$sha/frontend/package-lock.json" | jq -r '.version // empty')
v_backend=$(curl -sS -m 20 "${H[@]}" "https://raw.githubusercontent.com/$REPO/$sha/backend/app/main.py" | grep -o 'version="[0-9][0-9.]*"' | head -1 | cut -d'"' -f2)
echo "versions: desktop=$v_desktop frontend=$v_frontend lock_desktop=$v_lock_desktop lock_frontend=$v_lock_frontend backend=$v_backend"
[[ "$v_desktop" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || fail "desktop/package.json version '$v_desktop' is not X.Y.Z"
for pair in "frontend/package.json:$v_frontend" "desktop/package-lock.json:$v_lock_desktop" "frontend/package-lock.json:$v_lock_frontend" "backend/app/main.py:$v_backend"; do
  [ "${pair##*:}" = "$v_desktop" ] || fail "version files disagree: ${pair%%:*} is '${pair##*:}', desktop/package.json is '$v_desktop'"
done

# 2. Main validation must have concluded success on this exact sha.
mv=$(curl -sS -m 25 "${H[@]}" "$API/actions/workflows/main-validation.yml/runs?head_sha=$sha&per_page=10")
mv_state=$(echo "$mv" | jq -r --arg s "$sha" '[.workflow_runs[]? | select(.head_sha==$s)] | sort_by(.created_at) | last | "\(.status // "none")/\(.conclusion // "none")"')
echo "main validation on $sha: $mv_state"
case "$mv_state" in
  completed/success) ;;
  completed/cancelled) fail "Main validation on $sha was cancelled by a newer push, so this head has no verdict. Wait for the newest head to conclude, then run this again." ;;
  none/*) fail "Main validation never ran on $sha. Wait for a head it ran on." ;;
  *) fail "Main validation on $sha is $mv_state, not success." ;;
esac

# 3. CI on the same sha must be green too (that is what the release notes and the installer build assume).
ci_state=$(curl -sS -m 25 "${H[@]}" "$API/actions/runs?head_sha=$sha&per_page=50" | jq -r '[.workflow_runs[]? | select(.name=="CI")] | sort_by(.created_at) | last | "\(.status // "none")/\(.conclusion // "none")"')
echo "CI on $sha: $ci_state"
[ "$ci_state" = "completed/success" ] || fail "CI on $sha is $ci_state, not success."

# 4. The version must not already carry a tag.
existing=$(curl -sS -o /dev/null -w '%{http_code}' -m 20 "${H[@]}" "$API/git/ref/tags/v$v_desktop")
echo "tag v$v_desktop exists: $([ "$existing" = "200" ] && echo yes || echo no)"
[ "$existing" = "404" ] || fail "tag v$v_desktop already exists; nothing to release."

echo "GATE PASS: $sha is green on Main validation and CI, and version $v_desktop has no tag."

if [ "$do_tag" -eq 1 ]; then
  obj=$(curl -sS -m 20 -X POST "${H[@]}" "$API/git/tags" \
        -d "{\"tag\":\"v$v_desktop\",\"message\":\"Release v$v_desktop\",\"object\":\"$sha\",\"type\":\"commit\"}" | jq -r '.sha // empty')
  [ -n "$obj" ] || fail "could not create the tag object"
  curl -sS -m 20 -X POST "${H[@]}" "$API/git/refs" -d "{\"ref\":\"refs/tags/v$v_desktop\",\"sha\":\"$obj\"}" | jq -c '{ref, object: .object.sha}'
  echo "TAGGED v$v_desktop -> $sha (tag object $obj). The Desktop Release workflow starts on its own; watch it to publication."
fi
