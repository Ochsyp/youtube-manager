# -------------------------------------------------------
# Job-state vocabulary and aggregation
#
# Shared by app.py and worker.py, so the two processes never disagree on the status a job shows
# or settles into, how far along a parent is, or how fast it is going.
# Nothing here opens a Session or commits: every function mutates the rows it is handed and
# leaves the transaction to its caller, since SQLite admits only one writer at a time.
# -------------------------------------------------------

import re
from datetime import datetime
from typing import Callable, NamedTuple, Optional

from youtube_manager.database import normalize_datetime, utcnow
from youtube_manager.media import SEARCH_PATHS, find_existing_media, find_recorded_media

# =======================================================
#                   STATUS VOCABULARY
# =======================================================
# Every status name in the system, the groupings built from them, and the two predicates that read
# a job's shape. Nothing outside this section may hardcode a status string.

# Statuses that mean the job still has work left to do; anything in this set is "in flight".
ACTIVE_STATUSES = ('queued', 'metadata', 'redownload', 'expanding', 'downloading')

# Statuses that mean the job has stopped and will not change again on its own. 'deleted' means
# the user removed the downloaded file; the row is marked rather than dropped, but is inert.
TERMINAL_STATUSES = ('completed', 'failed', 'cancelled', 'deleted')

# Recorded by a subscription's first scan when backfill_existing is off: marks a video as known,
# without queuing it, so a later scan cannot take it for new. Queued only on request: a first scan
# with backfill_existing on ("Get older videos now"), a playlist or channel download that adopts
# the row, its URL pasted into the start page, or the button that downloads it or its whole playlist
# or channel (refresh_words). Never set on a parent; a parent left in flight with only such children
# fails (settle_parent).
SKIPPED_STATUS = 'skipped'

# Statuses the worker will pick up from the queue and act on.
WORKER_PICKUP_STATUSES = ('queued', 'metadata', 'expanding', 'redownload')

# Statuses on the dashboard queue view and on the history view; neither shows 'deleted' or
# SKIPPED_STATUS. query_downloads() filters on the *effective* status, so display-only values belong
# here too, or a job with a cancel still pending matches no list and vanishes from every view.
QUEUE_STATUSES = (
    'queued', 'metadata', 'redownload', 'expanding', 'downloading', 'failed', 'cancelled',
    'cancelling', 'cancel requested',
)
HISTORY_STATUSES = ('completed', 'failed', 'cancelled')

# Request types that expand into child jobs rather than downloading a single file.
PARENT_REQUEST_TYPES = ('playlist', 'channel')

# The error a parent left in flight fails with once every child is SKIPPED_STATUS (see
# settle_parent): nothing was downloaded, and the button of refresh_words() queues each child.
# Earlier releases stored the same beginning with the name that button had then (current_error).
ALL_SKIPPED_START = 'Every video was skipped, so nothing was downloaded'
ALL_SKIPPED_ERROR = f'{ALL_SKIPPED_START}. "Download all videos" on this download\'s page fetches them.'

# Frequently used status groupings, named so call sites read as intent rather than as literals.
FAILED_OR_CANCELLED = frozenset({'failed', 'cancelled'})
QUEUED_OR_EXPANDING = frozenset({'queued', 'expanding'})
ACTIVE_STATUS_SET = frozenset(ACTIVE_STATUSES)
TERMINAL_STATUS_SET = frozenset(TERMINAL_STATUSES)

# Statuses the queue machinery may write to a row, used to gate a derived value before storing
# it. SKIPPED_STATUS is stored too, but only by subscription scans, and is never derived here;
# compute_effective_status() also returns display-only values that must never be written back.
STORABLE_STATUSES = ACTIVE_STATUS_SET | TERMINAL_STATUS_SET

# Effective statuses, not raw stored ones, for which the UI shows the Cancel button; the two
# display-only states are included so it does not flicker away after a click. Not derived from
# ACTIVE_STATUSES: its 'redownload' always maps to 'queued' and is never an effective status.
CANCELABLE_EFFECTIVE_STATUSES = ('queued', 'metadata', 'expanding', 'downloading', 'cancelling', 'cancel requested')

# Raw statuses cleared of transient progress/speed once a job stops actively transferring data.
# 'completed' is deliberately excluded: its final progress/speed are the values worth keeping.
RESET_PROGRESS_ON_STATUSES = frozenset({'queued', 'failed', 'cancelled'})

# Automatic retries a failed video gets before the worker gives up on it. The waits between them
# double from 5 minutes up to 6 hours, so the eight come to about 17 hours. Here rather than in
# the worker, so that the job page can show the count out of it.
MAX_AUTO_RETRIES = 8

# How often the worker checks the subscriptions, at the earliest: a check waits for a running
# download. Here because the Subscriptions page says it too.
SUBSCRIPTION_CHECK_INTERVAL_SECONDS = 1800

