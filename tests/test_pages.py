# -------------------------------------------------------
# Subscriptions, history, download and log page tests
#
# What the pages beside the start page tell: every state of a subscription in words, a history entry
# with its outcome, a download's verdict with its actions, and its log. Every control has an id of
# its own where the page refreshes itself, and nothing a name holds can end the markup around it.
# -------------------------------------------------------

import html
import re
from datetime import timedelta

import pytest

from youtube_manager import worker
from youtube_manager.app import HISTORY_PAGE_SIZE, subscription_rows
from youtube_manager.database import Channel, Playlist, Subscription, check_waits, utcnow
from youtube_manager.jobstate import MAX_AUTO_RETRIES, SUBSCRIPTION_CHECK_INTERVAL_SECONDS

FORBIDDEN = 'ERROR: unable to download video data: HTTP Error 403: Forbidden'
REFUSED = 'YouTube refused the download (error 403).'
HOSTILE = '"\'><script>alert(1)</script> & co'
CHANNEL = 'https://www.youtube.com/@example'
PLAYLIST = 'https://www.youtube.com/playlist?list=PLexample'


# The visible text of `page`, tags dropped and white space folded, to compare sentences.
def visible(page: str) -> str:
    body = re.sub(r'<(script|style)\b.*?</\1>', ' ', page, flags=re.DOTALL)
    return ' '.join(html.unescape(re.sub(r'<[^>]+>', ' ', body)).split())


# Insert one subscription, resolved to a channel or playlist called `name` when one is given;
# returns its id.
def subscribe(db, name=None, kind='channel', **fields) -> int:
    values = {'url': CHANNEL if kind == 'channel' else PLAYLIST, 'subscription_type': kind,
              'enabled': True, 'backfill_existing': True} | fields
    with db() as session:
        if name:
            key = str(session.query(Channel).count())
            channel = Channel(youtube_id=f'UC{key}', name=name if kind == 'channel' else 'Its channel',
                              url=f'https://www.youtube.com/channel/UC{key}')
            session.add(channel)
            session.flush()
            values['channel_id'] = channel.id
            if kind == 'playlist':
                playlist = Playlist(youtube_id=f'PL{key}', title=name, channel_id=channel.id)
                session.add(playlist)
                session.flush()
                values['playlist_id'] = playlist.id
        sub = Subscription(**values)
        session.add(sub)
        session.commit()
        return sub.id


# The addresses of the forms in `page`.
def actions(page: str) -> set[str]:
    return set(re.findall(r'<form [^>]*?action="([^"]+)"', page))


# =======================================================
#                      SUBSCRIPTIONS
# =======================================================

GONE = 'YouTube does not find this channel. It was deleted, or its address has changed.'
LIMITED = 'YouTube limits this connection for now. The next check comes by itself.'
WAITS = 'A check waits for a running download.'


# Each state in words: checked, still to come, no answer for hours, asked for its older videos, and
# off. Only one that is overdue is marked as a problem.
@pytest.mark.parametrize(('name', 'fields', 'text', 'problem'), [
    ('Known', {'last_checked': timedelta(minutes=20)}, 'Checked ', False),
    (None, {}, 'First check still to come', False),
    ('Known', {'backfill_existing': False}, 'First check still to come', False),
    ('Known', {}, 'Older videos come with the next check', False),
    ('Known', {'last_checked': timedelta(hours=3)}, 'No successful check since ', True),
    (None, {'created_at': timedelta(hours=3)}, 'No successful check yet, added ', True),
    ('Known', {'last_checked': timedelta(days=9), 'enabled': False}, 'Off. Last checked ', False),
    (None, {'created_at': timedelta(days=9), 'enabled': False}, 'Off. Never checked', False),
    # Checked before: asking for the older videos emptied the time of its last check.
    ('Known', {'enabled': False}, 'Off · Older videos too', False),
])
def test_subscription_states(client, db, name, fields, text, problem):
    now = utcnow()
    subscribe(db, name, **{key: now - value if isinstance(value, timedelta) else value
                           for key, value in fields.items()})
    page = client.get('/subscriptions').text

    assert text in visible(page)
    assert ('class="why"' in page) == problem
    # Why a check can be late is said once, and only when one is late without a reason of its own. The
    # page never sends anyone to the log for a check that did not fail.
    assert (WAITS in visible(page)) == problem
    assert "worker's log" not in page


