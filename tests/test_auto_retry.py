# -------------------------------------------------------
# Persistent auto-retry tests
#
# The worker's automatic retries of failed videos: the count and the next retry time each video
# keeps on its row across restarts, the growing waits, the give-up after MAX_AUTO_RETRIES and the
# cleanup after it, and the count a video gets back once it stops failing.
# -------------------------------------------------------

import logging
from datetime import datetime, timedelta, timezone

import pytest

from youtube_manager import database, worker
from youtube_manager.database import Download
from youtube_manager.jobstate import MAX_AUTO_RETRIES

T0 = datetime(2026, 3, 1, 12, 0, tzinfo=timezone.utc)
V1, V2, V3, V4 = 'aaaaaaaaaaa', 'bbbbbbbbbbb', 'ccccccccccc', 'ddddddddddd'
ERROR = 'HTTP Error 403: Forbidden'


# T0 plus `count` minutes.
def minutes(count: int) -> datetime:
    return T0 + timedelta(minutes=count)


# One auto-retry pass with the worker's clock at `moment`.
def retry_pass(monkeypatch, moment: datetime) -> None:
    monkeypatch.setattr(worker, 'utcnow', lambda: moment)
    worker.retry_failed_jobs()


# The stored row of `job_id`, read fresh.
def row(db, job_id: int) -> Download:
    with db() as session:
        return session.get(Download, job_id)


# A stored time as an aware UTC time; SQLite hands it back naive.
def aware(value):
    return None if value is None else value.replace(tzinfo=timezone.utc)


# Mark `job_id` failed with ERROR, as the worker does when a retried download fails again.
def fail(db, job_id: int) -> None:
    with db() as session:
        job = session.get(Download, job_id)
        job.status = 'failed'
        job.error = ERROR
        session.commit()


# A failed single video, with `fields` on top.
def failed_video(make_job, youtube_id: str = V1, **fields) -> Download:
    return make_job(youtube_id=youtube_id, status='failed', error=ERROR, **fields)


# Messages logged at `level`.
def messages_at(caplog, level: int) -> list[str]:
    return [record.getMessage() for record in caplog.records if record.levelno == level]


# The count and the next retry time are on the row, so a new worker process, here a new engine on
# the same file, keeps the schedule instead of retrying at once. The in-memory record is gone.
def test_backoff_persists_across_restart(monkeypatch, db, make_job, library):
    job = failed_video(make_job, auto_retry_attempts=3, next_auto_retry_at=minutes(10))

    retry_pass(monkeypatch, T0)
    assert row(db, job.id).status == 'failed'

    database.configure_database(f'sqlite:///{database.database_file().as_posix()}')
    retry_pass(monkeypatch, minutes(5))
    assert row(db, job.id).status == 'failed'

    retry_pass(monkeypatch, minutes(10))
    stored = row(db, job.id)
    assert stored.status == 'queued'
    assert stored.auto_retry_attempts == 4
    assert aware(stored.next_auto_retry_at) == minutes(10 + 40)
    assert not hasattr(worker, '_retry_backoff')


# The first pass retries a failed video at once and sets its next time 5 minutes on. After the
# video fails again it waits until that time, then is retried with the next wait doubled.
def test_next_attempt_respected(monkeypatch, db, make_job, library):
    job = failed_video(make_job)

    retry_pass(monkeypatch, T0)
    stored = row(db, job.id)
    assert (stored.status, stored.auto_retry_attempts) == ('queued', 1)
    assert aware(stored.next_auto_retry_at) == minutes(5)

    fail(db, job.id)
    retry_pass(monkeypatch, minutes(4))
    assert (row(db, job.id).status, row(db, job.id).auto_retry_attempts) == ('failed', 1)

    retry_pass(monkeypatch, minutes(5))
    stored = row(db, job.id)
    assert (stored.status, stored.auto_retry_attempts) == ('queued', 2)
    assert aware(stored.next_auto_retry_at) == minutes(15)


