# youtube-manager

youtube-manager downloads YouTube videos, playlists and channels and files them into a Jellyfin
library, as named movies and shows with metadata and artwork. It is for one person who runs a
media server at home, with Docker on a Linux host.

## Features

- A web UI to queue single videos, playlists and whole channels, with live progress and a log
  for each download.
- Channel and playlist subscriptions, checked every 30 minutes. Older videos come too if you want.
- Downloads through yt-dlp, with PO tokens from a bgutil provider and JavaScript challenges
  solved by deno.
- Finished downloads are filed as movies, or as Sonarr/Radarr-style shows, with Kodi/Jellyfin
  NFOs, posters and thumbnails. Then Jellyfin is asked to rescan.
- Failed downloads are retried automatically ([Retries](docs/deployment.md#retries-and-stops)).
  The worker recovers jobs after a restart, and handles cancelled and stalled downloads.

## What you need

| Need | Details |
|---|---|
| Docker with Compose, on Linux | amd64 or arm64: the release image is built for both. The worker relies on POSIX process groups |
| A bgutil PO-token provider (recommended) | a `brainicism/bgutil-ytdlp-pot-provider` container the worker can reach ([which release, and why](#the-bgutil-provider)) |
| Network access | YouTube and its CDNs only. Pulling the image needs `ghcr.io` and `pkg-containers.githubusercontent.com`; the provider's image comes from Docker Hub |
| Optional | Jellyfin for the library refresh; an HTTP(S) proxy for egress |

Nothing is fetched from GitHub at run time: yt-dlp's JavaScript challenge solver (yt-dlp-ejs) and
deno, which runs it, ship in the image.

### The bgutil provider

The worker's `Components:` line in its log names the release of the image's bgutil plugin. Each
release's `compose.example.yaml` already names the same one for the provider. Keep them the same:

- The plugin refuses a provider of another major release, and warns about any other difference.
- yt-dlp asks YouTube as one of several clients, and a release can change which. YouTube gives some
  of them the full format list only with a PO token; without one, those get low-bitrate HLS.

The provider does not guarantee that YouTube's bot check ("Sign in to confirm you're not a bot")
stays away. That check often passes by itself after a few hours.

## Install

The example runs a web container and a worker from the same image, next to the bgutil provider.

1. Copy [compose.example.yaml](compose.example.yaml) to the host. Set its host paths, and set
   `YTM_ALLOWED_HOSTS` to the name your reverse proxy serves the UI under.

   > **Warning:** with a Compose file of your own, give the worker a stop grace period of 60
   > seconds, as the example does. Docker's default of 10 seconds can cut off a large copy
   > ([Stopping](docs/deployment.md#retries-and-stops)).

2. Make the library and staging folders writable for the user the containers run as, `PUID` and
   `PGID` (default 1000). The containers do not change the owner of these folders.

   For an existing library, do not run the block below on it. Set `PUID` and `PGID` in the
   example to the library's owner, and create the staging folder owned by those ids.

   For new folders beside the example:

```sh
mkdir -p library staging && sudo chown 1000:1000 library staging
```

3. Beside the example, write an `.env` file with the release to run. Every Compose command for
   this file needs it. The command below names the newest release when this README was written;
   it replaces an existing `.env`:

```sh
echo 'YTM_VERSION=1.6.0' > .env
```

   In production, pin the digest that the release notes list as well:
   `YTM_VERSION=X.Y.Z@sha256:<digest>`. A tag can be moved to another image; a digest cannot.
4. Start it. First note the warning:

   > **Warning:** the web UI has no login. Anyone who can reach it can use it. Keep it on a
   > trusted network behind the reverse proxy, and add a login in the proxy if you need one.

```sh
docker compose -f compose.example.yaml up -d
```

5. Put a reverse proxy in front of the UI, set up as
   [Reverse proxy](docs/deployment.md#reverse-proxy) says.
6. Back up the `/app/data` volume: it holds the database and its copies
   ([docs/backups.md](docs/backups.md)).

Each release is published as `ghcr.io/ochsyp/youtube-manager:X.Y.Z`. The tag `latest` moves with
every release that is not a pre-release.

## Use it

Open the UI under the name the proxy serves it at.

- **Queue a download:** paste a YouTube address and click Download. The page picks Video, Playlist
  or Channel by the address, and you can change it. An address that does not fit stays in the
  field with the reason under it.
- **Subscribe:** on the Subscriptions page, paste the address of a channel or playlist. Choose
  "Older videos too" or "New videos only". Each subscription says when it was last checked. It says
  in red why the checks fail: at once for a channel or playlist that is gone or private, else after
  two hours without a check that worked. Its switch turns the checks off and on.
- **Check a subscription now:** open its "…" menu and click Check now. The check starts within
  seconds, or after the video that downloads right now, and the page shows the result, a failure
  included. The same one can be checked again after 5 minutes, or 30 when YouTube limited requests.
- **Follow a download:** the start page shows what runs, what waits and what did not finish. A
  failure says why, and when the next automatic try comes. A download's page shows its details, the
  videos of a playlist and the end of its log. History lists what finished, failed or was cancelled.
- **Search the history** by title, channel, playlist or address. Every word must occur. Capital
  letters, accents and umlauts make no difference: "uber" finds "Über". A video inside a playlist is
  found too, with a link to it. A playlist found only through such a video is left out of "Select
  several" and "Refresh details of all found" ([what that does](docs/deployment.md#retries-and-stops)).
- **Rarer actions** are behind the "…" button of a row or a list, such as Remove, Cancel all and
  Select several. For a subscription, Get older videos now is there too.
- **Find finished files:** when a download failed although its file is in the library, open the
  "…" menu of the History page and click Check the library for finished files.

### Check that it works

- **Startup log.** The web UI logs `YouTube Manager <version> web UI starting, SQLite <version>`.
  The worker logs a `Components:` line with:
  - the release;
  - the versions of yt-dlp, yt-dlp-ejs and the bgutil plugin;
  - deno's path and the SQLite version.
- **Healthchecks.** The web UI answers `GET /health` without touching the database, and the
  image includes curl to ask it. The worker touches `WORKER_HEARTBEAT_PATH` from every
  long-running loop. Treat the worker as dead once that file is more than 600 seconds old.

## Update

1. Read the sections in [CHANGELOG.md](CHANGELOG.md) of every release between yours and the new
   one, not only the new one's. A major release lists what the host has to change.

   > **Warning:** if one of those sections has a `Migration (cannot be rolled back)` part, the
   > previous release cannot run on the migrated database. Going back then needs the database
   > copy from before the update ([Restore](docs/backups.md#restore)).

2. Write down the `YTM_VERSION` line of your `.env` and the `image:` line of `bgutil-provider` in
   your copy of the example. A way back needs both: steps 4 and 5 replace them, and the database
   copy names schema versions, not releases.
3. Make sure the `/app/data` volume has free space for a copy of the database. A release with a
   newer schema copies it before it migrates, and does not start without the copy.
4. Compare the `bgutil-provider` image in the release's `compose.example.yaml`, at
   `https://github.com/Ochsyp/youtube-manager/blob/vX.Y.Z/compose.example.yaml`, with your copy. If
   the release names a newer one, set it in your copy too
   ([The bgutil provider](#the-bgutil-provider)).
5. Set `YTM_VERSION` in `.env` to the new release, with its digest, and run:

```sh
docker compose -f compose.example.yaml up -d
```

   It pulls the images and recreates the containers together.

Going back to the previous release works the same way, with both lines from step 2, unless the
warning in step 1 applies. To try an update on a copy of the database first, see
[Rehearse an upgrade](docs/backups.md#rehearse-an-upgrade).

## What can go wrong

| What you see | Why | Where to look |
|---|---|---|
| Low-quality downloads | yt-dlp uses a client that needs a PO token, and no bgutil provider of the plugin's major release is reachable | [The bgutil provider](#the-bgutil-provider) |
| "YouTube limits this connection for now" | YouTube's bot check or rate limit, for every video asked for from your address; waiting helps | [The bgutil provider](#the-bgutil-provider), [Retries](docs/deployment.md#retries-and-stops) |
| Every request gets 400 | the `Host` is not in `YTM_ALLOWED_HOSTS`, or a client reaches the published port directly, under another address than `localhost` or `127.0.0.1` | [Host pinning](SECURITY.md#known-exposure) |
| Every POST over plain HTTP gets 403 | the proxy changes `Host`, or drops its port | [Reverse proxy](docs/deployment.md#reverse-proxy) |
| Nothing is filed | the `LIBRARY_SENTINEL` file is missing, or the library is not writable for `PUID` | [The library sentinel](docs/deployment.md#the-library-sentinel), [Install](#install), step 2 |
| The worker restarts in a loop | the staging folder is not writable for `PUID`, or the web UI did not finish a migration | [Install](#install), step 2, [Migrations](docs/backups.md#before-a-migration) |
| A service exits at start | the database has a schema from a later major release, the volume has no room for the pre-migration copy, or a migration step failed | [Older releases on a newer database](docs/backups.md#older-releases-on-a-newer-database), [Migrations](docs/backups.md#before-a-migration) |
| A stop is cut off | the stop grace period is too short for a large copy | [Stopping](docs/deployment.md#retries-and-stops) |

## Repository layout

Each module and script says what it does in its first lines.

```text
youtube_manager/      the app: web UI (app.py), worker, organizer, database, templates/, static/
tests/                the pytest suite; schemas/ holds each schema version for the migration tests
ci/, scripts/         what CI runs: the test stage and the image smoke test
docs/                 deployment, backups and the writing rules
.github/              CI and release workflows, Dependabot, the repository standard's tools
.githooks/            the hooks: no commit to main, no private data
data/                 the SQLite database and its backups, at run time only (git-ignored)
entrypoint.sh         drops root to PUID/PGID and starts the web UI or the worker
requirements*.in      the direct dependencies; the .txt files pin them with hashes
```

## Where the details are

- [docs/deployment.md](docs/deployment.md): how the parts fit, the volumes, the reverse proxy,
  every setting, retries and stops.
- [docs/backups.md](docs/backups.md): database snapshots, migrations, restore, and rehearsing an
  upgrade.
- [SECURITY.md](SECURITY.md): how to report a problem, and what the UI refuses.
- [CHANGELOG.md](CHANGELOG.md): what changed in each release.
- [CONTRIBUTING.md](https://github.com/Ochsyp/youtube-manager/blob/main/CONTRIBUTING.md): tests,
  building from a checkout and the release workflow.

## Licence

MIT License.

The image carries this licence as `/app/LICENSE`. It also holds software by others, each under
its own licence:

- Python, ffmpeg and the other Debian packages;
- deno;
- the Python packages, yt-dlp among them.

Release images carry a provenance attestation of the build and an SBOM that lists the image's
packages. This prints the SBOM:

```sh
docker buildx imagetools inspect ghcr.io/ochsyp/youtube-manager:<version> --format '{{ json .SBOM }}'
```
