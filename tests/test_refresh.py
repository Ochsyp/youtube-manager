# -------------------------------------------------------
# Refresh tests
#
# "Refresh details" on finished downloads: what is finished stays so when the lookup fails or a
# person cancels it, the pages say what failed and why, a file that is gone still fails, and a
# limit on YouTube's side ends the waiting refreshes and slows the retries of new downloads.
# -------------------------------------------------------

import subprocess
from datetime import datetime, timedelta, timezone

import pytest

from youtube_manager import worker
from youtube_manager.database import Download
from youtube_manager.jobstate import (
    LIBRARY_OUT_OF_REACH_ERROR, MAX_AUTO_RETRIES, next_try, original_message, refresh_failed_error,
)

T0 = datetime(2026, 3, 1, 12, 0, tzinfo=timezone.utc)
V1, V2, V3 = 'aaaaaaaaaaa', 'bbbbbbbbbbb', 'ccccccccccc'
BOT = "ERROR: [youtube] a: Sign in to confirm you're not a bot. Use --cookies"
PRIVATE = 'ERROR: [youtube] a: Private video. Sign in if you have been granted access'
LIMITED = 'YouTube limits this connection for now.'
LATER = 'Try again in a few hours.'


# Have every yt-dlp lookup fail with `error`; returns the list of addresses asked for.
def refuse_lookups(monkeypatch, error: str = BOT) -> list[str]:
    asked = []

    # Stands in for run_command: yt-dlp exits 1 with `error` on stderr.
    def refuse(command, *args, **kwargs):
        asked.append(command[-1])
        raise subprocess.CalledProcessError(1, command, '', error)

    monkeypatch.setattr(worker, 'run_command', refuse)
    return asked


# A finished video whose file is in the library, with `fields` on top.
def filed_video(make_job, library, youtube_id: str = V1, **fields) -> Download:
    path = library.media / f'Video {youtube_id} [{youtube_id}].mp4'
    path.write_bytes(b'video')
    values = {
        'url': f'https://www.youtube.com/watch?v={youtube_id}', 'youtube_id': youtube_id,
        'title': f'Video {youtube_id}', 'status': 'completed', 'filename': str(path),
        'completed_at': T0, 'organized_at': T0, 'progress': '100%',
    }
    return make_job(**{**values, **fields})


# A finished playlist.
def playlist(make_job, **fields) -> Download:
    values = {'url': 'https://www.youtube.com/playlist?list=PLexample', 'title': 'Example list',
              'request_type': 'playlist', 'status': 'completed', 'completed_at': T0,
              'created_at': T0 - timedelta(hours=1)}
    return make_job(**{**values, **fields})


# Work through the queue as the main loop does, up to a sane number of jobs.
def work(limit: int = 20) -> None:
    for _ in range(limit):
        job = worker.get_next_job()
        if job is None:
            return
        worker.run_job_guarded(job)
    raise AssertionError('the queue never ran empty')


# The stored row of `job`, read fresh.
def stored(db, job) -> Download:
    with db() as session:
        return session.get(Download, job.id)


# A stored time as an aware UTC time; SQLite hands it back naive.
def aware(value):
    return None if value is None else value.replace(tzinfo=timezone.utc)


# =======================================================
#              A FINISHED VIDEO STAYS FINISHED
# =======================================================

# Any failed lookup leaves the video finished as it was, and its own page and the History say why.
@pytest.mark.parametrize(('error', 'why'), [
    (BOT, f'{LIMITED} {LATER}'),
    (PRIVATE, 'This video is private.'),
])
def test_failed_refresh_keeps_the_video_finished(client, monkeypatch, db, make_job, library, error, why):
    refuse_lookups(monkeypatch, error)
    job = filed_video(make_job, library)

    client.post(f'/job/{job.id}/redownload')
    work()

    row = stored(db, job)
    assert (row.status, row.filename, aware(row.completed_at)) == ('completed', job.filename, T0)
    page = client.get(f'/job/{job.id}').text
    history = client.get('/history').text
    for text in (page, history):
        assert 'The details could not be refreshed (' in text and why in text
    assert (LATER in page) == (error == BOT)
    assert original_message(row) == error
    assert 'Refresh failed' not in page

    # Nothing asks YouTube again by itself.
    asked = refuse_lookups(monkeypatch)
    worker.retry_failed_jobs()
    work()
    assert asked == [] and stored(db, job).status == 'completed'