# A next time further ahead than the longest wait can only come from a clock that was wrong, so
# it counts as due rather than parking the video.
def test_next_time_far_ahead_counts_as_due(monkeypatch, db, make_job, library):
    job = failed_video(make_job, auto_retry_attempts=2, next_auto_retry_at=T0 + timedelta(hours=7))

    retry_pass(monkeypatch, T0)

    stored = row(db, job.id)
    assert (stored.status, stored.auto_retry_attempts) == ('queued', 3)
    assert aware(stored.next_auto_retry_at) == minutes(20)


# A pass that resets nothing, here a failed video with a cancel pending, spends nothing.
def test_pass_without_reset_spends_nothing(monkeypatch, db, make_job, library):
    job = failed_video(make_job, cancel_requested=True)

    retry_pass(monkeypatch, T0)

    stored = row(db, job.id)
    assert (stored.status, stored.auto_retry_attempts, stored.next_auto_retry_at) == (
        'failed', 0, None,
    )


# A video that stopped without failing gets its full count back; one still queued for its retry
# keeps its count. A pass with nothing left to change writes no row.
def test_budget_returned_once_download_stops_failing(monkeypatch, db, make_job, library):
    later = minutes(30)
    stopped = [
        make_job(youtube_id=youtube_id, status=status, auto_retry_attempts=3,
                 next_auto_retry_at=later)
        for youtube_id, status in ((V1, 'completed'), (V2, 'cancelled'), (V3, 'deleted'))
    ]
    waiting = make_job(youtube_id=V4, status='queued', auto_retry_attempts=4,
                       next_auto_retry_at=later)

    retry_pass(monkeypatch, T0)

    for job in stopped:
        stored = row(db, job.id)
        assert (stored.auto_retry_attempts, stored.next_auto_retry_at) == (0, None), job.status
    stored = row(db, waiting.id)
    assert (stored.auto_retry_attempts, aware(stored.next_auto_retry_at)) == (4, later)

    before = {job.id: row(db, job.id).updated_at for job in [*stopped, waiting]}
    retry_pass(monkeypatch, minutes(5))
    assert {job.id: row(db, job.id).updated_at for job in [*stopped, waiting]} == before


# A video that keeps failing is retried at 0, 5, 15, 35, 75, 155, 315 and 635 minutes, as the
# waits double from 5 minutes up to 6 hours, and given up on at 995 minutes, about 17 hours on.
def test_full_schedule_gives_up_after_about_17_hours(monkeypatch, db, make_job, library):
    job = failed_video(make_job)
    resets = []

    for minute in range(0, 1000, 5):
        retry_pass(monkeypatch, minutes(minute))
        if row(db, job.id).status == 'queued':
            resets.append(minute)
            fail(db, job.id)
        if minute == 990:
            assert row(db, job.id).error == ERROR

    assert MAX_AUTO_RETRIES == 8
    assert resets == [0, 5, 15, 35, 75, 155, 315, 635]
    stored = row(db, job.id)
    assert stored.error == f'Gave up after 8 automatic retries: {ERROR}'
    assert (stored.status, stored.next_auto_retry_at) == ('failed', None)


# At the cap, once its last wait has passed, the video stays failed with an error that says so,
# and one ERROR line names it. The give-up happens once: a later pass writes and logs nothing.
def test_gives_up_after_cap_with_message(monkeypatch, caplog, db, make_job, library):
    caplog.set_level(logging.INFO)
    job = failed_video(make_job, auto_retry_attempts=MAX_AUTO_RETRIES,
                       next_auto_retry_at=minutes(-1))

    retry_pass(monkeypatch, T0)

    stored = row(db, job.id)
    assert stored.error == f'Gave up after {MAX_AUTO_RETRIES} automatic retries: {ERROR}'
    assert (stored.status, stored.next_auto_retry_at) == ('failed', None)
    errors = messages_at(caplog, logging.ERROR)
    assert len(errors) == 1 and str(job.id) in errors[0]

    updated = stored.updated_at
    caplog.clear()
    retry_pass(monkeypatch, minutes(5))
    assert row(db, job.id).updated_at == updated
    assert messages_at(caplog, logging.ERROR) == []


