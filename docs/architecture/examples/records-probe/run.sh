#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Records R0: one Odoo version at a time, on a throwaway database made here and dropped at the end.
#
#     PYTHON=/path/to/python ODOO=/path/to/odoo-source bash run.sh 19 8197
#
# Creates turbodoo_r0_<version> (base only), seeds it (seed.py), starts Odoo on 127.0.0.1:<port> with one process,
# runs probe.py, stops Odoo and drops the database and its filestore. Keys stay in work/ (mode 0600) only while it
# runs. Writes results-<version>.jsonl next to this script.
set -euo pipefail
version=$1 port=$2
here=$(cd "$(dirname "$0")" && pwd)
work="$here/work/$version"
db="turbodoo_r0_$version"
: "${PYTHON:?PYTHON: the Python that runs this Odoo}" "${ODOO:?ODOO: the Odoo source folder}"
if psql -lqt | cut -d'|' -f1 | grep -qw "$db"; then echo "$db exists already: not touching it" >&2; exit 1; fi
mkdir -p "$work" && chmod 700 "$work"
printf '[options]\nlist_db = False\nhttp_interface = 127.0.0.1\n' > "$work/odoo.conf"
bin=(nice "$PYTHON" "$ODOO/odoo-bin")
opts=(-c "$work/odoo.conf" -d "$db" --db-filter "^$db\$"
      --addons-path "$ODOO/addons,$ODOO/odoo/addons" --data-dir "$work/data" --workers 0 --max-cron-threads 0)
cleanup() {
  [ -n "${server:-}" ] && kill "$server" 2>/dev/null && wait "$server" 2>/dev/null || true
  mkdir -p "$here/logs-$version" && cp "$work"/*.log "$here/logs-$version/" 2>/dev/null || true
  dropdb --if-exists "$db" && rm -rf "$work"
  echo "dropped $db and its files" >&2
}
trap cleanup EXIT
"${bin[@]}" "${opts[@]}" -i base --stop-after-init --log-level warn
umask 077
"${bin[@]}" shell "${opts[@]}" --log-level warn < "$here/seed.py" 2>"$work/seed.log" | grep '^{"keys"' > "$work/keys.json"
"${bin[@]}" "${opts[@]}" --http-port "$port" --gevent-port $((port + 100)) --log-level warn >"$work/server.log" 2>&1 &
server=$!
for _ in $(seq 60); do curl -s -o /dev/null "http://127.0.0.1:$port/web/health" && break; sleep 2; done
python3 "$here/probe.py" --url "http://127.0.0.1:$port" --db "$db" --seed "$work/keys.json" > "$here/results-$version.jsonl"
"$PYTHON" -c "import sys; print(sys.version.split()[0])" > "$here/versions-$version.txt"
"$PYTHON" "$ODOO/odoo-bin" --version >> "$here/versions-$version.txt"
git -C "$ODOO" log -1 --format='%H %cs' >> "$here/versions-$version.txt" 2>/dev/null || true