# The reason of a failed check: gone and private show at once, another problem only when no check has
# worked for two hours, or at once when there is no last check to count from. Off shows none.
@pytest.mark.parametrize(('name', 'fields', 'shown', 'hidden'), [
    ('Known', {'check_problem': 'gone', 'last_checked': timedelta(minutes=40)},
     r'No successful check since [^.]*\. ' + re.escape(GONE), 'Checked'),
    (None, {'check_problem': 'gone'}, r'The last check failed\. ' + re.escape(GONE), 'still to come'),
    ('List', {'check_problem': 'gone', 'kind': 'playlist'},
     r'The last check failed\. YouTube does not find this playlist\. It was deleted or made private\.',
     'channel'),
    ('List', {'check_problem': 'private', 'kind': 'playlist', 'last_checked': timedelta(minutes=40)},
     r'No successful check since [^.]*\. This playlist is private\.', 'Checked'),
    ('Known', {'check_problem': 'limited', 'last_checked': timedelta(minutes=40)}, 'Checked ', LIMITED),
    (None, {'check_problem': 'limited'}, 'No successful check yet · Older videos too', LIMITED),
    ('Known', {'check_problem': 'limited', 'last_checked': timedelta(hours=3)},
     r'No successful check since [^.]*\. ' + re.escape(LIMITED), 'Checked'),
    (None, {'check_problem': 'offline', 'created_at': timedelta(hours=3)},
     r'No successful check yet, added [^.]*\. The worker had no connection to YouTube\.', LIMITED),
    ('Known', {'check_problem': 'limited'}, 'Older videos come with the next check', LIMITED),
    ('Known', {'check_problem': 'limited', 'backfill_existing': False},
     'No successful check yet · New videos only', LIMITED),
    ('Known', {'check_problem': 'limited', 'created_at': timedelta(hours=3)},
     r'The last check failed\. ' + re.escape(LIMITED) + ' Older videos come with the next check',
     'still to come'),
    ('Known', {'check_problem': 'other', 'last_checked': timedelta(hours=3)},
     r"No successful check since [^.]*\. The worker's log says why\.", LIMITED),
    # Stored by a later release that knows more problems.
    ('Known', {'check_problem': 'unheard-of', 'last_checked': timedelta(hours=3)},
     r"No successful check since [^.]*\. The worker's log says why\.", 'unheard-of'),
    ('Known', {'check_problem': 'gone', 'last_checked': timedelta(days=9), 'enabled': False},
     'Off. Last checked ', 'YouTube does not find'),
    (None, {'check_problem': 'gone', 'enabled': False}, 'Off · Older videos too', 'Never checked'),
])
def test_reason_of_a_failed_check(client, db, name, fields, shown, hidden):
    now = utcnow()
    subscribe(db, name, **{key: now - value if isinstance(value, timedelta) else value
                           for key, value in fields.items()})
    page = client.get('/subscriptions').text
    rows = visible(page[page.index('<ul class="rows">'):])

    assert re.search(shown, rows)
    assert hidden not in rows
    # The reason stands in for the general line about late checks.
    assert WAITS not in visible(page)


# One whose check fails keeps the actions its state allows: asked for its older videos already, it is
# not asked again, and one that is gone but was checked before still offers them.
def test_actions_beside_a_reason(client, db):
    asked = subscribe(db, 'Asked', check_problem='gone')
    checked = subscribe(db, 'Checked', url=CHANNEL + '2', check_problem='gone', last_checked=utcnow())
    offered = actions(client.get('/subscriptions').text)

    assert [sub for sub in (asked, checked)
            if f'/subscriptions/{sub}/backfill-now' in offered] == [checked]


# Switching one off keeps its stored reason out of sight; switching it on forgets it, since only the
# next check can tell whether it still holds.
def test_switching_on_forgets_the_reason(client, db):
    sub_id = subscribe(db, 'Known', check_problem='gone', last_checked=utcnow())

    assert GONE in visible(client.get('/subscriptions').text)
    assert GONE not in visible(client.post(f'/subscriptions/{sub_id}/toggle-enabled').text)
    assert GONE not in visible(client.post(f'/subscriptions/{sub_id}/toggle-enabled').text)
    with db() as session:
        assert session.get(Subscription, sub_id).check_problem is None