# The next refresh that works takes the line away.
def test_a_refresh_that_works_removes_the_line(client, monkeypatch, db, make_job, library):
    job = filed_video(make_job, library, error=refresh_failed_error(BOT, T0))
    assert 'could not be refreshed' in client.get(f'/job/{job.id}').text
    monkeypatch.setattr(worker, 'discover_metadata', lambda job, **kwargs: {'title': 'Example'})
    monkeypatch.setattr(worker, 'organizer_organize_single_job', lambda job_id, tick: True)

    client.post(f'/job/{job.id}/redownload')
    work()

    assert (stored(db, job).status, stored(db, job).error) == ('completed', None)
    assert 'could not be refreshed' not in client.get(f'/job/{job.id}').text


# A file that moved within the library is found by its id, and the row points at it again.
def test_failed_refresh_follows_a_moved_file(client, monkeypatch, db, make_job, library):
    refuse_lookups(monkeypatch)
    job = filed_video(make_job, library)
    moved = library.media / f'Renamed [{V1}].mkv'
    (library.media / f'Video {V1} [{V1}].mp4').rename(moved)

    client.post(f'/job/{job.id}/redownload')
    work()

    assert (stored(db, job).status, stored(db, job).filename) == ('completed', str(moved))


# Without its file, or with the library disk away, the video is failed as any download is.
def test_failed_refresh_without_the_file_fails(client, monkeypatch, db, make_job, library):
    refuse_lookups(monkeypatch)
    job = filed_video(make_job, library)
    (library.media / f'Video {V1} [{V1}].mp4').unlink()

    client.post(f'/job/{job.id}/redownload')
    work()

    row = stored(db, job)
    assert (row.status, row.error) == ('failed', BOT)
    page = client.get(f'/job/{job.id}').text
    assert LIMITED in page and 'could not be refreshed' not in page


# The copy another download holds is not this video's file: with its own gone, it fails.
def test_the_file_of_another_download_does_not_count(client, monkeypatch, db, make_job, library):
    refuse_lookups(monkeypatch)
    job = filed_video(make_job, library)
    other = library.media / f'Other name [{V1}].mp4'
    (library.media / f'Video {V1} [{V1}].mp4').rename(other)
    make_job(youtube_id=V1, status='completed', filename=str(other))

    client.post(f'/job/{job.id}/redownload')
    work()

    assert (stored(db, job).status, stored(db, job).filename) == ('failed', job.filename)


# An unexpected error during a refresh is no reason to lose the video either.
def test_a_crashed_refresh_keeps_the_video_finished(client, monkeypatch, db, make_job, library):
    def crash(job):
        raise OSError('Example fault')

    monkeypatch.setattr(worker, 'redownload_or_rename', crash)
    job = filed_video(make_job, library)
    client.post(f'/job/{job.id}/redownload')
    work()

    assert stored(db, job).status == 'completed'
    assert 'Example fault' in client.get(f'/job/{job.id}').text


# A finished file in staging that cannot be renamed is kept under the name it has.
def test_failed_rename_keeps_the_existing_file(client, monkeypatch, db, make_job, library):
    path = library.staging / f'Old name [{V1}].mp4'
    path.write_bytes(b'video')
    job = make_job(youtube_id=V1, title='Old name', status='completed', filename=str(path))
    monkeypatch.setattr(worker, 'discover_metadata', lambda job, **kwargs: {'id': V1, 'title': 'New name'})
    target = library.staging / f'New name [{V1}].mp4'
    monkeypatch.setattr(worker, 'resolve_expected_output_path', lambda *args: target)
    monkeypatch.setattr(worker, 'resolve_output_template', lambda job: str(target))
    monkeypatch.setattr(worker, 'finalize_after_download', lambda job: None)

    def refuse(self, target):
        raise PermissionError('Example fault')

    monkeypatch.setattr(type(path), 'rename', refuse)
    client.post(f'/job/{job.id}/redownload')
    work()

    assert (stored(db, job).status, stored(db, job).filename) == ('completed', str(path))