# Raw statuses a job can be caught in if the worker dies mid-flight, recovered once at startup.
# 'downloading' is not in WORKER_PICKUP_STATUSES, so without this a job stuck there is never
# retried; the other two are pickable already but are normalized to clear stale bookkeeping.
RESTART_RECOVERY_STATUSES = frozenset({'downloading', 'metadata', 'expanding'})

# Multipliers used to convert a yt-dlp speed unit into plain bytes per second.
SPEED_UNIT_MULTIPLIERS = {
    'B': 1,
    'KB': 1000,
    'KIB': 1024,
    'MB': 1000 ** 2,
    'MIB': 1024 ** 2,
    'GB': 1000 ** 3,
    'GIB': 1024 ** 3,
    'TB': 1000 ** 4,
    'TIB': 1024 ** 4,
}


# Whether this job's request expands into child jobs. Keyed on request_type, not on parent_id or
# on children actually existing -- a parent still expanding has none yet and must still count.
def is_parent_request(job) -> bool:
    return job.request_type in PARENT_REQUEST_TYPES


# A job's children as a plain list, none for a single video. Download.children is lazy='selectin',
# so a playlist's or channel's comes back already populated. A video of one is loaded without its
# own, which it never has, and asking for them would fail once the session is closed.
def child_jobs(job) -> list:
    return list(job.children or []) if is_parent_request(job) else []


# =======================================================
#               PROGRESS AND SPEED VALUES
# =======================================================
# Progress and speed are stored as the display strings yt-dlp emits, so each is parsed back to a
# number before any arithmetic and re-rendered afterwards. An unparseable value is None, never 0.

# Parse a progress string (e.g. "50%" or "50.4") and return its numeric value, or None if invalid.
def parse_progress_value(progress: Optional[str]) -> Optional[float]:
    if not progress:
        return None

    # First number in the string, with an optional percent sign; anything else is not progress.
    match = re.search(r'([0-9]+(?:\.[0-9]+)?)\s*%?', str(progress).strip())
    if not match:
        return None

    return float(match.group(1))


# Render a numeric progress value in the "50.0%" form parse_progress_value() reads back.
def format_progress_value(progress: float) -> str:
    return f'{progress:.1f}%'


# Parse a yt-dlp speed string (e.g. "1.23MiB/s") into plain bytes per second, or None if invalid.
def parse_speed_value(speed: Optional[str]) -> Optional[float]:
    if not speed:
        return None

    match = re.match(r'([0-9]+(?:\.[0-9]+)?)\s*([KMGT]?i?B)/s', str(speed).strip(), re.I)
    if not match:
        return None

    value = float(match.group(1))
    unit = match.group(2).upper()
    return value * SPEED_UNIT_MULTIPLIERS.get(unit, 1)


# Format a speed in bytes per second into a human-readable string (B/s, KiB/s, MiB/s, GiB/s).
def format_speed_value(bytes_per_second: float) -> str:
    for factor, suffix in ((1024 ** 3, 'GiB/s'), (1024 ** 2, 'MiB/s'), (1024, 'KiB/s')):
        if bytes_per_second >= factor:
            return f'{bytes_per_second / factor:.1f}{suffix}'
    return f'{bytes_per_second:.1f}B/s'


# A stored speed as the pages show it, "11.4 MiB/s", or None when there is no readable one.
def display_speed(speed: Optional[str]) -> Optional[str]:
    value = parse_speed_value(speed)
    if value is None:
        return None
    return re.sub(r'(?<=\d)(?=[A-Z])', ' ', format_speed_value(value))


# =======================================================
#                   EFFECTIVE STATUS
# =======================================================
# The status a job displays as, which the stored one only sometimes matches.

# Derive a parent's status from its children, or None when there is nothing to derive it from.
# The one definition of "is the parent done, and how did it end", for the worker and the UI alike.
# One failed child outranks every completed one: a playlist reads 'failed' until none is left.
def resolve_parent_status(job) -> Optional[str]:
    children = child_jobs(job)
    if not children:
        return None

    # Anything still in flight keeps the parent in flight.
    if any(c.status == 'downloading' for c in children):
        return 'downloading'
    if any(c.status in ACTIVE_STATUS_SET for c in children):
        return 'queued'

    # Every child has settled; a failure anywhere outranks the successes, per the rule above.
    if any(c.status == 'failed' for c in children):
        return 'failed'
    if any(c.status == 'completed' for c in children):
        return 'completed'
    if any(c.status == 'cancelled' for c in children):
        return 'cancelled'

    # Only inert rows are left. Children whose files were deleted make the parent deleted too;
    # a set of nothing but SKIPPED_STATUS rows is no verdict at all, so the parent shows its own
    # (settle_parent fails one still stored in flight).
    if any(c.status == 'deleted' for c in children):
        return 'deleted'
    return None