# One that was off for long has no recent check to show when it is switched on. The page says that its
# next one is still to come, beside the time of the last.
def test_switched_on_after_long_says_the_check_is_to_come(client, db):
    sub_id = subscribe(db, 'Known', last_checked=utcnow() - timedelta(days=21), enabled=False)

    page = visible(client.post(f'/subscriptions/{sub_id}/toggle-enabled').text)

    assert 'Switched on. Its next check is still to come. Checks run every 30 minutes' in page
    assert 'One just switched on waits for its next check.' in page


# "Check now" is offered for a subscription that is on, first in its menu, and gone while a request
# waits. The row says when the check starts, and marks itself for app.js to follow.
@pytest.mark.parametrize(('waited', 'status', 'words'), [
    (timedelta(0), None, 'It starts in a moment.'),
    (timedelta(0), 'queued', 'It starts in a moment.'),
    (timedelta(hours=1), 'downloading', 'It starts after the running download.'),
    (timedelta(minutes=3), None, 'It starts when the worker is free.'),
])
def test_requested_check_on_the_page(client, db, make_job, waited, status, words):
    sub_id = subscribe(db, 'Known', last_checked=utcnow() - timedelta(days=1))
    subscribe(db, 'Off', url=CHANNEL + '2', enabled=False)
    if status:
        make_job(status=status)
    page = client.get('/subscriptions').text
    offered = re.findall(r'action="([^"]+/check-now)"', page)
    assert offered == [f'/subscriptions/{sub_id}/check-now']
    assert page.index('/check-now') < page.index('/backfill-now')
    assert 'data-asked' not in page

    client.post(offered[0])
    with db() as session:
        session.get(Subscription, sub_id).check_requested_at = utcnow() - waited
        session.commit()
    page = client.get('/subscriptions').text

    assert f'Check asked for. {words}' in visible(page)
    assert '/check-now' not in page and page.count(' data-asked') == 1
    section = client.get('/api/subscriptions/section').text
    assert '<html' not in section and section.strip() in page


# A second click while one waits keeps the first request's time.
def test_second_request_changes_nothing(client, db):
    sub_id = subscribe(db, 'Known')
    times = []
    for _ in range(2):
        page = client.post(f'/subscriptions/{sub_id}/check-now').text
        assert 'Check asked for. This page shows the result when it is done.' in visible(page)
        with db() as session:
            times.append(session.get(Subscription, sub_id).check_requested_at)
    assert times[0] is not None and times[0] == times[1]


# The same subscription is checked by hand again after five minutes, or after thirty when YouTube had
# just limited requests. A time in the future, from before the clock was set back, holds nothing up.
@pytest.mark.parametrize(('problem', 'ago', 'refusal'), [
    (None, timedelta(seconds=20), 'It was checked just now. It can be checked again in 5 minutes.'),
    ('gone', timedelta(minutes=4, seconds=20),
     'It was checked just now. It can be checked again in 1 minute.'),
    (None, timedelta(minutes=5), None),
    ('limited', timedelta(minutes=6),
     'YouTube limited requests at its last check. It can be checked again in 24 minutes.'),
    ('limited', timedelta(minutes=30), None),
    (None, timedelta(hours=-1), None),
])
def test_request_soon_after_a_check(client, db, problem, ago, refusal):
    sub_id = subscribe(db, 'Known', check_problem=problem, check_finished_at=utcnow() - ago)

    page = visible(client.post(f'/subscriptions/{sub_id}/check-now').text)

    assert ('Check asked for.' in page) == (refusal is None)
    if refusal:
        assert refusal in page
    with db() as session:
        assert check_waits(session.get(Subscription, sub_id)) == (refusal is None)


# One that is off or gone cannot be asked for a check.
def test_request_for_one_that_is_off_or_gone(client, db):
    sub_id = subscribe(db, 'Off', enabled=False)

    assert 'Switch the subscription on first.' in client.post(f'/subscriptions/{sub_id}/check-now').text
    assert 'Subscription not found.' in client.post('/subscriptions/99/check-now').text
    with db() as session:
        assert session.get(Subscription, sub_id).check_requested_at is None