# A playlist or channel whose lookup fails for good, here one that is gone, has no videos to follow.
# It is counted and waits as a video does, says so on its page, and is given up on.
@pytest.mark.parametrize('kind', ['playlist', 'channel'])
def test_gives_up_on_a_list_that_is_gone(monkeypatch, caplog, client, db, make_job, library, kind):
    caplog.set_level(logging.INFO)
    job = make_job(url='https://www.youtube.com/playlist?list=PLexample', request_type=kind,
                   status='failed', error=ERROR)

    resets = []
    for minute in range(0, 24 * 60, 5):
        retry_pass(monkeypatch, minutes(minute))
        if row(db, job.id).status == 'queued':
            resets.append(minute)
            assert len(resets) == row(db, job.id).auto_retry_attempts
            fail(db, job.id)
            page = client.get(f'/job/{job.id}').text.replace('&nbsp;', ' ')
            assert (f'try {len(resets) + 1} of {MAX_AUTO_RETRIES}' in page) == (len(resets) < 8)

    assert resets == [0, 5, 15, 35, 75, 155, 315, 635]
    assert row(db, job.id).error == f'Gave up after 8 automatic retries: {ERROR}'
    errors = messages_at(caplog, logging.ERROR)
    assert len(errors) == 1 and 'Gave up on 1 download(s)' in errors[0]


# A give-up removes what the video left in staging, for a single video and for a playlist's
# video. A failure there is a WARN, and the give-up stands.
def test_give_up_removes_staging_leftovers(monkeypatch, caplog, db, make_job, library):
    single = failed_video(make_job, V1, auto_retry_attempts=MAX_AUTO_RETRIES,
                          next_auto_retry_at=minutes(-1))
    parent = make_job(url='https://www.youtube.com/playlist?list=PL1', request_type='playlist',
                      status='failed')
    child = failed_video(make_job, V2, parent_id=parent.id, auto_retry_attempts=MAX_AUTO_RETRIES,
                         next_auto_retry_at=minutes(-1))
    removed = []
    monkeypatch.setattr(worker, 'organizer_remove_staging_leftovers',
                        lambda job: removed.append(job.id))

    retry_pass(monkeypatch, T0)

    assert sorted(removed) == sorted([single.id, child.id])

    third = failed_video(make_job, V3, auto_retry_attempts=MAX_AUTO_RETRIES,
                         next_auto_retry_at=minutes(-1))

    # The organizer's cleanup as on a file it cannot remove.
    def cleanup_fails(job):
        raise OSError(13, 'Permission denied')

    monkeypatch.setattr(worker, 'organizer_remove_staging_leftovers', cleanup_fails)
    retry_pass(monkeypatch, minutes(5))

    assert row(db, third.id).error.startswith('Gave up after')
    assert any(str(third.id) in message for message in messages_at(caplog, logging.WARNING))


# In a playlist each video keeps its own count: a video at the cap is given up on alone, another
# is retried with its own count, and the playlist goes back to the queue for it.
def test_playlist_videos_keep_their_own_counts(monkeypatch, db, make_job, library):
    parent = make_job(url='https://www.youtube.com/playlist?list=PL1', request_type='playlist',
                      status='failed')
    dead = failed_video(make_job, V1, parent_id=parent.id, auto_retry_attempts=MAX_AUTO_RETRIES,
                        next_auto_retry_at=minutes(-1))
    alive = failed_video(make_job, V2, parent_id=parent.id, auto_retry_attempts=2,
                         next_auto_retry_at=minutes(-1))

    retry_pass(monkeypatch, T0)

    assert row(db, dead.id).error.startswith('Gave up after')
    assert row(db, dead.id).status == 'failed'
    stored = row(db, alive.id)
    assert (stored.status, stored.auto_retry_attempts) == ('queued', 3)
    assert row(db, parent.id).status == 'queued'
    assert row(db, parent.id).auto_retry_attempts == 0