# Compute the status shown in the UI, which is not always the raw status stored on the row:
# a cancel can be pending, and a playlist/channel parent's real state lives in its children.
def compute_effective_status(job) -> str:
    status = job.status

    # A cancel the worker has not acted on yet is surfaced ahead of everything else, so the
    # UI acknowledges the click immediately instead of continuing to claim "downloading".
    if job.cancel_requested and status in ACTIVE_STATUS_SET:
        return 'cancelling' if status in {'downloading', 'metadata'} else 'cancel requested'

    # 'redownload' is an internal worker hand-off state; users only care that it is pending.
    if status == 'redownload':
        return 'queued'

    # A single video job has no children to reconcile against, so its own status is the answer.
    if not is_parent_request(job):
        return status

    children = child_jobs(job)

    # A parent with no children yet has not finished discovery. A parent recorded as
    # 'downloading' before a restart is really still expanding, so surface that instead.
    if not children:
        return 'expanding' if status == 'downloading' else status

    settled = not any(c.status in ACTIVE_STATUS_SET for c in children)

    # Cancelling or deleting the whole parent is a decision its children cannot express, so that
    # stored status stands once nothing is left in flight.
    if settled and status in {'cancelled', 'deleted'}:
        return status

    # Every other state is derived from what the children are actually doing: a stored 'completed'
    # cannot outrank a failed child, a stored 'failed' clears once no failure is left among them,
    # and a parent can never claim to be downloading while every child sits queued.
    return resolve_parent_status(job) or status


# Whether a job is still in flight as the UI shows it: queued, being worked on or being cancelled,
# which are the effective statuses the Cancel button is offered for. A parent goes by its children.
def is_in_progress(job) -> bool:
    return compute_effective_status(job) in CANCELABLE_EFFECTIVE_STATUSES


# Whether the UI has a file to delete for this job: its own, or one of a child's.
def has_files(job) -> bool:
    return bool(job.filename) or any(child.filename for child in child_jobs(job))


# Whether the UI offers Delete: on a top-level job that has stopped and has a file or children, or
# that failed or was cancelled without either, which only leaves the list. Asked for the button on
# the row, on the job's page and for the bulk action, so the three always agree.
def is_deletable(job) -> bool:
    if job.parent_id or is_in_progress(job):
        return False
    if job.filename or child_jobs(job):
        return True
    return compute_effective_status(job) in FAILED_OR_CANCELLED


# Whether every video among `children` is there, apart from those deleted or skipped: nothing was
# left for a cancel to stop, as when a refresh of a finished playlist is cancelled.
def all_videos_finished(children) -> bool:
    statuses = {child.status for child in children} - {'deleted', SKIPPED_STATUS}
    return statuses == {'completed'}


# When the last video of a playlist or channel that settles as `resolved` finished, so that a refresh
# which changed no video leaves the time as it was. None for one that did not finish, and for one
# asked for only after its videos were there: it finishes now.
def last_video_finished(parent, resolved: str) -> Optional[datetime]:
    ends = [child.completed_at for child in child_jobs(parent) if child.status == 'completed']
    if resolved != 'completed' or not ends or not all(ends):
        return None
    last = max(normalize_datetime(end) for end in ends)
    asked = normalize_datetime(parent.created_at)
    return last if asked is None or last >= asked else None


# Settle a parent's stored status by resolve_parent_status()'s rule, as compute_effective_status()
# shows it; both processes use this.
# A stored 'cancelled' or 'deleted' stands, a pending cancel on a parent in flight settles it as
# 'cancelled' once nothing runs unless all its videos are finished, and one left in flight with
# only skipped children fails. Mutates the row in the caller's session and never commits. True once
# settled into a terminal state with nothing in flight; False otherwise, and for a parent with no
# children yet.
def settle_parent(parent) -> bool:
    children = child_jobs(parent)
    if not children:
        return False
    in_flight = any(c.status in ACTIVE_STATUS_SET for c in children)

    if parent.status in {'cancelled', 'deleted'}:
        # Cancelling or deleting the whole parent is a decision its children cannot express, so it
        # stands, also while a video fetched again runs: compute_effective_status() shows that run
        # meanwhile, and the outcome cannot depend on how many run at once.
        if in_flight:
            return False
        resolved = parent.status
    elif (
        parent.cancel_requested and parent.status in ACTIVE_STATUS_SET and not in_flight
        and not all_videos_finished(children)
    ):
        # Only on a parent in flight: on a settled one the flag is stale, and
        # compute_effective_status() ignores it there too.
        resolved = 'cancelled'
    else:
        # A fresh cancel always lands on a parent stored in flight (app.request_job_cancel), so a
        # flag on one stored as settled is stale, and carried into an in-flight status it would
        # later settle the parent as cancelled.
        if parent.status not in ACTIVE_STATUS_SET:
            parent.cancel_requested = False
        resolved = resolve_parent_status(parent)
        if resolved is None and parent.status in ACTIVE_STATUS_SET:
            # Only SKIPPED_STATUS rows, which give no verdict: left in flight, the parent would
            # sit there forever, so it fails visibly with the way to fetch them.
            resolved = 'failed'
            parent.error = ALL_SKIPPED_ERROR

    # Nothing to derive from (only skipped children under a settled parent).
    if not resolved or resolved not in STORABLE_STATUSES:
        return False

    parent.status = resolved
    # As for a row (RESET_PROGRESS_ON_STATUSES): compute_parent_speed() falls back to the parent's
    # own stored speed, which would show the last live transfer on a stopped parent.
    if resolved in RESET_PROGRESS_ON_STATUSES:
        parent.progress = None
        parent.speed = None

    # Record when the parent settled, and clear it again if a redownload reopened the job.
    if resolved in TERMINAL_STATUS_SET:
        if parent.completed_at is None:
            parent.completed_at = last_video_finished(parent, resolved) or utcnow()
        # A settled parent has nothing left to cancel, and a stale flag would make
        # compute_effective_status() report 'cancel requested' over the real outcome forever.
        parent.cancel_requested = False
        return True

    parent.completed_at = None
    return False


