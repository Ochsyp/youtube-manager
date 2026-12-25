# -------------------------------------------------------
# Start page tests
#
# What the start page tells about each download: its group, why it stopped in plain words, when the
# worker tries again, and which video of a playlist runs. Then the page itself: every state offers
# its actions, a refused address comes back into the field, and what just finished is listed.
# -------------------------------------------------------

import html
import re
from datetime import datetime, timedelta

import pytest

from youtube_manager.app import KIND_PATTERNS, detect_youtube_type
from youtube_manager.database import Channel, Download, utcnow
from youtube_manager.jobstate import (
    ALL_SKIPPED_ERROR,
    MAX_AUTO_RETRIES,
    NextTry,
    failure_reason,
    next_try,
    original_message,
    queue_group,
    running_video,
    stopped_reason,
    video_position,
)

VIDEO_ID = 'exampleVid1'
FORBIDDEN = 'ERROR: unable to download video data: HTTP Error 403: Forbidden'
REFUSED = 'YouTube refused the download (error 403).'
LIMITED = 'YouTube limits this connection for now.'
PRIVATE = 'ERROR: [youtube] aaaaaaaaaaa: Private video. Sign in if you have been granted access'


# A transient row, as the worker would have stored it.
def row(status='queued', request_type='video', children=(), **fields) -> Download:
    values = {'cancel_requested': False, 'auto_retry_attempts': 0} | fields
    return Download(status=status, request_type=request_type, children=list(children), **values)


# The visible text of `page`, tags dropped and white space folded, to compare sentences.
def visible(page: str) -> str:
    body = re.sub(r'<(script|style)\b.*?</\1>', ' ', page, flags=re.DOTALL)
    return ' '.join(html.unescape(re.sub(r'<[^>]+>', ' ', body)).split())


# =======================================================
#                  GROUPS AND PROGRESS
# =======================================================

# Data moving is "running", work still to come is "waiting", and the rest has stopped. A cancel the
# worker has not acted on stays where the job was, so a click does not make it jump.
@pytest.mark.parametrize(('job', 'group'), [
    (row('downloading'), 'running'),
    (row('downloading', cancel_requested=True), 'running'),
    (row('queued'), 'waiting'),
    (row('metadata'), 'waiting'),
    (row('metadata', cancel_requested=True), 'waiting'),
    (row('expanding', 'playlist'), 'waiting'),
    (row('redownload'), 'waiting'),
    (row('failed'), 'stopped'),
    (row('cancelled'), 'stopped'),
    (row('queued', 'playlist', [row('downloading'), row('queued')]), 'running'),
    (row('downloading', 'playlist', [row('completed'), row('queued')]), 'waiting'),
    (row('downloading', 'playlist', [row('completed'), row('failed')]), 'stopped'),
])
def test_queue_group(job, group):
    assert queue_group(job) == group


# A playlist shows the video that runs and its place in the playlist; a single video is itself.
def test_running_video_and_its_position():
    videos = [row('queued', playlist_index=3), row('completed', playlist_index=1),
              row('downloading', playlist_index=2), row('skipped', playlist_index=4)]
    playlist = row('downloading', 'playlist', videos)
    single = row('downloading')

    assert running_video(playlist) is videos[2]
    assert video_position(playlist) == (2, 3)
    assert running_video(single) is single
    assert video_position(single) is None


# =======================================================
#                    WHY IT STOPPED
# =======================================================

