#!/usr/bin/env bash
set -euo pipefail

project_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

profile="all"
if [[ "${1:-}" =~ ^(unit|connection|protocol|types|execution|pool|sqlalchemy|all)$ ]]; then
    profile="$1"
    shift
fi

extra_args=(--kes-require password)
case "$profile" in
    unit) paths=(tests/kes); extra_args=(-m unit) ;;
    connection) paths=(tests/kes/connection_initialization) ;;
    protocol) paths=(tests/kes/protocol_and_async) ;;
    types) paths=(tests/kes/types_and_codecs) ;;
    execution) paths=(tests/kes/execution_transactions_statements
                      tests/kes/procedures_and_results) ;;
    pool) paths=(tests/kes/pool) ;;
    sqlalchemy) paths=(tests/kes/sqlalchemy_dialect) ;;
    all) paths=(tests/kes) ;;
esac

cd "$project_dir"
PYTHONPATH="$project_dir${PYTHONPATH:+:$PYTHONPATH}" \
    exec python3 -m pytest "${extra_args[@]}" "${paths[@]}" "$@"
