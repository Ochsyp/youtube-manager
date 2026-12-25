# Deployment

How youtube-manager runs on a host: its parts, volumes, reverse proxy, settings, retries and
stops. The README's [Install](../README.md#install) has the first start;
[backups.md](backups.md) has the database copies and migrations.

- [How the parts fit](#how-the-parts-fit)
- [Commands and processes](#commands-and-processes)
- [Volumes](#volumes)
- [Reverse proxy](#reverse-proxy)
- [Settings](#settings)
- [Retries and stops](#retries-and-stops)

## How the parts fit

```mermaid
flowchart LR
  B[Browser] --> P[Reverse proxy]
  P --> W["web container<br>FastAPI UI"]
  W --> D[("SQLite database<br>/app/data")]
  K["worker container<br>job loop"] --> D
  K --> G["bgutil-provider<br>PO tokens"]
  K --> Y[YouTube]
  K --> F["/downloads, then /media"]
  W --> F
  K --> J["Jellyfin<br>(optional)"]
```

1. The browser reaches the web container only through the reverse proxy.
2. The web UI (FastAPI with Jinja2 templates, under uvicorn) writes jobs and subscriptions into
   the SQLite database, which runs in WAL mode. It also deletes a job's files when you delete
   the job. A failed or cancelled job without a file can be removed from the list the same way.
3. The worker reads the jobs from the same database. Its job loop drives yt-dlp, the
   subscriptions and the organizer.
4. yt-dlp gets PO tokens from the bgutil provider (the `bgutil-provider` service) and downloads
   into `/downloads`. The README says [what the tokens are for](../README.md#the-bgutil-provider).
5. The organizer files each finished download into `/media`, then asks Jellyfin to rescan when
   Jellyfin is set up.

## Commands and processes

- **Two commands, one image.** `web`, the default, serves the UI on port 8080. `worker` runs the
  download worker. Arguments after `web` or `worker` go to that process. Any other command runs
  unchanged.
- **Exactly one of each.** Both services use the one SQLite database, so run exactly one web
  container and one worker.
- **Not root.** Every command runs as the `PUID`/`PGID` user.
- **Init.** tini is PID 1 in both containers. It passes on `docker stop`'s SIGTERM and reaps
  orphaned yt-dlp and ffmpeg processes, so neither container needs `init: true`.

## Volumes

| Path in the container | Holds | Note |
|---|---|---|
| `/app/data` | the database and its backups ([backups.md](backups.md)) | back it up |
| `/downloads` | the staging area yt-dlp writes into | |
| `/media` | the library | |

`/downloads` and `/media` may sit on different disks. To file a download, the worker copies it to a
hidden temporary file, syncs that file, then renames it into place.

The start page shows the free space of both, and warns below 20 GB. It leaves out a disk that does
not answer. With a library disk that is not mounted, it can show the disk underneath instead.

## Reverse proxy

Serve the UI through any reverse proxy:

1. Set `YTM_ALLOWED_HOSTS` to the name the proxy serves the UI under.
2. Let the proxy pass on the `Host` header the browser sent, port included. Otherwise every request
   gets 400, or every POST over plain HTTP gets 403. In nginx that is
   `proxy_set_header Host $http_host;`, because `$host` drops the port. Caddy and Traefik pass it
   on by default.
3. Let the proxy admit only the clients and probes that should reach the UI. Publish the
   container's port to nothing else:
   - for a proxy on the same host, on `127.0.0.1` only, as the example does;
   - for a proxy in a container, not at all: remove `ports:` and put both on one Docker network.

The UI refuses some requests on its own:
[SECURITY.md, Known exposure](../SECURITY.md#known-exposure) lists them. Its cross-origin guard
means a manual POST must send the UI's origin. The example below retries every failed job, so run
it only when you mean that. Put your UI's address in both places, with `https://` if it uses that:

```sh
curl -X POST -H 'Origin: http://ytdl.example.test' http://ytdl.example.test/retry-all
```

## Settings

All settings are environment variables.

| Variable | Default | Purpose |
|---|---|---|
| `DOWNLOAD_PATH` | `/downloads` | the staging area ([Volumes](#volumes)) |
| `MEDIA_PATH` | `/media` | the library ([Volumes](#volumes)) |
| `LIBRARY_SENTINEL` | unset | worker only: a file on the library disk. Create the file before you set the variable ([below](#the-library-sentinel)) |
| `YOUTUBE_DB_URI` | `sqlite:////app/data/youtube.db` | SQLite database URL ([below](#the-database-url)) |
| `POT_PROVIDER_URL` | unset | bgutil provider base URL passed to yt-dlp; when empty, no PO-token arguments are passed |
| `JELLYFIN_URL`, `JELLYFIN_TOKEN` | unset | Jellyfin base URL and API key (secret); the library refresh runs only when both are set |
| `WORKER_HEARTBEAT_PATH` | `/tmp/worker-heartbeat` | liveness file for the worker healthcheck. The healthcheck in `compose.example.yaml` reads the default path, so change it there too |
| `YTM_DB_SNAPSHOT_TIME` | `00:30` | worker only: UTC time of the daily database snapshot ([backups.md](backups.md#daily-snapshots)) |
| `YTM_ALLOWED_HOSTS` | unset | web only: comma-separated extra host names or IPs the UI answers to, such as `ytdl.example.test` ([host pinning](../SECURITY.md#known-exposure)) |
| `PUID`, `PGID` | `1000` | user and group the containers run as |
| `TZ` | | timezone of the log timestamps |
| `HTTP_PROXY`, `HTTPS_PROXY`, `NO_PROXY` | | egress proxy; `NO_PROXY` must cover Jellyfin and the bgutil provider ([below](#egress-proxy)) |

### The library sentinel

`LIBRARY_SENTINEL` names a file on the library disk, as the container sees it, such as
`/media/.library-mounted`. With the example's volumes, that file is `library/.library-mounted` on
the host. While the file is missing, the organizer files nothing and logs ERROR at most once an
hour. So a library disk that is not mounted gets no files.

"Refresh details" ([Retries and stops](#retries-and-stops)) downloads a video again when it cannot
find the video's file. While the sentinel file is missing, it does not do that for a video in the
library. Without the variable, it does so even when only the disk is gone.

> **Warning:** create the file before you set the variable, or nothing is filed.

### The database URL

`YOUTUBE_DB_URI` is a SQLite URL for Python's sqlite3 driver. The web UI and the worker refuse a
URL for any other database or driver at start. Run from a checkout, both use `data/youtube.db` in it
by default.

### Egress proxy

yt-dlp takes its proxy from `HTTP_PROXY` and `HTTPS_PROXY`. It reaches the hosts that
`NO_PROXY` names directly, such as the bgutil provider.

- With `HTTPS_PROXY` unset, yt-dlp also uses `HTTP_PROXY` for HTTPS. Set both, so every HTTPS
  client in the image uses the proxy.

## Retries and stops

**Retries.** A failed download is retried automatically. The wait starts at 5 minutes and doubles
up to 6 hours. It survives a restart, and the retries stop after 8 (about 17 hours). When YouTube
limits the connection (its bot check or rate limit), the wait starts at 1 hour instead, and the 8
retries take about 37 hours. An address that yt-dlp does not support is not retried.

**Refreshing the details.** "Refresh details" asks YouTube for a video's title and other details
again and files the video anew with them. It is on the page of each download, and in the History for
several at once.

- In a playlist, a selection or the whole history, it leaves alone what has no file yet and what was
  cancelled, removed or skipped. A video is skipped when a subscription for "New videos only" found
  it on its first check.
- For one failed or cancelled video without a file, it downloads that video, as Retry does.
- For one video that was skipped or removed, the button is called "Download video" and does that.
- For a playlist or channel whose videos were all skipped or removed, or never looked up, it is
  called "Download all videos". It asks first.

A finished video stays finished when "Refresh details" fails or is cancelled, as long as its file is
there. The page says why it failed, and it is not repeated by itself. After a bot check or rate
limit, the other refreshes that wait stop too.

**Silent servers.** YouTube names two servers for most videos. When the first does not answer two
tries in a row, the download goes to the other one and keeps what it already has.

**Restarts.** After a restart, the worker puts each job it left unfinished back where its work
can start again. A job with a cancel pending is cancelled instead.

**Stalls.** A download whose yt-dlp prints nothing for 30 minutes counts as failed, and is retried
like any other.

**Stopping.** On SIGTERM the worker stops within a few seconds, or once the copy of a file or of
the database that it is writing is done:

- A download or a yt-dlp lookup ends with every process it started, and its job goes back in the
  queue.
- The subscription check, the passes that fill in missing playlist details, and filing stop between
  two items, never inside a copy.

> **Warning:** give the worker a stop grace period of 60 seconds, as `compose.example.yaml` does.
> Filing a large file to a slow disk can outlast Docker's default of 10 seconds. A copy cut
> short is redone at the next start.