# The common errors in plain words, whichever prefix yt-dlp or the worker put before them.
@pytest.mark.parametrize(('error', 'reason'), [
    (FORBIDDEN, REFUSED),
    (f'Gave up after 8 automatic retries: {FORBIDDEN}', REFUSED),
    (PRIVATE, 'This video is private.'),
    ('ERROR: [youtube] a: Video unavailable. This video has been removed by the uploader',
     'This video was removed from YouTube.'),
    ('ERROR: [youtube] a: Video unavailable. The uploader has not made this video available in '
     'your country', 'This video is blocked in your country.'),
    ('ERROR: [youtube] a: Video unavailable', 'YouTube says this video is unavailable.'),
    ('ERROR: [youtube] a: Sign in to confirm you’re not a bot. Use --cookies',
     LIMITED),
    ('ERROR: [youtube] a: Sign in to confirm your age. This video may be inappropriate',
     'YouTube shows this video only after signing in.'),
    ("ERROR: [youtube] a: Video unavailable. This content isn't available, try again later. The "
     'current session has been rate-limited by YouTube for up to an hour',
     LIMITED),
    ('ERROR: unable to download webpage: HTTP Error 429: Too Many Requests',
     LIMITED),
    ('ERROR: Unsupported URL: https://www.youtube.com/feed/library',
     'This address is no video, playlist or channel.'),
    ('ERROR: unable to write data: [Errno 28] No space left on device', 'The disk is full.'),
    ('No yt-dlp output for 600s', 'The download stood still and was stopped.'),
    ('ERROR: unable to download video data: <urlopen error [Errno -3] Temporary failure in name '
     'resolution>', 'The worker had no connection to YouTube.'),
    # A network drive that is down is no missing connection to YouTube.
    ("ERROR: unable to open for writing: [Errno 113] No route to host: 'x.part'",
     "unable to open for writing: [Errno 113] No route to host: 'x.part'"),
    ('ERROR: unable to write data: [Errno 110] Connection timed out',
     'unable to write data: [Errno 110] Connection timed out'),
    ("[Errno 110] Connection timed out: 'Example'", "[Errno 110] Connection timed out: 'Example'"),
    (ALL_SKIPPED_ERROR, ALL_SKIPPED_ERROR),
    # As releases 1.0.3 to 1.2 and 1.3 to 1.5 stored it, with the names the button had then.
    ('Every video was skipped, so nothing was downloaded; Redownload (Fetch Metadata for All '
     'Children) fetches them', ALL_SKIPPED_ERROR),
    ('Every video was skipped, so nothing was downloaded. "Refresh details of all videos" on this '
     "download's page fetches them.", ALL_SKIPPED_ERROR),
    (None, 'No reason was recorded.'),
    ('  ', 'No reason was recorded.'),
])
def test_failure_reason(error, reason):
    assert failure_reason(error) == reason


# Any other error shows its ERROR line without yt-dlp's prefixes, or its first line, and never a
# screenful. A warning before the error does not decide the reason.
def test_failure_reason_falls_back_to_the_error_line():
    text = 'WARNING: HTTP Error 403 on a fragment\nERROR: [youtube] a: Something new broke\ntrace'
    assert failure_reason(text) == 'Something new broke'
    assert failure_reason('Library unavailable: no disk\nmore') == 'Library unavailable: no disk'
    long = failure_reason('ERROR: ' + 'x' * 1000)
    assert len(long) <= 200 and long.endswith('…')


# The original message beside the plain words does not name a button of an earlier release either.
def test_original_message_names_the_button_of_today():
    old = 'Every video was skipped, so nothing was downloaded. "Refresh details of all videos" ...'
    assert original_message(row('failed', 'playlist', error=old)) == ALL_SKIPPED_ERROR
    assert original_message(row('failed', error=FORBIDDEN)) == FORBIDDEN
    assert original_message(row('failed')) is None


# A playlist says how many videos failed, names a single one, and adds the reason they share.
def test_stopped_reason_of_a_playlist():
    done, failed = row('completed'), row('failed', title='Week 4: steam', error=FORBIDDEN)
    assert stopped_reason(row('failed', 'playlist', [done, failed])) == (
        f'1 of 2 videos failed, “Week 4: steam”. {REFUSED}')

    same = [row('failed', error=FORBIDDEN), row('failed', error=FORBIDDEN), done]
    assert stopped_reason(row('failed', 'playlist', same)) == f'2 of 3 videos failed. {REFUSED}'

    mixed = [row('failed', error=FORBIDDEN), row('failed', error=PRIVATE)]
    assert stopped_reason(row('failed', 'playlist', mixed)) == (
        '2 of 2 videos failed, for different reasons.')

    assert stopped_reason(row('failed', 'playlist', error='No videos found')) == 'No videos found'
    assert stopped_reason(row('failed', error=PRIVATE)) == 'This video is private.'


# =======================================================
#                     THE NEXT TRY
# =======================================================

# The worker's schedule as retry_failed_jobs runs it: at the stored time, or soon when there is
# none or it has passed, and never for what it leaves alone.
def test_next_try_follows_the_workers_schedule():
    now = utcnow()
    later, past = now + timedelta(minutes=38), now - timedelta(minutes=1)

    assert next_try(row('failed', auto_retry_attempts=3, next_auto_retry_at=later), now) == (
        NextTry(later, 4))
    assert next_try(row('failed'), now) == NextTry(None, 1)
    assert next_try(row('failed', auto_retry_attempts=3, next_auto_retry_at=past), now) == (
        NextTry(None, 4))

    spent = row('failed', auto_retry_attempts=MAX_AUTO_RETRIES, next_auto_retry_at=later)
    unsupported = row('failed', error='ERROR: Unsupported URL: https://www.youtube.com/feed/x')
    for job in (spent, unsupported, row('cancelled'), row('queued'),
                row('failed', cancel_requested=True)):
        assert next_try(job, now) is None


