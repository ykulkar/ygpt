#!/bin/sh
# Daily Japan Food Map backup: consistent DB copy + photos (hard-linked between days, so unchanged photos take no extra space). Keeps 14 days.
set -e
B=/home/ygpt/foodmap/backups; D=$(date +%F); PREV=$(ls -1d "$B"/20* 2>/dev/null | tail -1)
mkdir -p "$B/$D"
docker exec japan_food_map python -c "import sqlite3;s=sqlite3.connect('/data/food.db');d=sqlite3.connect('/data/backup.db');s.backup(d);d.close()"
mv /home/ygpt/foodmap/data/backup.db "$B/$D/food.db"
rsync -a --delete ${PREV:+--link-dest="$PREV/media"} /home/ygpt/foodmap/data/photos /home/ygpt/foodmap/data/thumbs "$B/$D/media/"
find "$B" -mindepth 1 -maxdepth 1 -type d -name '20*' -mtime +14 -exec rm -rf {} +