# Whoever asked for a check sees at once why it failed, not after two hours, and until a check works
# again. Asking again hides the old answer until the new one is there.
def test_requested_check_that_fails_shows_why_at_once(client, monkeypatch, db):
    monkeypatch.setattr(worker, '_subscription_failures', {})
    monkeypatch.setattr(worker, '_requests_run', {})
    sub_id = subscribe(db, 'Known', last_checked=utcnow() - timedelta(minutes=40))
    limited = ([], 'ERROR: [youtube:tab] PLx: HTTP Error 429: Too Many Requests')
    results = [limited, limited, limited, ([], None), limited]
    monkeypatch.setattr(worker, 'scan_video_ids', lambda url, playlist_items=None: results.pop(0))

    # The list as the page shows it.
    def shown() -> str:
        return visible(client.get('/api/subscriptions/section').text)

    worker.check_subscriptions()
    assert LIMITED not in shown()
    with db() as session:
        session.get(Subscription, sub_id).check_finished_at = utcnow() - timedelta(hours=1)
        session.commit()
    client.post(f'/subscriptions/{sub_id}/check-now')
    assert LIMITED not in shown() and 'Check asked for.' in shown()
    worker.check_subscriptions(asked_only=True)
    assert re.search(r'No successful check since [^.]*\. ' + re.escape(LIMITED), shown())
    assert 'Check asked for.' not in shown()
    worker.check_subscriptions()
    assert LIMITED in shown()

    # One that works takes the request with it, so a later failure waits its two hours again.
    worker.check_subscriptions()
    assert LIMITED not in shown()
    worker.check_subscriptions()
    assert LIMITED not in shown()


# A refresh replaces the list, and app.js finds the control the keyboard was on by its id again.
def test_subscription_controls_have_ids(client, db):
    subscribe(db, 'Known')
    subscribe(db, url=CHANNEL + '2')
    section = client.get('/api/subscriptions/section').text
    controls = re.findall(r'<(?:button|summary|a)\b[^>]*>', section)
    ids = [re.search(r' id="([^"]+)"', control) for control in controls]

    assert controls and all(ids)
    assert len({match[1] for match in ids}) == len(ids)


# The heading counts what is checked and what is off, with the worker's own interval.
def test_subscriptions_heading_counts(client, db):
    assert 'You have no subscriptions yet' in visible(client.get('/subscriptions').text)

    subscribe(db)
    subscribe(db, url=CHANNEL + '2')
    assert '2 checked every 30 minutes' in visible(client.get('/subscriptions').text)

    subscribe(db, url=CHANNEL + '3', enabled=False)
    assert '2 checked every 30 minutes, 1 off' in visible(client.get('/subscriptions').text)
    assert worker.SUBSCRIPTION_CHECK_INTERVAL_SECONDS == SUBSCRIPTION_CHECK_INTERVAL_SECONDS == 1800


# A subscription goes by the name YouTube gave it and by its address until that is known. Two of the
# same name, such as two tabs of one channel, show their addresses beside it.
def test_subscription_names(client, db):
    subscribe(db, url=CHANNEL + '/unknown')
    subscribe(db, 'Hand tools', kind='playlist')
    subscribe(db, 'Twin', url=CHANNEL + '/videos')
    subscribe(db, 'Twin', url=CHANNEL + '/shorts')
    with db() as session:
        rows = {row.sub.url: (row.name, row.address)
                for row in subscription_rows(session.query(Subscription).all())}

    assert rows == {
        CHANNEL + '/unknown': ('youtube.com/@example/unknown', None),
        PLAYLIST: ('Hand tools', None),
        CHANNEL + '/videos': ('Twin', 'youtube.com/@example/videos'),
        CHANNEL + '/shorts': ('Twin', 'youtube.com/@example/shorts'),
    }
    assert 'youtube.com/@example/shorts' in visible(client.get('/subscriptions').text)


# A row offers what would do something: older videos only for one that is on and known, and the
# older/new choice only while a first check can still follow it. Delete and the switch stay.
def test_subscription_actions(client, db):
    known = subscribe(db, 'Known', last_checked=utcnow())
    fresh = subscribe(db, url=CHANNEL + '2')
    off = subscribe(db, 'Off', url=CHANNEL + '3', enabled=False, last_checked=utcnow())
    asked = subscribe(db, 'Asked', url=CHANNEL + '4')
    page = client.get('/subscriptions').text
    offered = actions(page)

    for sub in (known, fresh, off, asked):
        assert {f'/subscriptions/{sub}/toggle-enabled', f'/subscriptions/delete/{sub}'} <= offered
    assert [sub for sub in (known, fresh, off, asked)
            if f'/subscriptions/{sub}/backfill-now' in offered] == [known]
    assert [sub for sub in (known, fresh, off, asked)
            if f'/subscriptions/{sub}/toggle-backfill' in offered] == [fresh, asked]
    # The switch says for which subscription it is, and how it stands.
    assert re.search(r'role="switch" aria-checked="true"[^>]*aria-label="Check Known for new videos"', page)
    assert re.search(r'role="switch" aria-checked="false"[^>]*aria-label="Check Off for new videos"', page)