# An error left on the row from before it finished is not shown.
def test_an_old_error_on_a_finished_video_stays_hidden(client, make_job, library):
    job = filed_video(make_job, library, error=BOT)
    parent = playlist(make_job, error='Parent metadata refresh failed')
    filed_video(make_job, library, V2, parent_id=parent.id, error=BOT)

    for page in (f'/job/{job.id}', f'/job/{parent.id}', '/history'):
        text = client.get(page).text
        assert 'not a bot' not in text and 'could not be refreshed' not in text
        assert 'Parent metadata' not in text


# =======================================================
#                  CANCELLING A REFRESH
# =======================================================

# A refresh cancelled before or during its lookup leaves the video finished, without a line.
@pytest.mark.parametrize('during', [False, True])
def test_cancelled_refresh_keeps_the_video_finished(client, monkeypatch, db, make_job, library, during):
    job = filed_video(make_job, library)
    client.post(f'/job/{job.id}/redownload')
    if during:
        def cancel_and_refuse(command, *args, **kwargs):
            client.post(f'/cancel/{job.id}')
            raise subprocess.CalledProcessError(1, command, '', BOT)

        monkeypatch.setattr(worker, 'run_command', cancel_and_refuse)
    else:
        assert refuse_lookups(monkeypatch) == []
        client.post(f'/cancel/{job.id}')
    work()

    row = stored(db, job)
    assert (row.status, row.cancel_requested, row.error) == ('completed', False, None)
    assert 'could not be refreshed' not in client.get(f'/job/{job.id}').text


# The same for a playlist whose videos are all finished. With one that is not, it is cancelled, and
# the refresh had left that video as it was.
@pytest.mark.parametrize(('second', 'expected'), [('completed', 'completed'), ('failed', 'cancelled')])
def test_cancelled_refresh_of_a_playlist(client, monkeypatch, db, make_job, library, second, expected):
    asked = refuse_lookups(monkeypatch)
    parent = playlist(make_job)
    first = filed_video(make_job, library, V1, parent_id=parent.id)
    other = filed_video(make_job, library, V2, parent_id=parent.id) if second == 'completed' else (
        make_job(youtube_id=V2, parent_id=parent.id, status='failed', error=PRIVATE))

    client.post(f'/job/{parent.id}/redownload')
    client.post(f'/cancel/{parent.id}')
    work()

    assert [stored(db, job).status for job in (parent, first, other)] == [
        expected, 'completed', second]
    assert stored(db, parent).cancel_requested is False and asked == []


# Without its file there is nothing finished to keep, so a cancelled refresh is a cancelled one.
def test_cancelled_refresh_without_the_file(client, db, make_job, library):
    job = filed_video(make_job, library)
    (library.media / f'Video {V1} [{V1}].mp4').unlink()
    client.post(f'/job/{job.id}/redownload')
    client.post(f'/cancel/{job.id}')
    work()

    assert stored(db, job).status == 'cancelled'


# A refresh that works keeps the day the video finished, so the library does not list it as new: for
# a file in the library, and for one still in staging that gets the name of its new title.
@pytest.mark.parametrize('place', ['library', 'staging'])
def test_refresh_keeps_the_finish_date(client, monkeypatch, db, make_job, library, place):
    job = filed_video(make_job, library)
    path = library.staging / f'Old title [{V1}].mp4'
    if place == 'staging':
        path.write_bytes(b'video')
        worker.update_job(job.id, filename=str(path))
    renamed = library.staging / f'New title [{V1}].mp4'
    monkeypatch.setattr(worker, 'discover_metadata', lambda job, **kwargs: {'title': 'New title'})
    monkeypatch.setattr(worker, 'resolve_expected_output_path', lambda job, *args: renamed)
    monkeypatch.setattr(worker, 'organizer_organize_single_job', lambda job_id, tick: True)
    monkeypatch.setattr(worker, 'organizer_scan_and_process', lambda tick: None)

    client.post(f'/job/{job.id}/redownload')
    work()

    row = stored(db, job)
    assert (row.status, aware(row.completed_at)) == ('completed', T0)
    assert row.filename == (job.filename if place == 'library' else str(renamed))


