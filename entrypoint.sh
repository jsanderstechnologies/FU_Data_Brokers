#!/bin/sh
set -eu

DATA_DIR="${DATA_DIR:-/data}"
FDB_HOME="${FDB_HOME:-${DATA_DIR}/fdb}"

mkdir -p "${DATA_DIR}" "${FDB_HOME}"

if [ "$(id -u)" = "0" ]; then
    chown -R appuser:appuser "${DATA_DIR}"
    exec gosu appuser "$@"
fi

exec "$@"
