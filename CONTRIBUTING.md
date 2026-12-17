# Contributing

youtube-manager downloads YouTube videos into a media library. One maintainer runs it.

<!-- standard:begin workflow -->
## Workflow

Every change reaches `main` through a pull request that the maintainer reviews and merges. This
holds for the maintainer too.

1. Branch from an up-to-date `main`: `phase/<n>-<slug>` for a phase of the plan, or `fix/`,
   `feat/`, `docs/` or `chore/` plus a short slug.
2. Write commit messages and the pull request title as Conventional Commits (`feat:`, `fix:`,
   `docs:`, `chore:`, `ci:`, `test:`, `refactor:`).
3. Add a line under `## [Unreleased]` in `CHANGELOG.md`. Three kinds of pull request add none
   there:

   | Pull request | Where its change is listed |
   |---|---|
   | a release, `chore/release-X.Y.Z` | it moves the lines into the new version |
   | the fix of a draft release, `fix/release-X.Y.Z-<slug>` | its line goes into that version's section |
   | a Dependabot update | the next release pull request sums it up |

4. Run the checks in Checks below, and fix what they find.
5. Push the branch and open a pull request against `main`. Before every `gh pr create` and
   `gh pr edit`, run `.github/standard/bin/pr-text` on the title and the body. It refuses
   denylist terms and rule pack hits, and never prints them.
6. Start the next phase only after the pull request is merged.

One pull request holds one change.

The maintainer works on this repository only on a machine with the maintainer's git
configuration, never in a hosted environment such as a codespace or a cloud workspace. Guard rails
below says what that configuration does, and what any other clone of this repository needs, such
as one made from a local path.

An outside contributor's pull request is reviewed in the browser and through CI. Hooks run from
the checked-out tree with the maintainer's credentials, even during a fetch, so:

- never check out a fork's pull request branch in a clone with the hooks on;
- clone a fork only with `git clone <fork URL>` or `gh repo clone <fork> <folder> --no-upstream`,
  into a scratch folder, and never add a remote for this repository there.
<!-- standard:end workflow -->

<!-- standard:begin guard-rails -->
## Guard rails

GitHub's ruleset on `main` blocks direct pushes, force pushes and its deletion, and the merge
of a pull request whose `all-passed` or `scan` check failed.

The hooks in `.githooks/` guard every commit and push. They refuse:

- **`pre-commit`**, and `pre-merge-commit` for a merge:
  - a commit while `main` or `master` is checked out;
  - a changed copy of the standard, or a staged file above `MAX_BLOB_KB`;
  - staged content, path names, author or committer that hold a denylist term or a rule pack hit.
- **`commit-msg`:** such a term or hit in the message.
- **`pre-push`:**
  - a push to `main` or `master`;
  - every tag push except a `v*` tag under `RELEASE_KIND=legacy`;
  - a branch or tag name with a term or hit;
  - a term or hit in what the pushed commits bring in, which covers rebase, cherry-pick and `am`
    too;
  - a line that the branch adds to `CHANGELOG.md` in a form CI would refuse. A branch without its
    line still goes through, and CI asks for it;
  - under `DOC_CHECK=fail`, a `doc-check` finding that the pushed branch brings;
  - what this repository's own `ci/pre-push` refuses, where there is one.

Two sources say what is private:

- **The denylists** hold names that must never be committed. They never leave the maintainer's
  machine.
- **The rule packs** in `.githooks/rules/` hold patterns: private addresses, local host names,
  MAC addresses, home paths and e-mail addresses. Disk and VM identifiers count where the config
  turns on their packs.

A refusal names the file, the line and the kind of finding, never the value.

The maintainer's git configuration turns the hooks on and loads the denylists for every clone of
this repository's GitHub URL. In any other clone of this repository, such as one made from a
local path, the hooks are off. Turn them on once, right after cloning:

```sh
git config core.hooksPath .githooks
```

Without the maintainer's configuration they may find no denylist; then they say so and run only
the rule packs. Never use `--no-verify`.
<!-- standard:end guard-rails -->

<!-- standard:begin standard -->
## The repository standard

Some files here are copies from repo-standard, the standard that these repositories share:

- the files that `.github/standard/MANIFEST` lists;
- each block between `standard:begin` and `standard:end` markers, such as this one.

Never edit them here. A change to them takes this way:

```mermaid
flowchart LR
  A["Change merged<br>in repo-standard"] --> B["Release vX.Y.Z<br>published"]
  B --> C["Sync: a pull request<br>from chore/standard-X.Y.Z"]
  C --> D["CI checks the copies<br>against the MANIFEST"]
  D --> E["Maintainer reviews<br>and merges"]
```