# Whether retrying this job would do anything. A retry cascades to each child (app.retry_job /
# apply_status_update_to_hierarchy), so a parent with children is retriable exactly when a child
# is, whatever its own status; with all children skipped or finished, a retry resets nothing.
def is_retriable(job) -> bool:
    children = child_jobs(job)
    if children:
        return any(compute_effective_status(child) in FAILED_OR_CANCELLED for child in children)
    return compute_effective_status(job) in FAILED_OR_CANCELLED


# Whether a refresh of its details has a file to keep: a finished or failed video with one on record.
# Without a file a refresh would be a download, and what a person cancelled, removed or never asked
# for stays as it is.
def has_details_to_refresh(job) -> bool:
    return bool(job.filename) and job.status not in ('cancelled', 'deleted', SKIPPED_STATUS)


# The videos that "Refresh details" on `job` works on: those with a file, of a playlist or channel or
# the video itself. Clicked for this job `alone`, a video is taken as it is, and so is a list whose
# videos were all removed or skipped: nothing else there downloads them. Empty when there is nothing.
def videos_to_refresh(job, alone: bool = False) -> list:
    children = child_jobs(job)
    videos = [video for video in children or [job] if has_details_to_refresh(video)]
    if alone and not videos and all(c.status in ('deleted', SKIPPED_STATUS) for c in children):
        return children or [job]
    return videos


# What the button that refreshes `job` alone is called, what it asks before it is clicked (None:
# nothing), what the page says after the click, and whether it downloads instead.
class RefreshWords(NamedTuple):
    button: str
    question: Optional[str]
    started: str
    downloads: bool = False


# The words for videos_to_refresh(job, alone=True), so that the button always says what it does: a
# playlist or channel with no file to keep, and a video that was removed or skipped, are downloaded.
# A failed or cancelled video keeps the name "Refresh details", since Retry stands beside it.
def refresh_words(job) -> RefreshWords:
    if not is_parent_request(job):
        if job.status in ('deleted', SKIPPED_STATUS):
            return RefreshWords('Download video', None, 'Downloading the video.', downloads=True)
        return RefreshWords('Refresh details', None, 'Refreshing the details.')

    videos = videos_to_refresh(job, alone=True)
    if not videos or any(map(has_details_to_refresh, videos)):
        return RefreshWords('Refresh details of all videos', None, 'Refreshing the details.')
    if not child_jobs(job):
        question = 'Look up its videos and download them all?'
        started = 'Looking up the videos, then downloading them.'
    elif len(videos) == 1:
        question, started = 'Download its one video?', 'Downloading its one video.'
    else:
        question = f'Download all {len(videos):,} videos?'
        started = f'Downloading all {len(videos):,} videos.'
    return RefreshWords('Download all videos', question, started, downloads=True)


# =======================================================
#                  PARENT AGGREGATION
# =======================================================
# What a playlist or channel row reports for itself, rolled up from its children.

# How much of a single child counts as done, as a percentage. Anything that is not completed or
# actively transferring counts 0, not 100: it has no usable output on disk right now, and a
# parent whose children all failed must not read 100%. summarize_children() breaks out the rest.
def child_completion_value(child) -> float:
    if child.status == 'completed':
        return 100.0
    if child.status == 'downloading':
        return parse_progress_value(child.progress) or 0.0
    return 0.0


# Compute a parent job's progress as completion across *all* of its children, so a playlist
# with one child at 50% and nine still queued reads 5.0% rather than 50%. Jobs without
# children (single videos, and parents still expanding) report their own progress unchanged.
def compute_parent_progress(job) -> Optional[str]:
    children = child_jobs(job)
    if not children:
        return job.progress

    return format_progress_value(
        sum(child_completion_value(child) for child in children) / len(children)
    )


