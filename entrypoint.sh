#!/bin/sh
set -e

# /app/data is a Fly volume mount -- empty on the very first boot of a
# fresh volume (Fly mounts it over whatever was in the image at that path,
# so the seed copy has to live elsewhere in the image; see Dockerfile).
# Copying the seed data in only when election.db doesn't exist yet means
# a redeploy (or a restart) never overwrites real data written since that
# first boot -- the whole point of a persistent volume.
if [ ! -f /app/data/election.db ]; then
    echo "First boot: seeding /app/data from the image's baked-in copy..."
    cp -r /app/data_seed/. /app/data/
fi

# --no-server-header: responses do not advertise which server software answers them.
# --ws-max-size: no WebSocket frame larger than the largest one the app accepts (8 MB) is ever buffered.
exec python -m uvicorn app.main:app --host 0.0.0.0 --port 8080 --no-server-header --ws-max-size 8388608
