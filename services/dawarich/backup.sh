#!/bin/sh
# Daily Dawarich DB backup; keeps 14 days
set -e
D=/home/ygpt/dawarich/backups
docker exec dawarich_db pg_dump -U postgres -Fc dawarich_development > "$D/dawarich-$(date +%F).dump"
find "$D" -name 'dawarich-*.dump' -mtime +14 -delete
