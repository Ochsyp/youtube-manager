# -------------------------------------------------------
# YouTube Manager web app
#
# FastAPI routes and UI helpers: pages, flash messages, job and subscription actions, polling APIs.
# Every route is a plain `def` that FastAPI runs in a worker thread, which keeps the blocking SQLite
# and filesystem work off the event loop, so no route may become `async def`. The ASGI middlewares
# are async but do no I/O.
# -------------------------------------------------------

import json
import logging
import math
import os
import sqlite3
from collections.abc import Mapping
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, NamedTuple, Optional
from datetime import datetime, timezone, timedelta
from sqlalchemy import func, not_, or_
from sqlalchemy.exc import IntegrityError
from urllib.parse import parse_qs, quote, unquote, urlencode, urlparse, urlsplit

from youtube_manager import VERSION, applog

from fastapi import FastAPI, Form, Request
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import Field
from sqlalchemy.orm import aliased, joinedload, selectinload
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from youtube_manager.database import (
    Download,
    Session,
    Subscription,
    check_is_asked,
    check_waits,
    initialize_database,
    normalize_datetime,
    utcnow,
)

# Job-state vocabulary and progress/speed aggregation, shared with the worker so
# both processes describe a job the same way.
from youtube_manager.diskspace import free_space
from youtube_manager.jobstate import (
    ACTIVE_STATUSES,
    ACTIVE_STATUS_SET,
    CHECK_PROBLEM_LIMITED,
    FAILED_OR_CANCELLED,
    HISTORY_STATUSES,
    LASTING_CHECK_PROBLEMS,
    MAX_AUTO_RETRIES,
    PARENT_REQUEST_TYPES,
    QUEUE_STATUSES,
    QUEUED_OR_EXPANDING,
    SKIPPED_STATUS,
    SUBSCRIPTION_CHECK_INTERVAL_SECONDS,
    TERMINAL_STATUS_SET,
    adopt_existing_download,
    apply_status_update_to_hierarchy,
    check_problem_words,
    compute_effective_status,
    display_speed,
    format_children_summary,
    has_details_to_refresh,
    has_files,
    is_deletable,
    is_in_progress,
    is_retriable,
    next_try,
    original_message,
    ordered_videos,
    parse_progress_value,
    queue_group,
    refresh_problem,
    refresh_words,
    reset_job_for_retry,
    restart_auto_retry,
    running_video,
    settle_parent,
    stopped_by_limit,
    stopped_reason,
    summarize_children,
    video_position,
    videos_to_refresh,
)
from youtube_manager.media import extract_youtube_id
from youtube_manager.organizer import remove_downloaded_files, remove_staging_leftovers
from youtube_manager.search import SEARCH_LENGTH, Hit, clean_search, find, search_words

# Install the shared log format before anything else emits a line, including
# uvicorn's own startup/access logging -- see applog.py.
applog.configure()

# Both directories are relative to this file, so the app can be run from anywhere.
BASE_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = BASE_DIR / 'templates'
STATIC_DIR = BASE_DIR / 'static'


# Only this process creates the schema, and the worker blocks in database.wait_for_schema until it
# appears, so it lands before the first request. The release and the SQLite library are logged
# first, so every start names the build that served it and the SQLite it ran on.
@asynccontextmanager
async def lifespan(_app: FastAPI):
    logging.info('YouTube Manager %s web UI starting, SQLite %s', VERSION, sqlite3.sqlite_version)
    initialize_database()
    yield


# Docs/OpenAPI endpoints disabled: nothing consumes them.
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

# Every render goes through this one environment, which is also where the Jinja globals below are
# registered, so a template can call them without each route passing them in.
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

# The style, script, logo and icons, all served from here: the content security policy lets a page
# load nothing from another site. Pages add ?v=<release> to each address, so a browser never pairs
# a new page with a style it kept from the release before.
app.mount('/static', StaticFiles(directory=STATIC_DIR), name='static')
templates.env.globals['VERSION'] = VERSION

# What the add form may submit; validate_request_type() rejects anything else. Each names a shape
# of YouTube URL rather than a download option, and the two parent types expand into child jobs.
VALID_REQUEST_TYPES = ('video', 'playlist', 'channel')
FLASH_COOKIE_NAME = 'flash_message'

# How many of the last day's finished downloads the start page lists; History has them all.
FINISHED_SHOWN = 5

# The id of a row as a request names it. SQLite keeps 64 bits, and a larger number would fail in the
# query, so it is refused with 422 as any other text that is no id.
RowId = Annotated[int, Field(ge=0, le=2**63 - 1)]

# History grows without bound, so the page renders a slice of it at a time.
HISTORY_PAGE_SIZE = 50


# =======================================================
#          REQUEST GUARDS AND SECURITY HEADERS
# =======================================================
# The app has no authentication, so these keep other sites out: Host pinning against DNS
# rebinding, an origin check on every state-changing request, and browser hardening headers.

# Hosts the UI always answers to: its Compose service name, for probes on the same network, and
# the loopback names a container healthcheck uses. The name the reverse proxy serves the UI under
# comes from YTM_ALLOWED_HOSTS, which adds to these.
DEFAULT_ALLOWED_HOSTS = ('youtube-manager', 'localhost', '127.0.0.1')

# Methods no route here changes state on, so a cross-site request using one is harmless.
SAFE_METHODS = frozenset({'GET', 'HEAD', 'OPTIONS'})

# Sec-Fetch-Site values for a request from this app's own pages, or one typed into the address bar.
TRUSTED_FETCH_SITES = frozenset({'same-origin', 'none'})

# 'unsafe-inline' because the templates keep small scripts and event handlers inline.
# Referrer-Policy is same-origin, not no-referrer: no-referrer makes a same-origin form post send
# `Origin: null`, which CrossOriginGuard refuses.
SECURITY_HEADERS = (
    (
        b'content-security-policy',
        b"default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
        b"img-src 'self' data:; connect-src 'self'; form-action 'self'; frame-ancestors 'none'; "
        b"base-uri 'none'; object-src 'none'",
    ),
    (b'x-frame-options', b'DENY'),
    (b'x-content-type-options', b'nosniff'),
    (b'cross-origin-resource-policy', b'same-origin'),
    (b'referrer-policy', b'same-origin'),
)


# The default hosts plus each comma-separated entry of YTM_ALLOWED_HOSTS in `env`, trimmed, with
# empty entries dropped. Reads nothing but the mapping it is given.
def load_allowed_hosts(env: Mapping[str, str]) -> list[str]:
    extra = (entry.strip() for entry in env.get('YTM_ALLOWED_HOSTS', '').split(','))
    return [*DEFAULT_ALLOWED_HOSTS, *(entry for entry in extra if entry)]


# Refuses a state-changing request that did not come from this app's own pages: 403 and one WARN
# line, before any route runs. Every form here is a browser form, so a POST without Origin is
# refused too.
class CrossOriginGuard:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    # Whether `headers` show a request from this app's own pages. Sec-Fetch-Site decides when the
    # browser sends it; over plain HTTP it does not, and Origin's host[:port] must equal Host.
    @staticmethod
    def is_same_origin(headers: Headers) -> bool:
        fetch_site = headers.get('sec-fetch-site')
        if fetch_site is not None:
            return fetch_site in TRUSTED_FETCH_SITES

        origin = headers.get('origin', '')
        host = headers.get('host', '').lower()
        if not origin or origin == 'null' or not host:
            return False
        # urlsplit raises on a malformed bracketed IPv6 netloc, which is no origin of ours either.
        try:
            return urlsplit(origin).netloc.lower() == host
        except ValueError:
            return False

    # Passes safe methods and non-HTTP scopes straight through; answers anything else that fails
    # is_same_origin() itself. The log line carries no cookies or body.
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope['type'] != 'http' or scope['method'] in SAFE_METHODS:
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        if self.is_same_origin(headers):
            await self.app(scope, receive, send)
            return

        # %r, because the path arrives percent-decoded and could otherwise forge a log line.
        logging.warning(
            'Cross-origin request refused: %s %r, Origin %r, Sec-Fetch-Site %r',
            scope['method'], scope['path'], headers.get('origin'), headers.get('sec-fetch-site'),
        )
        response = PlainTextResponse('Cross-origin request refused', status_code=403)
        await response(scope, receive, send)


# Adds each SECURITY_HEADERS entry to every HTTP response that does not already set that header.
class SecurityHeaders:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    # Wraps `send`, so the headers land on whatever produces the response, refusals included.
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope['type'] != 'http':
            await self.app(scope, receive, send)
            return

        # Forwards `message`, adding the missing headers to the response start.
        async def send_with_headers(message: Message) -> None:
            if message['type'] == 'http.response.start':
                headers = list(message.get('headers', []))
                present = {name.lower() for name, _ in headers}
                headers.extend(header for header in SECURITY_HEADERS if header[0] not in present)
                message = {**message, 'headers': headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)


# Read once at import, so a YTM_ALLOWED_HOSTS change needs a restart.
ALLOWED_HOSTS = load_allowed_hosts(os.environ)

# The middleware added last runs first, so a request passes SecurityHeaders, then TrustedHost,
# then CrossOriginGuard. Headers outermost puts them on the 400 and 403 refusals too. TrustedHost
# answers 400 to any Host not in ALLOWED_HOSTS and ignores the port.
app.add_middleware(CrossOriginGuard)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)
app.add_middleware(SecurityHeaders)


# =======================================================
#             FLASH MESSAGES AND RENDERING
# =======================================================

# What an action leaves for the next page to say. `refused` marks one that changed nothing because
# of what was asked. A refused address also carries itself and the choices made with it, so the form
# can show them again: its kind and, for a subscription, `new_only`.
class Flash(NamedTuple):
    message: str
    refused: bool = False
    address: Optional[str] = None
    kind: Optional[str] = None
    new_only: bool = False


