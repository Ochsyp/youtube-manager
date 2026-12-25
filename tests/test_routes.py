# -------------------------------------------------------
# Route tests
#
# What the web routes answer over HTTP, beyond the URL helpers tests/test_urls.py covers: each
# rejection of /add and /subscriptions/add ends in a redirect with its message and stores
# nothing, the two subscription toggles flip and report, the polling endpoints the dashboard, the
# job page and the log page use report a change only after a write, and a malformed id or page
# number ends in no error.
# -------------------------------------------------------

import re
from datetime import datetime, timedelta, timezone

import pytest

from youtube_manager import worker
from youtube_manager.app import NOT_DOWNLOADABLE_MESSAGE
from youtube_manager.database import Download, Subscription, utcnow

VIDEO_ID = 'exampleVid1'
VIDEO_URL = f'https://www.youtube.com/watch?v={VIDEO_ID}'
CHANNEL_URL = 'https://www.youtube.com/@example'
PLAYLIST_URL = 'https://www.youtube.com/playlist?list=PLexample'


# POST `data` to `path` without following the redirect; returns the response.
def post(client, path: str, data: dict | None = None):
    return client.post(path, data=data or {}, follow_redirects=False)


# Count of stored rows of `model`.
def count(db, model) -> int:
    with db() as session:
        return session.query(model).count()


# Each rejection of /add redirects to the dashboard, which then shows the reason, and queues
# nothing.
@pytest.mark.parametrize(('url', 'request_type', 'message'), [
    (VIDEO_URL, 'movie', 'Invalid request type.'),
    ('https://example.com/watch?v=exampleVid1', 'video', 'This is not a YouTube address'),
    ('https://www.youtube.com/results?search_query=x', 'video', NOT_DOWNLOADABLE_MESSAGE),
    (CHANNEL_URL, 'video', 'This address is a channel, not a video.'),
    (VIDEO_URL, 'channel', 'This address is a video, not a channel.'),
])
def test_add_rejections_store_nothing(client, db, url, request_type, message):
    response = post(client, '/add', {'url': url, 'request_type': request_type})

    assert response.status_code == 303
    assert response.headers['location'] == '/'
    assert message in client.get('/').text
    assert count(db, Download) == 0


# Each rejection of /subscriptions/add redirects to the subscriptions page with its reason and
# stores nothing; a URL already subscribed is refused with its own message.
@pytest.mark.parametrize(('url', 'subscription_type', 'message'), [
    (CHANNEL_URL, 'movie', 'Invalid subscription type.'),
    (VIDEO_URL, 'video', 'Invalid subscription type.'),
    ('https://example.com/@example', 'channel', 'This is not a YouTube address'),
    ('https://www.youtube.com/feed/subscriptions', 'channel', NOT_DOWNLOADABLE_MESSAGE),
    (PLAYLIST_URL, 'channel', 'This address is a playlist, not a channel.'),
    (CHANNEL_URL, 'playlist', 'This address is a channel, not a playlist.'),
])
def test_subscription_rejections_store_nothing(client, db, url, subscription_type, message):
    response = post(client, '/subscriptions/add',
                    {'url': url, 'subscription_type': subscription_type})

    assert response.status_code == 303
    assert response.headers['location'] == '/subscriptions'
    assert message in client.get('/subscriptions').text
    assert count(db, Subscription) == 0


# A second subscription to a URL already subscribed is refused with its own message.
def test_second_subscription_to_a_url_is_refused(client, db):
    form = {'url': CHANNEL_URL, 'subscription_type': 'channel'}
    post(client, '/subscriptions/add', form)
    assert 'Subscribed.' in client.get('/subscriptions').text

    post(client, '/subscriptions/add', form)

    assert 'You already have this subscription.' in client.get('/subscriptions').text
    assert count(db, Subscription) == 1


# A stored subscription, enabled with backfill on; returns its id.
def make_subscription(db) -> int:
    with db() as session:
        sub = Subscription(url=CHANNEL_URL, subscription_type='channel', enabled=True,
                           backfill_existing=True)
        session.add(sub)
        session.commit()
        return sub.id