# A playlist is tried again when its first failed video is; the count is a video's, so it shows for
# one failed video only. A cancelled playlist is left alone.
def test_next_try_of_a_playlist():
    now = utcnow()
    soon, later = now + timedelta(minutes=5), now + timedelta(minutes=40)
    first = row('failed', auto_retry_attempts=1, next_auto_retry_at=soon)
    second = row('failed', auto_retry_attempts=2, next_auto_retry_at=later)

    assert next_try(row('failed', 'playlist', [first, row('completed')]), now) == NextTry(soon, 2)
    assert next_try(row('failed', 'playlist', [second, first]), now) == NextTry(soon, None)
    assert next_try(row('cancelled', 'playlist', [first]), now) is None
    # Without videos it has a count of its own.
    assert next_try(row('failed', 'playlist'), now) == NextTry(None, 1)
    alone = row('failed', 'playlist', auto_retry_attempts=3, next_auto_retry_at=later)
    assert next_try(alone, now) == NextTry(later, 4)


# A stored time read back from SQLite has lost its offset and still compares.
def test_next_try_reads_a_naive_time_as_utc():
    now = utcnow()
    later = now + timedelta(minutes=5)
    job = row('failed', next_auto_retry_at=later.replace(tzinfo=None))
    assert next_try(job, now) == NextTry(later, 1)


# =======================================================
#                 PICKING THE KIND
# =======================================================

# The patterns the page's script picks the kind by agree with the server's own check, which has the
# last word. The first match wins, in Python as in the browser.
@pytest.mark.parametrize('url', [
    f'https://www.youtube.com/watch?v={VIDEO_ID}',
    f'youtube.com/watch?v={VIDEO_ID}&list=PLexample',
    f'https://m.youtube.com/watch?list=PLexample&v={VIDEO_ID}',
    f'https://youtu.be/{VIDEO_ID}?si=x',
    f'https://www.youtube.com/shorts/{VIDEO_ID}',
    f'https://www.youtube.com/live/{VIDEO_ID}?feature=share',
    f'https://www.youtube-nocookie.com/embed/{VIDEO_ID}',
    'https://www.youtube.com/embed/videoseries?list=PLexample',
    'https://www.youtube.com/playlist?list=PLexample',
    'https://music.youtube.com/playlist?list=PLexample',
    'https://www.youtube.com/@example',
    'https://www.youtube.com/@example/videos',
    'https://www.youtube.com/channel/UCexample',
    'https://www.youtube.com/c/example',
    'https://www.youtube.com/user/example',
    'https://www.youtube.com/feed/subscriptions',
    'https://www.youtube.com/',
    f'https://example.com/watch?v={VIDEO_ID}',
    f'https://notyoutube.com/watch?v={VIDEO_ID}',
    'words',
])
def test_kind_patterns_agree_with_the_server(url):
    picked = next((kind for kind, pattern in KIND_PATTERNS if re.search(pattern, url, re.I)), None)
    assert picked == detect_youtube_type(url)


# =======================================================
#                       THE PAGE
# =======================================================

# Each group appears only with something in it, and an empty queue says what to do instead.
def test_empty_start_page_says_what_to_do(client):
    text = visible(client.get('/').text)
    assert 'Nothing is downloading' in text
    for heading in ('Waiting', 'Did not finish', 'Recently finished'):
        assert heading not in text


# A failure tells its reason, the next try and the way out, on the page and in the polled fragment.
def test_failure_shows_reason_and_next_try(client, make_job):
    job = make_job(title='Glue-up', status='failed', error=FORBIDDEN, auto_retry_attempts=3,
                   next_auto_retry_at=utcnow() + timedelta(minutes=38))

    for path in ('/', '/api/queue/section'):
        page = client.get(path).text
        text = visible(page)
        assert REFUSED in text
        assert re.search(rf'Tries again after .+, try 4 of {MAX_AUTO_RETRIES}', text)
        assert f'action="/retry/{job.id}"' in page
        assert f'action="/job/{job.id}/delete"' in page