# =======================================================
#                  PLAYLISTS AND LIMITS
# =======================================================

# A playlist whose own lookup failed says so and stays finished with its videos.
def test_playlist_lookup_that_fails_shows_its_own_line(client, monkeypatch, db, make_job, library):
    parent = playlist(make_job)
    child = filed_video(make_job, library, parent_id=parent.id)

    # The playlist's lookup fails, the video's works.
    def lookup(command, *args, **kwargs):
        if 'playlist' in command[-1]:
            raise subprocess.CalledProcessError(1, command, '', 'ERROR: [youtube:tab] a: Something broke')
        return subprocess.CompletedProcess(command, 0, '{"title": "Video"}', '')

    monkeypatch.setattr(worker, 'run_command', lookup)
    monkeypatch.setattr(worker, 'organizer_organize_single_job', lambda job_id, tick: True)
    client.post(f'/job/{parent.id}/redownload')
    work()

    assert [stored(db, job).status for job in (parent, child)] == ['completed', 'completed']
    page = client.get(f'/job/{parent.id}').text
    assert page.count('could not be refreshed') == 1 and 'Something broke' in page


# In a playlist where one video failed and one could not be refreshed, each row tells its own.
def test_mixed_playlist(client, monkeypatch, db, make_job, library):
    parent = playlist(make_job)
    kept = filed_video(make_job, library, V1, parent_id=parent.id)
    lost = filed_video(make_job, library, V2, parent_id=parent.id)
    fine = filed_video(make_job, library, V3, parent_id=parent.id)
    (library.media / f'Video {V2} [{V2}].mp4').unlink()

    # Everything but the third video is private.
    def lookup(job, **kwargs):
        if job.id in (parent.id, fine.id):
            return {'title': job.title}
        worker.update_job(job.id, error=PRIVATE)
        return None

    monkeypatch.setattr(worker, 'discover_metadata', lookup)
    monkeypatch.setattr(worker, 'organizer_organize_single_job', lambda job_id, tick: True)
    client.post(f'/job/{parent.id}/redownload')
    work()

    assert [stored(db, job).status for job in (parent, kept, lost, fine)] == [
        'failed', 'completed', 'failed', 'completed']
    page = client.get(f'/job/{parent.id}').text
    assert '1 of 3 videos failed' in page and page.count('could not be refreshed') == 1

    # Once the lost one is there again, the playlist is finished and counts the other.
    worker.update_job(lost.id, status='completed', error=None)
    page = client.get('/history').text
    assert 'The details of 1 of 3 videos could not be refreshed (' in page
    worker.update_job(lost.id, error=refresh_failed_error(PRIVATE, T0))
    worker.update_job(fine.id, error=refresh_failed_error(BOT, T0))
    page = client.get('/history').text
    assert 'The details of all 3 videos could not be refreshed (' in page
    assert 'The reasons differ.' in page


# One bot check ends every refresh that waits, a playlist's and its videos' too: YouTube is asked
# once. A download that waits keeps its place.
def test_a_limit_stops_the_waiting_refreshes(client, monkeypatch, db, make_job, library):
    asked = refuse_lookups(monkeypatch)
    single = filed_video(make_job, library, V1)
    parent = playlist(make_job)
    children = [filed_video(make_job, library, video, parent_id=parent.id) for video in (V2, V3)]
    for job in (single, parent):
        client.post(f'/job/{job.id}/redownload')
    waiting = make_job(youtube_id='ddddddddddd')

    worker.process_job(worker.get_next_job())

    assert len(asked) == 1
    for job in (single, parent, *children):
        assert (stored(db, job).status, aware(stored(db, job).completed_at)) == ('completed', T0)
        assert f'{LIMITED} {LATER}' in client.get(f'/job/{job.id}').text
    # The playlist's page gives the shared reason once and marks its videos.
    page = client.get(f'/job/{parent.id}').text
    assert (page.count(LATER), page.count('Finished, details not refreshed')) == (1, 2)
    assert stored(db, waiting).status == 'queued'