# A parent's speed is the combined live speed of whichever children are downloading, so the row
# tracks the transfer actually happening; once none are, it is the average of every speed the
# children recorded, i.e. the throughput the job achieved overall.
def compute_parent_speed(job) -> Optional[str]:
    children = child_jobs(job)
    if not children:
        return job.speed

    # Unparseable and zero speeds are dropped rather than counted: a child that has not reported
    # a figure yet would otherwise drag the sum down and make the transfer look slower than it is.
    live_speeds = [
        speed
        for speed in (parse_speed_value(c.speed) for c in children if c.status == 'downloading')
        if speed
    ]
    if live_speeds:
        return format_speed_value(sum(live_speeds))

    # Children that never recorded a speed at all leave the parent's own value alone.
    recorded_speeds = [speed for speed in (parse_speed_value(c.speed) for c in children) if speed]
    if not recorded_speeds:
        return job.speed
    return format_speed_value(sum(recorded_speeds) / len(recorded_speeds))


# Break a parent's children down by outcome so the UI can show completion across all children
# ("8/10 done") alongside the aggregate percentage, and still surface failures on a parent
# whose overall status is 'completed'.
def summarize_children(job) -> Optional[dict]:
    children = child_jobs(job)
    if not children:
        return None

    # The buckets need not add up to 'total': a SKIPPED_STATUS child belongs to none of them.
    return {
        'total': len(children),
        'completed': sum(1 for c in children if c.status == 'completed'),
        'failed': sum(1 for c in children if c.status == 'failed'),
        'cancelled': sum(1 for c in children if c.status == 'cancelled'),
        'deleted': sum(1 for c in children if c.status == 'deleted'),
        'active': sum(1 for c in children if c.status in ACTIVE_STATUS_SET),
    }


# Render summarize_children() as a one-line label for table cells, e.g. "8/10 done - 2 failed".
def format_children_summary(job) -> Optional[str]:
    summary = summarize_children(job)
    if not summary:
        return None

    # Only non-zero outcomes are appended, so a clean playlist reads as the count alone.
    parts = [f"{summary['completed']}/{summary['total']} done"]
    if summary['failed']:
        parts.append(f"{summary['failed']} failed")
    if summary['cancelled']:
        parts.append(f"{summary['cancelled']} cancelled")
    if summary['deleted']:
        parts.append(f"{summary['deleted']} deleted")
    return ' · '.join(parts)


# =======================================================
#                      THE PAGES' WORDS
# =======================================================
# What the pages tell about a job beyond its status: the group it stands in, why it stopped in
# plain words, and when the worker tries it again. Read-only, like the status above.

# yt-dlp's error for an address it can never download, alone or after the warnings of a lookup.
# The worker never retries such a job by itself, and next_try() promises none.
UNSUPPORTED_URL_ERROR = re.compile(r'^ERROR: (?:\[[^\]]*\] )?Unsupported URL\b', re.MULTILINE)

# What the worker puts before the error of a video it has given up on (worker.retry_failed_jobs).
GAVE_UP_PREFIX = re.compile(r'^Gave up after \d+ automatic retries: ')

# What the worker puts before the error of a refresh that failed on a job that stays finished, with
# the time. Only such an error shows on a finished job: others are left from before it finished.
REFRESH_FAILED_PREFIX = re.compile(r'^Refresh failed (\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)Z: ')

# The worker's error for a refresh that could not reach the recorded file. The lookup itself worked.
LIBRARY_OUT_OF_REACH_ERROR = 'Library unavailable: the recorded file is out of reach'

# The common errors by what yt-dlp or the worker writes, each with a name for its cause. The first
# match wins, so a narrower case stands before the wider one that would also match it: YouTube
# reports a rate limit, a removal and a country block all as "Video unavailable". The causes that
# pass by themselves stand before the ones that call a channel or playlist gone. 'offline' takes
# only yt-dlp's errors about a request: a folder on a network drive that is down fails with the same
# "No route to host", and that is no missing connection to YouTube.
ERROR_CAUSES = tuple((cause, re.compile(pattern, re.I)) for cause, pattern in (
    ('limited', r'rate-limited|HTTP Error 429'),
    ('refused', r'HTTP Error 403'),
    ('offline', r'^ERROR:.*(?:unable to download|got error|urlopen error).*'
                r'(?:name resolution|name or service not known|(?:failed to|could not) resolve'
                r'|no address associated|network is unreachable|no route to host'
                r'|connection refused|(?:could not|unable to) connect|tunnel connection failed'
                r'|\btimed out)'),
    ('private', r'\bprivate video|video is private'),
    ('robot', r'not a bot'),
    ('age', r'confirm your age'),
    ('members', r'members[- ]only|join this channel'),
    ('country', r'(?:available|blocked).* in your country'),
    ('upcoming', r'(?:premieres|live event will begin) in'),
    ('private_playlist', r'playlist is private'),
    ('missing', r'(?:channel|playlist) (?:does not exist|was removed)|HTTP Error 404'),
    ('removed', r'removed by the uploader|has been removed|account .*terminated'),
    ('unavailable', r'video unavailable|video is (?:not|no longer) available'),
    ('address', r'Unsupported URL'),
    ('disk', r'No space left on device'),
    ('stalled', r'^No yt-dlp output for|made no progress'),
))