# A failure the worker has given up on says so instead of promising another try.
def test_given_up_failure_promises_no_try(client, make_job):
    make_job(status='failed', error=FORBIDDEN, auto_retry_attempts=MAX_AUTO_RETRIES)
    text = visible(client.get('/').text)
    assert 'Tries again' not in text
    assert 'It is not tried again by itself.' in text


# A failed playlist names its failed video and the time of its next try, and offers both ways out.
def test_failed_playlist_on_the_page(client, make_job):
    parent = make_job(url='https://www.youtube.com/playlist?list=PLexample', title='Bread',
                      request_type='playlist', status='failed')
    make_job(parent_id=parent.id, playlist_index=1, status='completed', filename='/x/1.mp4')
    make_job(parent_id=parent.id, playlist_index=2, status='failed', title='Week 4: steam',
             error=FORBIDDEN, next_auto_retry_at=utcnow() + timedelta(minutes=5))

    page = client.get('/').text
    text = visible(page)

    assert f'1 of 2 videos failed, “Week 4: steam”. {REFUSED}' in text
    assert re.search(r'Tries again after .+, try 1 of 8', text)
    assert f'action="/retry/{parent.id}"' in page
    assert 'Delete files' in text


# The running panel: the playlist's current video with its own progress, and Retry for what failed
# meanwhile, which today's rows offer too.
def test_running_playlist_shows_the_current_video(client, make_job):
    parent = make_job(url='https://www.youtube.com/playlist?list=PLexample', title='Hand tools',
                      request_type='playlist', status='downloading')
    for index, fields in enumerate([
        {'status': 'completed', 'title': 'First'},
        {'status': 'failed', 'title': 'Second', 'error': FORBIDDEN},
        {'status': 'downloading', 'title': 'Fitting a tenon', 'progress': '62.5%',
         'speed': '11.40MiB/s'},
        {'status': 'queued', 'title': 'Fourth'},
    ], start=1):
        make_job(parent_id=parent.id, playlist_index=index, youtube_id=f'aaaaaaaaaa{index}',
                 **fields)

    page = client.get('/').text
    text = visible(page)

    assert 'aria-valuenow="62"' in page
    assert 'Fitting a tenon Video 3 of 4 in Hand tools' in text
    assert '11.4 MiB/s 1 done 1 failed 1 waiting' in text
    assert f'action="/cancel/{parent.id}"' in page and f'action="/retry/{parent.id}"' in page


# A download that has not reported a percentage yet has a bar without a value, not 0 %.
def test_running_without_progress(client, make_job):
    make_job(title='Just begun', status='downloading')
    page = client.get('/').text
    assert 'aria-valuenow' not in page
    assert 'Starting' in visible(page)


# Every waiting state in words, each with its Cancel; "Cancel all" asks first.
def test_waiting_states(client, make_job):
    jobs = [make_job(status=status, request_type=kind, title=status) for status, kind in (
        ('queued', 'video'), ('metadata', 'video'), ('expanding', 'channel'))]
    page = client.get('/').text
    text = visible(page)

    for words in ('Waiting', 'Looking up the details', 'Listing its videos'):
        assert words in text
    for job in jobs:
        assert f'action="/cancel/{job.id}"' in page
    form = re.search(r'<form action="/cancel-all"[^>]*>', page)
    assert form and 'confirm(' in form[0]


# What finished in the last 24 hours is listed, newest first and at most five; History has the rest.
def test_just_finished(client, db, make_job):
    now = utcnow()
    make_job(status='completed', title='Yesterday morning', completed_at=now - timedelta(hours=30))
    for hour in range(1, 8):
        make_job(status='completed', title=f'Done {hour}', completed_at=now - timedelta(hours=hour))
    parent = make_job(status='completed', request_type='playlist', title='A playlist',
                      completed_at=now - timedelta(minutes=5))
    make_job(status='completed', title='One of its videos', parent_id=parent.id, completed_at=now)

    text = visible(client.get('/').text)

    assert re.findall(r'A playlist|Done \d|Yesterday morning|One of its videos', text) == [
        'A playlist', 'Done 1', 'Done 2', 'Done 3', 'Done 4']