# The stored (enabled, backfill_existing) of subscription `sub_id`.
def flags(db, sub_id: int) -> tuple[bool, bool]:
    with db() as session:
        sub = session.get(Subscription, sub_id)
        return sub.enabled, sub.backfill_existing


# Pause and resume flip enabled and say which; backfill_existing is left as it was.
def test_toggle_enabled_flips_and_reports(client, db):
    sub_id = make_subscription(db)

    post(client, f'/subscriptions/{sub_id}/toggle-enabled')
    assert flags(db, sub_id) == (False, True)
    assert 'Switched off.' in client.get('/subscriptions').text

    post(client, f'/subscriptions/{sub_id}/toggle-enabled')
    assert flags(db, sub_id) == (True, True)
    assert 'Switched on.' in client.get('/subscriptions').text


# The older/new toggle flips backfill_existing and names the new choice; enabled is left alone.
def test_toggle_backfill_flips_and_reports(client, db):
    sub_id = make_subscription(db)

    post(client, f'/subscriptions/{sub_id}/toggle-backfill')
    assert flags(db, sub_id) == (True, False)
    assert 'Changed to new videos only.' in client.get('/subscriptions').text

    post(client, f'/subscriptions/{sub_id}/toggle-backfill')
    assert flags(db, sub_id) == (True, True)
    assert 'Changed to older videos too.' in client.get('/subscriptions').text


# Either toggle of an id with no subscription says so and changes nothing.
@pytest.mark.parametrize('action', ['toggle-enabled', 'toggle-backfill'])
def test_toggle_of_a_missing_subscription_says_so(client, db, action):
    sub_id = make_subscription(db)

    response = post(client, f'/subscriptions/{sub_id + 1}/{action}')

    assert response.status_code == 303
    assert 'Subscription not found.' in client.get('/subscriptions').text
    assert flags(db, sub_id) == (True, True)


# A playlist row with one video under it; returns (parent, child).
def playlist_with_a_video(make_job) -> tuple[Download, Download]:
    parent = make_job(url=PLAYLIST_URL, request_type='playlist', status='downloading')
    child = make_job(youtube_id=VIDEO_ID, parent_id=parent.id, status='queued')
    return parent, child


# The job page's poll reports no change until a row of the job is written, a video under it
# included, and carries the status, progress and speed it shows in place.
def test_job_poll_reports_a_change_after_a_write(client, make_job):
    parent, child = playlist_with_a_video(make_job)
    first = client.get(f'/api/job/{parent.id}').json()
    assert first['changed'] is False and first['latest']

    assert client.get(f'/api/job/{parent.id}', params={'since': first['latest']}).json()['changed'] is False

    worker.update_job(child.id, status='downloading', progress='40%', speed='1.0MiB/s')

    answer = client.get(f'/api/job/{parent.id}', params={'since': first['latest']}).json()
    assert answer['changed'] is True
    assert answer['latest'] > first['latest']
    assert answer['status'] == 'downloading'
    video = client.get(f'/api/job/{child.id}').json()
    assert (video['status'], video['progress'], video['speed']) == ('downloading', '40%', '1.0MiB/s')


# The log page's poll carries the whole log and reports a change once the log grows.
def test_log_poll_reports_a_change_and_carries_the_log(client, make_job):
    job = make_job(youtube_id=VIDEO_ID, status='downloading', log='first line\n')
    first = client.get(f'/api/job/{job.id}/log').json()
    assert (first['changed'], first['log_content']) == (False, 'first line\n')
    assert client.get(f'/api/job/{job.id}/log', params={'since': first['latest']}).json()['changed'] is False

    worker.update_job(job.id, log='first line\nsecond line\n')

    answer = client.get(f'/api/job/{job.id}/log', params={'since': first['latest']}).json()
    assert answer['changed'] is True
    assert answer['log_content'] == 'first line\nsecond line\n'


