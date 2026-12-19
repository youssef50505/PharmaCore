#!/usr/bin/env bash
# session-shard.sh - run one CI shard of the backend suite, so a session can verify without the whole suite.
#
# CI splits tests/test_*.py across four shards by the checksum of each file's name (ci.yml, job
# "backend tests (py3.12 shard N/4)"). This reproduces that split exactly, so "shard 3 is green" here means the
# same files CI's shard 3 runs. The whole suite is ~6 minutes on one CPU and ~22 on a two-core container; one
# shard is a quarter of it, which is the difference between verifying and skipping verification.
#
# Usage:
#   ./scripts/session-shard.sh --shards             # what each shard holds, and how many tests
#   ./scripts/session-shard.sh --shard 3            # the exact files CI's shard 3 runs
#   ./scripts/session-shard.sh --area attendance    # files whose name contains the word, with their shard
#   ./scripts/session-shard.sh --shard 1 -- -x -k health   # extra pytest args after --
#
# Environment:
#   PHARMACORE_SHARD_PY      python to run pytest with (default: backend/.sandbox-venv, then backend/.venv, then python3)
#   PHARMACORE_SHARD_TIMEOUT per-test timeout (default: 120 seconds, pytest-timeout)
#
# Exit code: pytest's own exit code (2 for a usage error).

set -u
cd "$(dirname "$0")/.." || exit 1
ROOT=$(pwd)
BACKEND=$ROOT/backend
SHARDS=4

if [ -n "${PHARMACORE_SHARD_PY:-}" ]; then
  PY=$PHARMACORE_SHARD_PY
elif [ -x "$BACKEND/.sandbox-venv/bin/python" ]; then
  PY=$BACKEND/.sandbox-venv/bin/python
elif [ -x "$BACKEND/.venv/bin/python" ]; then
  PY=$BACKEND/.venv/bin/python
else
  PY=python3
fi

usage() {
  sed -n '8,20p' "$0" | sed 's/^# \{0,1\}//'
  exit 2
}

# shard_files <n>: the files CI's shard <n> runs, in the same order. The rule is the checksum of the file's name,
# not its position in the sorted list, so a file keeps its shard when another file is added or renamed.
shard_files() {
  local want=$(( $1 % SHARDS ))
  cd "$BACKEND" || return 1
  local f h
  for f in tests/test_*.py; do
    h=$(printf '%s' "$f" | cksum | cut -d' ' -f1)
    if [ $((h % SHARDS)) -eq "$want" ]; then echo "$f"; fi
  done | sort
}

run_files() {  # run_files <label> <file...>
  local label=$1
  shift
  local count=$#
  if [ "$count" -eq 0 ]; then
    echo "no files in $label" >&2
    return 2
  fi
  echo "==> $label: $count files, python $("$PY" -c 'import sys;print(".".join(map(str,sys.version_info[:3])))' 2>/dev/null)"
  local start=$SECONDS rc=0
  ( cd "$BACKEND" && "$PY" -m pytest "$@" -q -rs --timeout="${PHARMACORE_SHARD_TIMEOUT:-120}" ) || rc=$?
  echo "==> $label finished in $((SECONDS - start))s (exit $rc)"
  return $rc
}

mode=${1:-}
case "$mode" in
  --shards)
    cd "$BACKEND" || exit 1
    for n in $(seq 1 $SHARDS); do
      files=$(shard_files "$n")
      echo "shard $n/$SHARDS: $(echo "$files" | grep -c . ) files"
    done
    ;;
  --shard)
    n=${2:-}
    case "$n" in
      1|2|3|4) ;;
      *) echo "--shard needs 1, 2, 3 or 4" >&2; usage ;;
    esac
    shift 2
    [ "${1:-}" = "--" ] && shift
    files=$(shard_files "$n")
    # shellcheck disable=SC2086  # the file list is meant to split into arguments
    run_files "shard $n/$SHARDS" $files "$@"
    ;;
  --area)
    area=${2:-}
    [ -z "$area" ] && usage
    shift 2
    [ "${1:-}" = "--" ] && shift
    cd "$BACKEND" || exit 1
    files=""
    for f in tests/test_*.py; do
      case "$f" in
        *"$area"*)
          h=$(printf '%s' "$f" | cksum | cut -d' ' -f1)
          echo "  $f  -> shard $(( (h % SHARDS) == 0 ? SHARDS : (h % SHARDS) ))/$SHARDS"
          files="$files $f"
          ;;
      esac
    done
    if [ -z "$files" ]; then echo "no test file matches '$area'" >&2; exit 2; fi
    # shellcheck disable=SC2086
    run_files "area '$area'" $files "$@"
    ;;
  -h|--help|help)
    usage
    ;;
  *)
    usage
    ;;
esac
