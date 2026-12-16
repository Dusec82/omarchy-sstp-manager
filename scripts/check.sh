#!/bin/sh
[ -x /usr/bin/python3 ] || exit 42
exec /usr/bin/python3 -I "$(/usr/bin/dirname -- "$0")/setup.py" check