# A refused address comes back with both choices: falling back to "older videos too" would download
# a whole channel somebody wanted only the new videos of.
def test_refused_subscription_keeps_the_choices(client, db):
    typed = f'https://example.com/{HOSTILE}'
    # The answer is the page the refusal leads to.
    page = client.post('/subscriptions/add', data={
        'url': typed, 'subscription_type': 'playlist', 'backfill_existing': 'false'}).text

    assert html.unescape(re.search(r'<input id="url"[^>]*? value="([^"]*)"', page)[1]) == typed
    assert re.search(r'name="subscription_type" value="playlist" checked', page)
    assert re.search(r'name="backfill_existing" value="false" checked', page)
    assert '<script>alert' not in page

    page = client.get('/subscriptions').text
    assert re.search(r'name="subscription_type" value="channel" checked', page)
    assert re.search(r'name="backfill_existing" value="true" checked', page)


# =======================================================
#                         HISTORY
# =======================================================

# Each entry says how it ended, with what applies to it behind its dots.
def test_history_entries(client, db, make_job):
    with db() as session:
        channel = Channel(youtube_id='UC1', name='Night Trains', url='https://www.youtube.com/channel/UC1')
        session.add(channel)
        session.commit()
        channel_id = channel.id
    done = make_job(status='completed', title='Done', channel_id=channel_id, completed_at=utcnow(),
                    filename='/media/done.mkv')
    failed = make_job(status='failed', title='Failed', error=FORBIDDEN)
    cancelled = make_job(status='cancelled', title='Stopped by hand')
    make_job(status='downloading', title='Still running')
    page = client.get('/history').text
    text = visible(page)

    assert '3 past downloads' in text and 'Still running' not in text
    assert 'Done Night Trains' in text
    assert REFUSED in text and 'Tries again soon, try 1 of 8' in text
    assert 'Stopped by hand Cancelled' in text
    offered = actions(page)
    assert {f'/job/{job.id}/redownload' for job in (done, failed, cancelled)} <= offered
    assert {f'/retry/{failed.id}', f'/retry/{cancelled.id}'} <= offered
    assert f'/retry/{done.id}' not in offered
    assert {'/history/redownload-all', '/admin/sweep_existing'} <= offered


# A playlist says how many of its videos arrived, and its title leads to them.
def test_history_playlist(client, make_job):
    parent = make_job(url=PLAYLIST, request_type='playlist', status='completed', title='Hand tools')
    make_job(parent_id=parent.id, status='completed', title='First')
    make_job(parent_id=parent.id, status='cancelled', title='Second')
    page = client.get('/history').text

    assert 'Playlist · 1/2 done · 1 cancelled' in visible(page)
    assert f'href="/job/{parent.id}"' in page
    assert 'First' not in visible(page)


# An empty history says so and still offers the library check, which can find files of its own.
def test_empty_history(client):
    page = client.get('/history').text

    assert 'Nothing has finished yet' in visible(page)
    assert actions(page) >= {'/admin/sweep_existing'} and '/history/redownload-all' not in actions(page)


# A long history turns pages, and a bulk action comes back to the one it was started on.
def test_long_history_turns_pages(client, make_job):
    for number in range(HISTORY_PAGE_SIZE + 1):
        make_job(status='completed', title=f'Part {number}', completed_at=utcnow())
    first, second = client.get('/history').text, client.get('/history?page=2').text

    assert f'{HISTORY_PAGE_SIZE + 1} past downloads' in visible(first)
    assert 'Page 1 of 2' in visible(first)
    assert 'href="/history?page=2"' in first and 'href="/history?page=1"' not in first
    assert 'href="/history?page=1"' in second and 'href="/history?page=3"' not in second
    assert 'name="return_to" value="/history?page=2"' in second


