# Changelog

All notable changes to this project are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and releases follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html) as CONTRIBUTING.md's Releasing section
describes.

## [Unreleased]

## [1.6.0] - 2026-12-25

The history has a search, and the button that downloads skipped or removed videos says so. An
address with "HTTPS://" in capitals is no longer refused. No setting changes. yt-dlp stays at
2026.12.12 and the bgutil plugin at 2.0.2, so the PO-token provider stays at 2.0.2.

The database stays at schema version 5, so an update from 1.5.0 changes nothing in it. From an older
release, read the notes of 1.5.0 first: they say what the first start does to the database.

Going back to 1.5.0 needs no step. The error message of a playlist whose videos were all skipped
under 1.6.0 still names the button "Download all videos". In 1.5.0 that button is called "Refresh
details of all videos".

### Added

- The history has a search: by title, channel, playlist or address, and for videos inside a
  playlist. ([#106](https://github.com/Ochsyp/youtube-manager/pull/106))

### Changed

- The documents repeat less, and the way back to an older release names the bgutil provider too.
  ([#104](https://github.com/Ochsyp/youtube-manager/pull/104))
- The button that downloads what was skipped or removed now says so: "Download video", or "Download
  all videos" for a playlist or channel, which asks first. It was called "Refresh details".
  ([#105](https://github.com/Ochsyp/youtube-manager/pull/105))
- The documents say more exactly what "Refresh details" leaves alone and which copy of the database
  to take after a failed update. ([#108](https://github.com/Ochsyp/youtube-manager/pull/108))

### Fixed

- An address that begins with "HTTPS://" in capitals is taken, on the start page, for a
  subscription and in the search. ([#108](https://github.com/Ochsyp/youtube-manager/pull/108))

## [1.5.0] - 2026-12-25

Subscriptions can be checked on request, a finished video stays finished when its refresh fails, and
the start page shows the free disk space. "Refresh details" of many downloads no longer fetches what
was cancelled, removed or skipped. No setting changes. yt-dlp stays at 2026.12.12 and the bgutil
plugin at 2.0.2, so the PO-token provider stays at 2.0.2.

Before a host upgrades, check that the volume holding the database has room for one more copy of it.
The first start copies the database to `backups/` beside it (`data/backups` by default), then brings
it to schema version 5. From 1.4.0 that adds two columns, and the copy is
`youtube-pre-v5-from-v4-<UTC time>.db`. From 1.3.0 it adds three in the same start, with one copy,
`youtube-pre-v5-from-v3-<UTC time>.db`. If the copy cannot be written, the web UI logs an ERROR and
does not start, and the database stays as it was. Upgrade the web UI and the worker in one step, as
`docker compose up -d` does: the worker waits up to 300 seconds for that migration.

Going back to 1.4.0 or 1.3.0 needs no step: both run on the upgraded database and log a warning
about the newer schema in each service. A check asked for but not yet run then waits until the host
goes forward again.

### Added

- A subscription's "…" menu has "Check now". The worker checks that one between two downloads, and
  the page shows the result by itself, with the reason if it failed.
  ([#96](https://github.com/Ochsyp/youtube-manager/pull/96))
- The start page says how much disk space is free, for downloads and in the library. Below 20 GB it
  warns above the lists. ([#98](https://github.com/Ochsyp/youtube-manager/pull/98))

### Changed

- When YouTube limits the connection, all pages say so in the same words. A failed download, or a
  new playlist, then waits 1 hour before its first automatic retry and up to 6 between the next.
  ([#97](https://github.com/Ochsyp/youtube-manager/pull/97))
- The README says what the bgutil provider does not do: it does not guarantee that YouTube's bot
  check stays away. Its reason for the provider no longer claims that every download needs one.
  ([#97](https://github.com/Ochsyp/youtube-manager/pull/97))
- "Refresh details" of many downloads downloads nothing new. In the history, a selection or a
  playlist, what was cancelled, removed or skipped, or has no file, stays as it is.
  ([#100](https://github.com/Ochsyp/youtube-manager/pull/100))
- The documents repeat less, and "What can go wrong" in the README leads to more of the places
  that help. ([#102](https://github.com/Ochsyp/youtube-manager/pull/102))
- The image ships FastAPI 0.168.4 instead of 0.168.3.
  ([#103](https://github.com/Ochsyp/youtube-manager/pull/103))

### Fixed

- A finished video stays finished when refreshing its details fails or is cancelled, and the page
  says why it failed. Videos that already failed this way are put right some minutes after a start.
  ([#97](https://github.com/Ochsyp/youtube-manager/pull/97))
- A playlist or channel that could not be looked up shows YouTube's own reason.
  ([#97](https://github.com/Ochsyp/youtube-manager/pull/97))
- A playlist or channel that cannot be looked up is given up on after 8 automatic retries, as a
  video is. One that was gone was asked for again for good.
  ([#100](https://github.com/Ochsyp/youtube-manager/pull/100))
- A refresh keeps the day a video finished, so Jellyfin does not list it as new.
  ([#100](https://github.com/Ochsyp/youtube-manager/pull/100))
- An open page keeps following changes after the server's clock was set back.
  ([#100](https://github.com/Ochsyp/youtube-manager/pull/100))
- An impossible id or page number no longer ends in an internal error, and a subscription can no
  longer be stored as a single video.
  ([#100](https://github.com/Ochsyp/youtube-manager/pull/100))

## [1.4.0] - 2026-12-24

The Subscriptions page says why a check failed. No setting changes. yt-dlp stays at 2026.12.12 and
the bgutil plugin at 2.0.2, so the PO-token provider stays at 2.0.2.

Before a host upgrades, check that the volume holding the database has room for one more copy of it.
The first start copies the database to `backups/` beside it (`data/backups` by default), as
`youtube-pre-v4-from-v3-<UTC time>.db`, then adds one column. If the copy cannot be written, the web
UI logs an ERROR and does not start, and the database stays as it was. Upgrade the web UI and the
worker in one step, as `docker compose up -d` does: the worker waits up to 300 seconds for that
migration.

Going back to 1.3.0 needs no step: it runs on the upgraded database and logs a warning about the
newer schema in each service. After going forward again, an old reason can show until the next check
of that subscription.

### Added

- A subscription says why its checks fail. Gone or private shows after the first failed check;
  request limits, no connection and the rest after two hours. Only one word for it is stored.
  ([#94](https://github.com/Ochsyp/youtube-manager/pull/94))
- A failed download says when the worker had no connection to YouTube, instead of showing yt-dlp's
  error line.
  ([#94](https://github.com/Ochsyp/youtube-manager/pull/94))

### Fixed

- When the first lookup of a subscription fails, the worker's log has yt-dlp's message. It had only
  the command that failed, although the Subscriptions page pointed to the log for the reason.
  ([#94](https://github.com/Ochsyp/youtube-manager/pull/94))
- A subscription whose first check failed no longer says "First check still to come".
  ([#94](https://github.com/Ochsyp/youtube-manager/pull/94))

## [1.3.0] - 2026-12-24

A new look for every page of the web UI, on a desktop, on a phone and in the dark. It changes no
setting, volume or schema, and every page keeps its address, so going back to 1.2.9 needs no step.
yt-dlp stays at 2026.12.12 and the bgutil plugin at 2.0.2, so the PO-token provider stays at 2.0.2.

One host may need a change: the pages now load their style, script and icons as files from the UI,
so a reverse proxy that passes on only some paths has to pass on `/static/` and `/favicon.ico` too.

### Added

- The UI has a logo, an icon in the browser tab and one for a phone's home screen.
  ([#91](https://github.com/Ochsyp/youtube-manager/pull/91))
- The UI follows the device's light or dark setting.
  ([#91](https://github.com/Ochsyp/youtube-manager/pull/91),
  [#92](https://github.com/Ochsyp/youtube-manager/pull/92))
- A failed download says why in plain words, and when the next automatic try comes. The page of a
  playlist or channel says so for each video.
  ([#91](https://github.com/Ochsyp/youtube-manager/pull/91),
  [#92](https://github.com/Ochsyp/youtube-manager/pull/92))
- The start page lists what finished in the last 24 hours, up to five.
  ([#91](https://github.com/Ochsyp/youtube-manager/pull/91))
- A subscription says whether it is off, was never checked, or had no successful check for two
  hours.
  ([#92](https://github.com/Ochsyp/youtube-manager/pull/92))
- Pasting an address picks Video, Playlist or Channel. The choice can still be changed.
  ([#91](https://github.com/Ochsyp/youtube-manager/pull/91),
  [#92](https://github.com/Ochsyp/youtube-manager/pull/92))
- A page that refreshes itself says when it lost its connection, and since when.
  ([#91](https://github.com/Ochsyp/youtube-manager/pull/91))

### Changed

- All pages have a new design that fits a phone. Lists replace the wide tables, so nothing scrolls
  sideways. The start page shows the running download on top, and a download's page starts with how
  it stands and what can be done about it.
  ([#91](https://github.com/Ochsyp/youtube-manager/pull/91),
  [#92](https://github.com/Ochsyp/youtube-manager/pull/92))
- Rarer actions are behind a "…" button, and checkboxes appear after Select several.
  ([#91](https://github.com/Ochsyp/youtube-manager/pull/91),
  [#92](https://github.com/Ochsyp/youtube-manager/pull/92))
- Some actions have clearer names:
  - Fetch Metadata is now Refresh details.
  - Download existing now is now Get older videos now.
  - Sweep existing files is now Check the library for finished files, in the "…" menu of History.
  ([#91](https://github.com/Ochsyp/youtube-manager/pull/91),
  [#92](https://github.com/Ochsyp/youtube-manager/pull/92))
- A new subscription offers "Older videos too" or "New videos only" in place of the backfill
  setting. The choice can be changed until the first check, since it did nothing after that. Get
  older videos now fetches them later.
  ([#92](https://github.com/Ochsyp/youtube-manager/pull/92))
- A refused address stays in its field, with the reason under it and the choices made.
  ([#91](https://github.com/Ochsyp/youtube-manager/pull/91),
  [#92](https://github.com/Ochsyp/youtube-manager/pull/92))
- Messages stay until they are closed, and a refusal is red. They used to vanish after ten seconds.
  ([#91](https://github.com/Ochsyp/youtube-manager/pull/91))
- Cancel all asks first.
  ([#91](https://github.com/Ochsyp/youtube-manager/pull/91))
- Times are shown in the device's own time zone instead of UTC.
  ([#91](https://github.com/Ochsyp/youtube-manager/pull/91))
- The image ships Starlette 1.11.2 instead of 1.11.0.
  ([#90](https://github.com/Ochsyp/youtube-manager/pull/90))

### Fixed

- The question before Remove says that a partial download is deleted too.
  ([#91](https://github.com/Ochsyp/youtube-manager/pull/91))

## [1.2.9] - 2026-12-22

A patch release with four fixes, among them the library refresh on Jellyfin 12. It changes no
setting, volume or schema, so nothing has to change on a host and going back to 1.2.8 needs no
step. yt-dlp stays at 2026.12.12 and the bgutil plugin at 2.0.2, so the PO-token provider stays
at 2.0.2.

### Changed

- The image ships FastAPI 0.168.3 instead of 0.168.1, Starlette 1.11.0 instead of 1.10.0, uvicorn
  0.58.0 instead of 0.57.0, python-multipart 0.0.37 instead of 0.0.34, and opentelemetry-api 1.46.2
  instead of 1.46.1.
  ([#87](https://github.com/Ochsyp/youtube-manager/pull/87))

### Fixed

- Jellyfin 12 scans the library after a download again: the refresh sends its API key in the
  Authorization header. Jellyfin 12 refused the old header with HTTP 401.
  ([#88](https://github.com/Ochsyp/youtube-manager/pull/88))
- A download whose YouTube server hangs up goes to the video's other server after two tries, and
  keeps its partial file. It used to ask the same server for minutes.
  ([#88](https://github.com/Ochsyp/youtube-manager/pull/88))
- An address that is no video, playlist or channel, such as YouTube's search page, is refused with
  a hint on what to paste. A job that fails with "Unsupported URL" is no longer retried by itself.
  ([#88](https://github.com/Ochsyp/youtube-manager/pull/88))
- A failed or cancelled entry without a file can be removed from the list, one by one or with the
  bulk button. It used to stay there for good. A partial download it left in staging goes with it.
  Adding the same address again queues it again.
  ([#88](https://github.com/Ochsyp/youtube-manager/pull/88))

## [1.2.8] - 2026-12-19

A patch release of dependency updates, mainly urllib3 2.8.1 with four security fixes. It changes
no setting, volume or schema, so nothing has to change on a host and going back to 1.2.7 needs no
step. yt-dlp stays at 2026.12.12 and the bgutil plugin at 2.0.2, so the PO-token provider stays
at 2.0.2.

urllib3 carries yt-dlp's downloads, the thumbnail downloads and the Jellyfin library refresh. The
fixes matter in two cases:

- A host that gives yt-dlp a proxy with a password in `HTTP_PROXY` or `HTTPS_PROXY`: a redirect
  could pass the proxy's credentials on.
- A server that answers with broken data on purpose, such as a device on the local network that
  poses as Jellyfin: it could hang the worker or fill its memory.

The fourth fix is for a Brotli library that the image does not install.

### Changed

- The image ships urllib3 2.8.1 instead of 2.8.0, FastAPI 0.168.1 instead of 0.168.0, and
  uvicorn 0.57.0 instead of 0.56.0.
  ([#83](https://github.com/Ochsyp/youtube-manager/pull/83),
  [#85](https://github.com/Ochsyp/youtube-manager/pull/85))
- Repository standard 2.2.2: the copies and blocks of this release.
  ([#84](https://github.com/Ochsyp/youtube-manager/pull/84))
- The README has a short repository layout, and CONTRIBUTING no longer has the long one.
  ([#82](https://github.com/Ochsyp/youtube-manager/pull/82))

## [1.2.7] - 2026-12-17

A patch release: videos with very long titles now download, and yt-dlp is newer, so downloads
keep working as YouTube changes. It changes no setting, volume or schema, so nothing has to change
on a host and going back to 1.2.6 needs no step. The bgutil plugin stays at 2.0.2, so the PO-token
provider stays at 2.0.2; `compose.example.yaml` now pins it by digest as well, which a host's copy
may take over.

A job that gave up on a long title before this release stays failed: click Retry on it once.

In the image smoke test the new yt-dlp runs only its version check and the worker's startup; no
test downloads from YouTube, so it was not tried on a live download.

### Changed

- The image ships yt-dlp 2026.12.12 instead of 2026.12.6, FastAPI 0.168.0 instead of 0.165.1,
  uvicorn 0.56.0 instead of 0.55.0, idna 3.22 instead of 3.21, and deno 2.9.9 instead of 2.9.8.
  ([#71](https://github.com/Ochsyp/youtube-manager/pull/71),
  [#72](https://github.com/Ochsyp/youtube-manager/pull/72),
  [#73](https://github.com/Ochsyp/youtube-manager/pull/73),
  [#74](https://github.com/Ochsyp/youtube-manager/pull/74),
  [#75](https://github.com/Ochsyp/youtube-manager/pull/75),
  [#76](https://github.com/Ochsyp/youtube-manager/pull/76))
- Repository standard 2.2.1: the copies and blocks of this release.
  ([#77](https://github.com/Ochsyp/youtube-manager/pull/77))
- The documents are shorter and easier to follow; deployment and backups have pages under docs/.
  The writing check now fails a pull request that breaks the rules.
  ([#78](https://github.com/Ochsyp/youtube-manager/pull/78))
- compose.example.yaml pins the bgutil provider image by digest as well, and Dependabot moves the
  digest. The tests no longer carry Windows skips; they run on Linux, as CI runs them.
  ([#80](https://github.com/Ochsyp/youtube-manager/pull/80))

### Fixed

- A partial download kept for a second row of the same video is removed once that row finds the
  finished file. ([#80](https://github.com/Ochsyp/youtube-manager/pull/80))
- A video with a very long title, such as 80 Chinese characters, downloads instead of failing
  with "File name too long". Staging names cut the title to 150 bytes; retry such a failed job.
  ([#79](https://github.com/Ochsyp/youtube-manager/pull/79))
- Dependabot can update a package that both requirements files pin, such as certifi or idna:
  requirements-dev.txt is compiled on its own. A test still fails differing pins in the two files.
  The image does not change. ([#70](https://github.com/Ochsyp/youtube-manager/pull/70))

## [1.2.6] - 2026-12-08

A patch release, mainly of dependency updates: a newer yt-dlp and JavaScript solver, so downloads
keep working as YouTube changes, and a newer CA bundle, both listed below. It changes no behaviour,
setting or schema, so nothing has to change on a host and going back to 1.2.5 needs no step. The
bgutil plugin stays at 2.0.2, so the PO-token provider stays at 2.0.2.

In the image smoke test the new yt-dlp runs only its version check and the worker's startup; no
test downloads from YouTube, so it was not tried on a live download.

### Changed

- The image ships yt-dlp 2026.12.6 instead of 2026.11.23, yt-dlp-ejs 0.9.0 instead of 0.8.0,
  uvicorn 0.55.0 instead of 0.54.0, FastAPI 0.165.1 instead of 0.165.0, SQLAlchemy 2.1.10
  instead of 2.1.9, opentelemetry-api 1.46.1 instead of 1.45.2 (FastAPI pulls it in),
  charset-normalizer 3.5.3 instead of 3.5.2, and a newer build of its Python 3.13 base image.
  The tests use httpx 0.29.0 instead of 0.28.1.
  ([#59](https://github.com/Ochsyp/youtube-manager/pull/59),
  [#60](https://github.com/Ochsyp/youtube-manager/pull/60),
  [#63](https://github.com/Ochsyp/youtube-manager/pull/63),
  [#64](https://github.com/Ochsyp/youtube-manager/pull/64),
  [#65](https://github.com/Ochsyp/youtube-manager/pull/65),
  [#67](https://github.com/Ochsyp/youtube-manager/pull/67))
- README, CONTRIBUTING and SECURITY say each fact once, with a link from the other places. The
  test commands live in CONTRIBUTING's Checks, the web UI's protections in SECURITY's Known
  exposure, and a few repeated sentences are gone. Warnings stay where the reader acts. No fact
  is dropped, and the repository standard's blocks are unchanged.
  ([#61](https://github.com/Ochsyp/youtube-manager/pull/61))
- SECURITY now says what the README says: run the web UI on a trusted network, behind a reverse
  proxy, with authentication in the proxy where needed. It used to allow either one alone. The
  README's Architecture says the bgutil provider's PO tokens are what YouTube requires for its
  full format list, which matches its "Recommended" in Requirements.
  ([#62](https://github.com/Ochsyp/youtube-manager/pull/62))
- Repository standard 1.5.0: the copies and blocks of this release. The sealed-releases text
  allows a host that runs a pinned release to have the seal verified on the change that moves the
  pin, as the Release contract says. Dependabot sets no cooldown any more, so the Python updates
  arrive as soon as they are published, as yt-dlp's already did.
  ([#66](https://github.com/Ochsyp/youtube-manager/pull/66))

### Fixed

- The image carries certifi 2026.11.20, the newer CA bundle that HTTPS connections are checked
  against, and idna 3.21. Both are pinned in requirements.txt and requirements-dev.txt, and
  Dependabot updates one file at a time, so it could not move them: its daily Python run failed
  from 2026-11-28 on. Both files now pin the new versions, so that run can pass again until the
  next release of either package. ([#68](https://github.com/Ochsyp/youtube-manager/pull/68))

## [1.2.5] - 2026-11-28

A patch release with the fixes from the second final check. yt-dlp stays at 2026.11.23 and the
bgutil plugin at 2.0.2, and the database is unchanged, so going back to 1.2.4 needs no step.

A host whose `JELLYFIN_URL` is answered with a redirect, such as `http://` to `https://`, sets it
to the address Jellyfin redirects to: the library refresh no longer follows a redirect, and logs a
warning instead. Other hosts need no change. One that copied `compose.example.yaml` can take its
new `logging:` lines to cap each service's log at three files of 10 MB.

### Changed

- The image ships pydantic 2.14.4 instead of 2.14.3 and pydantic-core 2.50.5 instead of 2.50.4.
  ([#50](https://github.com/Ochsyp/youtube-manager/pull/50))
- Repository standard 1.3.1: the copies and blocks of this release, which also bring 1.3.0's.
  ([#51](https://github.com/Ochsyp/youtube-manager/pull/51))
- Repository standard 1.4.0: the copies and blocks of this release. CI also runs when a pull
  request's title or body is edited, and the seal texts say that only the maintainer's own hosts
  require a seal. The Release contract says how the host's seal check is met here.
  ([#52](https://github.com/Ochsyp/youtube-manager/pull/52))
- Tests now cover what the README promises for playlists and channels: filing an episode into
  its show's Season 01 folder with its NFO, thumbnail, `tvshow.nfo` and posters, the wait for an
  episode number, the move of a show into a newly subscribed channel's folder and the re-fetch of
  a lost thumbnail. They also cover each rejection of the add forms, the subscription toggles and
  the polling endpoints. No change to the app.
  ([#54](https://github.com/Ochsyp/youtube-manager/pull/54))
- The docs say exactly what the code does: `SHA256SUMS` holds the checksum of `image.json`, which
  names the image; only a start that migrates needs room for the pre-migration copy; and the
  example worker healthcheck must change along with `WORKER_HEARTBEAT_PATH`. Three code comments
  and one test line that were out of date are corrected or removed.
  ([#55](https://github.com/Ochsyp/youtube-manager/pull/55))
- The image installs its Python packages with `--require-hashes`: `requirements.txt` lists the
  hash of every file each pinned release publishes, and a wheel whose hash is not listed is
  refused. The test dependencies are compiled the same way, in full, into `requirements-dev.txt`
  from the new `requirements-dev.in`. Dependabot writes the new hashes into its own pull
  requests. `compose.example.yaml` rotates each service's log at three files of 10 MB.
  ([#57](https://github.com/Ochsyp/youtube-manager/pull/57))

### Removed

- The organizer's standalone dry-run mode, `python -m youtube_manager.organizer --dry-run`. It
  was untested and undocumented, and it still wrote folder names to the database. The `web` and
  `worker` commands are unchanged. Inside the organizer, the three names for the library root are
  now one.
  ([#56](https://github.com/Ochsyp/youtube-manager/pull/56))

### Fixed

- The worker's automatic retry no longer holds the database's write lock while it searches the
  library for a failed video's file, so the web page can save changes during a retry pass on a
  large library instead of failing after 15 seconds. A delete or cancel made during that search
  is kept, not overwritten by the retry.
  ([#53](https://github.com/Ochsyp/youtube-manager/pull/53))
- The Jellyfin library refresh no longer follows a redirect, which would have sent the Jellyfin
  token to the host the redirect names. A redirect is logged as a warning to fix `JELLYFIN_URL`.
  ([#53](https://github.com/Ochsyp/youtube-manager/pull/53))
- Adding a subscription twice at the same moment shows "Subscription already exists." for the
  second one instead of an error page.
  ([#53](https://github.com/Ochsyp/youtube-manager/pull/53))

## [1.2.4] - 2026-11-26

A patch release with the fixes from a final audit. yt-dlp stays at 2026.11.23 and the bgutil
plugin at 2.0.2, and the database is unchanged, so going back to 1.2.3 needs no step.

A host with a proxy sets `HTTPS_PROXY` as well as `HTTP_PROXY` and lists the bgutil provider in
`NO_PROXY`. Downloads no longer pass `HTTP_PROXY` to yt-dlp as `--proxy`, so they reach the
provider directly, as the lookups already did, and the proxy need not let the worker reach it.

### Changed

- yt-dlp takes its proxy from `HTTP_PROXY`, `HTTPS_PROXY` and `NO_PROXY` instead of a `--proxy`
  the worker passed on, so hosts that `NO_PROXY` names, such as the bgutil provider, are reached
  directly. A host with a proxy sets `HTTPS_PROXY` as well. Every yt-dlp call puts `--` before its
  URL, so a stored URL is never read as an option.
  ([#47](https://github.com/Ochsyp/youtube-manager/pull/47))
- Small cleanups: `.dockerignore` is an allowlist of the files the Dockerfile copies, which a test
  checks; the compose example no longer sets `MEDIA_PATH` and `DOWNLOAD_PATH` to their defaults;
  and a wrapper, a dead import fallback and a repeated pytest flag are gone.
  ([#48](https://github.com/Ochsyp/youtube-manager/pull/48))
- `release-prepare` writes the README's install command through `VERSION_COPY`, and
  `standard-check` fails until it matches, so `tests/test_readme.py` is gone.
  ([#46](https://github.com/Ochsyp/youtube-manager/pull/46))
- The docs and comments describe the host deployment and the log pipeline in neutral terms, and
  the example UI name is `ytdl.example.test` in the README and the tests. SECURITY.md states
  exactly what a release build takes from that day's Debian archive.
  ([#45](https://github.com/Ochsyp/youtube-manager/pull/45))

## [1.2.3] - 2026-11-26

A patch release, and the first built, drafted and sealed by the repository standard's release
flow. In the image only FastAPI and annotated-doc change, so nothing has to change on a host and
going back to 1.2.2 needs no step. yt-dlp stays at 2026.11.23 and the bgutil plugin at 2.0.2.

From this release on, each release has a seal, the signed tag `seal/vX.Y.Z`. A host that follows
the Release contract in CONTRIBUTING.md takes only sealed releases. The release notes name the
image as `ghcr.io/ochsyp/youtube-manager:X.Y.Z@sha256:...` in their "Container image" section.

### Changed

- The image ships FastAPI 0.165.0 instead of 0.163.2 and annotated-doc 0.0.7 instead of 0.0.6.
  ([#40](https://github.com/Ochsyp/youtube-manager/pull/40))
- Repository standard 1.2.0: adopted, with the hooks, checks, workflows and blocks, after two
  made-up placeholder values were exempted from its privacy scan.
  ([#39](https://github.com/Ochsyp/youtube-manager/pull/39),
  [#41](https://github.com/Ochsyp/youtube-manager/pull/41))
- Releases use the standard's image flow with a seal: a merged release pull request builds,
  attests and drafts the release; Publish sets the image tags; the maintainer then seals it. The
  image build argument is `VERSION`, and `scripts/check_release.py` is gone.
  ([#43](https://github.com/Ochsyp/youtube-manager/pull/43))
- The README follows the writing rule's order, with new "Who it is for", "Checking that it works"
  and "What can go wrong" sections, and comments in the code and tests are shorter. No code
  changes. ([#42](https://github.com/Ochsyp/youtube-manager/pull/42))

## [1.2.2] - 2026-11-25

A patch release that brings yt-dlp 2026.11.23, so downloads keep working as YouTube changes. It
changes no behaviour, setting or schema, so nothing has to change on a host and going back to 1.2.1
needs no step. yt-dlp-ejs stays at 0.8.0 and the bgutil plugin at 2.0.2, so the PO-token provider
stays at 2.0.2.

In the image smoke test the new yt-dlp runs only its version check and the worker's startup; no
test downloads from YouTube, so it was not tried on a live download.

### Changed

- The image ships yt-dlp 2026.11.23 instead of 2026.10.26, FastAPI 0.163.2 instead of 0.163.1 and
  SQLAlchemy 2.1.9 instead of 2.1.8. ([#36](https://github.com/Ochsyp/youtube-manager/pull/36),
  [#37](https://github.com/Ochsyp/youtube-manager/pull/37))

## [1.2.1] - 2026-11-24

A patch release. A process that yt-dlp starts and that ignores SIGTERM, such as a stuck ffmpeg, no
longer keeps running after a cancel, a timeout or a finished call. The release also brings a
dependency update. The schema stays at version 3, so going back to 1.2.0 needs no step. Update
the web UI and the worker together as usual; nothing in the compose file has to change. yt-dlp and
the bgutil plugin are unchanged, so the PO-token provider stays at 2.0.2.

The longest stop of the worker is unchanged: about 8 seconds for the parts with a fixed limit. A
stop can take up to 5 seconds longer than on 1.2.0 when a process yt-dlp started is slow to exit,
because the worker now waits for it.

The new cleanup was tested with a stand-in for yt-dlp, not with a real ffmpeg or deno.

### Changed

- The image smoke test also stops a worker during a hanging lookup and during a hanging download,
  on amd64 and arm64, with a stand-in for yt-dlp. It fails unless the worker exits 0 in time, ends
  the stand-in and its child itself, and puts the job back in the queue with no retry used.
  ([#33](https://github.com/Ochsyp/youtube-manager/pull/33))
- The image ships FastAPI 0.163.1 instead of 0.162.7 and python-multipart 0.0.34 instead of
  0.0.33. ([#31](https://github.com/Ochsyp/youtube-manager/pull/31))

### Fixed

- A child of yt-dlp that ignores SIGTERM, such as a wedged ffmpeg, no longer keeps running after a
  cancel, a timeout or a finished call. The worker waits for yt-dlp's whole process group within
  the same 5 s as before, then kills what is left, and does so also when yt-dlp has already exited
  and left a child behind. The longest stop is unchanged; a stop whose child is slow to exit can
  take up to those 5 s longer than before. Killing a group logs one WARN line.
  ([#34](https://github.com/Ochsyp/youtube-manager/pull/34))
- The README's install command names the current release instead of 1.0.0. A test fails when it
  falls behind the newest release in this file, so each release pull request moves it. The other
  version examples in the README and `compose.example.yaml` read `X.Y.Z`.
  ([#32](https://github.com/Ochsyp/youtube-manager/pull/32))

## [1.2.0] - 2026-11-23

Phase 13, a fix to how the worker stops, and dependency updates: most stops of the worker take a
few seconds, and schema version 3 closes two gaps in how an upgrade builds the schema.

Before a host upgrades from 1.1.0, check that the volume holding the database has room for one
more copy of it. The first start copies the database to `backups/` beside it (`data/backups` by
default) before it migrates the schema to version 3, as `youtube-pre-v3-from-v2-<UTC time>.db`. If
the copy cannot be written, the web UI logs an ERROR and does not start, and the database stays
as it was. Upgrade the web UI and the worker in one step, as `docker compose up -d` does: the
1.2.0 worker waits up to 300 seconds for that migration, which a 1.1.0 web UI never runs.

A host that comes straight from 1.0.x needs room for 9 copies of the database beside the live
file: the first copy, named `youtube-pre-v3-from-v0-<UTC time>.db`, the 7 daily snapshots that
start with this upgrade, and one more while a snapshot is written. The 1.1.0 section below
describes those snapshots and what else changes for such a host.

The schema change only adds indexes, so going back needs no step: 1.1.0 runs on the upgraded
database with a warning in the log of each service, and 1.0.3 ignores the schema version. If a
host goes back to 1.0.3 and then forward again, a video that had been given up on and that failed
again after 1.0.3 queued it stays failed, showing auto-retry 8/8, with no new ERROR line, until
someone uses Retry. yt-dlp and the bgutil plugin are unchanged, so the PO-token provider stays at
2.0.2.

The parts of a stop that have a fixed limit now take about 8 seconds at most: up to 3 to notice
the stop and 5 for a yt-dlp that ignores SIGTERM and then ends on SIGKILL. That limit was about 90
seconds before the stop fix. A rare database lock can add up to 15 seconds per write, and a process
stuck on a hung disk, which SIGKILL cannot end, can take longer.

Keep `stop_grace_period: 60s` on the worker, as `compose.example.yaml` sets it, because Docker's
default of 10 seconds can cut off the slow steps. Some steps do not check for a stop and have no
fixed limit: a copy into the library with the artwork fetched for it, the daily database snapshot,
and the repairs at the start of a filing pass (missing thumbnails and stale paths).

If Docker kills one of these steps, no video or database data is lost. A killed copy leaves a
hidden `.partial` file in the library, never a half-written video under its final name. It is
normally redone at the first filing pass after the next start, at most 5 minutes after it unless
a job is running. A playlist still in progress or a missing library disk delays it. A snapshot is
written again after the next start, once the first queued job and any task due by then are done.
A kill right after a video's move can leave its thumbnail and description in staging. A refresh
that never reaches Jellyfin means the video appears at Jellyfin's next library scan.

Stops were tested with a fake yt-dlp and a stubbed Jellyfin. They were not tried on a live
download or a real Jellyfin.

### Changed

- A stop of the worker, such as `docker stop` or an update, usually takes a few seconds, and the
  notes above list what can take longer. A metadata lookup or channel scan ends yt-dlp together
  with every process it started, and the subscription check, the parent backfills and filing
  stop between two items, never inside a copy. A download cut short goes back in the queue, and
  a refresh or an expansion keeps its status, so the next start does the same work again. A
  yt-dlp that ignores SIGTERM is killed 5 seconds later instead of 15. (phase 13)
- The image ships FastAPI 0.162.7 instead of 0.162.0, annotated-doc 0.0.6 instead of 0.0.5, and
  a newer build of its Python 3.13 base image. The image workflow uses docker/login-action 4.8.0.
  ([#23](https://github.com/Ochsyp/youtube-manager/pull/23),
  [#24](https://github.com/Ochsyp/youtube-manager/pull/24),
  [#26](https://github.com/Ochsyp/youtube-manager/pull/26),
  [#28](https://github.com/Ochsyp/youtube-manager/pull/28))

### Fixed

- The worker exits with status 1 instead of 0 when the web UI has not prepared the database
  within 300 seconds, so a container set to restart on failure comes back and monitoring sees
  the failure. (phase 13)
- A metadata lookup or scan that runs out of time also ends the processes yt-dlp started, such
  as deno, instead of leaving them running. (phase 13)
- A stop no longer waits up to 60 seconds for a yt-dlp that has closed its output but not exited.
  It ends yt-dlp within seconds, and the job goes back in the queue with its retries unchanged.
  Two rare cases still fail the job and use one retry: a stop that arrives while yt-dlp is being
  ended after the full 60-second wait, and a yt-dlp that exits 0 on SIGTERM and leaves no file. A
  Jellyfin refresh that gets no answer holds up a stop for about 3 seconds, and a Jellyfin that
  answers still gets the refresh. ([#30](https://github.com/Ochsyp/youtube-manager/pull/30))
- Filing and the parent backfills touch the worker's heartbeat for each item, so a filing run of
  many videos no longer marks the worker unhealthy. A single copy or repair pass that outlasts
  the healthcheck's 600 seconds still can. (phase 13)
- Schema version 3 makes sure every database has four indexes on downloads that the app's queries
  use. A database from before 1.0 whose youtube_id was never unique could reach version 2
  without them. (phase 13)
- The upgrade code writes a column default that holds a quote, a date or a date-time correctly,
  and stops with an error naming the column for a SQL-function default, which SQLite cannot add
  to an existing table. No column of this release has such a default. (phase 13)

## [1.1.0] - 2026-11-14

Phases 9 to 11, a fix to how an upgrade adds columns, and a dependency update: SQLite connection
settings, versioned schema upgrades with daily backups, and automatic retries that survive a
restart and stop after 8. Before a host upgrades, check that the volume holding the database has
room for copies of it. The first start copies the database to `backups/` beside it
(`data/backups` by default) before it migrates the schema to version 2. The web UI answers only
once the copy and the migration are done, and it does not start if the copy fails. Upgrade the
web UI and the worker in one step, as `docker compose up -d` does: the 1.1.0 worker waits up to
300 seconds for that migration, which a 1.0.3 web UI never runs. The schema change only adds, so
1.0.3 still runs on the upgraded database and going back needs no step. If a host goes back and
then forward again, a video that 1.1.0 had given up on and that failed again after 1.0.3 queued
it stays failed, showing auto-retry 8/8, with no new ERROR line, until someone uses Retry. yt-dlp
and the bgutil plugin are unchanged, so the PO-token provider stays at 2.0.2.

After the upgrade the worker writes a snapshot of the database into the same folder soon after it
starts, between two jobs, then each day from `YTM_DB_SNAPSHOT_TIME` (set on the worker, HH:MM in
UTC, 00:30 unless set), and keeps 7. A week after a clean upgrade the folder holds 8 copies, and 9
while a snapshot is written. They sit beside the database, so a host that backs up its volume
copies them too and can set that time well before its own backup. Videos that were failing under
1.0.3 start their 8 retries afresh: any still failing about 17 hours after the upgrade are given
up, and an ERROR line counts them and names up to 20 by job id.

### Added

- The web UI's starting line and the worker's `Components:` line name the version of the SQLite
  library the process runs on. (phase 9)
- The database has a schema version, its `PRAGMA user_version`. At start the web UI copies an
  older database to `data/backups/youtube-pre-v<new version>-from-v<old version>-<UTC time>.db`,
  then migrates it one step at a time, each step and its version in one transaction, so a step
  that fails changes nothing. The log names the copy and each table's row count before and after.
  The first start of this release brings the existing schema up to date, after such a copy:
  it needs free space for a full copy of the database, and if the copy cannot be written the web
  UI does not start and logs an ERROR. Of the copies before one migration the newest 3 are kept,
  and copies from earlier upgrades stay until deleted by hand. Earlier releases ignore the
  version, so going back to one still works. (phase 10)
- The worker writes a consistent snapshot of the database to
  `data/backups/youtube-daily-<UTC time>.db` once a day, from the time `YTM_DB_SNAPSHOT_TIME` sets
  (HH:MM in UTC, 00:30 by default), and keeps the newest 7. A worker that starts with no snapshot
  since the previous day's time writes one at once. README, Backups and restore, says how to
  restore one and how to rehearse an upgrade on a copy. (phase 10)
- Each failed video keeps its automatic-retry count and the time of its next retry in the
  database, so the waits, which double from 5 minutes up to 6 hours, survive a worker restart.
  After 8 retries, about 17 hours, the worker gives up on the video: its error says so, one ERROR
  line names it, and its leftover files in staging are removed. Retry, Retry All, adding the URL
  again and Fetch Metadata give a video its 8 retries back, and so does finishing without
  failing. The job page shows "auto-retry n/8" under a video's status. (phase 11)

### Changed

- Every database connection waits up to 15 seconds for another's write lock instead of 5, and
  cuts the WAL file back to 8 MiB at the first write after a checkpoint has emptied it. Under WAL
  it also uses `synchronous=NORMAL`, which saves an fsync per commit: a power cut or an OS crash
  can roll back the last few commits but cannot corrupt the database, and a crash of the app or
  its container loses none. A connection that cannot use WAL keeps SQLite's default and logs a
  warning. (phase 9)
- The sqlite3 driver's legacy transaction control is set explicitly, so a newer Python cannot
  change when a transaction begins, and the connection pool no longer pings or recycles
  connections, which a SQLite file never needs. (phase 9)
- `YOUTUBE_DB_URI` must be a SQLite URL for Python's sqlite3 driver: the web UI and the worker
  stop at start on a URL for any other database or driver, or one that does not parse, with an
  error that never repeats more of the URL than its scheme. (phase 9)
- The worker waits up to 300 seconds instead of 60 for the web UI to create or migrate the schema.
  Both run on a newer schema that only adds to their own, with a warning, and stop with an error
  on one from a later major release. (phase 10)
- Schema version 2 adds each download's retry count and next retry time, and an index on its
  last-change time. It fills that time on old rows that lack it, from when they finished or were
  created, else 1 January 1970. The previous release runs on it. The dashboard's change check now
  reads that one indexed value instead of three. (phase 11)
- The image ships click 8.5.1 instead of 8.5.0, pycryptodomex 3.24.2 instead of 3.24.1, pydantic
  2.14.3 instead of 2.14.2, and pydantic-core 2.50.4 instead of 2.50.2.
  ([#22](https://github.com/Ochsyp/youtube-manager/pull/22))

### Fixed

- A column that an upgrade adds to an existing table now gets NOT NULL where the schema declares
  it and the column has a default, so a database from 1.0.x comes out as a new one does. Until
  now such a column was always added without NOT NULL, and a database from 1.0.x would have taken
  the new retry count that way. The table's existing rows read the column's default, and adding
  the column rewrites none of them. A column with no default for those rows is still added
  without NOT NULL, because SQLite refuses that on a table with rows.
  ([#21](https://github.com/Ochsyp/youtube-manager/pull/21))

## [1.0.3] - 2026-11-12

Phase 8, the job state machine, and a dependency update. The web app and the worker now settle a
playlist or channel by one rule, and a cancel or delete holds against auto-retry and the worker.
A playlist or channel download now fetches the videos a subscription only recorded. There is no
schema change and no new setting, so a host needs no step before it upgrades. A playlist that an
earlier version left in progress with nothing but skipped videos stays so: Cancel it, then use
Fetch Metadata for All Children to fetch its videos. yt-dlp and the bgutil plugin are unchanged,
so the PO-token provider stays at 2.0.2.

### Changed

- Fetch Metadata is refused while a job is in progress: queued, downloading or being cancelled, or
  a playlist or channel with a video still in flight. The job page and the bulk button no longer
  offer it on such a job, a request that reaches the server anyway is answered with a flash saying
  the job is still in progress, and a job the worker takes up while the request runs is left as
  the worker set it. (phase 8)
- Retry All reuses a file already on disk: a failed or cancelled video whose file is still where
  its row says, in staging or in the library, has its metadata refreshed instead of being
  downloaded again. Retry All still searches no folder, so the request stays quick on a large
  library; a file moved since is found when the worker reaches the video. (phase 8)
- Cancel acts only on jobs in progress. A bulk Cancel or Cancel All whose selection includes
  finished jobs leaves those as they are, so a failed one is still retried automatically, and the
  flash counts only the jobs actually cancelled. (phase 8)
- Retry is offered on a playlist or channel that has videos only when one of them failed or was
  cancelled, since that is all a retry resets. (phase 8)
- The image ships SQLAlchemy 2.1.8 instead of 2.1.6, and typing-inspection 0.4.5 instead of
  0.4.4. ([#14](https://github.com/Ochsyp/youtube-manager/pull/14))

### Fixed

- A playlist or channel download now downloads the videos it adopts that a subscription recorded
  as skipped, and queues again those deleted or cancelled earlier, instead of adopting them
  unchanged, never downloading them and staying in "expanding". It queues one row per video, and
  none beside a row that already holds the video. Pasting the URL of a video a subscription
  skipped into the add form downloads it instead of reporting it as already there. (phase 8)
- A playlist or channel is settled by one rule in the web app and the worker whenever one of its
  videos stops, on every path, including a video refused before it ran, a download that failed to
  start, a video cancelled at a restart, and cancelling or deleting a single video in the web UI.
  A playlist still showing queued once every video has finished is no longer held back from the
  library, and one whose video was queued again is no longer filed before that video finishes.
  (phase 8)
- A cancelled playlist or channel stays cancelled when a video finishes after the cancel or is
  fetched again, however many run at once, also when it was cancelled while one of its videos ran
  again on its own. Auto-retry no longer restarts its failed videos, nor a video whose own cancel
  was still pending when it failed. A deleted one likewise stays deleted, also when auto-retry
  reruns a video fetched again under it. A cancel flag left on a playlist that had already
  finished no longer turns it cancelled later. (phase 8)
- Cancelling a playlist, or one of its videos, while the worker refreshes the playlist's
  metadata for Fetch Metadata for All Children is no longer undone by that refresh. (phase 8)
- A playlist or channel left with nothing but videos a subscription skipped no longer stays in
  progress for good once it settles: it fails with an error saying that Fetch Metadata for All
  Children downloads them. (phase 8)
- The worker no longer writes over a download deleted in the web UI while the worker still held
  it, so a deleted video no longer comes back as completed or failed; it logs one WARN instead.
  (phase 8)
- The admin sweep settles each playlist it reaches by the same rule, so a playlist with a failed
  video is no longer marked completed, and it leaves a video still in progress to the worker.
  (phase 8)
- A youtu.be share link, or a Shorts, embed, live or /v link, that carries the playlist it was
  shared from is classified as a video. A video request downloads that video, and a playlist
  request, now accepted for it as for a watch link opened inside a playlist, downloads the
  playlist instead of the single video. YouTube's playlist embed link still counts as a playlist.
  (phase 8)

## [1.0.2] - 2026-11-11

Phase 7, subscription scan correctness, and the switch of channel subscriptions to the uploads
playlist. Before a host moves to this release, follow the deploy notes of
[#10](https://github.com/Ochsyp/youtube-manager/pull/10): copy the database with SQLite's backup
API and run its two read-only queries. At its first start the worker retires the rows whose id is
not a video id and re-baselines their subscriptions record-only; its log names how many rows it
retired and each subscription it re-baselined. yt-dlp and the bgutil plugin are unchanged, so the
PO-token provider stays at 2.0.2.

### Changed

- A subscription to a channel's own URL is scanned through the channel's uploads playlist, one
  newest-first listing of every upload: videos, live streams and Shorts alike. The channel's URL
  lists each kind in turn, so a back catalogue is now queued and numbered in upload order instead
  of kind by kind. A subscription to one tab, such as a channel's Videos tab, still reads that tab.
  When the uploads playlist cannot be read, the check reads the channel's URL instead, and logs WARN
  the first time if that URL lists uploads.
- Download existing now takes effect at the next subscription check, which runs every 30 minutes
  between downloads, instead of at once. That check scans the channel or playlist in full and
  queues every skipped video it still lists, and any it has not recorded yet, in the order it lists
  them: a channel's oldest first (kind by kind when its uploads playlist cannot be read), a
  playlist in playlist order, videos recorded before 1.0.1 included. A video recorded twice is
  queued once. The button also sets the subscription to "All existing", and a disabled
  subscription has to be enabled first. (phase 7)
- Once a channel subscription has its baseline, each check reads only the channel's 50 newest
  uploads. When 50 or more of them are new, the check reads the whole channel, so a burst of
  uploads is not missed; if that scan fails, the check keeps the newest uploads and logs WARN. A
  first scan and every playlist scan still read the whole listing. A video of the channel
  downloaded on its own moves into the channel's folder at a check only while it is among those
  newest uploads. (phase 7)

### Fixed

- A subscription's baseline comes only from a scan that succeeded. A failed scan no longer counts
  as a check, so an "Only new" subscription whose first scan failed no longer queues its whole
  back catalogue at the next one, and Last Checked shows the last scan that succeeded. (phase 7)
- A subscription check no longer holds the database's write lock while yt-dlp scans: resolving a
  new subscription is committed before its scan, and a failed resolve is rolled back, so changes
  in the web UI no longer fail with "database is locked" meanwhile. (phase 7)
- A subscription deleted while a check runs no longer stops the check of the subscriptions after
  it. (phase 7)
- A scan keeps only the lines that are video ids, each once. A subscription or channel download no
  longer records a playlist's or channel's id as a video, or one video twice, and a scan whose
  every line is dropped fails instead of recording an empty baseline. (phase 7)
- At start, the worker retires the rows such scans left: a skipped, queued or failed row a scan
  recorded under an id that is not a video id is marked deleted, and a channel or playlist download
  it belongs to is settled again, unless only skipped videos are left beside it. A subscription of
  that channel or playlist is set to "Only new" and records its current listing as skipped at its
  next check, without queuing it; the worker log names it, and Download existing now fetches its
  back catalogue. (phase 7)
- The background repairs of missing parent titles and playlist episode numbers first run one
  check interval after the worker starts, not ahead of the queue on its first pass, and a failed
  title lookup or scan during them no longer marks a finished playlist or channel failed: each logs
  WARN instead. (phase 7)

## [1.0.1] - 2026-11-10

### Changed

- CONTRIBUTING's release steps name the release signing key, its `maintainer` principal and the
  tag message `youtube-manager vX.Y.Z`, check the tag's signature before pushing it, and keep the
  image digest section in every release's notes.

### Fixed

- Channel episodes already filed keep their number. A newly filed video takes the next free number
  instead of renumbering the filed ones, so a backfill no longer files every video under the same
  number. A video that arrives after newer ones were filed takes the next number, a download that
  failed keeps its number until it is retried, and numbers already duplicated on disk stay.
  (phase 6)
- Videos from a playlist subscription get an episode number from their position in the playlist,
  or the next free number when another video holds that position, so they are filed. Rows
  recorded before this release get theirs at the next scan that still lists them. A playlist
  download numbers its videos the same way. (phase 6)
- A video with several rows is one episode: a further row of a video that already has a number in
  the playlist or channel shares it, the number it is filed under first. (phase 6)
- A channel or playlist download keeps the number of every episode it adopts that is already filed
  in its show, and leaves it filed there. (phase 6)
- Retry all no longer downloads a video again when its file is already in the library. The worker
  refreshes it in place, as a single retry does, so it is not filed a second time. A video whose
  library file is gone is downloaded again under its old number, but not while LIBRARY_SENTINEL
  reports the library missing: the job fails, and a later retry finds the file. (phase 6)
- The worker takes jobs created together in the order they were created, and a channel
  subscription records new videos oldest first, so a new subscription's backfill downloads in
  upload order. Videos a subscription recorded before this release still download newest first
  with Download existing now, and are numbered in that order. (phase 6)

## [1.0.0] - 2026-11-03

The first release: the web UI, the download worker and the organizer, imported with phases 1 to 4
of the maintainer's hardening plan applied, then phases 5 and 12. Each entry's phase tag names the
step it came from, and the entries compare 1.0.0 with the code that ran before this repository.

Hosts switch to the published image, `ghcr.io/ochsyp/youtube-manager:<version>`, and start the
worker with the image's `worker` command instead of `python worker.py`. The image carries the
code, so a host mounts only `/app/data`, `/downloads` and `/media`. Run the bgutil provider at the
release of the image's plugin, `brainicism/bgutil-ytdlp-pot-provider:2.0.2`, not `latest`: the
plugin refuses a provider of another major release and warns about any other difference.
`compose.example.yaml` shows the result. (phase 12)

### Added

- A pytest suite with a temp SQLite database per test and a fake yt-dlp, and CI that runs it on
  Python 3.13 (`.github/workflows/ci.yml`). The README's Running tests section runs it locally
  through uv. (phase 1)
- `YTM_ALLOWED_HOSTS`, a comma-separated list of extra host names the web UI answers to.
  (phase 2)
- yt-dlp keeps unfinished downloads in `/downloads/.incomplete`, and the worker records the
  path yt-dlp reports for the finished file. (phase 4)
- Git hooks that refuse commits on and pushes to `main`, `CONTRIBUTING.md`, a pull request
  template and this changelog.
- `LIBRARY_SENTINEL`, an opt-in file on the library disk. While it is missing the organizer files
  nothing and creates nothing under `/media`, logs ERROR at most once an hour, and leaves the
  jobs to be filed once the disk is back. (phase 5)
- `compose.example.yaml`, an example deployment of the web UI, the worker and the bgutil provider.
- Release images on ghcr.io: `ghcr.io/ochsyp/youtube-manager:X.Y.Z` for amd64 and arm64, with
  provenance and SBOM attestations, and `latest`, which every release that is not a prerelease
  moves. (phase 12)
- The image's `web` and `worker` commands. `web`, the default, starts the web UI and `worker` the
  download worker; extra arguments pass through, and any other command runs as given. (phase 12)
- A release workflow, `.github/workflows/release.yml`. Publishing a GitHub release whose tag is
  `vX.Y.Z` on main, with a dated CHANGELOG heading, builds and smoke-tests the image, pushes it
  and adds its digest to the release notes. CONTRIBUTING.md's Releasing section gives the steps
  and the versioning rules, and the pull request template asks for the release impact.
  (phase 12)
- CI builds the image for amd64 and arm64 on pull requests and on main and smoke-tests each build
  with `scripts/smoke-test-image.sh`: the imports, yt-dlp, deno and ffmpeg, the web UI's
  `/health`, the worker's `Components:` line with nothing missing, and the worker's start and
  stop under tini. Nothing is pushed. (phase 12)
- At start, the worker logs the release, the versions of yt-dlp, yt-dlp-ejs and the bgutil plugin,
  and deno's path; the web UI logs the release. (phase 12)

### Changed

- Importing `worker` no longer reconfigures stdout or creates `DOWNLOAD_PATH`; that happens when
  it runs. (phase 1)
- Failures log at WARN or ERROR instead of INFO. ERROR is kept for what needs a human: a failed
  move or NFO write, a refused delete, Jellyfin refusing the API key, a full disk, and a
  subscription that failed three scans in a row. (phase 3)
- yt-dlp's warnings reach the log, and a failed job keeps yt-dlp's last `ERROR:` line as its
  error. (phase 3)
- A job's file is found only by its recorded name or its `[<id>]` tag, never by part of its
  title. Single-stream `.fNNN` files and anything under `/downloads/.incomplete` are never taken
  for a finished download. (phase 4)
- An `.info.json` whose video id differs from the job's is not applied. (phase 4)
- Cancelling a download removes its leftovers from staging, and deleting a job never removes a
  library folder that contains a subfolder. (phase 4)
- Filing into the library copies to a hidden `.<name>.partial`, syncs it to disk and renames it
  into place before the staging file is removed, so a crash never leaves a truncated file under
  its final name or loses the only copy. NFOs and artwork are written the same way. (phase 5)
- When the destination already exists with a different size, the organizer replaces it if no
  other job uses it, and otherwise keeps both files and logs a WARN naming them. (phase 5)
- The check whether another job uses a file refuses, rather than allows, a delete or overwrite
  when it has no database session. (phase 5)
- The git history was rewritten on 2026-10-31 and the GitHub repository was recreated. Two
  playlist IDs in the tests and a deploy path in an early README were replaced, and commit dates
  are recorded in UTC. Every commit ID changed: re-clone, or reset an existing clone with
  `git fetch` and `git reset --hard origin/main`. Do not pull or merge the old history.
- The README and SECURITY.md describe deployment on any Docker host behind any reverse proxy
  instead of one particular stack. Code comments no longer assume that stack's host, probes or
  log pipeline.
- SECURITY.md names GitHub's private vulnerability reporting as the way to report a problem.
- The modules move into the `youtube_manager` package: `uvicorn youtube_manager.app:app`,
  `python -m youtube_manager.worker` and `python -m youtube_manager.organizer --dry-run` replace
  `uvicorn app:app`, `python worker.py` and `python organizer.py --dry-run`. The database stays in
  `data/` at the repository root, `/app/data` in the image. (phase 12)
- `requirements.txt` pins every runtime dependency exactly. uv compiles it from the direct
  dependencies in `requirements.in`, and the image installs only those pins, as wheels. `pip check`
  and the tests verify that the pins fit together. Dependabot proposes updates to every pin daily,
  each held back seven days, except yt-dlp, its yt-dlp-ejs solver and the bgutil plugin, which
  skip the wait. A new major of the plugin moves by hand, together with the provider. (phase 12)
- The base image, `python:3.13-slim-trixie`, and deno, from the `denoland/deno` image, are pinned
  by digest. (phase 12)
- yt-dlp solves YouTube's JavaScript challenges with the yt-dlp-ejs solver installed in the image
  instead of downloading one from GitHub at run time, so the worker needs no egress to GitHub.
  Pulling the image needs `ghcr.io` and `pkg-containers.githubusercontent.com`. (phase 12)
- Every yt-dlp call passes `--ignore-config`, so no yt-dlp config file in the image, the
  staging directory or a home directory can change what it does. (phase 12)
- tini runs as PID 1 in every container and reaps orphaned yt-dlp and ffmpeg processes, so a host
  no longer needs `init: true`. (phase 12)
- The image holds only the package, `entrypoint.sh`, `requirements.txt` and `LICENSE` instead of
  the whole checkout, and yt-dlp and deno cache under `/tmp/.cache` instead of `/app/.cache`.
  (phase 12)

### Removed

- aiofiles, an unused dependency. (phase 12)
- The deno install script: deno comes from the pinned `denoland/deno` image instead of
  `curl -fsSL https://deno.land/install.sh | sh`, and unzip is no longer installed. (phase 12)

### Security

- The web UI answers only to the host names it knows, refuses state-changing requests from other
  origins, and sends a Content-Security-Policy and other hardening headers. Values put into
  page scripts are JSON-encoded. (phase 2)
- Artwork is fetched only over HTTPS from `*.ytimg.com`, `*.ggpht.com` and
  `*.googleusercontent.com`, without following redirects, capped at 10 MB and only when the
  response is an image. (phase 5)
- No reverse-proxy name is built in. Before deploying, set `YTM_ALLOWED_HOSTS` on the web service
  to the name the proxy serves the UI under, or every request through the proxy gets 400.

[Unreleased]: https://github.com/Ochsyp/youtube-manager/compare/v1.6.0...HEAD
[1.6.0]: https://github.com/Ochsyp/youtube-manager/compare/v1.5.0...v1.6.0
[1.5.0]: https://github.com/Ochsyp/youtube-manager/compare/v1.4.0...v1.5.0
[1.4.0]: https://github.com/Ochsyp/youtube-manager/compare/v1.3.0...v1.4.0
[1.3.0]: https://github.com/Ochsyp/youtube-manager/compare/v1.2.9...v1.3.0
[1.2.9]: https://github.com/Ochsyp/youtube-manager/compare/v1.2.8...v1.2.9
[1.2.8]: https://github.com/Ochsyp/youtube-manager/compare/v1.2.7...v1.2.8
[1.2.7]: https://github.com/Ochsyp/youtube-manager/compare/v1.2.6...v1.2.7
[1.2.6]: https://github.com/Ochsyp/youtube-manager/compare/v1.2.5...v1.2.6
[1.2.5]: https://github.com/Ochsyp/youtube-manager/compare/v1.2.4...v1.2.5
[1.2.4]: https://github.com/Ochsyp/youtube-manager/compare/v1.2.3...v1.2.4
[1.2.3]: https://github.com/Ochsyp/youtube-manager/compare/v1.2.2...v1.2.3
[1.2.2]: https://github.com/Ochsyp/youtube-manager/compare/v1.2.1...v1.2.2
[1.2.1]: https://github.com/Ochsyp/youtube-manager/compare/v1.2.0...v1.2.1
[1.2.0]: https://github.com/Ochsyp/youtube-manager/compare/v1.1.0...v1.2.0
[1.1.0]: https://github.com/Ochsyp/youtube-manager/compare/v1.0.3...v1.1.0
[1.0.3]: https://github.com/Ochsyp/youtube-manager/compare/v1.0.2...v1.0.3
[1.0.2]: https://github.com/Ochsyp/youtube-manager/compare/v1.0.1...v1.0.2
[1.0.1]: https://github.com/Ochsyp/youtube-manager/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/Ochsyp/youtube-manager/releases/tag/v1.0.0
