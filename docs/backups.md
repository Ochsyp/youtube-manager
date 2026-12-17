# Backups, migrations and restore

<!-- doc-check: runbook -->

How youtube-manager copies its database, what happens when a release migrates it, and how to
restore a copy or rehearse an upgrade.

- [The copies](#the-copies)
- [Daily snapshots](#daily-snapshots)
- [Before a migration](#before-a-migration)
- [Older releases on a newer database](#older-releases-on-a-newer-database)
- [Restore](#restore)
- [Rehearse an upgrade](#rehearse-an-upgrade)

## The copies

Both services copy the database into `data/backups`, beside `youtube.db`, with SQLite's backup
API. Each copy is one consistent snapshot, taken while both services run, and a single
self-contained file.

> **Warning:** a plain copy of `youtube.db` can catch it mid-write. Restore from these copies.

| Copy | Written by | When | Kept |
|---|---|---|---|
| `youtube-daily-<UTC time>.db` | the worker | each day, from `YTM_DB_SNAPSHOT_TIME` | the newest 7 |
| `youtube-pre-v<new version>-from-v<old version>-<UTC time>.db` | the web UI | before it migrates to a newer schema | the newest 3 for each pair of versions |

The versions in a pre-migration copy's name are schema versions, such as `youtube-pre-v3-from-v2-…`,
not release numbers. Pre-migration copies from earlier upgrades stay until you delete them.

## Daily snapshots

- **The time.** `YTM_DB_SNAPSHOT_TIME` is a UTC time, HH:MM, after which the worker writes the
  day's snapshot; `TZ` does not change it. The default is `00:30`. Any other value is
  logged at ERROR, and the default is used.
- **Between jobs.** The worker takes the snapshot between jobs. If a download is running at that
  time, the snapshot waits for it, and for the filing and subscription check after it.
- **A late start.** If no snapshot exists since the last scheduled time, the worker writes one as
  soon as it starts.

If the host backs up `/app/data`, set `YTM_DB_SNAPSHOT_TIME` far enough before that backup.

## Before a migration

When a release brings a newer schema, the web UI migrates the database at its start:

```mermaid
flowchart TD
  A[Web UI starts on an older schema] --> D[Copy to youtube-pre-v...db]
  D --> B{Copy written?}
  B -->|no| C["ERROR logged, nothing migrated:<br>the web UI does not start"]
  B -->|yes| E[Migrate one step, in one transaction]
  E --> F{Step failed?}
  F -->|yes| G["That step rolled back, ERROR logged:<br>the web UI does not start"]
  F -->|no| H{More steps?}
  H -->|yes| E
  H -->|no| I[Both services run]
```

1. The web UI first copies the database to `youtube-pre-v<new version>-from-v<old version>-<UTC
   time>.db`. A start that keeps failing takes a copy each time.
2. It then migrates the database one step at a time, each step in one transaction. A step that
   fails is rolled back: the database stays at the last step that completed, and the web UI does
   not start.
3. The log names the copy, and each table's row count before and after.
4. The worker waits up to 300 seconds for the web UI to finish. Only if the web UI has not
   finished by then does the worker exit with status 1, so a restart policy brings it back.

> **Warning:** every start that migrates needs free space on the `/app/data` volume for that
> copy. If the copy cannot be written, nothing is migrated: the web UI logs an ERROR and does not
> start, and the worker exits when its 300-second wait runs out.

## Older releases on a newer database

| The database's schema is | What the release does |
|---|---|
| newer, but only by additions to this release's schema (releases 1.1.0 and later) | it runs, and logs a warning |
| from a later major release | both services log an ERROR and exit, and keep restarting that way |

On a schema from a later major release, run that release, or restore a copy from before it.

> **Warning:** releases before 1.1.0 ignore the schema version. Never run one on a database that
> a major release has migrated.

## Restore

1. Stop both containers:

```sh
docker compose -f compose.example.yaml stop
```

2. Move the database files aside. With the example's volumes they are in `data/` beside
   `compose.example.yaml`.

   > **Warning:** move `youtube.db` and every `youtube.db-*` file beside it (`-wal`, `-shm`,
   > `-journal`) together, and keep them: they hold the current state. Moving them all stops
   > SQLite from applying an old journal to the snapshot.

   Move them into a new directory. The files belong to `PUID`, so this may need `sudo`.
3. Copy the snapshot from `data/backups/` into `data/` as `youtube.db`.

   > **Warning:** to undo an update, take the `youtube-pre-v…` copy that the update made, not a
   > daily snapshot: one taken after the update holds the migrated schema.

4. To go back to the release the copy came from, set `YTM_VERSION` in `.env` to that release: the
   line you wrote down before the update ([Update](../README.md#update), step 2).

   > **Warning:** a copy from an older schema is migrated again by a newer release, after its own
   > pre-migration copy. Set the older release first if you restore the copy to undo an update.

5. Start both containers:

```sh
docker compose -f compose.example.yaml up -d
```

## Rehearse an upgrade

Try a new release's migration on a copy, on any machine with Docker:

1. Copy the newest snapshot into an empty directory, as `youtube.db`.
2. From that directory, let the new release migrate it:

   ```sh
   docker run --rm --user "$(id -u):$(id -g)" -v "$PWD:/app/data" --entrypoint python \
     ghcr.io/ochsyp/youtube-manager:<version> \
     -c "from youtube_manager import applog, database; applog.configure(); database.initialize_database()"
   ```

3. Check the log: every table the database had keeps its row count. No output means that release
   has no schema change for this database.