# =======================================================
#                     A DOWNLOAD'S PAGE
# =======================================================

# The verdict comes first and in the words of the start page, for every state a row can have.
@pytest.mark.parametrize(('fields', 'text'), [
    ({'status': 'queued'}, 'Waiting Added '),
    ({'status': 'redownload'}, 'Waiting Added '),
    ({'status': 'metadata'}, 'Looking up the details'),
    ({'status': 'downloading', 'cancel_requested': True}, 'Stopping'),
    ({'status': 'downloading', 'progress': '62.5%', 'speed': '11.40MiB/s'}, '62 % Downloading 11.4 MiB/s'),
    ({'status': 'downloading'}, 'Downloading Starting'),
    ({'status': 'completed', 'completed_at': utcnow()}, 'Finished '),
    ({'status': 'failed', 'error': FORBIDDEN}, f'{REFUSED} Tries again soon, try 1 of 8'),
    ({'status': 'failed', 'error': 'Gave up after 8 automatic retries: ' + FORBIDDEN,
      'auto_retry_attempts': MAX_AUTO_RETRIES}, f'{REFUSED} It is not tried again by itself.'),
    ({'status': 'cancelled'}, 'Cancelled '),
    ({'status': 'deleted'}, 'Removed It is on no list any more.'),
    ({'status': 'skipped'}, 'Skipped It is older than the subscription that found it.'),
])
def test_download_page_states(client, make_job, fields, text):
    job = make_job(title='A video', **fields)

    for path in (f'/job/{job.id}', f'/api/job/{job.id}/section'):
        page = client.get(path)
        assert page.status_code == 200
        assert text in visible(page.text)
        assert re.search(r'<h1[^>]*>A video</h1>', page.text)


# The facts are listed once known, in a form people read; what is missing takes no row.
def test_download_page_facts(client, make_job):
    full = make_job(status='completed', title='Full', duration=7384, upload_date='20261201',
                    view_count=1204993, like_count=88120, filename='/media/full.mkv',
                    completed_at=utcnow())
    text = visible(client.get(f'/job/{full.id}').text)
    assert 'Length 2:03:04' in text
    assert 'Uploaded 1 December 2026' in text
    assert 'Views 1,204,993' in text and 'Likes 88,120' in text
    assert 'File /media/full.mkv' in text

    text = visible(client.get(f'/job/{make_job(title="Bare", upload_date="soon").id}').text)
    assert 'Uploaded soon' in text
    for absent in ('Length', 'Views', 'Likes', 'File', 'Channel', 'N/A'):
        assert absent not in text


# The original error stays on the page, for a stopped download only: a stored one outlives the retry
# that cleared it.
def test_download_page_keeps_the_original_error(client, make_job):
    failed = make_job(status='failed', error='WARNING: something\n' + FORBIDDEN)
    running = make_job(status='downloading', error=FORBIDDEN)

    assert FORBIDDEN in visible(client.get(f'/job/{failed.id}').text)
    assert FORBIDDEN not in visible(client.get(f'/job/{running.id}').text)


# A playlist lists its videos in the playlist's order, each with its state and its own actions.
def test_playlist_page_lists_its_videos(client, make_job):
    parent = make_job(url=PLAYLIST, request_type='playlist', status='downloading', title='Hand tools')
    third = make_job(parent_id=parent.id, status='queued', title='Third', playlist_index=3)
    second = make_job(parent_id=parent.id, status='failed', title='Second', playlist_index=2,
                      error=FORBIDDEN, auto_retry_attempts=4)
    first = make_job(parent_id=parent.id, status='downloading', title='First', playlist_index=1,
                     progress='40%')
    make_job(parent_id=parent.id, status='skipped', title='Left out')
    page = client.get(f'/job/{parent.id}').text
    text = visible(page)

    assert 'Video 1 of 3: First' in text and 'Videos 4' in text
    order = [text.index(f' {name} ', text.index('Videos 4')) for name in ('First', 'Second', 'Third', 'Left out')]
    assert order == sorted(order)
    assert f'{REFUSED} Tries again soon, try 5 of 8' in text
    offered = actions(page)
    assert {f'/cancel/{parent.id}', f'/retry/{second.id}', f'/job/{second.id}/redownload'} <= offered
    assert f'/job/{first.id}/redownload' not in offered and f'/job/{third.id}/redownload' not in offered
    # Each video leads back to its playlist.
    assert f'href="/job/{parent.id}">' in client.get(f'/job/{first.id}').text


