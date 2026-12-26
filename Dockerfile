# The youtube-manager image, built for amd64 and arm64. Base images are pinned
# by digest and Python packages by exact version, in requirements.txt.

# deno runs yt-dlp's JavaScript challenge solver. This image holds only the
# binary, at /deno, for amd64 and arm64.
FROM denoland/deno:bin-2.9.10@sha256:dcadea25f8b10026c9242f00d966e51563ef3adaee5d25cc9d2ae416835980c6 AS deno

# The multi-arch index digest. 3.13 is the Python the test suite runs on.
FROM python:3.13-slim-trixie@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7

# yt-dlp and deno cache under XDG_CACHE_HOME; /tmp/.cache, which entrypoint.sh
# creates for PUID/PGID, keeps that off the root-owned /app home.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    XDG_CACHE_HOME=/tmp/.cache

# curl runs the web healthcheck; tini and gosu start the command (ENTRYPOINT).
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg curl gosu tini \
    && rm -rf /var/lib/apt/lists/*

COPY --from=deno /deno /usr/local/bin/deno

WORKDIR /app

# --no-deps installs exactly the pins: a set missing a dependency fails pip
# check here instead of pulling in an unpinned package. --only-binary takes
# wheels only, which keeps unpinned build tools out. --require-hashes refuses
# any wheel whose hash requirements.txt does not list. pip check skips extras,
# so tests/test_build.py checks the pins of yt-dlp's default extra.
COPY requirements.txt ./
RUN pip install --no-deps --only-binary=:all: --require-hashes -r requirements.txt && pip check

COPY --chmod=755 entrypoint.sh ./
COPY LICENSE ./
COPY youtube_manager/ ./youtube_manager/
# The database directory, so the image also runs with no volume on /app/data.
RUN mkdir -p data

EXPOSE 8080

# The release, from the VERSION build argument the release build passes; the
# app reads it as YTM_VERSION. Set last, so a new release changes no layer above it.
ARG VERSION=dev
ENV YTM_VERSION=${VERSION}

# The web UI and the worker share this image and differ only in the command.
# entrypoint.sh maps `web` or `worker` to its process and execs it as
# PUID/PGID, not root. tini, as PID 1, reaps the orphaned yt-dlp and ffmpeg
# processes a Python PID 1 would leave as zombies. -s (subreaper) keeps that
# working when the host runs an init of its own.
ENTRYPOINT ["/usr/bin/tini", "-s", "--", "./entrypoint.sh"]
CMD ["web"]