# A playlist row and the failed videos under it, each video with `attempts` retries spent.
def failed_playlist(make_job, list_id: str, videos: dict) -> tuple:
    parent = make_job(url=f'https://www.youtube.com/playlist?list={list_id}',
                      request_type='playlist', status='failed')
    children = [
        failed_video(make_job, youtube_id, parent_id=parent.id, auto_retry_attempts=attempts,
                     next_auto_retry_at=minutes(5))
        for youtube_id, attempts in videos.items()
    ]
    return parent, children


# Whether `job_id` has its full count back: no retries spent and no next time.
def count_restarted(db, job_id: int) -> bool:
    stored = row(db, job_id)
    return (stored.auto_retry_attempts, stored.next_auto_retry_at) == (0, None)


# Retry gives a video its full count back, a video already given up on included, and for a
# playlist each video it requeues; Retry on one video of a playlist does the same for it.
def test_manual_retry_resets_attempts(client, db, make_job, library):
    gone = failed_video(make_job, V1, auto_retry_attempts=MAX_AUTO_RETRIES)
    parent, children = failed_playlist(make_job, 'PL1', {V2: 3, V3: 5})
    _, (child,) = failed_playlist(make_job, 'PL2', {V4: 2})

    for job_id in (gone.id, parent.id, child.id):
        client.post(f'/retry/{job_id}', follow_redirects=False)

    for job in (gone, *children, child):
        assert count_restarted(db, job.id), job.youtube_id
        assert row(db, job.id).status in ('queued', 'redownload')


# Retry All gives every failed video it requeues its full count back, and leaves a row it does
# not requeue as it was, updated_at included.
def test_retry_all_resets_attempts(client, db, make_job, library):
    single = failed_video(make_job, V1, auto_retry_attempts=4, next_auto_retry_at=minutes(5))
    _, (child,) = failed_playlist(make_job, 'PL1', {V2: 6})
    done = make_job(youtube_id=V3, status='completed', auto_retry_attempts=2)
    before = row(db, done.id).updated_at

    client.post('/retry-all', follow_redirects=False)

    assert count_restarted(db, single.id)
    assert count_restarted(db, child.id)
    assert (row(db, done.id).auto_retry_attempts, row(db, done.id).updated_at) == (2, before)


# A download's page says which automatic try comes next, on the page and in the section it refreshes
# from, and while one runs which it is; a playlist's page says it for each video.
def test_job_page_shows_auto_retry_count(client, db, make_job, library):
    spent = failed_video(make_job, V1, auto_retry_attempts=3)
    fresh = failed_video(make_job, V2)
    parent, _ = failed_playlist(make_job, 'PL1', {V3: 5})

    running = make_job(url=V1, status='downloading', auto_retry_attempts=2)

    # The words of a page, without the line breaks and hard spaces between them.
    def words(path: str) -> str:
        return ' '.join(client.get(path).text.replace('&nbsp;', ' ').split())

    assert f'try 4 of {MAX_AUTO_RETRIES}' in words(f'/job/{spent.id}')
    assert f'try 4 of {MAX_AUTO_RETRIES}' in words(f'/api/job/{spent.id}/section')
    assert f'try 1 of {MAX_AUTO_RETRIES}' in words(f'/job/{fresh.id}')
    assert f'try 6 of {MAX_AUTO_RETRIES}' in words(f'/job/{parent.id}')
    assert f'Automatic try 2 of {MAX_AUTO_RETRIES}' in words(f'/job/{running.id}')


# Refresh details gives each video it resets its full count back, for a single video given up on
# and for each video of a playlist that has a file.
def test_redownload_resets_attempts(client, db, make_job, library):
    gone = failed_video(make_job, V1, auto_retry_attempts=MAX_AUTO_RETRIES)
    parent, children = failed_playlist(make_job, 'PL1', {V2: 3, V3: 7})
    for child in children:
        worker.update_job(child.id, filename=f'Video [{child.youtube_id}].mp4')

    client.post(f'/job/{gone.id}/redownload', follow_redirects=False)
    client.post(f'/job/{parent.id}/redownload', follow_redirects=False)

    for job in (gone, *children):
        assert count_restarted(db, job.id), job.youtube_id