NO_CONNECTION_WORDS = 'The worker had no connection to YouTube.'

# The causes that mean YouTube refuses this connection for a while, whatever video is asked for: its
# check for bots and its rate limit. Asking again soon only prolongs either.
LIMIT_CAUSES = frozenset({'limited', 'robot'})
LIMITED_WORDS = 'YouTube limits this connection for now.'

# What a failed download says for each cause. One without words here shows its own error line.
FAILURE_REASONS = {
    'limited': LIMITED_WORDS,
    'refused': 'YouTube refused the download (error 403).',
    'offline': NO_CONNECTION_WORDS,
    'private': 'This video is private.',
    'robot': LIMITED_WORDS,
    'age': 'YouTube shows this video only after signing in.',
    'members': "This video is for the channel's members only.",
    'country': 'This video is blocked in your country.',
    'upcoming': 'This video has not started yet.',
    'removed': 'This video was removed from YouTube.',
    'unavailable': 'YouTube says this video is unavailable.',
    'address': 'This address is no video, playlist or channel.',
    'disk': 'The disk is full.',
    'stalled': 'The download stood still and was stopped.',
}

# Why a subscription's check failed, as Subscription.check_problem stores it: one of the words on the
# right or CHECK_PROBLEM_OTHER, never anything of the error itself.
CHECK_PROBLEM_LIMITED = 'limited'
CHECK_PROBLEMS = {
    'limited': CHECK_PROBLEM_LIMITED,
    'robot': CHECK_PROBLEM_LIMITED,
    'offline': 'offline',
    'private_playlist': 'private',
    'missing': 'gone',
    'removed': 'gone',
}
CHECK_PROBLEM_OTHER = 'other'

# The problems that waiting does not solve: the page shows them after the first failed check.
LASTING_CHECK_PROBLEMS = frozenset({'gone', 'private'})

# What the Subscriptions page says for each stored problem; 'gone' reads differently for a channel.
CHECK_PROBLEM_WORDS = {
    'gone': 'YouTube does not find this playlist. It was deleted or made private.',
    'private': 'This playlist is private.',
    CHECK_PROBLEM_LIMITED: f'{LIMITED_WORDS} The next check comes by itself.',
    'offline': NO_CONNECTION_WORDS,
    CHECK_PROBLEM_OTHER: "The worker's log says why.",
}
CHANNEL_GONE_WORDS = (
    'YouTube does not find this channel. It was deleted, or its address has changed.')

# Longest text failure_reason() returns; the whole error stays on the download's own page.
REASON_MAX_LENGTH = 200


# The video of `job` whose data is moving, or None: the job itself for a single video, else the
# child that downloads.
def running_video(job):
    candidates = child_jobs(job) if is_parent_request(job) else [job]
    return next((video for video in candidates if video.status == 'downloading'), None)


# The start page's group for a job of its queue: 'running' while a video of it downloads, 'waiting'
# while work is still to come, else 'stopped'. A cancel the worker has not acted on yet keeps the
# job where it was.
def queue_group(job) -> str:
    if not is_in_progress(job):
        return 'stopped'
    return 'running' if running_video(job) else 'waiting'


# The place of the running video among its parent's as (position, total), or None for a single
# video. Skipped videos are not part of the request, so neither number counts them.
def video_position(job) -> Optional[tuple[int, int]]:
    video = running_video(job)
    if video is None or video is job:
        return None
    videos = [child for child in ordered_videos(job) if child.status != SKIPPED_STATUS]
    return videos.index(video) + 1, len(videos)


# The videos of a playlist or channel by their number in it, those without one last.
def ordered_videos(job) -> list:
    return sorted(
        child_jobs(job), key=lambda v: (v.playlist_index is None, v.playlist_index or 0, v.id or 0))


# `error` as this release words it: a playlist whose videos were all skipped may hold the text of an
# earlier one, which names a button that is called something else now.
def current_error(error: Optional[str]) -> str:
    return ALL_SKIPPED_ERROR if (error or '').startswith(ALL_SKIPPED_START) else error or ''


# The lines of `error` that tell why: only its ERROR lines when it has any, since a lookup's
# warnings stand before them.
def reason_lines(error: Optional[str]) -> list[str]:
    text = GAVE_UP_PREFIX.sub('', REFRESH_FAILED_PREFIX.sub('', current_error(error).strip()))
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return [line for line in lines if line.startswith('ERROR:')] or lines


# The causes any of `lines` names, in the order of ERROR_CAUSES.
def error_causes(lines: list[str]) -> list[str]:
    return [cause for cause, pattern in ERROR_CAUSES if any(pattern.search(line) for line in lines)]