1. The change is merged in repo-standard, which publishes it in a release `vX.Y.Z`.
2. The maintainer makes a branch `chore/standard-X.Y.Z` from an up-to-date `main`. A sync writes
   that release's copies and blocks into it, for one pull request.
3. CI fails when a copy or block differs from the MANIFEST, or changes on a branch other than
   `chore/standard-*`.
4. The maintainer reviews and merges the pull request.

Some changes need a branch of their own kind:

| A pull request that | comes from |
|---|---|
| switches `VISIBILITY` or `SEAL`, or moves off `RELEASE_KIND=legacy` | a `chore/standard-*` branch, since it changes blocks or copies |
| loosens a check by rule 10 in `.github/standard/README.md`, such as a switch to `RELEASE_KIND=legacy` | a `chore/privacy-*` branch, in a pull request of its own |

When a private repository goes public, it does so in this order:

1. A pull request sets `VISIBILITY=public`, and a sync writes the public block texts into it.
2. The maintainer switches the repository to public on GitHub, and turns on the security settings
   and the ruleset that those texts promise.
3. A new commit on that branch reruns its checks. A rerun from the Actions page keeps the old
   private flag.
4. That pull request merges before anything else. Until it does, `main` says private while GitHub
   says public, and both CI on `main` and the maintainer's audit fail.
<!-- standard:end standard -->

## Checks

Run these from the repository root.

**The test suite.** It needs Python 3.13, the version CI uses: the pins in the requirements files
are compiled for it. On Linux or macOS, install the pinned packages into a virtual environment,
as `ci/test` does, then run pytest:

```sh
python3.13 -m venv .venv && .venv/bin/python -m pip install --require-hashes -r requirements.txt -r requirements-dev.txt && .venv/bin/python -m pytest -q
```

