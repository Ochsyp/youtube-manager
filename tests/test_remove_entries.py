# -------------------------------------------------------
# Remove entries without a file
#
# A failed or cancelled job that has no file can be taken off the list, on its own or with the bulk
# button. The row stays, marked 'deleted', so a subscription still knows the video and adding the
# address again queues it. A queued or running job is refused.
# -------------------------------------------------------

import re

import pytest

from youtube_manager import worker
from youtube_manager.database import Download, Subscription

V1, V2, V3 = (f'aaaaaaaaaa{n}' for n in range(1, 4))
CONFIRM_REMOVE = 'Remove this entry from the list?'
CONFIRM_DELETE = 'Delete this download and its file(s)?'


# Insert a video row for `youtube_id` with `fields` on top.
def video(make_job, youtube_id: str, **fields) -> Download:
    return make_job(url=f'https://www.youtube.com/watch?v={youtube_id}', youtube_id=youtube_id,
                    **fields)


# The stored row for `job_id`, read in a fresh session.
def stored(db, job_id: int) -> Download:
    with db() as session:
        return session.get(Download, job_id)


# The data-* attributes of the row checkbox of `job_id` on `page`, or None when it lists no such row.
def row_flags(client, page: str, job_id: int) -> dict | None:
    found = re.search(rf'<input type="checkbox" name="job_ids" value="{job_id}"[^>]*>', client.get(page).text)
    return dict(re.findall(r'data-([a-z-]+)="(\d)"', found[0])) if found else None


# Every page that shows such an entry offers its removal, with a confirm text that speaks of no
# file, and a removed one is gone from the lists.
@pytest.mark.parametrize('status', ['failed', 'cancelled'])
def test_entry_without_a_file_can_be_removed(client, db, make_job, library, status):
    job = video(make_job, V1, status=status)

    for page in ('/', '/history'):
        assert row_flags(client, page, job.id) | {'deletable': '1', 'has-files': '0'} == (
            row_flags(client, page, job.id))
    for page in ('/', '/history', f'/job/{job.id}'):
        text = client.get(page).text
        assert f'action="/job/{job.id}/delete"' in text
        assert CONFIRM_REMOVE in text and CONFIRM_DELETE not in text

    response = client.post(f'/job/{job.id}/delete')

    assert 'Removed 1 without a file from the list.' in response.text
    assert stored(db, job.id).status == 'deleted'
    assert row_flags(client, '/', job.id) is None
    assert row_flags(client, '/history', job.id) is None


# A playlist that failed before it listed a video is such an entry too.
def test_playlist_without_videos_can_be_removed(client, db, make_job, library):
    job = make_job(url='https://www.youtube.com/playlist?list=PLexample', request_type='playlist',
                   status='failed')

    assert row_flags(client, '/', job.id)['deletable'] == '1'
    client.post(f'/job/{job.id}/delete')

    assert stored(db, job.id).status == 'deleted'


# A job with a file keeps the text that says the file goes.
def test_job_with_a_file_keeps_the_delete_text(client, make_job, library):
    job = video(make_job, V1, status='completed', filename=str(library.media / 'a.mp4'))

    assert row_flags(client, '/history', job.id)['has-files'] == '1'
    assert CONFIRM_DELETE in client.get(f'/job/{job.id}').text


# A queued or running job is offered no removal, and both routes refuse it.
@pytest.mark.parametrize('status', ['queued', 'metadata', 'expanding', 'downloading', 'redownload'])
def test_active_job_is_refused(client, db, make_job, library, status):
    job = video(make_job, V1, status=status)

    assert row_flags(client, '/', job.id)['deletable'] == '0'
    assert '/delete"' not in client.get(f'/job/{job.id}').text
    client.post(f'/job/{job.id}/delete')
    client.post('/bulk/delete', data={'job_ids': [job.id], 'return_to': '/'})

    assert stored(db, job.id).status == status