# A download's stored error in one plain sentence. An error in no known shape shows its own first
# line without yt-dlp's "[youtube] <id>:" prefix.
def failure_reason(error: Optional[str]) -> str:
    lines = reason_lines(error)
    if not lines:
        return 'No reason was recorded.'

    for cause in error_causes(lines):
        if cause in FAILURE_REASONS:
            return FAILURE_REASONS[cause]

    reason = re.sub(r'^ERROR:\s*(?:\[[^\]]*\]\s*(?:[\w-]+:\s+)?)?', '', lines[0]) or lines[0]
    if len(reason) > REASON_MAX_LENGTH:
        reason = reason[:REASON_MAX_LENGTH - 1].rstrip() + '…'
    return reason


# Whether `error` says that YouTube limits this connection, as failure_reason() would tell it.
def is_limited(error: Optional[str]) -> bool:
    causes = error_causes(reason_lines(error))
    return bool(causes) and causes[0] in LIMIT_CAUSES


# The word Subscription.check_problem stores for the `error` of a failed check.
def check_problem(error: Optional[str]) -> str:
    causes = error_causes(reason_lines(error))
    return next((CHECK_PROBLEMS[cause] for cause in causes if cause in CHECK_PROBLEMS),
                CHECK_PROBLEM_OTHER)


# The page's sentence for a stored `problem` of a 'channel' or 'playlist' subscription. A word this
# release does not know, which a later one may have stored, reads as CHECK_PROBLEM_OTHER.
def check_problem_words(problem: str, subscription_type: str) -> str:
    if problem == 'gone' and subscription_type == 'channel':
        return CHANNEL_GONE_WORDS
    return CHECK_PROBLEM_WORDS.get(problem, CHECK_PROBLEM_WORDS[CHECK_PROBLEM_OTHER])


# Why a failed job stopped. A playlist or channel says how many of its videos failed, names a
# single one, and adds the reason when they share it.
def stopped_reason(job) -> str:
    videos = [child for child in child_jobs(job) if child.status != SKIPPED_STATUS]
    failed = [video for video in videos if video.status == 'failed']
    if not failed:
        return failure_reason(job.error)

    text = f'{len(failed)} of {len(videos)} videos failed'
    if len(failed) == 1 and failed[0].title:
        text += f', “{failed[0].title}”'
    reasons = {failure_reason(video.error) for video in failed}
    if len(reasons) > 1:
        return f'{text}, for different reasons.'
    return f'{text}. {reasons.pop()}'


# Whether a failed job stopped only because YouTube limits this connection, so that a try by hand a
# few hours later is worth it. Of a playlist or channel, every failed video did.
def stopped_by_limit(job) -> bool:
    failed = [child for child in child_jobs(job) if child.status == 'failed'] or [job]
    return all(row.status == 'failed' and is_limited(row.error) for row in failed)


# `error` as stored on a finished job whose refresh failed at `moment`.
def refresh_failed_error(error: Optional[str], moment: datetime) -> str:
    stamp = normalize_datetime(moment).strftime('%Y-%m-%dT%H:%M:%S')
    return f'Refresh failed {stamp}Z: {REFRESH_FAILED_PREFIX.sub("", error or "")}'


# When the last refresh of this finished row failed, or None when none did.
def refresh_failed_at(job) -> Optional[datetime]:
    marked = REFRESH_FAILED_PREFIX.match(job.error or '')
    if job.status != 'completed' or not marked:
        return None
    return normalize_datetime(datetime.fromisoformat(marked.group(1)))


# What a page says on a finished job whose last refresh failed: what could not be refreshed, when,
# and why in plain words.
class RefreshProblem(NamedTuple):
    what: str
    at: datetime
    why: str


# The refresh problem of a finished job, or None. A playlist or channel whose own lookup worked tells
# of its videos instead, with the latest time.
def refresh_problem(job) -> Optional[RefreshProblem]:
    if compute_effective_status(job) != 'completed':
        return None

    def why(errors) -> str:
        reasons = {failure_reason(error) for error in errors}
        if len(reasons) > 1:
            return 'The reasons differ.'
        # No automatic try follows a failed refresh, so the page says when a click is worth it.
        wait = ' Try again in a few hours.' if reasons == {LIMITED_WORDS} else ''
        return reasons.pop() + wait

    at = refresh_failed_at(job)
    if at:
        return RefreshProblem('The details', at, why([job.error]))
    videos = [child for child in child_jobs(job) if child.status != SKIPPED_STATUS]
    marked = [video for video in videos if refresh_failed_at(video)]
    if not marked:
        return None
    count = 'all' if len(marked) == len(videos) else f'{len(marked)} of'
    return RefreshProblem(
        f'The details of {count} {len(videos)} videos' if len(videos) > 1 else 'The details',
        max(refresh_failed_at(video) for video in marked), why([video.error for video in marked]))


