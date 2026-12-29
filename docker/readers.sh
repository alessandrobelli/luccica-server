#!/usr/bin/env bash
# "readers" in the container: docker exec -it <container> readers pair (raccontami_sync/readers.py)
cd /opt/raccontami/server
exec /opt/raccontami/env/bin/python -m raccontami_sync.readers "$@"
