#!/bin/sh
set -e

mkdir -p \
  "${STAGING_DIR:-/data/staging}/usgs" \
  "${STAGING_DIR:-/data/staging}/eonet" \
  "${STAGING_DIR:-/data/staging}/csv_bulletin" \
  "${CSV_INBOX_DIR:-/data/csv_inbox}"

# Export container environment variables so cron jobs can read them
python - <<'EOF'
import os, shlex
with open("/app/cron.env", "w", encoding="utf-8") as f:
    for key, value in sorted(os.environ.items()):
        f.write(f"export {key}={shlex.quote(value)}\n")
EOF

SCHEDULE="${INGEST_CRON_SCHEDULE:-*/5 * * * *}"

# Write cron job file (logs go to container stdout/stderr via /proc/1/fd/1)
cat <<EOF > /etc/cron.d/earthsense
SHELL=/bin/sh
${SCHEDULE} root . /app/cron.env && /usr/local/bin/python -u /app/run_once.py >> /proc/1/fd/1 2>&1
EOF
chmod 0644 /etc/cron.d/earthsense

echo "[ingestor] Running initial startup fetch (including one-off 30-day USGS backfill)..."
python -u /app/run_once.py --backfill || echo "[ingestor] Initial fetch had errors; cron will retry on schedule."

echo "[ingestor] Starting cron scheduler (${SCHEDULE})..."
exec cron -f