# The library walk for a due video holds no write lock: a video that once succeeded on a retry
# gets its count back first and that is committed, and a playlist's second video is searched
# with its first video's reset still unwritten, so the web can write during every walk.
def test_library_walk_holds_no_write_lock(monkeypatch, db, make_job, library):
    import sqlite3

    from youtube_manager import jobstate

    make_job(youtube_id=V2, status='completed', auto_retry_attempts=1)
    job = failed_video(make_job)
    failed_playlist(make_job, 'PL1', {V3: 0, V4: 0})
    path = database.database_file()
    writes: list[bool] = []

    # Stands in for the walk: another connection tries to take the write lock without waiting.
    def walk(target, search_paths):
        other = sqlite3.connect(path, timeout=0, isolation_level=None)
        try:
            other.execute('BEGIN IMMEDIATE')
            other.execute('ROLLBACK')
            writes.append(True)
        except sqlite3.OperationalError:
            writes.append(False)
        finally:
            other.close()
        return None

    monkeypatch.setattr(jobstate, 'find_existing_media', walk)
    retry_pass(monkeypatch, minutes(5))

    assert writes == [True, True, True]
    assert row(db, job.id).status == 'queued'


# A delete or a cancel that the web commits while the pass searches the library wins: the pass
# drops its reset of that video instead of writing it back to queued over the user's change. For
# a playlist, the whole job keeps what is stored: its other video and the playlist row too.
def test_change_during_the_walk_wins(monkeypatch, db, make_job, library):
    import sqlite3

    from youtube_manager import jobstate

    deleted = failed_video(make_job, V1)
    cancelled = failed_video(make_job, V2)
    kept = failed_video(make_job, V3)
    parent, (gone, sibling) = failed_playlist(make_job, 'PL1', {V4: 0, 'eeeeeeeeeee': 0})
    path = database.database_file()
    changes = {
        deleted.id: "status = 'deleted'",
        cancelled.id: 'cancel_requested = 1',
        gone.id: "status = 'deleted'",
    }

    # Stands in for the walk of each video: the web changes the deleted and the cancelled one.
    def walk(target, search_paths):
        if target.id in changes:
            other = sqlite3.connect(path, timeout=5, isolation_level=None)
            try:
                other.execute(f'UPDATE downloads SET {changes[target.id]} WHERE id = ?', (target.id,))
            finally:
                other.close()
        return None

    monkeypatch.setattr(jobstate, 'find_existing_media', walk)
    retry_pass(monkeypatch, minutes(5))

    assert row(db, deleted.id).status == 'deleted'
    assert row(db, gone.id).status == 'deleted'
    assert (row(db, sibling.id).status, row(db, sibling.id).auto_retry_attempts) == ('failed', 0)
    assert row(db, parent.id).status == 'failed'
    stored = row(db, cancelled.id)
    assert (stored.status, stored.cancel_requested, stored.auto_retry_attempts) == ('failed', True, 0)
    assert (row(db, kept.id).status, row(db, kept.id).auto_retry_attempts) == ('queued', 1)


# From the check for changes made during the walk until the commit, the pass holds the write
# lock, so no web delete or cancel can land between the check and the write.
def test_no_write_between_the_check_and_the_commit(monkeypatch, db, make_job, library):
    import sqlite3

    job = failed_video(make_job)
    path = database.database_file()
    check = worker.changed_since_read
    writes: list[bool] = []

    # Right after the check, the web tries to delete the video without waiting for the lock.
    def check_then_web_write(session, rows):
        changed = check(session, rows)
        other = sqlite3.connect(path, timeout=0, isolation_level=None)
        try:
            other.execute("UPDATE downloads SET status = 'deleted' WHERE id = ?", (job.id,))
            writes.append(True)
        except sqlite3.OperationalError:
            writes.append(False)
        finally:
            other.close()
        return changed

    monkeypatch.setattr(worker, 'changed_since_read', check_then_web_write)
    retry_pass(monkeypatch, T0)

    assert writes == [False]
    assert row(db, job.id).status == 'queued'