# The bulk button removes the entries, deletes the files and counts the two apart; what still runs
# is left alone.
def test_bulk_delete_counts_files_and_entries_apart(client, db, make_job, library):
    media = library.media / f'Title [{V1}].mp4'
    media.write_bytes(b'video')
    filed = video(make_job, V1, status='completed', filename=str(media))
    failed = video(make_job, V2, status='failed')
    running = video(make_job, V3, status='downloading')

    response = client.post(
        '/bulk/delete', data={'job_ids': [filed.id, failed.id, running.id], 'return_to': '/'})

    assert ('Deleted 1 file(s); removed 1 without a file from the list; '
            '1 still in progress were left alone.') in response.text
    assert not media.exists()
    assert [stored(db, job.id).status for job in (filed, failed, running)] == [
        'deleted', 'deleted', 'downloading']


# The partial download a failed job left in staging goes with its entry: no list shows the row any
# more, so nothing would clean it up later. Another video's partial stays.
def test_removal_cleans_up_the_partial_download(client, make_job, library):
    partial = library.staging / f'Title [{V1}].mp4.part'
    other = library.staging / f'Title [{V2}].mp4.part'
    for path in (partial, other):
        path.write_bytes(b'half')
    job = video(make_job, V1, status='failed')

    client.post(f'/job/{job.id}/delete')

    assert not partial.exists() and other.exists()


# An automatic retry that takes the job up while its entry is being removed is told to stop: the
# worker sees the cancel, and the row stays removed.
def test_removal_stops_a_retry_that_just_started(client, db, make_job, library, monkeypatch):
    job = video(make_job, V1, status='failed')

    # Stands in for the cleanup: the worker's retry starts the download meanwhile.
    def retried(target):
        worker.retry_failed_jobs()
        worker.update_job(job.id, status='downloading')

    monkeypatch.setattr('youtube_manager.app.remove_staging_leftovers', retried)
    client.post(f'/job/{job.id}/delete')

    assert stored(db, job.id).status == 'deleted'
    assert worker.is_cancelled(job.id)


# A cleanup that fails is logged, and the entry is removed all the same.
def test_removal_survives_a_failed_cleanup(client, db, make_job, library, monkeypatch, caplog):
    def broken(job):
        raise OSError('read-only file system')

    monkeypatch.setattr('youtube_manager.app.remove_staging_leftovers', broken)
    job = video(make_job, V1, status='failed')

    client.post(f'/job/{job.id}/delete')

    assert stored(db, job.id).status == 'deleted'
    assert 'read-only file system' in caplog.text


# The subscription that found the video does not queue it again, and adding its address does,
# without a second row.
def test_removed_video_stays_known_and_can_be_added_again(client, db, make_job, library):
    job = video(make_job, V1, status='cancelled', cancel_requested=True)
    client.post(f'/job/{job.id}/delete')

    with db() as session:
        subscription = Subscription(subscription_type='playlist',
                                    url='https://www.youtube.com/playlist?list=PLexample')
        session.add(subscription)
        session.flush()
        worker.create_download_jobs_for_subscription(session, subscription, [V1])
        session.commit()
        assert session.query(Download).count() == 1
    assert stored(db, job.id).status == 'deleted'

    client.post('/add', data={'url': job.url, 'request_type': 'video'})

    row = stored(db, job.id)
    assert (row.status, row.cancel_requested) == ('queued', False)
    with db() as session:
        assert session.query(Download).count() == 1


# A playlist cancelled and then removed while the worker still lists its videos gets none queued,
# and does not come back to the list.
def test_removal_during_a_scan_still_cancels_it(client, db, make_job, library, monkeypatch):
    job = make_job(url='https://www.youtube.com/playlist?list=PLexample', request_type='playlist',
                   status='expanding')

    # Stands in for the scan: the user cancels and removes the playlist meanwhile.
    def scan(url, *args, **kwargs):
        client.post(f'/cancel/{job.id}')
        client.post(f'/job/{job.id}/delete')
        return [V1, V2], None

    monkeypatch.setattr(worker, 'discover_metadata', lambda *args, **kwargs: {'title': 'Example'})
    monkeypatch.setattr(worker, 'scan_video_ids', scan)
    worker.expand_playlist(job)
    assert worker.create_child_jobs(job, [V1]) == 0

    assert stored(db, job.id).status == 'deleted'
    with db() as session:
        assert session.query(Download).count() == 1
