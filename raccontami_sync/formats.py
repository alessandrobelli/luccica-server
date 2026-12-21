"""The tag in the `format` field of a sync file: written with the new name, read with the old one too.

Since 0.7.0 the server writes `luccica-sync`. Sync files made before keep `raccontami-sync` on the
drive and are served as they are, so a reader takes both (docs/api.md). App 0.5.0 or later
reads both; apps up to 0.4.1 do not look at the tag."""

SYNC = "luccica-sync"  # what a new sync file says (pipeline.Result.to_json)
SYNC_READ = (SYNC, "raccontami-sync")  # what a reader takes: the new tag and the one before the rename