Run the install again after a pull request changes a requirements file: a test fails when the
installed yt-dlp differs from its pin. With [uv](https://docs.astral.sh/uv/), one line fetches a
standalone CPython 3.13 and runs the suite without a virtual environment. No system Python is
needed, so on Windows it also sidesteps the Microsoft Store Python:

```sh
uv run --no-project --python 3.13 --with-requirements requirements.txt --with-requirements requirements-dev.txt python -m pytest -q
```

- **Skipped tests.** Tests marked `posix` need `os.killpg` and `SIGKILL`, so they skip on Windows.
  CI runs `ci/test` on Linux (`.github/workflows/ci.yml`). There they run with the rest of the
  suite, and a skipped test fails the run.
- **Where tests write.** The suite writes only under pytest's temp directories, never to
  `data/`, `/downloads` or `/media`.
- **The image.** CI's `image` job builds the image for amd64 and arm64 and smoke-tests each build
  with `scripts/smoke-test-image.sh`. It pushes nothing. On Linux with Docker, build the image
  first ([Building from a checkout](#building-from-a-checkout)); then this runs the same smoke
  test on it:

  ```sh
  bash scripts/smoke-test-image.sh youtube-manager
  ```

## Building from a checkout

```sh
docker build -t youtube-manager .
```

- It builds the image for the local architecture, with `dev` as its version.
  `--build-arg VERSION=<version>` sets another.
- It needs BuildKit, Docker's default builder since version 23.
- To run such a build with `compose.example.yaml`, set both `image:` lines to `youtube-manager`.

The image takes only the files that `.dockerignore` lets in; no document reaches it.
`tests/test_build.py` checks that list against the Dockerfile's `COPY` lines.

## Repository layout

[docs/deployment.md](docs/deployment.md#how-the-parts-fit) shows how the parts fit.

```text
youtube_manager/    the application package
  app.py            web UI and API, the polling endpoints included
  worker.py         download worker
  organizer.py      moves finished files into the library, writes NFOs and artwork
  database.py       SQLAlchemy models and migrations
  jobstate.py       job status and progress helpers
  media.py          paths and media lookup
  applog.py         shared log formatter
  templates/        Jinja2 templates
tests/              pytest suite and its fixtures (conftest.py)
  schemas/          each schema version as a release created it, for the migration tests
scripts/            the image smoke test, run by ci/image-smoke
ci/image-smoke      the image check CI and the release run on each platform
ci/test             the test stage CI runs: the pytest suite
data/               SQLite database and its backups (runtime, git-ignored)
docs/               deployment, backups, and the writing rules
Dockerfile          image build: base images pinned by digest, deno, the pinned packages
entrypoint.sh       drops root to PUID/PGID and maps the web and worker commands
compose.example.yaml  example deployment: web UI, worker and bgutil provider
requirements.in     direct runtime dependencies, unpinned
requirements.txt    exact pins with hashes uv compiles from requirements.in; the image installs these
requirements-dev.in   test-only dependencies (pytest, httpx)
requirements-dev.txt  their exact pins with hashes, compiled on its own
pytest.ini          pytest settings and the posix marker
VERSION             the current release
.github/workflows/  CI (tests, image build and smoke test), release and secret scan
.github/standard/   the repository standard's tools and tests (The repository standard, above)
.github/            Dependabot and the pull request template
.githooks/          hooks: no commit to main, no private data (Guard rails, above)
CHANGELOG.md        changes, newest first
CONTRIBUTING.md     branch, pull request and release workflow
SECURITY.md         security policy
```

## Test data

Examples and tests use made-up values only:

- reserved example host names;
- video ids such as `dQw4w9WgXcQ` and `smoketest01`;
- the stand-in for yt-dlp in `tests/fakes/yt_dlp_fake.py`.

The privacy rules are the `base` pack.

## Schema changes

The database's schema version is its `PRAGMA user_version`. `SCHEMA_VERSION` in
`youtube_manager/database.py` is the version a release creates and migrates to.

A schema change:

1. adds a step to `MIGRATIONS` there, keyed by the version it brings the database to;
2. raises `SCHEMA_VERSION` to that key.

After the pre-migration copy ([docs/backups.md](docs/backups.md#before-a-migration)), each step
runs in one transaction that also writes the version it reaches.

| Kind of step | Version | Release |
|---|---|---|
| one the previous release keeps working through | the next in its hundred, such as 2 after 1 | can be a minor |
| any other | the next hundred, such as 101 after 1 | a major, with `### Migration (cannot be rolled back)` ([Versioning](#versioning)) |

**A step the previous release keeps working through** may:

- add a nullable column, a non-unique index or a table;
- fill in values the previous release reads the same way;
- add a column with a DDL default (`server_default`).

An ORM `default=` alone never reaches the DDL, so a file created fresh would refuse the previous
release's inserts.

**Any other step** is one such as a dropped, renamed or retyped column, a NOT NULL column without
a DDL default, or a UNIQUE or CHECK constraint. Releases that know schema versions refuse the
migrated file, and older ones would misread it.

**Every step** runs against a live file and against today's ORM. A step may meet a database that
already has its change, so it must then change nothing. That includes columns, tables and indexes that an earlier step
already created from the ORM.

**Freeze the schema.** Save the new version's schema as `tests/schemas/v<version>.sql`, from a file
the release creates fresh. A schema change without its step and its frozen file fails the tests.
They:

- compare the newest frozen schema with a new file, down to column types, defaults and index
  uniqueness;
- migrate a file at every frozen version to the ORM's tables, columns and indexes;
- upgrade a file as a 1.0.x release creates it: version 1's schema with no `user_version`. They
  compare the result with the newest frozen schema, NOT NULL included.

<!-- standard:begin releasing -->
## Releasing

GitHub Actions builds each release, and only the maintainer publishes it, in the browser, then
seals it. `SECURITY.md`, Sealed releases, says what the seal is for.

```mermaid
flowchart TD
  A["Pull request chore/release-X.Y.Z<br>with release-prepare's changes"] --> B["Maintainer reviews<br>and squash-merges it"]
  B --> C["release workflow: checks, build,<br>draft release vX.Y.Z"]
  C --> D{"Is the draft right?"}
  D -->|no| E["Fix pull request<br>fix/release-X.Y.Z-slug, rerun"]
  E --> C
  D -->|yes| F["Maintainer publishes it;<br>GitHub creates the tag"]
  F --> G["verify job checks<br>the published release"]
  G --> H["Maintainer seals it:<br>tag seal/vX.Y.Z"]
```

1. On a branch `chore/release-X.Y.Z` from an up-to-date `main`, run
   `.github/standard/bin/release-prepare X.Y.Z`. It writes `VERSION`, the `VERSION_COPY` files
   and the `CHANGELOG.md` section with its links. It prints the pull request's body, which names
   the dependency updates since the last release. Commit, push and open the pull request with
   that body. CI checks the version, the date and the links.

   For a zip, tar or stack release, the dry run of the `release` workflow builds it twice and
   compares the builds. It runs on every pull request that touches the release files:
   `VERSION`, `.gitattributes`, the config, the `release` and `image` workflows,
   `.github/standard/bin/release-*`, the `lib.bash` and `conf` they use, or `ci/release-*`.
2. The maintainer reviews and squash-merges it. The push to `main` that changes `VERSION` runs
   the `release` workflow on that commit:
   - the checks of `ci`;
   - the build;
   - an attestation, in a public repository;
   - a draft release `vX.Y.Z` of that commit.
3. The maintainer checks the draft: notes, assets, target commit, image digest. For a zip, tar or
   stack release, `gh release download` puts the draft's assets into a folder `DIR`. Then
   `.github/standard/bin/release-build --compare DIR`, run at the target commit, compares them
   with a local build, file by file. Then the maintainer clicks **Publish release**, and GitHub
   creates the tag and the immutable release. The `verify` job then checks the published release,
   and the maintainer looks for it to pass.
4. Then the maintainer seals the release with the seal tool, from its install folder. The tool
   comes from a published release of repo-standard, never from a clone:
   - On Linux, in a terminal of the desktop session, run
     `./release-seal check --repo OWNER/NAME --version X.Y.Z`. Read what it prints: each check
     the tool ran, the release's commit and pull request, and the commits since the last seal.
     Then run the same line with `seal` in place of `check`, and type the passphrase of the
     offline signing key into the tool's passphrase prompt.
   - On Windows, double-click this repository's seal shortcut and check the same in the dialog.
     Click **Seal** and type the passphrase there.

   The tool pushes the annotated, SSH-signed tag `seal/vX.Y.Z` on the release's commit, from a
   mirror of its own; `pre-push` refuses `refs/tags/seal/*` from every clone.
5. To fix a draft, merge a pull request from `fix/release-X.Y.Z-<slug>`; its `CHANGELOG.md` line
   goes into `## [X.Y.Z]`. Then run the `release` workflow on `main` (Actions, release, Run
   workflow). Merge nothing else until the draft is published: CI says so on every pull request
   while a release waits.
6. Never delete a published release, and never move or delete a seal: a host stops on a seal
   that moved.
   - A tag ruleset enforces it: target tags, `refs/tags/seal/*`, the rules deletion and update,
     no bypass. It leaves creating a seal open. The maintainer sets it once, when the repository
     starts to seal.
   - To stop a release before its seal, leave it unsealed and tick **Set as a pre-release**, so
     the maintainer's regular audit stops asking for its seal. Then ship X.Y.Z+1.
   - To stop a sealed release, use the hold that the Release contract names, and ship X.Y.Z+1.
   - For a container image, the pre-release tick also moves `latest` back.

No one creates a release tag or a seal by hand, and no script or automation publishes a release,
or edits or deletes a published one.
<!-- standard:end releasing -->

## Release contract

- **What a release is.** One container image for linux/amd64 and linux/arm64, at
  `ghcr.io/ochsyp/youtube-manager`.
  - The "Container image" section of the release notes names it by version and digest:
    `ghcr.io/ochsyp/youtube-manager:X.Y.Z@sha256:...`. A host pins that whole reference.
  - The image is attested by that digest.
  - The release's asset `image.json` names it, and `SHA256SUMS` holds the checksum of
    `image.json`.
- **The host.** The maintainer's host deployment runs youtube-manager.
  - Once it switches to this image, it runs the image pinned by version and digest in its own
    Compose file, and never pulls `latest`. Until then, it builds youtube-manager from a clone.
  - The host does not check this repository's seal itself. It installs only sealed releases of
    its own deployment, and those carry the pin.
  - Before a reviewed change moves the pin, whoever writes that change verifies `seal/vX.Y.Z`
    against the release key. They also check that the digest it pins is the one this release
    names. This is the pinned host's seal check that `SECURITY.md`, Sealed releases, allows.
- **The hold.** A release that is published but not yet sealed, or whose seal does not verify, is
  held.
  - The pin stays on the last sealed release, and the host keeps running that image unchanged.
  - Such a release reaches the host only after it is sealed, and a new sealed release of the host
    deployment carries its pin.
  - A release that must not reach it is never sealed, and a later sealed release replaces it.

## Versioning

Releases follow [Semantic Versioning](https://semver.org/spec/v2.0.0.html). The version covers the
image and its interface: the environment variables, the volumes, the `web` and `worker` commands
and the database.

| Release | What it holds |
|---|---|
| Major | anything a host has to change by hand, or a database migration the previous release cannot run on. Its CHANGELOG section has a `### Migration (cannot be rolled back)` subsection |
| Minor | new features and settings, and additive schema changes the previous minor release still runs on |
| Patch | fixes and dependency updates, yt-dlp included, so Dependabot's yt-dlp pull requests become patch releases |

When a yt-dlp update raises the bgutil plugin, raise the provider image in `compose.example.yaml`
to the same release in that pull request. The tests fail until they match. A host's provider of
the same major release keeps working, with a warning in the log.

`release-prepare` also sets the README's install command to `YTM_VERSION=X.Y.Z` (`VERSION_COPY`
in `.github/standard.conf`), and `standard-check` fails until it matches.