# The stored error as the job's own page shows it beside the plain words, or None. An error outlives
# the retry that cleared it, so only that of a stopped job or of a failed refresh counts.
def original_message(job) -> Optional[str]:
    status = compute_effective_status(job)
    if status in FAILED_OR_CANCELLED or (status == 'completed' and refresh_failed_at(job)):
        return REFRESH_FAILED_PREFIX.sub('', current_error(job.error)) or None
    return None


# The worker's next automatic retry: the earliest time (None: at its next pass, which waits for a
# running download to end) and which of the MAX_AUTO_RETRIES it is (None when more than one video waits).
class NextTry(NamedTuple):
    at: Optional[datetime]
    number: Optional[int]


# When worker.retry_failed_jobs tries `job` again by itself, or None when it does not. A single video
# of a playlist or channel is asked about with its `parent`: the worker leaves all of a cancelled one.
def next_try(job, now: Optional[datetime] = None, parent=None) -> Optional[NextTry]:
    now = now or utcnow()
    if parent is not None and (parent.cancel_requested or parent.status == 'cancelled'):
        return None
    if job.cancel_requested or job.status == 'cancelled':
        return None

    # Only a playlist or channel is asked for children: on one of its videos they are not loaded.
    children = child_jobs(job) if is_parent_request(job) else []
    if children:
        tries = [found for found in (next_try(child, now) for child in children) if found]
        if len(tries) < 2:
            return tries[0] if tries else None
        times = [found.at for found in tries]
        return NextTry(None if None in times else min(times), None)

    if job.status != 'failed' or UNSUPPORTED_URL_ERROR.search(job.error or ''):
        return None
    attempts = job.auto_retry_attempts or 0
    if attempts >= MAX_AUTO_RETRIES:
        return None
    due = normalize_datetime(job.next_auto_retry_at)
    return NextTry(due if due and due > now else None, attempts + 1)


# =======================================================
#                  RETRY AND ADOPTION
# =======================================================
# Putting a stopped job back to work. The app's buttons and the worker's auto-retry both land here,
# so a retry means the same thing whichever side asked for it.

# Adopt a file already sitting on disk (staging or library), found by its recorded name or its
# '[<id>]' tag, as a completed download rather than fetching it again. Shared by the app's Retry
# button and the worker's auto-retry so the shortcut cannot exist on one side only.
def adopt_existing_download(job) -> bool:
    # A playlist/channel row owns no media file of its own: anything a lookup found for it would
    # be one video's file, and adopting it would complete the whole request.
    if is_parent_request(job):
        return False

    found_path = find_existing_media(job, search_paths=SEARCH_PATHS)
    if not found_path:
        return False

    # The row is pointed at the file where it already sits: nothing is copied or moved, so a file
    # the organizer has filed into the library is adopted in place.
    job.status = 'completed'
    job.completed_at = utcnow()
    job.filename = str(found_path)
    info_path = found_path.with_name(found_path.stem + '.info.json')
    if info_path.exists():
        job.metadata_file = str(info_path)
    return True


# Apply update_fn to a parent's children, then to the parent itself only if at least one child
# actually changed, so a parent with nothing left needing the update is not forced anyway. A
# plain video just gets update_fn applied directly.
def apply_status_update_to_hierarchy(job, update_fn: Callable[[object], bool]) -> bool:
    children = child_jobs(job)
    if job.parent_id is None and children:
        any_updated = False
        for child in children:
            if update_fn(child):
                any_updated = True
        if any_updated:
            update_fn(job)
        return any_updated
    return update_fn(job)


# Give `job` its full automatic-retry count back, because a person asked for it again: the
# worker's schedule then starts over. Only sets the fields; the caller commits.
def restart_auto_retry(job) -> None:
    job.auto_retry_attempts = 0
    job.next_auto_retry_at = None


# Reset one job so the worker picks it up again, if its status is in allowed_statuses: the Retry
# button passes failed and cancelled, auto-retry only {'failed'} so it never overrides a cancel.
# A file already on disk routes to 'redownload' and is reused, since the metadata may be what
# failed. It is found by recorded name or '[<id>]' tag, or with search_library=False by one stat.
def reset_job_for_retry(
    job, allowed_statuses=FAILED_OR_CANCELLED, search_library: bool = True,
) -> bool:
    if job.status not in allowed_statuses:
        return False

    job.cancel_requested = False
    job.error = None
    job.progress = None
    job.speed = None
    job.completed_at = None

    # Parents are excluded for the same reason as in adopt_existing_download(): a video's file
    # found for one would send a playlist for a metadata refresh instead of re-expanding it.
    lookup = find_existing_media if search_library else find_recorded_media
    if not is_parent_request(job) and lookup(job, search_paths=SEARCH_PATHS):
        job.status = 'redownload'
        return True

    job.status = 'queued'
    job.organized_at = None
    return True
