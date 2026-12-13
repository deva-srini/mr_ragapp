#!/bin/sh
# Container entrypoint: make the data volume writable for the `app` user, then run the command
# as `app`.
#
# Fly mounts the volume at /data owned by root, and a volume has no uid option. The container
# therefore starts as root, and this script only does two things as root:
#   1. hands ownership of anything under $DATA_DIR not already owned by app to app
#      (`chown -h` and `find` without -L, so symlinks are never followed);
#   2. drops to app with `setpriv` (util-linux, part of Debian's essential set) and execs the
#      command. Changing uid from 0 clears the capability sets, so the server runs unprivileged.
# Started as any other user (e.g. `docker run --user app`), it just execs the command.
set -eu

DATA_DIR="${DATA_DIR:-/data}"

if [ "$(id -u)" = "0" ]; then
    mkdir -p "$DATA_DIR"
    find "$DATA_DIR" -xdev \( ! -user app -o ! -group app \) -exec chown -h app:app {} +
    exec setpriv --reuid=app --regid=app --init-groups -- "$@"
fi

exec "$@"