# After the clock was set back, rows can be dated later than now. Every poll still sees a new change
# behind such a row, starting from what the page itself carries, and then reports no change again.
@pytest.mark.parametrize('page', ['/', '/job/{id}', '/job/{id}/log'])
def test_polls_see_changes_behind_a_future_date(client, db, make_job, page):
    parent, child = playlist_with_a_video(make_job)
    ahead = make_job(youtube_id='aaaaaaaaaaa', parent_id=None if page == '/' else parent.id,
                     updated_at=utcnow() + timedelta(hours=1))
    page = page.format(id=parent.id)
    poll = '/api/queue' if page == '/' else f'/api{page}'

    baseline = re.search(r'LastUpdate = "([^"]+)"', client.get(page).text).group(1)
    assert datetime.fromisoformat(baseline) <= utcnow()
    baseline = client.get(poll, params={'since': baseline}).json()['latest']
    assert client.get(poll, params={'since': baseline}).json()['changed'] is False

    worker.update_job(child.id, status='downloading', progress='40%')
    answer = client.get(poll, params={'since': baseline}).json()
    assert answer['changed'] is True
    assert client.get(poll, params={'since': answer['latest']}).json()['changed'] is False

    # A page that was open while the clock went back still carries the later date.
    with db() as session:
        later = session.get(Download, ahead.id).updated_at.replace(tzinfo=timezone.utc)
    answer = client.get(poll, params={'since': later.isoformat()}).json()
    assert answer['changed'] is True
    assert client.get(poll, params={'since': answer['latest']}).json()['changed'] is False


# An id SQLite cannot hold is refused as any text that is no id, on every route that takes one.
@pytest.mark.parametrize('number', [2**63, -1])
def test_impossible_id_is_refused(client, number):
    for path in ('/job/{}', '/job/{}/log', '/api/job/{}', '/api/job/{}/log', '/api/job/{}/section'):
        assert client.get(path.format(number)).status_code == 422, path
    for path in ('/retry/{}', '/cancel/{}', '/job/{}/redownload', '/job/{}/delete',
                 '/subscriptions/{}/check-now', '/subscriptions/delete/{}'):
        assert post(client, path.format(number)).status_code == 422, path
    for path in ('/bulk/retry', '/bulk/cancel', '/bulk/redownload', '/bulk/delete'):
        assert post(client, path, {'job_ids': [number]}).status_code == 422, path
    assert client.get(f'/job/{2**63 - 1}').status_code == 200


# A bulk action returns to the page of the history it came from; anything that is no page number
# leads to the first one. A search goes along, encoded anew.
@pytest.mark.parametrize(('page', 'location'), [
    ('2', '/history?page=2'), ('²', '/history'), ('-2', '/history'), ('9' * 5000, '/history'),
    ('2&q=100%25+%C3%BCber', '/history?q=100%25+%C3%BCber&page=2'),
    ('1&q=a%0D%0ASet-Cookie:+b', '/history?q=a+Set-Cookie%3A+b'),
    ('1&q=%2F%2Fexample.net%26page%3D9', '/history?q=%2F%2Fexample.net%26page%3D9'),
])
def test_bulk_action_returns_to_its_page(client, page, location):
    response = post(client, '/bulk/retry', {'return_to': f'/history?page={page}'})

    assert (response.status_code, response.headers['location']) == (303, location)


# Both polls answer 404 for a job that is gone, so the page stops polling it: the job poll with
# no change, the log poll with an error.
@pytest.mark.parametrize(('path', 'body'), [
    ('/api/job/999', {'changed': False}),
    ('/api/job/999/log', {'error': 'Job not found.'}),
])
def test_poll_of_a_missing_job_is_404(client, path, body):
    response = client.get(path)

    assert response.status_code == 404
    assert response.json() == body


# The queue section is a fragment for the dashboard to swap in: it lists a job in progress and
# carries no page around it.
def test_queue_section_is_a_fragment_listing_the_queue(client, make_job):
    make_job(youtube_id=VIDEO_ID, status='downloading', title='A video in progress')

    response = client.get('/api/queue/section')

    assert response.status_code == 200
    assert 'A video in progress' in response.text
    assert '<html' not in response.text.lower()
