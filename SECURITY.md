# Security policy

youtube-manager is a single-maintainer project.

<!-- standard:begin reporting -->
## Reporting a vulnerability

Report a vulnerability through GitHub's private vulnerability reporting: the **Security** tab,
then **Report a vulnerability**. Do not open a public issue.
<!-- standard:end reporting -->

## Secrets

- `JELLYFIN_TOKEN` and every other credential come from the environment; nothing
  secret is stored in this repository.
- The SQLite database in `data/` holds download history and subscription URLs. It is
  runtime state, and `.gitignore` and `.dockerignore` keep it out of git and images.
- Never paste tokens, keys or logs that contain them into issues, pull requests or commits.
- Deleting a committed secret's file leaves the secret in earlier commits; the end of
  Automated checks says what to do.

## Known exposure

The web UI has no authentication. Run it only on a trusted network, behind a reverse proxy,
and add authentication in the proxy where needed.

It does refuse requests that other web pages make through a visitor's browser:

- **Host pinning** blocks DNS rebinding. A request gets 400 unless its `Host` is one of:
  - `youtube-manager`, the Compose service name;
  - `localhost` or `127.0.0.1`, for healthchecks;
  - an entry of the comma-separated `YTM_ALLOWED_HOSTS`, the name the reverse proxy serves the UI
    under.

  The port is not compared.
- **A cross-origin guard:** every request other than GET, HEAD and OPTIONS must come from the
  UI's own pages. It accepts:
  - a `Sec-Fetch-Site` of `same-origin` or `none`;
  - when the browser sends no `Sec-Fetch-Site`, as over plain HTTP, an `Origin` whose host and
    port equal `Host`.

  Anything else, including a missing or `null` Origin, gets 403 and one WARN line in the app log.
- **Headers on every response:** a Content-Security-Policy limited to the app's own origin
  (inline scripts and styles allowed), `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`,
  and same-origin Referrer and Cross-Origin-Resource policies.

None of this stops a client on the network that sends the right headers itself. So:

- publish the container's port only to the reverse proxy;
- let the proxy admit only the clients and probes that should reach it.

A client that reaches the port directly gets 400 unless `YTM_ALLOWED_HOSTS` lists the address it
uses.

The Jellyfin refresh call does not verify TLS, so that a self-signed Jellyfin certificate on an
internal network works. The API key is therefore sent without verifying the server, and urllib3's
`InsecureRequestWarning` is silenced process-wide.

<!-- standard:begin sealed-releases -->
## Sealed releases

The maintainer seals each release of this repository, and the maintainer's own hosts install a
release only when it is sealed. Anyone else downloads and installs a release without a seal: the
seal guards the maintainer's hosts and is no condition for using the software.

A seal is an annotated tag `seal/vX.Y.Z` on the commit of the published release `vX.Y.Z`. Its
message is `<repository> vX.Y.Z`, and it is signed with the maintainer's offline SSH key.

The maintainer seals after the publish, with a seal tool that first checks the release:

- it is published and immutable, neither a draft nor a pre-release;
- GitHub Actions drafted it;
- its commit is on `main`, and its `verify` run is green;
- `SEAL=yes` is set once in `.github/standard.conf` at that commit. The tool refuses a release
  made before the repository set `SEAL=yes`.

Each of the maintainer's hosts checks the seal with `git verify-tag` against its own root-owned
list of allowed signers. It also checks:

- the seal's message;
- that the seal and `vX.Y.Z` name the same commit, and that this commit is on `main`;
- that no tag it has seen has moved;
- that the version is newer.

It needs no GitHub token for any of these checks and calls no API.

A host that runs a release pinned in its own files may instead have the seal verified on the
reviewed change that moves the pin, before the pin moves. The Release contract in
`CONTRIBUTING.md` then says how.

How the seal protects the hosts:

- A stolen GitHub token or session can publish a release but cannot seal it, so none of the
  maintainer's hosts installs that release.
- A seal never moves and is never deleted. A tag ruleset on GitHub refuses to delete or move any
  `seal/*` tag, for every login, and the maintainer's regular audit checks that it is in place.
- A release that the maintainer's hosts must not install stays unsealed, or is held on them as
  the Release contract in `CONTRIBUTING.md` says.
<!-- standard:end sealed-releases -->

## Image and release checks

- CI builds the image for amd64 and arm64 on every pull request and on main, and smoke-tests each
  build with `ci/image-smoke`.
- A merged release pull request builds the release image without the layer cache. The packages
  the Dockerfile installs come from that day's Debian archive. The base image is as current as
  its pinned digest, which Dependabot moves weekly. The image is pushed by digest only, after both
  builds pass the smoke test, with provenance and an SBOM, and attested by digest. The draft
  release names that digest.
- GitHub creates the tag `vX.Y.Z` when the maintainer publishes the release, and only then do
  the tags `X.Y.Z` and `latest` point at the digest. The maintainer's signature is the seal
  `seal/vX.Y.Z`, not the release tag.
- Dependabot checks the exact pins in `requirements.txt` daily, and offers each update as soon as
  it is published. It also keeps deno current.

<!-- standard:begin automated-checks -->
## Automated checks

- **Secret scan.** The `secret-scan` workflow runs gitleaks and this repository's rule packs over
  the commits of each pull request and each push to `main`. It scans the whole history every
  Monday and when run by hand.
  - Gitleaks (MIT) is pinned by version and SHA-256, and always runs with its default rules.
  - Positive controls run first, so a scanner that finds nothing fails.
  - Findings are redacted.
  - GitHub's secret scanning and push protection are on as well.
  - GitHub turns the Monday run off after 60 days without activity in this repository; the
    maintainer's audit, below, reports it.
- **Hooks.** The hooks in `.githooks/` check every commit and push on the maintainer's machine.
  They check content, path names, messages, ref names and identities against the rule packs and
  a denylist that never leaves that machine.
- **Audit.** The maintainer regularly audits every repository of the standard on GitHub, and
  checks what reached it, pull request texts and release notes included.
- **CI and releases.** The `ci` workflow runs the tests and checks the standard's copies, the
  privacy rules over the tree, the version, the changelog and the pull request. The `release`
  workflow builds, attests and drafts each release, and verifies it once it is published.
- **Dependencies.** Dependabot watches the ecosystems in `.github/dependabot.yml`, with security
  updates on.

If a secret is ever committed, rotate it first, then remove it from the history.
<!-- standard:end automated-checks -->
