#!/bin/sh
set -eu
PROJECT_ROOT='/Users/seongjki/Documents/jeju-property-v2'
export TZ=Asia/Seoul
PATH=/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin
export PATH
# launchd uses the Mac's local calendar; refuse a wrongly configured timezone.
[ "$(readlink /etc/localtime)" = '/var/db/timezone/zoneinfo/Asia/Seoul' ] || { echo 'ERROR: Mac timezone is not Asia/Seoul' >&2; exit 1; }
[ "$(date +%H)" = 21 ] || { echo "ERROR: missed 21:00 KST window; manual review required" >&2; exit 1; }
cd "$PROJECT_ROOT"
docker info >/dev/null 2>&1 || { echo 'ERROR: Docker is unavailable; daily run not started' >&2; exit 1; }
exec docker compose -p jeju-property-v2 -f docker-compose.yml -f docker-compose.collectors.yml run -T --rm --no-deps -e V2_COLLECTOR_WRITE_ENABLED=YES -e PYTHONUNBUFFERED=1 v2-collector python -u -m collectors.kcr_crawling --apply