# Browsers drop a cookie above 4096 bytes, name and attributes included, and the message with it.
FLASH_MAX_LENGTH = 3500


# `flash` as a cookie value: JSON, percent-encoded because a cookie holds neither quotes nor
# letters outside Latin-1. An address too long for a cookie is left out.
def encode_flash(flash: Flash) -> str:
    value = quote(json.dumps(flash._asdict()))
    if len(value) > FLASH_MAX_LENGTH and flash.address:
        return encode_flash(flash._replace(address=None))
    return value


# The Flash in a cookie value, or None for one encode_flash did not write: the value comes from the
# browser, and the release before stored plain text.
def decode_flash(value: Optional[str]) -> Optional[Flash]:
    try:
        fields = json.loads(unquote(value or ''))
    except ValueError:
        return None
    if not isinstance(fields, dict):
        return None
    message, address, kind = (fields.get(name) for name in ('message', 'address', 'kind'))
    if not isinstance(message, str) or not message:
        return None
    return Flash(
        message,
        fields.get('refused') is True,
        address if isinstance(address, str) else None,
        kind if kind in VALID_REQUEST_TYPES else None,
        fields.get('new_only') is True,
    )


# Short-lived on purpose: it must outlive the redirect but not a later refresh.
def set_flash(response: RedirectResponse, flash: Flash) -> None:
    response.set_cookie(
        FLASH_COOKIE_NAME, encode_flash(flash), max_age=10, httponly=True, samesite='lax')


# Redirects to `url` with 303, so the browser follows a POSTed form action with a GET. A falsy
# `message` redirects without setting a flash cookie.
def redirect_with_flash(url: str, message: Optional[str] = None) -> RedirectResponse:
    response = RedirectResponse(url, status_code=303)
    if message:
        set_flash(response, Flash(message))
    return response


# redirect_with_flash() for a request that was refused, which the page shows as such. `address`,
# `kind` and `new_only` are what a form sent, for the page that shows them again.
def redirect_refused(
    url: str, message: str, address: Optional[str] = None, kind: Optional[str] = None,
    new_only: bool = False,
) -> RedirectResponse:
    response = RedirectResponse(url, status_code=303)
    set_flash(response, Flash(message, True, address, kind, new_only))
    return response


# A count as the messages say it: "1 download", "2 downloads".
def downloads_text(count: int) -> str:
    return f"{count} download{'' if count == 1 else 's'}"


# How many of a selection were left alone and why, as an end of a sentence.
def left_alone_text(count: int, why: str = 'still in progress') -> str:
    return f"{count} {why} {'was' if count == 1 else 'were'} left alone"


# Renders `name` with the message the last response left as `flash`, then drops the cookie so the
# message shows exactly once.
def render_template(request: Request, name: str, context: dict):
    cookie = request.cookies.get(FLASH_COOKIE_NAME)

    response = templates.TemplateResponse(
        request,
        name,
        {**context, 'flash': decode_flash(cookie)},
    )

    # Cleared only once the render has succeeded, so a template that raises leaves the message
    # waiting for the next page rather than swallowing it.
    if cookie:
        response.delete_cookie(FLASH_COOKIE_NAME)

    return response


# =======================================================
#            TIMESTAMPS AND POLLING BASELINE
# =======================================================
# Parsed, normalised to UTC, and reduced to the baseline the pollers compare against.