# The worker leaves a cancelled playlist alone (worker.retry_failed_jobs), so neither its page nor
# the page of a video that failed in it promises a try.
def test_cancelled_playlist_promises_no_try(client, make_job):
    playlist = make_job(request_type='playlist', status='cancelled', title='Playlist')
    video = make_job(parent_id=playlist.id, status='failed', error=FORBIDDEN, title='Video')

    for job in (playlist, video):
        page = visible(client.get(f'/job/{job.id}').text)
        assert 'It is not tried again by itself.' in page
        assert 'Tries again' not in page


# The page swaps its content while it is read, and app.js finds an open menu and the keyboard's
# place again by their ids.
@pytest.mark.parametrize('status', ['downloading', 'failed'])
def test_every_control_of_a_download_has_its_own_id(client, make_job, status):
    parent = make_job(url=PLAYLIST, request_type='playlist', status=status, title='Hand tools',
                      log='a line\n')
    make_job(parent_id=parent.id, status=status, title='First', error=FORBIDDEN)
    make_job(parent_id=parent.id, status='failed', title='Second', error=FORBIDDEN)
    single = make_job(status=status, title='Alone', error=FORBIDDEN, log='a line\n')

    for job in (parent, single):
        page = client.get(f'/api/job/{job.id}/section').text
        controls = re.findall(r'<(?:a|button|input|summary)\b[^>]*>|<[a-z]+ [^>]*tabindex="0"[^>]*>', page)
        ids = [found and found[1] for found in (re.search(r'\bid="([^"]+)"', c) for c in controls)]
        assert controls and all(ids), [c for c, name in zip(controls, ids) if not name]
        assert len(set(ids)) == len(ids)


# =======================================================
#                          THE LOG
# =======================================================

# The log page names its download and leads back to it; one without a log is empty rather than
# filled with a sentence the first refresh would take away again.
def test_log_page(client, make_job):
    job = make_job(title='A video', log='first line\nsecond <line>\n')
    page = client.get(f'/job/{job.id}/log').text
    assert re.search(r'class="log-output[^>]*>first line\nsecond &lt;line&gt;\n</div>', page)
    assert f'href="/job/{job.id}"' in page and 'A video' in visible(page)

    empty = make_job(title='Quiet')
    assert re.search(r'class="log-output[^>]*></div>', client.get(f'/job/{empty.id}/log').text)
    assert client.get(f'/api/job/{empty.id}/log').json()['log_content'] == ''

    missing = client.get('/job/999/log')
    assert missing.status_code == 200 and 'Download not found.' in visible(missing.text)


# =======================================================
#                        EVERY PAGE
# =======================================================

# Names come from YouTube, so none may end the markup or the question it stands in.
def test_hostile_names_are_escaped(client, db, make_job):
    subscribe(db, HOSTILE, last_checked=utcnow())
    parent = make_job(url=PLAYLIST, request_type='playlist', status='failed', title=HOSTILE)
    child = make_job(parent_id=parent.id, status='failed', title=HOSTILE, error=HOSTILE, log=HOSTILE)

    for path in ('/subscriptions', '/history', f'/job/{parent.id}', f'/job/{child.id}',
                 f'/job/{child.id}/log'):
        page = client.get(path).text
        assert HOSTILE in visible(page), path
        assert '<script>alert' not in page, path


# One word for one thing: the pages speak of downloads, videos and subscriptions, not of the code's
# jobs, items and backfills.
def test_pages_use_the_readers_words(client, db, make_job):
    subscribe(db, 'Known', last_checked=utcnow())
    parent = make_job(url=PLAYLIST, request_type='playlist', status='failed', title='Hand tools')
    child = make_job(parent_id=parent.id, status='failed', title='First', error=FORBIDDEN, log='x')

    for path in ('/', '/subscriptions', '/history', f'/job/{parent.id}', f'/job/{child.id}',
                 f'/job/{child.id}/log'):
        page = client.get(path).text
        assert not re.search(r'\b(jobs?|items?|child(ren)?|backfill|metadata|sweep)\b', visible(page), re.I), path
        assert '<table' not in page, path