# The library is searched once per refused lookup, for the video it was about, however many others
# without a file wait.
def test_a_limit_does_not_search_for_every_waiting_video(client, monkeypatch, make_job, library):
    refuse_lookups(monkeypatch)
    searched = []
    monkeypatch.setattr(worker, 'find_existing_media', lambda job, **kwargs: searched.append(job.id))
    jobs = [filed_video(make_job, library, video) for video in (V1, V2, V3)]
    for job, video in zip(jobs, (V1, V2, V3)):
        (library.media / f'Video {video} [{video}].mp4').unlink()
        client.post(f'/job/{job.id}/redownload')
    work()

    assert searched == [job.id for job in jobs]


# A playlist asked for today whose videos were all there before finishes today, so the start page
# lists it as just finished.
def test_new_playlist_of_old_videos_finishes_now(client, db, make_job, library):
    old = filed_video(make_job, library)
    parent = playlist(
        make_job, status='expanding', completed_at=None, created_at=datetime.now(timezone.utc))

    worker.create_child_jobs(parent, [V1])

    assert stored(db, old).parent_id == parent.id
    assert aware(stored(db, parent).completed_at) > datetime.now(timezone.utc) - timedelta(minutes=1)
    assert 'Example list' in client.get('/').text


# Any other failure says nothing about the next video, so the waiting ones are still tried.
def test_another_failure_stops_nothing(client, monkeypatch, make_job, library):
    asked = refuse_lookups(monkeypatch, PRIVATE)
    for video in (V1, V2):
        client.post(f'/job/{filed_video(make_job, library, video).id}/redownload')
    work()

    assert len(asked) == 2


# =======================================================
#              VIDEOS THAT FAILED BEFORE 1.5.0
# =======================================================

# A video an earlier release failed on a refresh is finished again at the worker's next pass, also
# one given up on or inside a playlist, without a question to YouTube. The line keeps the old time.
@pytest.mark.parametrize('error', [BOT, f'Gave up after 8 automatic retries: {BOT}'])
def test_videos_failed_before_come_right(client, monkeypatch, db, make_job, library, error):
    asked = refuse_lookups(monkeypatch)
    fields = {'status': 'failed', 'error': error, 'auto_retry_attempts': MAX_AUTO_RETRIES,
              'updated_at': T0, 'organized_at': None}
    single = filed_video(make_job, library, V1, **fields)
    parent = playlist(make_job, status='failed')
    child = filed_video(make_job, library, V2, parent_id=parent.id, **fields)

    worker.retry_failed_jobs()
    work()

    assert asked == []
    assert [stored(db, job).status for job in (single, parent, child)] == ['completed'] * 3
    assert stored(db, single).auto_retry_attempts == 0
    page = client.get(f'/job/{single.id}').text
    assert '2026-03-01T12:00' in page.split('could not be refreshed')[1][:80]
    assert f'{LIMITED} {LATER}' in page


# A failed video without its file goes the usual way, and so does one whose lookup had worked
# before the library went away: its refresh has only to be finished.
def test_other_failed_videos_are_retried(db, make_job, library):
    gone = filed_video(make_job, library, V1, status='failed', error=PRIVATE)
    (library.media / f'Video {V1} [{V1}].mp4').unlink()
    back = filed_video(make_job, library, V2, status='failed', error=LIBRARY_OUT_OF_REACH_ERROR)

    worker.retry_failed_jobs()

    assert [stored(db, job).status for job in (gone, back)] == ['queued', 'redownload']