# A refresh replaces the lists, and app.js finds the control the keyboard was on by its id again.
def test_every_control_of_the_lists_has_its_own_id(client, make_job):
    empty = client.get('/api/queue/section').text
    parent = make_job(url='https://www.youtube.com/playlist?list=PLexample', title='Hand tools',
                      request_type='playlist', status='downloading')
    make_job(parent_id=parent.id, status='downloading', title='First')
    make_job(parent_id=parent.id, status='failed', title='Second', error=FORBIDDEN)
    for status in ('queued', 'failed', 'cancelled'):
        make_job(status=status, title=status)
    make_job(status='completed', title='Done', completed_at=utcnow())

    for page in (empty, client.get('/api/queue/section').text):
        controls = re.findall(r'<(?:a|button|input|summary)\b[^>]*>', page)
        ids = [found and found[1] for found in (re.search(r'\bid="([^"]+)"', c) for c in controls)]
        assert controls and all(ids), [c for c, name in zip(controls, ids) if not name]
        assert len(set(ids)) == len(ids)


# A cancelled refresh of an old download says when it was cancelled, not when the video finished.
def test_cancelled_row_shows_the_time_of_the_cancel(client, make_job):
    make_job(status='cancelled', title='Refreshed', completed_at=utcnow() - timedelta(days=90))
    shown = re.search(r'Cancelled <time datetime="([^"]+)"', client.get('/').text)[1]
    assert utcnow() - datetime.fromisoformat(shown) < timedelta(minutes=1)


# The retry pass runs between downloads, so a failure that is due promises no time.
def test_due_failure_is_tried_again_soon(client, make_job):
    make_job(status='failed', title='Due', error=FORBIDDEN)
    assert 'Tries again soon, try 1 of 8' in visible(client.get('/').text)


# Titles and channel names come from YouTube, so none may end the markup it stands in.
def test_hostile_title_is_escaped(client, db, make_job):
    hostile = '"><script>alert(1)</script>'
    with db() as session:
        channel = Channel(name=hostile, url='https://www.youtube.com/channel/UCexample')
        session.add(channel)
        session.commit()
        channel_id = channel.id
    for status in ('downloading', 'queued', 'failed'):
        make_job(status=status, title=hostile, channel_id=channel_id, error=f'ERROR: {hostile}')
    assert '<script>alert(1)' not in client.get('/').text


# =======================================================
#                 MESSAGES AND REFUSALS
# =======================================================

# A refused address stays in the field with its kind and the reason beside it, once: a reload shows
# the empty form again. Quotes, tags and letters outside Latin-1 come back as they were typed.
@pytest.mark.parametrize('typed', [
    'https://example.com/video',
    '"><script>alert(1)</script>',
    'https://example.com/ü/видео?a=b;c="d"',
])
def test_refused_address_comes_back(client, typed):
    page = client.post('/add', data={'url': typed, 'request_type': 'playlist'}).text

    field = re.search(r'<input id="url"[^>]*>', page)[0]
    assert html.unescape(re.search(r'value="([^"]*)"', field)[1]) == typed
    assert 'aria-invalid="true"' in field
    assert re.search(r'<p[^>]*role="alert"[^>]*>\s*This is not a YouTube address', page)
    assert re.search(r'value="playlist"[^>]*checked', page)
    assert '<script>alert(1)' not in page

    again = client.get('/').text
    assert 'aria-invalid' not in again and 'This is not a YouTube address' not in again


# An address too long for a cookie is dropped rather than losing the message with it.
def test_overlong_refused_address_keeps_the_message(client):
    page = client.post('/add', data={'url': 'x' * 5000, 'request_type': 'video'}).text
    assert 'This is not a YouTube address' in page
    assert 'xxxxx' not in page


# A success and a refusal look different, on every page that shows messages.
def test_messages_know_a_refusal(client, make_job):
    good = client.post('/add', data={
        'url': f'https://youtu.be/{VIDEO_ID}', 'request_type': 'video'}).text
    assert re.search(r'id="flash-message" class="notice"[^>]*>', good)

    bad = client.post('/subscriptions/999/toggle-enabled').text
    assert re.search(r'id="flash-message" class="notice refused"[^>]*>', bad)


# The cookie comes from the browser, so one that this release did not write is ignored.
@pytest.mark.parametrize('value', ['Video queued.', '%7B', '%5B1%5D', '%22x%22', '%7B%22a%22%3A1%7D'])
def test_foreign_flash_cookie_is_ignored(client, value):
    client.cookies.set('flash_message', value)
    response = client.get('/')
    assert response.status_code == 200
    assert 'id="flash-message"' not in response.text