# An absent or malformed `since` is not an error: the caller just treats it as "no baseline".
def parse_iso_datetime(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None

    try:
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


# The most recent time anything on this row changed, in UTC: updated_at, else completed_at, else
# created_at. None only when the row carries none of the three.
def latest_job_timestamp(job: Download) -> Optional[datetime]:
    return (
        normalize_datetime(job.updated_at)
        or normalize_datetime(job.completed_at)
        or normalize_datetime(job.created_at)
    )


# The newest timestamp across one job or a list of them -- the baseline a page sends back as
# `since`. With include_children it reads job.children, so the rows must still be attached or
# eager-loaded. `until` leaves out later ones (is_changed). None when nothing carries a timestamp.
def compute_latest_timestamp(
    jobs: Download | list[Download],
    include_children: bool = True,
    until: Optional[datetime] = None,
) -> Optional[datetime]:
    job_list = [jobs] if isinstance(jobs, Download) else jobs

    timestamps = [latest_job_timestamp(job) for job in job_list]
    if include_children:
        for job in job_list:
            timestamps.extend(latest_job_timestamp(child) for child in job.children)

    known = (t for t in timestamps if t is not None and (until is None or t <= until))
    return max(known, default=None)


# Whether something changed since the baseline a page sent. `latest` leaves out rows dated later than
# now, which a clock set back leaves behind: every new change is dated earlier and would go unseen
# behind them. A page may still hold such a date itself, so any difference counts, not a later time.
def is_changed(latest: Optional[datetime], since: Optional[str]) -> bool:
    since_dt = parse_iso_datetime(since)
    return latest is not None and since_dt is not None and latest != since_dt


# A stored time as UTC in ISO 8601, for the `datetime` of a <time> element; static/app.js turns it
# into the device's own time zone. Empty for None.
def isotime(value: Optional[datetime]) -> str:
    moment = normalize_datetime(value)
    return moment.isoformat(timespec='seconds') if moment else ''


# The same time in words, for a browser that runs no script.
def utc_text(value: Optional[datetime]) -> str:
    moment = normalize_datetime(value)
    return f'{moment:%d %b %H:%M} UTC' if moment else ''


# A length in seconds as "12:34" or "2:03:04".
def length_text(seconds: int) -> str:
    minutes, rest = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f'{hours}:{minutes:02d}:{rest:02d}' if hours else f'{minutes}:{rest:02d}'


# yt-dlp's upload date, YYYYMMDD, as "1 December 2026"; anything else as it is.
def upload_day(value: str) -> str:
    try:
        day = datetime.strptime(value, '%Y%m%d')
    except ValueError:
        return value
    return f'{day.day} {day:%B %Y}'


templates.env.filters['isotime'] = isotime
templates.env.filters['utc_text'] = utc_text
templates.env.filters['length_text'] = length_text
templates.env.filters['upload_day'] = upload_day


# =======================================================
#                 URL CANONICALISATION
# =======================================================
# Which URLs this app accepts, and the single form it stores them in.

# Domains this app knows how to canonicalise and is willing to hand to the worker.
YOUTUBE_DOMAINS = ('youtube.com', 'youtu.be', 'youtube-nocookie.com')

# Path prefixes that address one video; the same set media.extract_youtube_id reads ids from.
VIDEO_PATH_PREFIXES = ('/shorts/', '/embed/', '/live/', '/v/')

# The id segment of YouTube's playlist embed, /embed/videoseries?list=<id>, which names no video.
PLAYLIST_EMBED_SEGMENT = 'videoseries'


# Canonicalises a URL so it carries a scheme, which urlparse() needs to parse the hostname.
def with_scheme(url: str) -> str:
    return url if url.startswith(('http://', 'https://')) else f'https://{url}'


# The YOUTUBE_DOMAINS entry this URL belongs to, matched exactly or as a subdomain, else None.
# hostname, not netloc: netloc carries userinfo and a port, so a substring test on it accepts
# "youtu.be@evil.example" -- and endswith without the dot accepts "notyoutube.com".
def youtube_domain(url: str) -> Optional[str]:
    host = (urlparse(with_scheme(url)).hostname or '').lower()
    for domain in YOUTUBE_DOMAINS:
        if host == domain or host.endswith(f'.{domain}'):
            return domain
    return None


# The video id a URL names in its path: a youtu.be link's first path segment, or the segment after
# one of VIDEO_PATH_PREFIXES on another YouTube domain (`domain` is youtube_domain()'s answer).
# None for any other path, an empty id, and the playlist embed, so a `list=` beside them counts.
def path_video_id(domain: Optional[str], path: str) -> Optional[str]:
    # strip, not lstrip: a trailing slash left on the id makes the same video normalise two
    # different ways, and the duplicate check in queue_download() compares these strings.
    if domain == 'youtu.be':
        segment = path.strip('/').split('/')[0]
    elif domain:
        path = path.rstrip('/')
        prefix = next((p for p in VIDEO_PATH_PREFIXES if path.startswith(p)), None)
        if prefix is None:
            return None
        segment = path[len(prefix):].split('/')[0]
    else:
        return None
    if not segment or segment == PLAYLIST_EMBED_SEGMENT:
        return None
    return segment


# Canonicalise a URL so the same target pasted in different forms compares equal against stored
# rows. `kind` is the type validate_url_type accepted: a URL with a video id and `list=` (youtu.be
# included) is the video for 'video', and the playlist for 'playlist' or without a kind.
def normalize_url(url: str, kind: Optional[str] = None) -> str:
    url = with_scheme(url)
    parsed = urlparse(url)
    domain = youtube_domain(url)
    qs = parse_qs(parsed.query)
    video_id = path_video_id(domain, parsed.path)

    # A playlist keeps only its list id, whichever video it was opened at or shared from.
    if domain and kind == 'playlist' and 'list' in qs:
        return 'https://www.youtube.com/playlist?list=' + qs['list'][0]

    # A short link carries the id as its entire path, so it rewrites without consulting the query.
    if domain == 'youtu.be' and video_id:
        return 'https://www.youtube.com/watch?v=' + video_id

    if domain:
        path = parsed.path.rstrip('/')

        # Only the id survives: playlist position, timestamps and tracking parameters are all
        # dropped, which is what makes two pastes of the same target compare equal.
        if 'v' in qs and kind == 'video':
            return 'https://www.youtube.com/watch?v=' + qs['v'][0]

        # Shorts, embeds and live URLs each address one video, so they collapse to the same watch
        # form, ahead of any `list=` they carry, as in detect_youtube_type; a channel URL falls
        # through with its path intact.
        if video_id:
            return 'https://www.youtube.com/watch?v=' + video_id

        if 'list' in qs:
            return 'https://www.youtube.com/playlist?list=' + qs['list'][0]

        if 'v' in qs:
            return 'https://www.youtube.com/watch?v=' + qs['v'][0]

        return 'https://www.youtube.com' + path

    # Nothing off YouTube can be canonicalised here, so it only loses a trailing slash.
    return url.rstrip('/')


# Classifies a YouTube URL as 'video', 'playlist' or 'channel' from its path and query. None for
# a non-YouTube URL, and for a YouTube one in no shape this recognises.
def detect_youtube_type(url: str) -> Optional[str]:
    domain = youtube_domain(url)
    if not domain:
        return None

    parsed = urlparse(with_scheme(url))
    path = parsed.path.rstrip('/')
    qs = parse_qs(parsed.query)

    # Shapes naming one video are checked before `list=`: a video opened from a channel's Videos tab
    # carries its Uploads playlist id, a share link its source playlist, and neither is a playlist.
    # validate_url_type still accepts such a URL for a playlist request. The playlist embed names no
    # video, so its `list=` decides.
    names_video = path == '/watch' and 'v' in qs
    if names_video or path_video_id(domain, parsed.path):
        return 'video'

    if 'list' in qs or path == '/playlist':
        return 'playlist'

    # /c/ and /user/ are YouTube's pre-handle channel URLs, still in circulation.
    if path.startswith(('/@', '/channel/', '/c/', '/user/')):
        return 'channel'

    return None


# detect_youtube_type() as patterns the start page's script can use, first match first: it picks the
# kind as soon as an address is pasted. Written for JavaScript and Python alike. The server's own
# check has the last word, so a shape missing here costs one click, not a wrong download.
YOUTUBE_URL_START = r'^(?:https?://)?(?:[\w-]+\.)*'
KIND_PATTERNS = (
    ('video', YOUTUBE_URL_START + (
        r'(?:youtube\.com/watch/?\?(?:[^#]*&)?v=[^&#]'
        r'|(?:youtu\.be|youtube(?:-nocookie)?\.com/(?:shorts|embed|live|v))'
        r'/(?!videoseries(?:[/?#]|$))[^/?#])')),
    ('playlist', YOUTUBE_URL_START + (
        r'(?:youtu\.be|youtube(?:-nocookie)?\.com)/'
        r'(?:[^?#]*\?(?:[^#]*&)?list=[^&#]|playlist/?(?:[?#]|$))')),
    ('channel', YOUTUBE_URL_START + r'youtube\.com/(?:@|(?:channel|c|user)/[^/?#])'),
)
templates.env.globals['KIND_PATTERNS'] = KIND_PATTERNS


# First path segments that name a page of YouTube itself. Any other one can be a channel's old
# short address, youtube.com/<name>, which yt-dlp resolves.
YOUTUBE_PAGES = frozenset({
    'about', 'account', 'attribution_link', 'browse', 'c', 'channel', 'clip', 'e', 'embed',
    'explore', 'feed', 'feeds', 'get_video_info', 'hashtag', 'iframe_api', 'index', 'live', 'logout',
    'movies', 'oembed', 'oops', 'playlist', 'post', 'redirect', 'results', 'search', 'shared',
    'shorts', 'signin', 'source', 'storefront', 't', 'trending', 'upload', 'user', 'v', 'w', 'watch',
    'watch_popup',
})

NOT_YOUTUBE_MESSAGE = (
    'This is not a YouTube address. Copy it from the page of the video, playlist or channel.'
)
NOT_DOWNLOADABLE_MESSAGE = (
    'That address is no video, playlist or channel. Open the one you want on YouTube and paste '
    'the address of its page.'
)


# Whether a YouTube URL can name a video, playlist or channel at all. False for YouTube's other
# pages, such as the search results.
def names_download(url: str) -> bool:
    parsed = urlparse(with_scheme(url))
    qs = parse_qs(parsed.query)
    if 'v' in qs or 'list' in qs:
        return True
    domain = youtube_domain(url)
    if domain == 'youtu.be' or path_video_id(domain, parsed.path):
        return path_video_id(domain, parsed.path) is not None
    segments = [segment for segment in parsed.path.split('/') if segment]
    if not segments or segments[0] == '@':
        return False
    # /browse/ is YouTube Music's address of an album or artist, /e/ a short form of /embed/.
    if segments[0] in ('channel', 'c', 'user', 'clip', 'browse', 'e'):
        return len(segments) > 1
    return segments[0].lower() not in YOUTUBE_PAGES


# =======================================================
#                  REQUEST VALIDATION
# =======================================================
# Helpers for the /add and /subscriptions/add routes.
def validate_request_type(request_type: str) -> bool:
    return request_type in VALID_REQUEST_TYPES


# Returns the detected type only when it contradicts `expected_type`; an
# unrecognisable URL is not treated as a mismatch, and a URL carrying both a video
# id and `list=` is accepted as either a video or a playlist.
def validate_url_type(url: str, expected_type: str) -> Optional[str]:
    detected = detect_youtube_type(url)
    if not detected or detected == expected_type:
        return None
    # detect_youtube_type reads such a URL as its video; normalize_url keeps the list instead.
    carries_list = 'list' in parse_qs(urlparse(with_scheme(url)).query)
    if detected == 'video' and expected_type == 'playlist' and carries_list:
        return None
    return detected


# Register the shared job-state helpers and vocabulary as Jinja globals, so templates render
# exactly the same status/progress/speed values the worker persists, and check membership
# against the same status lists rather than keeping their own hardcoded copies.
templates.env.globals['MAX_AUTO_RETRIES'] = MAX_AUTO_RETRIES
templates.env.globals['compute_effective_status'] = compute_effective_status
templates.env.globals['format_children_summary'] = format_children_summary
templates.env.globals['display_speed'] = display_speed
templates.env.globals['has_files'] = has_files
templates.env.globals['videos_to_refresh'] = videos_to_refresh
templates.env.globals['is_deletable'] = is_deletable
templates.env.globals['is_in_progress'] = is_in_progress
templates.env.globals['is_retriable'] = is_retriable
templates.env.globals['next_try'] = next_try
templates.env.globals['ordered_videos'] = ordered_videos
templates.env.globals['original_message'] = original_message
templates.env.globals['parse_progress_value'] = parse_progress_value
templates.env.globals['refresh_problem'] = refresh_problem
templates.env.globals['refresh_words'] = refresh_words
templates.env.globals['running_video'] = running_video
templates.env.globals['stopped_by_limit'] = stopped_by_limit
templates.env.globals['stopped_reason'] = stopped_reason
templates.env.globals['summarize_children'] = summarize_children
templates.env.globals['video_position'] = video_position
templates.env.globals['FAILED_OR_CANCELLED'] = FAILED_OR_CANCELLED


# =======================================================
#                      JOB LOOKUPS
# =======================================================

# Eager-load every relationship the templates touch, so list views don't fire a
# lazy query per row.
def apply_eager_loads(query):
    return query.options(
        joinedload(Download.channel),
        joinedload(Download.playlist),
        selectinload(Download.children),
        joinedload(Download.parent),
    )


# The job with `job_id`, or None when no such row exists. Eager-loaded, so callers may keep
# reading it -- children and parent included -- after the session closes.
def load_job(db, job_id: int) -> Optional[Download]:
    return apply_eager_loads(db.query(Download)).filter(Download.id == job_id).first()


# One query for a whole checkbox selection, so a bulk route holds one transaction
# instead of taking SQLite's single write lock once per row while the worker waits.
def load_jobs(db, job_ids: list[int]) -> list[Download]:
    if not job_ids:
        return []
    return apply_eager_loads(db.query(Download)).filter(Download.id.in_(job_ids)).all()


# =======================================================
#                     JOB MUTATIONS
# =======================================================
# Retry, cancel and delete come in pairs: a helper that acts inside the caller's transaction, and
# an entry point taking an id that opens its own session and commits.

# Statuses /add requeues rather than rejects as a duplicate. 'deleted' counts: pasting the URL again
# after removing the file asks to fetch it again, and nothing else on that row offers to.
# SKIPPED_STATUS counts because a video a subscription only recorded has never been fetched.
REQUEUEABLE_STATUSES = FAILED_OR_CANCELLED | {'deleted', SKIPPED_STATUS}


# Requeues failed/cancelled work in the caller's transaction; returns whether anything changed.
# Shares reset_job_for_retry with the worker's auto-retry (jobstate.py): same fields, same reuse of
# a file on disk. search_library=False finds that file by a stat of its recorded name, no tree walk.
def requeue_job(job: Download, statuses=FAILED_OR_CANCELLED, search_library: bool = True) -> bool:
    # Reset one row and, when it was reset, give it its automatic-retry count back.
    def reset(target) -> bool:
        if not reset_job_for_retry(target, statuses, search_library):
            return False
        restart_auto_retry(target)
        return True

    changed = apply_status_update_to_hierarchy(job, reset)
    if changed and job.parent_id is None and job.children:
        # Parent shows queued too, so the UI reflects the retry; one that waits for its own refresh
        # does already, and the worker takes no other status of it. A cancel still pending on it
        # would settle the rerun hierarchy as cancelled (jobstate.settle_parent), so it goes.
        if job.status != 'redownload':
            job.status = 'queued'
        job.cancel_requested = False
    return changed


# Queues a new job, or requeues the existing one for the same URL instead of
# creating a duplicate.
def queue_download(url: str, request_type: str) -> str:
    with Session() as db:
        # Top-level rows only: a child carries its parent's video URL, so matching one would
        # requeue a single episode of a playlist as though it were the request itself.
        existing = (
            db.query(Download)
            .filter(
                Download.url == url,
                Download.request_type == request_type,
                Download.parent_id.is_(None),
            )
            .first()
        )

        # Every branch returns the wording the caller flashes; a duplicate or a stale row is
        # reported as a message, never raised.
        if existing:
            if existing.status not in REQUEUEABLE_STATUSES:
                return 'You already have this download.'
            # A row a subscription only recorded was never fetched, so queuing it is no retry.
            first_fetch = existing.status == SKIPPED_STATUS
            if not requeue_job(existing, REQUEUEABLE_STATUSES):
                return 'No failed downloads to retry.'
            db.commit()
            return f'{request_type.capitalize()} queued.' if first_fetch else 'Retry queued.'

        # Capture the video id up front -- the organizer tags every filename with it,
        # and a row that reaches it without one produces "... [None]" filenames.
        job = Download(
            url=url,
            request_type=request_type,
            youtube_id=extract_youtube_id(url) if request_type == 'video' else None,
            status='queued',
        )
        db.add(job)
        db.commit()

    return f'{request_type.capitalize()} queued.'


# Requeues one job's failed/cancelled work in its own session and returns the flash wording.
# Reports a missing id rather than raising.
def retry_job(job_id: int) -> str:
    with Session() as db:
        job = db.get(Download, job_id)
        if not job:
            return 'Download not found.'

        changed = requeue_job(job)
        # Commit even when nothing was requeued: the reset may instead have adopted an
        # already-completed child, and that mutation still needs persisting.
        db.commit()

    return 'Retry queued.' if changed else 'No failed downloads to retry.'


# The flag is for the worker to notice mid-download; a job that has not started yet
# can be cancelled outright here. A row that has stopped is left unflagged: it has nothing to
# cancel, and the flag would steer a later settle or auto-retry against what the UI shows.
def apply_cancel(target: Download) -> bool:
    if target.status not in ACTIVE_STATUS_SET:
        return False
    target.cancel_requested = True
    if target.status in QUEUED_OR_EXPANDING:
        target.status = 'cancelled'
        target.organized_at = None
        # Clear transient progress/speed so the UI shows no stale metrics.
        target.progress = None
        target.speed = None
        return True
    return False


# Settle `parent` (None is a no-op) in the caller's transaction via jobstate.settle_parent once no
# child is in flight, e.g. after the app cancels or deletes its last active child. Otherwise it is
# left alone: the worker owns in-flight states and settles the parent when that child stops.
def settle_idle_parent(parent: Optional[Download]) -> None:
    if parent is None or any(child.status in ACTIVE_STATUS_SET for child in parent.children):
        return
    settle_parent(parent)


# Cancels a job in progress (jobstate.is_in_progress) in the caller's transaction; returns whether
# it was one. Not apply_status_update_to_hierarchy: it touches the parent only when a child changed,
# so it never flags a parent whose children are all mid-download. The parent, own or a cancelled
# child's, is settled here once nothing is left in flight, in the same transaction.
def request_job_cancel(job: Download) -> bool:
    if not is_in_progress(job):
        return False

    if job.parent_id is None and job.children:
        # A parent stored as settled while a video of it runs again on its own lags its children:
        # settled from them first, it is stored in flight, where the flag set below settles it
        # as 'cancelled' however many videos are still running (jobstate.settle_parent).
        in_flight = any(child.status in ACTIVE_STATUS_SET for child in job.children)
        if in_flight and job.status not in ACTIVE_STATUS_SET:
            settle_parent(job)
        for child in job.children:
            apply_cancel(child)

        job.cancel_requested = True
        # Nothing left in progress, so the parent settles here -- no other code path would move
        # it out of an active status.
        settle_idle_parent(job)
    else:
        apply_cancel(job)
        if job.parent_id is not None:
            settle_idle_parent(job.parent)
    return True


# Requests cancellation of one job in its own session. A missing id is a silent no-op -- the
# caller redirects with no message either way.
def cancel_job(job_id: int) -> None:
    with Session() as db:
        job = db.get(Download, job_id)
        if not job:
            return

        request_job_cancel(job)
        db.commit()


# What a failed or cancelled job without a file left in staging, such as a partial download. The row
# leaves every list, so nothing would clean it up later. A failure is logged and never stops the
# removal.
def discard_leftovers(job: Download) -> None:
    try:
        remove_staging_leftovers(job)
    except Exception as exc:
        logging.warning('Job %s: could not remove staging leftovers: %s', job.id, exc)


# Removes the files but keeps the row, marked 'deleted', which no list shows: subscriptions still
# know the video by it, and adding the URL again requeues it. Returns (rows with a file, rows
# without one, active rows skipped). A playlist/channel parent delegates to each child first.
# Active jobs are skipped: the worker may be writing those files. Writes nothing to the database,
# so the caller's write lock stays unheld.
def delete_job_files(job: Download) -> tuple[int, int, int]:
    targets = job.children if (job.parent_id is None and job.children) else [job]
    deleted = 0
    removed = 0
    skipped_active = 0
    for target in targets:
        if target.status in ACTIVE_STATUS_SET:
            skipped_active += 1
            continue
        # A row already emptied is neither re-swept nor counted again, so the button is safe to
        # press twice.
        if target.status == 'deleted':
            continue
        # Files first, then every path on the row that pointed at them -- a leftover filename or
        # sidecar would let find_existing_media() adopt the job as complete on its next retry.
        if target.filename:
            remove_downloaded_files(target)
            deleted += 1
        else:
            if target.status in FAILED_OR_CANCELLED:
                discard_leftovers(target)
            removed += 1
        target.filename = None
        target.metadata_file = None
        target.thumbnail = None
        target.organized_at = None
        # The worker may still be in a lookup for a cancelled job, or an automatic retry may have
        # just taken up a failed one: it stops only by the flag. Queuing the row again clears it.
        target.cancel_requested = target.status in FAILED_OR_CANCELLED
        target.status = 'deleted'

    # Mirror the deletion onto the parent once no child is still active.
    if job.parent_id is None and job.children and not any(c.status in ACTIVE_STATUS_SET for c in job.children):
        job.status = 'deleted'
        job.filename = None

    return deleted, removed, skipped_active


# Flash wording for a delete; the entries without a file and the "left alone" clause appear only
# when there are some.
def describe_deletion(deleted: int, removed: int, skipped_active: int) -> str:
    parts = []
    if deleted or not removed:
        parts.append(f'deleted {deleted} file(s)')
    if removed:
        parts.append(f'removed {removed} without a file from the list')
    if skipped_active:
        parts.append(left_alone_text(skipped_active))
    message = '; '.join(parts)
    return f'{message[0].upper()}{message[1:]}.'


# Deletes one job's files in its own session and returns the flash wording. The row survives,
# marked 'deleted', and a child's parent is settled in the same commit; a missing id is reported,
# not raised.
def delete_job(job_id: int) -> str:
    with Session() as db:
        job = db.get(Download, job_id)
        if not job:
            return 'Download not found.'

        deleted, removed, skipped_active = delete_job_files(job)
        # After the files are gone: loading the parent may autoflush and take the write lock.
        if job.parent_id is not None:
            settle_idle_parent(job.parent)
        db.commit()

    return describe_deletion(deleted, removed, skipped_active)


# Deletes the subscription row in its own session; a missing id is a no-op. Downloads it already
# queued keep their rows -- only the subscription itself goes.
def remove_subscription(subscription_id: int) -> None:
    with Session() as db:
        subscription = db.get(Subscription, subscription_id)
        if not subscription:
            return

        db.delete(subscription)
        db.commit()


# =======================================================
#               QUEUE AND HISTORY QUERIES
# =======================================================

# Stored statuses that could make a row -- or one of its children -- display as one of
# `statuses`. compute_effective_status() returns display-only values ('cancelling') and derives
# a parent's state from its children, so this is a superset that Python then narrows exactly.
def storable_statuses(statuses: tuple[str, ...]) -> set[str]:
    return set(statuses) & (ACTIVE_STATUS_SET | TERMINAL_STATUS_SET)


# Top-level jobs whose *effective* status is one of `statuses`, newest first.
# Filtering on the stored status instead would hide a parent row that lags behind
# its children, after a restart or a retry that adopted existing downloads.
def query_downloads(statuses: tuple[str, ...], hide_stale_endings: bool = False) -> list[Download]:
    # Failed and cancelled jobs older than this leave the active queue for history.
    cutoff = datetime.now(timezone.utc) - timedelta(days=1)
    raw_statuses = storable_statuses(statuses)

    with Session() as db:
        query = apply_eager_loads(db.query(Download)).filter(Download.parent_id.is_(None))

        # Narrow in SQL first, against idx_download_parent_status: the dashboard polls this every
        # few seconds, and filtering every row ever downloaded in Python grows with the table. Empty
        # only if a caller asks purely for display-only statuses, which no stored row can match.
        if raw_statuses:
            child = aliased(Download)
            has_matching_child = (
                db.query(child.id)
                .filter(child.parent_id == Download.id, child.status.in_(raw_statuses))
                .exists()
            )
            query = query.filter(or_(Download.status.in_(raw_statuses), has_matching_child))

        # Ordered by when the request was made, not by when the worker last touched it, so a job
        # does not jump around the dashboard as its children report progress.
        parents = query.order_by(Download.created_at.desc()).all()

        results: list[Download] = []
        # A parent matched only through a child is dropped again unless its own effective status
        # belongs to `statuses`, so a job appears in the queue view or history, never both.
        for parent in parents:
            effective = compute_effective_status(parent)
            if effective not in statuses:
                continue

            # Aged out on the whole hierarchy's newest timestamp: a parent whose child failed
            # minutes ago stays visible even though the parent row itself is a day old.
            if hide_stale_endings and effective in FAILED_OR_CANCELLED:
                latest = compute_latest_timestamp(parent)
                if not latest or latest < cutoff:
                    continue

            results.append(parent)

        return results


# The newest top-level jobs that finished in the last 24 hours, at most FINISHED_SHOWN. "Today"
# would depend on the reader's time zone, which the server does not know. One whose video runs
# again is left to the queue.
def query_just_finished() -> list[Download]:
    cutoff = datetime.now(timezone.utc) - timedelta(days=1)
    with Session() as db:
        jobs = (
            apply_eager_loads(db.query(Download))
            .filter(
                Download.parent_id.is_(None),
                Download.status == 'completed',
                Download.completed_at >= cutoff,
            )
            .order_by(Download.completed_at.desc())
            .limit(FINISHED_SHOWN)
            .all()
        )
    return [job for job in jobs if compute_effective_status(job) == 'completed']


# What the start page and its polled fragment show: every job of the queue in its group, and what
# just finished. The waiting ones stand in the order the worker takes them, the stopped ones by
# their last change, newest first. `space` is the free disk space, None when no disk answered;
# `return_to` is where a bulk action comes back to.
def queue_context() -> dict:
    jobs = query_downloads(QUEUE_STATUSES, hide_stale_endings=True)
    groups: dict[str, list[Download]] = {'running': [], 'waiting': [], 'stopped': []}
    for job in reversed(jobs):
        groups[queue_group(job)].append(job)
    oldest = datetime.min.replace(tzinfo=timezone.utc)
    groups['stopped'].sort(key=lambda job: compute_latest_timestamp(job) or oldest, reverse=True)
    return {
        'jobs': jobs, **groups, 'finished': query_just_finished(), 'space': free_space(),
        'return_to': '/',
    }


# =======================================================
#             PAGE ROUTES AND FORM ACTIONS
# =======================================================

# GET /favicon.ico: the address a browser asks for on its own, whatever a page links.
@app.get('/favicon.ico')
def favicon():
    return FileResponse(STATIC_DIR / 'favicon.ico', media_type='image/x-icon')


# GET /: the start page with the queue, failed/cancelled entries older than a day dropped, plus the
# timestamp its poller sends back as `since`.
@app.get('/')
def index(request: Request):
    context = queue_context()
    last_update = compute_latest_timestamp(context['jobs'], include_children=False, until=utcnow())

    return render_template(
        request,
        'index.html',
        {**context, 'last_update': last_update.isoformat() if last_update else ''},
    )


# POST /add: validates the type, rejects anything that is not a YouTube URL, canonicalises it,
# then queues or requeues. Every path ends in a redirect to / carrying a flash message; a refusal
# brings the address and its kind back into the form.
@app.post('/add')
def add(url: str = Form(...), request_type: str = Form(...)):
    if not validate_request_type(request_type):
        return redirect_refused('/', 'Invalid request type.', url)

    # Anything queued here is handed to yt-dlp by the worker, and only YouTube URLs
    # normalise, carry an id the organizer can file under, or belong on this service.
    url = url.strip()
    if not youtube_domain(url):
        return redirect_refused('/', NOT_YOUTUBE_MESSAGE, url, request_type)
    if not names_download(url):
        return redirect_refused('/', NOT_DOWNLOADABLE_MESSAGE, url, request_type)

    # Classified before normalising, not after: normalising first rewrites a
    # watch+list URL to its playlist and destroys the `v=` that decides the type.
    detected = validate_url_type(url, request_type)
    if detected:
        return redirect_refused(
            '/', f'This address is a {detected}, not a {request_type}.', url, request_type)

    url = normalize_url(url, request_type)
    message = queue_download(url, request_type)
    return redirect_with_flash('/', message)


# POST /retry/{job_id}: requeues that job's failed/cancelled work, then back to the dashboard.
@app.post('/retry/{job_id}')
def retry(job_id: RowId):
    message = retry_job(job_id)
    return redirect_with_flash('/', message)


# POST /cancel/{job_id}: requests cancellation of the job if it is still in progress, and returns
# to the dashboard with no message, whether or not the id matched a row.
@app.post('/cancel/{job_id}')
def cancel(job_id: RowId):
    cancel_job(job_id)
    return redirect_with_flash('/')


# Cancels every top-level job in progress and its children in flight, in one session; returns how
# many hierarchies were cancelled. Selection mirrors query_downloads(), so a parent whose status
# lags behind an active child counts, and a parent stored active with all children stopped does not.
def cancel_all_jobs() -> int:
    with Session() as db:
        child = aliased(Download)
        has_active_child = (
            db.query(child.id)
            .filter(child.parent_id == Download.id, child.status.in_(ACTIVE_STATUS_SET))
            .exists()
        )

        # Children come along eagerly because request_job_cancel() reads each one, flagging those
        # in flight: lazy-loading them would fire a query per parent from inside the write
        # transaction below.
        jobs = (
            db.query(Download)
            .options(selectinload(Download.children))
            .filter(
                Download.parent_id.is_(None),
                or_(Download.status.in_(ACTIVE_STATUSES), has_active_child),
            )
            .all()
        )

        # request_job_cancel, not apply_status_update_to_hierarchy: the latter updates a parent
        # only when a child's status actually changed, so a playlist whose children are all
        # mid-download would have its children flagged and its own flag left unset.
        count = sum(1 for job in jobs if request_job_cancel(job))
        db.commit()
    return count


# Requeues every failed/cancelled item, children included, through requeue_job() as one Retry does;
# returns how many hierarchies it reached. A recorded file on disk still means 'redownload', but
# with search_library=False: a walk of staging and the library per row is too much for one request.
def retry_all_jobs() -> int:
    with Session() as db:
        # Every top-level row, not just the failed ones: a parent can read completed while a child
        # underneath it failed, and reset_job_for_retry() is what filters row by row.
        parents = (
            db.query(Download)
            .options(selectinload(Download.children))
            .filter(Download.parent_id.is_(None))
            .all()
        )

        count = 0
        for job in parents:
            if requeue_job(job, search_library=False):
                count += 1
        db.commit()
    return count


# POST /cancel-all: requests cancellation of every active job and reports the count.
@app.post('/cancel-all')
def cancel_all():
    count = cancel_all_jobs()
    message = f'Cancelling {downloads_text(count)}.' if count else 'Nothing runs or waits.'
    return redirect_with_flash('/', message)


# POST /retry-all: requeues every failed/cancelled job in the table and reports the count.
@app.post('/retry-all')
def retry_all():
    count = retry_all_jobs()
    if count:
        return redirect_with_flash('/', f'Retrying {downloads_text(count)}.')
    return redirect_with_flash('/', 'No failed or cancelled downloads to retry.')


# The history's address for one page of it, or of what a search finds, for every link and redirect.
def history_path(search: str = '', page: int = 1) -> str:
    query = ({'q': search} if search else {}) | ({'page': page} if page > 1 else {})
    return f'/history?{urlencode(query)}' if query else '/history'


# Every download in the history that `search` finds, with what it found, or all of them without one.
def search_history(search: str) -> list[tuple[Download, Hit]]:
    jobs = query_downloads(HISTORY_STATUSES)
    if not search:
        return [(job, Hit(True, [])) for job in jobs]
    words = search_words(search)
    return [(job, hit) for job in jobs if (hit := find(job, words))]


# GET /history: one page of finished jobs, most recent activity first, or of those that the search
# `q` finds. The search, the sort and the paging all run over the full result set, so `page` is
# clamped into range rather than trusted.
@app.get('/history')
def history(request: Request, page: int = 1, q: str = ''):
    search = clean_search(q)
    found = search_history(search)
    hits = {job.id: hit for job, hit in found}
    jobs = [job for job, _ in found]

    jobs.sort(key=lambda job: compute_latest_timestamp(job) or datetime.min.replace(tzinfo=timezone.utc), reverse=True)

    # The status filter and this sort both run in Python, so the slice bounds what gets
    # rendered rather than what gets loaded -- rendering is what a full history costs most.
    page_count = max(1, -(-len(jobs) // HISTORY_PAGE_SIZE))
    page = min(max(page, 1), page_count)
    start = (page - 1) * HISTORY_PAGE_SIZE
    shown = jobs[start:start + HISTORY_PAGE_SIZE]

    return render_template(request, 'history.html', {
        'jobs': shown,
        'total': len(jobs),
        'page': page,
        'page_count': page_count,
        'search': search,
        'search_length': SEARCH_LENGTH,
        'hits': hits,
        'can_select': any(hits[job.id].itself for job in shown),
        # What "Refresh details of all found" takes, which leaves alone a list that was found only
        # through a video in it, as /history/redownload-all does.
        'refreshable': sum(1 for job in jobs if hits[job.id].itself and videos_to_refresh(job)),
        'newer': history_path(search, page - 1) if page > 1 else None,
        'older': history_path(search, page + 1) if page < page_count else None,
        # With the search and the page, so a bulk action comes back to where it was started.
        'return_to': history_path(search, page),
    })


# =======================================================
#             SUBSCRIPTION PAGE AND ACTIONS
# =======================================================

# How long a subscription that is on may go without a successful check before the page says so, with
# the reason if the last one failed; a long download holds the checks up too. Four checks fit in.
CHECK_OVERDUE_AFTER = timedelta(seconds=4 * SUBSCRIPTION_CHECK_INTERVAL_SECONDS)


# How a subscription stands: 'off'; 'overdue'; 'failed', with a reason to show but no last check to
# count from; 'checked'; 'asked', a known one whose older videos come with the next check; or 'new',
# before its first check. A failed check counts as overdue at once when waiting does not help, for a
# channel or playlist that is gone or private, or when someone asked for it. `last_checked` is its
# last successful check, and empty again once someone asked for the older videos.
def subscription_state(sub: Subscription, now: Optional[datetime] = None) -> str:
    now = now or datetime.now(timezone.utc)
    if not sub.enabled:
        return 'off'
    known = sub.channel_id is not None or sub.playlist_id is not None
    # One never looked up has had no successful check since it was added. One known without a check
    # may have been asked for its older videos a minute ago, and nothing stored says when.
    since = sub.last_checked if sub.last_checked or known else sub.created_at
    if since and now - normalize_datetime(since) > CHECK_OVERDUE_AFTER:
        return 'overdue'
    # Only a failed check leaves its request behind.
    answers_request = sub.check_requested_at is not None and not check_waits(sub)
    at_once = sub.check_problem in LASTING_CHECK_PROBLEMS or bool(
        sub.check_problem and answers_request)
    if sub.last_checked:
        return 'overdue' if at_once else 'checked'
    # Another reason waits its two hours for a new subscription too, counted from when it was added.
    added = normalize_datetime(sub.created_at)
    is_new = added is not None and now - added <= CHECK_OVERDUE_AFTER
    if at_once or (known and sub.check_problem and not is_new):
        return 'failed'
    return 'asked' if known and sub.backfill_existing else 'new'


# A subscription as the page shows it. `address` is set when another one has the same name, such as
# a second tab of the same channel. `reason` is why the last check failed, None when nothing says so.
# `asked` is a "Check now" still to be answered: 'soon', 'after' the running download, or 'late' when
# neither held for CHECK_LATE_AFTER.
class SubscriptionRow(NamedTuple):
    sub: Subscription
    name: str
    address: Optional[str]
    state: str
    reason: Optional[str]
    asked: Optional[str]


# How long a requested check may wait without a running download before the page stops saying that it
# starts in a moment: the worker may be filing, or not run at all.
CHECK_LATE_AFTER = timedelta(minutes=2)


# The rows for `subs`: each by the name of its playlist or channel, or by its address until the worker
# has looked that up. `downloading` says whether a video downloads right now.
def subscription_rows(subs: list[Subscription], downloading: bool = False) -> list[SubscriptionRow]:
    def name(sub: Subscription) -> Optional[str]:
        if sub.subscription_type == 'playlist':
            return sub.playlist.title if sub.playlist else None
        return sub.channel.name if sub.channel else None

    def asked(sub: Subscription) -> Optional[str]:
        if not sub.enabled or not check_waits(sub):
            return None
        if downloading:
            return 'after'
        waited = utcnow() - normalize_datetime(sub.check_requested_at)
        return 'late' if waited > CHECK_LATE_AFTER else 'soon'

    addresses = [sub.url.removeprefix('https://www.') for sub in subs]
    names = [name(sub) or address for sub, address in zip(subs, addresses)]
    return [
        SubscriptionRow(
            sub, shown, address if names.count(shown) > 1 else None, subscription_state(sub),
            check_problem_words(sub.check_problem, sub.subscription_type) if sub.check_problem else None,
            asked(sub),
        )
        for sub, shown, address in zip(subs, names, addresses)
    ]


# What the Subscriptions page and its polled fragment show: every subscription, newest first, with the
# channel or playlist the worker resolved it to.
def subscriptions_context() -> dict:
    with Session() as db:
        subs = (
            db.query(Subscription)
            .options(joinedload(Subscription.channel), joinedload(Subscription.playlist))
            .order_by(Subscription.created_at.desc())
            .all()
        )
        downloading = db.query(Download.id).filter(Download.status == 'downloading').first() is not None

    return {
        'subscriptions': subscription_rows(subs, downloading),
        'check_minutes': SUBSCRIPTION_CHECK_INTERVAL_SECONDS // 60,
    }


# GET /subscriptions: the address field and the list.
@app.get('/subscriptions')
def subscriptions(request: Request):
    return render_template(request, 'subscriptions.html', subscriptions_context())


# GET /api/subscriptions/section: the list alone, which app.js asks for while a requested check waits.
@app.get('/api/subscriptions/section')
def api_subscriptions_section(request: Request):
    return templates.TemplateResponse(
        request, 'partials/subscriptions_section.html', subscriptions_context())


SUBSCRIBED_ALREADY_MESSAGE = 'You already have this subscription.'
SWITCH_ON_FIRST_MESSAGE = 'Switch the subscription on first. One that is off is never checked.'
CHECKS_RUN_MESSAGE = (
    f'Checks run every {SUBSCRIPTION_CHECK_INTERVAL_SECONDS // 60} minutes, between downloads.'
)


# POST /subscriptions/add: validates and canonicalises the URL as /add does, then records the
# subscription unless one already exists for it; a refusal brings what was sent back into the form.
# Queues nothing itself -- the worker's periodic check resolves the target and downloads from it.
@app.post('/subscriptions/add')
def add_subscription(
    url: str = Form(...),
    subscription_type: str = Form(...),
    backfill_existing: str = Form('true'),
):
    if subscription_type not in PARENT_REQUEST_TYPES:
        return redirect_refused('/subscriptions', 'Invalid subscription type.')

    # backfill_existing arrives as the form's string, so it is compared rather than cast --
    # bool('false') is True and would silently subscribe with backfill on.
    new_only = backfill_existing != 'true'

    # A refusal keeps all that was sent: with the choice lost, the corrected address would fetch
    # every older video of a channel somebody wanted only the new ones of.
    url = url.strip()

    def refused(message: str) -> RedirectResponse:
        return redirect_refused('/subscriptions', message, url, subscription_type, new_only)

    # Only YouTube URLs, as in /add.
    if not youtube_domain(url):
        return refused(NOT_YOUTUBE_MESSAGE)
    if not names_download(url):
        return refused(NOT_DOWNLOADABLE_MESSAGE)

    # Classified before normalising -- see /add.
    detected = validate_url_type(url, subscription_type)
    if detected:
        return refused(f'This address is a {detected}, not a {subscription_type}.')

    address = normalize_url(url, subscription_type)

    # The unique constraint on url blocks duplicates; this check gives the friendlier message. Of
    # two submissions that race past it, the second meets the constraint at its commit and gets
    # the same message.
    with Session() as db:
        exists = db.query(Subscription).filter(Subscription.url == address).first()

        if exists:
            return refused(SUBSCRIBED_ALREADY_MESSAGE)

        sub = Subscription(
            url=address,
            subscription_type=subscription_type,
            enabled=True,
            backfill_existing=not new_only,
        )
        db.add(sub)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            return refused(SUBSCRIBED_ALREADY_MESSAGE)

    return redirect_with_flash('/subscriptions', f'Subscribed. {CHECKS_RUN_MESSAGE}')


# POST /subscriptions/delete/{id}: drops the subscription row, reporting success even when the id
# matched nothing.
@app.post('/subscriptions/delete/{subscription_id}')
def delete_subscription_route(subscription_id: RowId):
    remove_subscription(subscription_id)

    return redirect_with_flash('/subscriptions', 'Subscription deleted. What it downloaded stays.')


# Paused subscriptions are never checked for new videos, but keep their history
# and settings.
@app.post('/subscriptions/{subscription_id}/toggle-enabled')
def toggle_subscription_enabled(subscription_id: RowId):
    with Session() as db:
        sub = db.get(Subscription, subscription_id)
        if not sub:
            return redirect_refused('/subscriptions', 'Subscription not found.')
        sub.enabled = not sub.enabled
        # A reason from before it was off may no longer hold; its next check finds out.
        if sub.enabled:
            sub.check_problem = None
        # One that is off is never checked, so a request for a check goes too.
        sub.check_requested_at = None
        # The page may show a long-past last check in red, so the message says that the next is due.
        message = (
            f'Switched on. Its next check is still to come. {CHECKS_RUN_MESSAGE}'
            if sub.enabled else 'Switched off.'
        )
        db.commit()
    return redirect_with_flash('/subscriptions', message)


# How soon after a check the same subscription can be checked again by hand, and how soon when YouTube
# limited requests at that check: asking again at once would only prolong the limit.
CHECK_AGAIN_AFTER = timedelta(minutes=5)
CHECK_AGAIN_AFTER_LIMIT = timedelta(minutes=30)


# Why `sub` cannot be checked again yet, or None when it can. A last check in the future, after the
# clock was set back, holds nothing up.
def check_again_refusal(sub: Subscription) -> Optional[str]:
    if sub.check_finished_at is None:
        return None
    limited = sub.check_problem == CHECK_PROBLEM_LIMITED
    since = utcnow() - normalize_datetime(sub.check_finished_at)
    left = (CHECK_AGAIN_AFTER_LIMIT if limited else CHECK_AGAIN_AFTER) - since
    if since < timedelta(0) or left <= timedelta(0):
        return None
    minutes = math.ceil(left.total_seconds() / 60)
    why = 'YouTube limited requests at its last check.' if limited else 'It was checked just now.'
    return f"{why} It can be checked again in {minutes} minute{'' if minutes == 1 else 's'}."


# "Check now": asks the worker, a process of its own, for a check by storing the time of the request.
# It looks for one between two jobs (worker.check_subscriptions). A second request while one waits
# changes nothing.
@app.post('/subscriptions/{subscription_id}/check-now')
def check_subscription_now(subscription_id: RowId):
    with Session() as db:
        sub = db.get(Subscription, subscription_id)
        if not sub:
            return redirect_refused('/subscriptions', 'Subscription not found.')
        if not sub.enabled:
            return redirect_refused('/subscriptions', SWITCH_ON_FIRST_MESSAGE)
        if not check_waits(sub):
            refusal = check_again_refusal(sub)
            if refusal:
                return redirect_refused('/subscriptions', refusal)
            # Later than the last check even if the clock was set back since, or it would not wait.
            now = utcnow()
            if sub.check_finished_at is not None:
                now = max(now, normalize_datetime(sub.check_finished_at) + timedelta(microseconds=1))
            # Conditional, so of two clicks at once the first one's time stays.
            db.query(Subscription).filter(
                Subscription.id == sub.id, Subscription.enabled.is_(True), not_(check_is_asked()),
            ).update({Subscription.check_requested_at: now}, synchronize_session=False)
            db.commit()
    return redirect_with_flash(
        '/subscriptions', 'Check asked for. This page shows the result when it is done.')


# "Older videos too" or "New videos only" governs a subscription's first scan alone (see
# worker.check_subscriptions), so flipping it later does nothing on its own, and the page offers it
# only before that scan. "Get older videos now" below, which sets it too, queues what was skipped.
@app.post('/subscriptions/{subscription_id}/toggle-backfill')
def toggle_subscription_backfill(subscription_id: RowId):
    with Session() as db:
        sub = db.get(Subscription, subscription_id)
        if not sub:
            return redirect_refused('/subscriptions', 'Subscription not found.')
        sub.backfill_existing = not sub.backfill_existing
        message = f"Changed to {'older videos too' if sub.backfill_existing else 'new videos only'}."
        db.commit()
    return redirect_with_flash('/subscriptions', message)


# Asks for this subscription's skipped videos: sets backfill_existing and clears last_checked, so
# the worker's next check is a full first scan queueing them in scan order
# (worker.check_subscriptions). Queues nothing itself, and changes nothing for a disabled
# subscription, which is never checked.
@app.post('/subscriptions/{subscription_id}/backfill-now')
def backfill_subscription_now(subscription_id: RowId):
    with Session() as db:
        sub = db.get(Subscription, subscription_id)
        if not sub:
            return redirect_refused('/subscriptions', 'Subscription not found.')

        if not sub.enabled:
            return redirect_refused('/subscriptions', SWITCH_ON_FIRST_MESSAGE)

        # Both stay empty until the worker's periodic check resolves them (see
        # worker.resolve_subscription_target), which a new subscription may not have
        # run yet.
        if sub.channel_id is None and sub.playlist_id is None:
            return redirect_refused(
                '/subscriptions',
                f'Its first check is still to come. {CHECKS_RUN_MESSAGE}',
            )

        # A fresh scan, not a requeue here: the scan queues the skipped rows in its own order. Both
        # columns are always written: a first scan already reads last_checked empty, and an UPDATE
        # without it would leave a stamp that scan may commit.
        db.query(Subscription).filter(Subscription.id == sub.id).update(
            {Subscription.backfill_existing: True, Subscription.last_checked: None},
            synchronize_session=False,
        )
        db.commit()

    return redirect_with_flash(
        '/subscriptions',
        f'The older videos are queued at the next check. {CHECKS_RUN_MESSAGE}',
    )


# =======================================================
#              JOB DETAIL, LOG AND ACTIONS
# =======================================================
# The job detail page, its log, and the redownload/delete actions the job and history pages post.

# Number of trailing log lines the job page shows inline; the log page shows all of them.
JOB_LOG_TAIL_LINES = 150


# The tail of a job's log for the inline view, or None when it has logged nothing yet.
def job_log_tail(job: Download) -> Optional[str]:
    if not job.log:
        return None
    return '\n'.join(job.log.splitlines()[-JOB_LOG_TAIL_LINES:])


# GET /job/{job_id}: the job detail page, with the tail of its log and the baseline its poller
# compares against. A missing job redirects to / instead of rendering.
@app.get('/job/{job_id}')
def job_details(request: Request, job_id: RowId):
    with Session() as db:
        job = load_job(db, job_id)

    # job.html and its partials dereference the job unconditionally, so a missing one has to
    # be turned away here rather than rendered as an empty page.
    if not job:
        return redirect_refused('/', 'Download not found.')

    # The baseline covers the children too, so a playlist page keeps repolling while only its
    # children are moving.
    latest = compute_latest_timestamp(job, until=utcnow())

    # Rendered with the session already closed; load_job()'s eager loading is what makes the
    # template's job.children and job.parent reads safe here.
    return render_template(
        request,
        'job.html',
        {
            'job': job,
            'job_last_update': latest.isoformat() if latest else '',
            'job_log': job_log_tail(job),
        },
    )


# Clears a job's transient state and returns it to a state the worker acts on (`status` if given),
# via one UPDATE conditional on the status this request read, so a row the worker took is left
# alone. Returns whether the row was reset; its updated_at moves too, so polls and lists see it.
def reset_for_redownload(db, target: Download, status: Optional[str] = None) -> bool:
    # An existing file means 'redownload', which runs the worker's rename/refresh
    # path; otherwise this is just a fresh download.
    new_status = status or ('redownload' if target.filename else 'queued')
    reset = (
        db.query(Download)
        .filter(Download.id == target.id, Download.status == target.status)
        .update(
            {
                'error': None,
                'organized_at': None,
                'progress': None,
                'speed': None,
                'cancel_requested': False,
                'status': new_status,
                # A person asked for it again, so the worker's retry schedule starts over.
                'auto_retry_attempts': 0,
                'next_auto_retry_at': None,
            },
            synchronize_session=False,
        )
    )
    return bool(reset)


# Queue a refresh of one job in the caller's transaction, for a playlist or channel of the videos
# that videos_to_refresh() names; `alone` as there. Refused, changing nothing and returning False,
# with nothing to refresh, while the job is in progress (jobstate.is_in_progress) or once the worker
# has changed it since this request read it.
def request_job_redownload(db, job: Download, alone: bool = False) -> bool:
    videos = videos_to_refresh(job, alone)
    if is_in_progress(job) or not videos:
        return False

    if not job.children:
        requested = reset_for_redownload(db, job)
    elif job.status in ('cancelled', 'deleted') and any(map(has_details_to_refresh, videos)):
        # The list was cancelled or removed as a whole, and that stands (jobstate.settle_parent):
        # reset, it would settle as failed, and auto-retry would fetch its failed videos after all.
        requested = any([reset_for_redownload(db, video) for video in videos])
    else:
        # The parent goes first and decides for the whole hierarchy. It owns no file, so it is sent
        # to 'redownload' outright; its empty filename would send it to 'queued' instead.
        requested = reset_for_redownload(db, job, 'redownload')
        if requested:
            for video in videos:
                reset_for_redownload(db, video)
    if not requested:
        return False

    job.log = (job.log or '') + 'Redownload requested by user\n'
    return True


# The flash for a redownload refused while the job is in progress.
REDOWNLOAD_REFUSED_MESSAGE = 'Still in progress. Its details can be refreshed once it has stopped.'

# The flash for a playlist or channel none of whose videos was downloaded.
NOTHING_TO_REFRESH_MESSAGE = 'None of its videos has a file, so there are no details to refresh.'


# Queue a refresh of several jobs in the caller's transaction and return the flash for it, which also
# says how many were left alone and why.
def request_redownloads(db, jobs: list[Download]) -> str:
    wanted = [job for job in jobs if is_in_progress(job) or videos_to_refresh(job)]
    requested = sum(request_job_redownload(db, job) for job in wanted)
    left_out = len(jobs) - len(wanted)
    in_progress = len(wanted) - requested

    parts = [
        f'Refreshing the details of {downloads_text(requested)}.' if requested
        else 'No details to refresh.'
    ]
    if in_progress:
        parts.append(f'{left_alone_text(in_progress)}.')
    if left_out:
        parts.append(f"{left_alone_text(left_out, 'cancelled or without a file')}.")
    return ' '.join(parts)


# POST /job/{job_id}/redownload: queues a refresh of the job, or a download of it when it has no
# file (jobstate.refresh_words), then back to the job page; refused with a flash while it is in
# progress or a list has nothing.
@app.post('/job/{job_id}/redownload')
def request_redownload(job_id: RowId):
    with Session() as db:
        job = load_job(db, job_id)
        if not job:
            return redirect_refused('/', 'Download not found.')

        # The stored id, so nothing from the request ends up in the redirect.
        page = f'/job/{job.id}'
        # Read before the request changes the statuses they follow from.
        words = refresh_words(job)
        nothing = not is_in_progress(job) and not videos_to_refresh(job, alone=True)
        requested = request_job_redownload(db, job, alone=True)
        db.commit()

    if nothing:
        return redirect_refused(page, NOTHING_TO_REFRESH_MESSAGE)
    if not requested:
        return redirect_refused(page, REDOWNLOAD_REFUSED_MESSAGE)
    return redirect_with_flash(page, words.started)


# POST /job/{job_id}/delete: removes the job's files, keeping the row as 'deleted'.
@app.post('/job/{job_id}/delete')
def delete_job_route(job_id: RowId):
    message = delete_job(job_id)
    # A deleted job leaves both the queue and history views, so land on history
    # whichever page triggered this.
    return redirect_with_flash('/history', message)


# Only ever redirect a bulk action back to a page this app actually serves it from, so a bulk
# form's return_to field can't be abused to redirect somewhere else.
BULK_RETURN_PATHS = frozenset({'/', '/history'})


# The target is rebuilt from parts that are each validated on their own -- the path against the
# allowlist, the page through int(), a search encoded anew -- so none reaches the redirect as sent.
def safe_return_path(path: str) -> str:
    parsed = urlparse(path)
    # A scheme or host means it addresses somewhere else, whatever path it carries.
    if parsed.scheme or parsed.netloc or parsed.path not in BULK_RETURN_PATHS:
        return '/'

    query = parse_qs(parsed.query)
    page = query.get('page', [''])[0]
    # int() refuses a superscript two, which isdigit() takes, and thousands of digits.
    number = int(page) if page.isdecimal() and len(page) < 10 else 1
    if parsed.path != '/history':
        return parsed.path
    return history_path(clean_search(query.get('q', [''])[0]), number)


# POST /history/redownload-all: queues a refresh of every entry the history view lists that has a
# file, in one session and one commit, leaving alone any that went back into progress meanwhile.
# With a search `q`, only of what it finds, and not of a playlist found through a video in it.
@app.post('/history/redownload-all')
def redownload_all(q: str = Form('')):
    # Reuse the history query so the button acts on every entry that view lists, which is
    # more than the page on screen once history is paginated.
    search = clean_search(q)
    job_ids = [job.id for job, hit in search_history(search) if hit.itself]

    with Session() as db:
        jobs = load_jobs(db, job_ids)
        message = request_redownloads(db, jobs) if jobs else 'Nothing to refresh.'
        db.commit()

    return redirect_with_flash(history_path(search), message)


# GET /job/{job_id}/log: the whole log for one job on its own page. A missing job still renders
# the page, with "Download not found." where the log would be.
@app.get('/job/{job_id}/log')
def view_job_log(request: Request, job_id: RowId):
    with Session() as db:
        job = load_job(db, job_id)

    if not job:
        return render_template(request, 'log.html', {
            'job': None, 'log_content': 'Download not found.', 'job_last_update': None,
        })

    job_last_update = compute_latest_timestamp(job, until=utcnow())

    return render_template(request, 'log.html', {
        'job': job,
        'log_content': job.log or '',
        'job_last_update': job_last_update.isoformat() if job_last_update else None,
    })


# Marks failed/cancelled jobs completed when their file is already on disk (e.g. a crash lost the
# row update), then settles each parent reached via jobstate.settle_parent. It walks the library per
# job, so it is a manual button rather than something the page does on its own.
@app.post('/admin/sweep_existing')
def sweep_existing():
    updated = 0

    # The worker's adopt_existing_download() is the retry flow's lookup and refuses parent rows,
    # which own no file. So every failed/cancelled row is checked, and of a parent only its
    # failed/cancelled children, leaving a child in flight to the worker.
    with Session() as db:
        items = (
            db.query(Download)
            .options(selectinload(Download.children), joinedload(Download.parent))
            .filter(Download.status.in_(FAILED_OR_CANCELLED))
            .all()
        )

        logging.info('Admin sweep: checking %d failed/cancelled items', len(items))

        parents: dict[int, Download] = {}
        for item in items:
            is_parent = item.parent_id is None and bool(item.children)
            targets = item.children if is_parent else [item]

            # The same lookup the worker and the retry flow use; it refuses parent rows, which
            # own no file of their own. A child reached both as an item and through its parent
            # is completed by the first pass, so the second skips it.
            for target in (t for t in targets if t.status in FAILED_OR_CANCELLED):
                if adopt_existing_download(target):
                    updated += 1
                    logging.info('Marked job %s completed -> %s', target.id, target.filename)

            parent = item if is_parent else item.parent
            if parent is not None:
                parents[parent.id] = parent

        # Each parent the sweep reached settles by the shared rule once its children are done,
        # so a failed child still outranks completed ones.
        for parent in parents.values():
            settle_idle_parent(parent)

        db.commit()

    message = f'Library checked. Finished files found for {updated} failed or cancelled video(s).'
    return redirect_with_flash('/history', message)


# =======================================================
#                  BULK ACTION ROUTES
# =======================================================
# Apply retry/cancel/redownload/delete to the job IDs ticked on the start page or in the history. Each
# loads the whole selection and commits once -- a session per row would take SQLite's single write
# lock once per row, with the worker queued behind every one.

NOTHING_SELECTED_MESSAGE = 'Nothing was selected.'


# POST /bulk/retry: requeues the failed/cancelled work in every selected job.
@app.post('/bulk/retry')
def bulk_retry(job_ids: list[RowId] = Form(default=[]), return_to: str = Form('/')):
    with Session() as db:
        jobs = load_jobs(db, job_ids)
        count = sum(1 for job in jobs if requeue_job(job))
        db.commit()
    if jobs:
        message = f'Retrying {downloads_text(count)}.' if count else 'No failed downloads to retry.'
    else:
        message = NOTHING_SELECTED_MESSAGE
    return redirect_with_flash(safe_return_path(return_to), message)


# POST /bulk/cancel: requests cancellation of every selected job still in progress; the rest of
# a selection has stopped already and is left alone.
@app.post('/bulk/cancel')
def bulk_cancel(job_ids: list[RowId] = Form(default=[]), return_to: str = Form('/')):
    with Session() as db:
        jobs = load_jobs(db, job_ids)
        cancelled = sum(1 for job in jobs if request_job_cancel(job))
        db.commit()
    message = f'Cancelling {downloads_text(cancelled)}.' if jobs else NOTHING_SELECTED_MESSAGE
    return redirect_with_flash(safe_return_path(return_to), message)


# POST /bulk/redownload: queues a refresh of every selected job that has a file and has stopped.
@app.post('/bulk/redownload')
def bulk_redownload(job_ids: list[RowId] = Form(default=[]), return_to: str = Form('/')):
    with Session() as db:
        jobs = load_jobs(db, job_ids)
        message = request_redownloads(db, jobs) if jobs else NOTHING_SELECTED_MESSAGE
        db.commit()
    return redirect_with_flash(safe_return_path(return_to), message)


# POST /bulk/delete: removes the files for every selected job, skipping any still active.
@app.post('/bulk/delete')
def bulk_delete(job_ids: list[RowId] = Form(default=[]), return_to: str = Form('/history')):
    with Session() as db:
        # Every row is loaded before the first file goes, so nothing here re-queries mid-loop
        # and autoflushes -- that would open the write transaction and hold it across the
        # deletions, which is exactly when the worker starts failing on "database is locked".
        jobs = load_jobs(db, job_ids)
        deleted = 0
        removed = 0
        skipped_active = 0
        for job in jobs:
            job_deleted, job_removed, job_skipped = delete_job_files(job)
            deleted += job_deleted
            removed += job_removed
            skipped_active += job_skipped
        # A deleted child may leave its parent settled; settled only once every file is gone, as
        # loading a parent may autoflush and take the write lock.
        for job in jobs:
            if job.parent_id is not None:
                settle_idle_parent(job.parent)
        db.commit()

    message = describe_deletion(deleted, removed, skipped_active) if jobs else NOTHING_SELECTED_MESSAGE
    return redirect_with_flash(safe_return_path(return_to), message)


# =======================================================
#                     POLLING APIS
# =======================================================
# The `since` endpoints only answer "has anything changed?"; the pages fetch the matching /section
# partial and swap it in themselves once the answer is yes.

# GET /api/queue: whether any row changed since `since`, plus the current baseline. Without a
# `since` it reports no change, so a first poll only picks the baseline up. `space` is the text about
# the free disk space, which changes without any row: the page compares it with the one it shows.
@app.get('/api/queue')
def api_queue(since: Optional[str] = None):
    # One value, read from the updated_at index on every poll from every open tab. Every row has
    # an updated_at since schema version 2, and every write moves it, through the column's
    # onupdate.
    with Session() as db:
        latest = db.query(func.max(Download.updated_at)).filter(Download.updated_at <= utcnow())
        latest_update = normalize_datetime(latest.scalar())
    space = free_space()

    return JSONResponse(
        {
            'changed': is_changed(latest_update, since),
            'latest': latest_update.isoformat() if latest_update else None,
            'space': space.text if space else '',
        }
    )


# GET /api/queue/section: re-renders the queue for a dashboard poller that has already been told
# something changed.
@app.get('/api/queue/section')
def api_queue_section(request: Request):
    # A fragment, not a page: the start page drops it straight into #queue-content.
    return templates.TemplateResponse(request, 'partials/queue_section.html', queue_context())


# GET /api/job/{job_id}: whether this job changed since `since`, plus the fields the job page
# updates in place. 404 with changed=False once the row is gone.
@app.get('/api/job/{job_id}')
def api_job(job_id: RowId, since: Optional[str] = None):
    with Session() as db:
        job = load_job(db, job_id)

    if not job:
        return JSONResponse({'changed': False}, status_code=404)

    # The job page's poller compares the last update timestamp of the job and all its children
    # against the last poll's timestamp, so a parent whose own status lags behind an active child
    # still shows as changed. The page then fetches the /section partial to swap in.
    latest_update = compute_latest_timestamp(job, until=utcnow())

    # Status, error, progress and speed ride along with the answer, so a poll that only moves a
    # progress bar updates from this response without fetching the /section partial at all.
    return JSONResponse(
        {
            'changed': is_changed(latest_update, since),
            'latest': latest_update.isoformat() if latest_update else None,
            'status': compute_effective_status(job),
            'error': job.error,
            'progress': job.progress,
            'speed': job.speed,
        }
    )


# GET /api/job/{job_id}/section: the job's content block as a fragment for the job page's poller
# to swap in; 404 JSON when the row is gone.
@app.get('/api/job/{job_id}/section')
def api_job_section(request: Request, job_id: RowId):
    with Session() as db:
        job = load_job(db, job_id)

    if not job:
        return JSONResponse({'error': 'Job not found.'}, status_code=404)

    return templates.TemplateResponse(
        request,
        'partials/job_content.html',
        {'job': job, 'job_log': job_log_tail(job)},
    )


# Carries the whole log, so the log page's poller renders straight from this response rather
# than fetching it a second time.
@app.get('/api/job/{job_id}/log')
def api_job_log(job_id: RowId, since: Optional[str] = None):
    with Session() as db:
        job = load_job(db, job_id)

    if not job:
        return JSONResponse({'error': 'Job not found.'}, status_code=404)

    # Change detection as in /api/job/{job_id}, except the log travels with this response, so the
    # page renders from it instead of fetching a partial.
    latest_update = compute_latest_timestamp(job, until=utcnow())

    return JSONResponse(
        {
            'changed': is_changed(latest_update, since),
            'latest': latest_update.isoformat() if latest_update else None,
            'log_content': job.log or '',
        }
    )


# =======================================================
#                        HEALTH
# =======================================================

# GET /health: what the container healthcheck calls. It touches neither the database nor the
# filesystem on purpose -- it answers "is uvicorn still serving requests?", and a slow query or a
# locked SQLite file must not be reported as a dead container and restarted.
@app.get('/health')
def health():
    return JSONResponse({'status': 'ok'})