# =======================================================
#              RETRIES WHILE YOUTUBE LIMITS
# =======================================================

# A video that keeps meeting the bot check is retried 1, 2, 4 and then 6 hours after each failure,
# 8 times in all, and given up on after that. The page announces each time.
def test_retry_schedule_while_limited(monkeypatch, db, make_job, library):
    clock = [T0]
    monkeypatch.setattr(worker, 'utcnow', lambda: clock[0])
    job = make_job(youtube_id=V1)
    worker.update_job(job.id, status='failed', error=BOT)

    waits = []
    while stored(db, job).auto_retry_attempts < MAX_AUTO_RETRIES:
        failed_at = clock[0]
        row = stored(db, job)
        announced = next_try(row, now=failed_at)
        assert announced.number == row.auto_retry_attempts + 1
        clock[0] = announced.at - timedelta(seconds=1)
        worker.retry_failed_jobs()
        assert stored(db, job).status == 'failed'
        clock[0] = announced.at
        worker.retry_failed_jobs()
        assert stored(db, job).status == 'queued'
        waits.append((clock[0] - failed_at) / timedelta(hours=1))
        worker.update_job(job.id, status='failed', error=BOT)

    assert waits == [1, 2, 4, 6, 6, 6, 6, 6]
    assert next_try(stored(db, job), now=clock[0]) is None
    clock[0] += timedelta(hours=6)
    worker.retry_failed_jobs()
    row = stored(db, job)
    assert row.status == 'failed' and row.error.startswith('Gave up after 8')


# Another error keeps the short first wait.
def test_other_errors_keep_the_short_wait(db, make_job, library):
    job = make_job(youtube_id=V1)
    worker.update_job(job.id, status='failed', error='ERROR: HTTP Error 403: Forbidden')

    assert stored(db, job).next_auto_retry_at is None
    worker.retry_failed_jobs()
    assert stored(db, job).status == 'queued'


# A new playlist that meets the bot check keeps YouTube's reason and waits as a video does, instead
# of asking at every pass; one that failed for another reason is counted too, with the shorter wait.
def test_new_playlist_waits_while_limited(client, monkeypatch, db, make_job, library):
    asked = refuse_lookups(monkeypatch)
    parent = playlist(make_job, status='queued', completed_at=None, title=None)
    work()

    row = stored(db, parent)
    assert (row.status, row.error, len(asked)) == ('failed', BOT, 1)
    assert LIMITED in client.get('/').text
    wait = aware(row.next_auto_retry_at) - datetime.now(timezone.utc)
    assert timedelta(minutes=58) < wait <= timedelta(hours=1)
    with db() as session:
        announced = next_try(session.get(Download, parent.id))
    assert announced == (aware(row.next_auto_retry_at), 1)
    worker.retry_failed_jobs()
    assert stored(db, parent).status == 'failed'

    worker.update_job(parent.id, next_auto_retry_at=T0)
    worker.retry_failed_jobs()
    assert (stored(db, parent).status, stored(db, parent).auto_retry_attempts) == ('queued', 1)

    worker.update_job(parent.id, status='failed', error='No videos found', next_auto_retry_at=T0)
    worker.retry_failed_jobs()
    row = stored(db, parent)
    assert (row.status, row.auto_retry_attempts) == ('queued', 2)
    wait = aware(row.next_auto_retry_at) - datetime.now(timezone.utc)
    assert timedelta(minutes=8) < wait <= timedelta(minutes=10)


# A download that is not tried again by itself says when a click is worth it after a limit only.
@pytest.mark.parametrize(('error', 'later'), [(BOT, True), (PRIVATE, False)])
def test_given_up_download_says_when_to_try(client, make_job, error, later):
    job = make_job(status='failed', error=f'Gave up after 8 automatic retries: {error}',
                   auto_retry_attempts=MAX_AUTO_RETRIES)

    for page in ('/', '/history', f'/job/{job.id}'):
        assert (LATER in client.get(page).text) is later