# A video given up on in this pass is checked too: when the web retries it while the pass
# searches the library for another video, it stays queued, gets no "gave up" error, and its
# staging files are not cleaned up.
def test_give_up_yields_to_a_web_retry_during_the_walk(monkeypatch, db, make_job, library):
    import sqlite3

    from youtube_manager import jobstate

    searched = failed_video(make_job, V1)
    spent = failed_video(make_job, V2, auto_retry_attempts=MAX_AUTO_RETRIES,
                         next_auto_retry_at=minutes(-1))
    path = database.database_file()
    cleaned = []

    # Stands in for the walk of the first video: the web retries the spent one meanwhile.
    def walk(target, search_paths):
        other = sqlite3.connect(path, timeout=5, isolation_level=None)
        try:
            other.execute(
                "UPDATE downloads SET status = 'queued', auto_retry_attempts = 0, "
                'next_auto_retry_at = NULL WHERE id = ?', (spent.id,),
            )
        finally:
            other.close()
        return None

    monkeypatch.setattr(jobstate, 'find_existing_media', walk)
    monkeypatch.setattr(worker, 'remove_cancelled_leftovers', cleaned.append)
    retry_pass(monkeypatch, T0)

    stored = row(db, spent.id)
    assert (stored.status, stored.error) == ('queued', ERROR)
    assert cleaned == []
    assert row(db, searched.id).status == 'queued'


# The same inside a playlist: one video is reset and one given up, and the web deletes the reset
# one during its search. The whole playlist keeps what is stored: the deleted video stays
# deleted, the spent one is not given up, the playlist row stays failed, nothing is cleaned up.
def test_playlist_with_a_give_up_yields_to_a_web_delete(monkeypatch, db, make_job, library):
    import sqlite3

    from youtube_manager import jobstate

    parent, (searched, spent) = failed_playlist(make_job, 'PL1', {V1: 0, V2: MAX_AUTO_RETRIES})
    path = database.database_file()
    cleaned = []

    # Stands in for the walk of the first video: the web deletes it meanwhile.
    def walk(target, search_paths):
        other = sqlite3.connect(path, timeout=5, isolation_level=None)
        try:
            other.execute("UPDATE downloads SET status = 'deleted' WHERE id = ?", (searched.id,))
        finally:
            other.close()
        return None

    monkeypatch.setattr(jobstate, 'find_existing_media', walk)
    monkeypatch.setattr(worker, 'remove_cancelled_leftovers', cleaned.append)
    retry_pass(monkeypatch, minutes(5))

    assert row(db, searched.id).status == 'deleted'
    assert (row(db, spent.id).status, row(db, spent.id).error) == ('failed', ERROR)
    assert row(db, parent.id).status == 'failed'
    assert cleaned == []


# An address yt-dlp does not support never works, so its job stays failed, whether it asked for a
# video or a playlist and whatever warnings came first. Another failure is retried in the same
# pass, and the Retry button still works.
def test_unsupported_url_is_not_retried(client, monkeypatch, db, make_job, library):
    refused = 'ERROR: Unsupported URL: https://www.youtube.com/results'
    video = make_job(status='failed', error=refused, auto_retry_attempts=4,
                     next_auto_retry_at=minutes(-1))
    playlist = make_job(status='failed', error=f'WARNING: example\n{refused}',
                        request_type='playlist')
    other = failed_video(make_job)

    retry_pass(monkeypatch, T0)

    assert row(db, video.id).status == 'failed'
    assert row(db, video.id).error == refused
    assert row(db, playlist.id).status == 'failed'
    assert row(db, other.id).status == 'queued'

    client.post(f'/retry/{video.id}', follow_redirects=False)
    assert row(db, video.id).status == 'queued'
