#!/bin/sh
# archive_command for infra/docker-compose.pitr.yml:  sh /usr/local/lib/selia/archive_wal.sh "%p" "%f"
# Durable and idempotent: copy to a temporary name, fsync, rename. A segment that is already archived with the
# same content is a success (PostgreSQL may retry after a crash); different content is refused, never overwritten.
set -eu
src="$1"; name="$2"; dir="${WAL_ARCHIVE_DIR:-/wal_archive}"
if [ -f "$dir/$name" ]; then
  cmp -s "$src" "$dir/$name" && exit 0
  echo "archive_wal: $name already archived with different content; refusing to overwrite" >&2
  exit 1
fi
cp "$src" "$dir/.$name.tmp"
sync "$dir/.$name.tmp"
mv "$dir/.$name.tmp" "$dir/$name"
sync "$dir"
