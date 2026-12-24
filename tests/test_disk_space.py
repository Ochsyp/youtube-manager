# -------------------------------------------------------
# Free disk space tests
#
# The line about free space on the start page: its words for one disk and two, the level at which it
# becomes a warning, a disk that is missing, does not know its size or hangs, and that no path shows.
# -------------------------------------------------------

import re
import threading
import time
from collections import namedtuple
from types import SimpleNamespace

import pytest

from youtube_manager import diskspace
from youtube_manager.diskspace import GB, LOW_SPACE_BYTES, DiskWatch, Space, describe, size_text

TB = 1000 * GB
Usage = namedtuple('Usage', 'total used free')


# What the example disk number `device` answers. Each has a size of its own.
def disk(free: int, device: int) -> Space:
    return Space(free, (3 + device) * TB, device)


# Stand in for both disks: `downloads` and `library` are free bytes, or None for a folder that is
# not there; `shared` puts both on one disk. Starts with nothing measured yet.
def set_disks(monkeypatch, downloads, library, shared=False) -> None:
    for name, free, device in (('DOWNLOADS', downloads, 1), ('LIBRARY', library, 1 if shared else 2)):
        def ask(path, free=free, device=device):
            if free is None:
                raise FileNotFoundError(path)
            return disk(free, device)

        watch = DiskWatch(diskspace.DOWNLOAD_PATH if name == 'DOWNLOADS' else diskspace.MEDIA_PATH)
        monkeypatch.setattr(watch, '_ask', ask, raising=False)
        monkeypatch.setattr(diskspace, name, watch)
    watches = {diskspace.DOWNLOAD_PATH: diskspace.DOWNLOADS, diskspace.MEDIA_PATH: diskspace.LIBRARY}
    monkeypatch.setattr(diskspace, 'ask_disk', lambda path: watches[path]._ask(path))


# =======================================================
#                       THE WORDS
# =======================================================

# Sizes are rounded down, in the units disks are sold in, with a decimal only where it helps.
@pytest.mark.parametrize(('size', 'text'), [
    (0, '0 MB'),
    (999_999, '0 MB'),
    (350_900_000, '350 MB'),
    (GB - 1, '999 MB'),
    (GB, '1 GB'),
    (4_290_000_000, '4.2 GB'),
    (10 * GB - 1, '9.9 GB'),
    (10 * GB, '10 GB'),
    (LOW_SPACE_BYTES - 1, '19 GB'),
    (412_900_000_000, '412 GB'),
    (TB - 1, '999 GB'),
    (TB, '1 TB'),
    (1_890_000_000_000, '1.8 TB'),
    (20 * TB, '20 TB'),
])
def test_size_text(size, text):
    assert size_text(size) == text


# One disk needs one number, two are told apart, and one that did not answer is left out.
@pytest.mark.parametrize(('downloads', 'library', 'words'), [
    (disk(412 * GB, 1), disk(412 * GB, 1), '412 GB free'),
    (disk(412 * GB, 1), disk(1800 * GB, 2), 'Free: 412 GB for downloads, 1.8 TB in the library'),
    (disk(412 * GB, 1), None, 'Free: 412 GB for downloads'),
    (None, disk(1800 * GB, 2), 'Free: 1.8 TB in the library'),
])
def test_words_with_enough_space(downloads, library, words):
    space = describe(downloads, library)
    assert (space.words, space.low, space.text) == (words, None, words)


# Two btrfs subvolumes of one disk differ in the device number only; the lower number shows.
@pytest.mark.parametrize(('library', 'words'), [
    (Space(412 * GB, 4 * TB, 2), '412 GB free'),
    (Space(411 * GB + 1, 4 * TB, 2), '411 GB free'),
    (Space(411 * GB, 4 * TB, 2), 'Free: 412 GB for downloads, 411 GB in the library'),
    (Space(412 * GB, 5 * TB, 2), 'Free: 412 GB for downloads, 412 GB in the library'),
])
def test_one_disk_with_two_device_numbers(library, words):
    assert describe(Space(412 * GB, 4 * TB, 1), library).words == words


def test_no_words_without_an_answer():
    assert describe(None, None) is None


# The warning starts below 20 GB on either disk and says which one it means.
@pytest.mark.parametrize(('downloads', 'library', 'low'), [
    (disk(LOW_SPACE_BYTES, 1), disk(LOW_SPACE_BYTES, 2), None),
    (disk(LOW_SPACE_BYTES, 1), disk(LOW_SPACE_BYTES, 1), None),
    (disk(LOW_SPACE_BYTES - 1, 1), disk(TB, 2), 'Little space is left for downloads.'),
    (disk(TB, 1), disk(LOW_SPACE_BYTES - 1, 2), 'Little space is left in the library.'),
    (disk(0, 1), disk(0, 2), 'Little space is left for downloads and in the library.'),
    (disk(LOW_SPACE_BYTES - 1, 1), disk(LOW_SPACE_BYTES - 1, 1), 'Little space is left.'),
    (None, disk(0, 2), 'Little space is left in the library.'),
])
def test_warning_level(downloads, library, low):
    space = describe(downloads, library)
    assert space.low == low
    assert space.text == (f'{low} {space.words}' if low else space.words)


# =======================================================
#                     THE MEASUREMENT
# =======================================================

# The number is what the app's user may still write, and two folders on one disk are recognised.
def test_asks_the_real_disk(library):
    downloads, filed = (diskspace.ask_disk(path) for path in (library.staging, library.media))
    assert downloads.device == filed.device and downloads.free > 0


# A file system that does not know its size answers 0 for everything, which is no full disk.
def test_a_disk_of_unknown_size_counts_as_no_answer(monkeypatch, tmp_path):
    monkeypatch.setattr(diskspace.shutil, 'disk_usage', lambda path: Usage(0, 0, 0))
    assert diskspace.ask_disk(tmp_path) is None
    monkeypatch.setattr(diskspace.shutil, 'disk_usage', lambda path: Usage(100, 100, 0))
    assert diskspace.ask_disk(tmp_path).free == 0


# A clock that stands still until the test moves it.
@pytest.fixture
def clock(monkeypatch):
    now = SimpleNamespace(value=1000.0)
    monkeypatch.setattr(diskspace, 'time', SimpleNamespace(monotonic=lambda: now.value))
    return now


# Wait for the measurement under way in `watch`, if any.
def settle(watch: DiskWatch) -> None:
    answered = watch.answered
    assert answered is None or answered.wait(5)


# A measurement, a failed one too, holds for 20 seconds; the next one replaces it.
def test_a_measurement_is_renewed_after_20_seconds(monkeypatch, clock, tmp_path):
    answers = [disk(GB, 1), OSError('Example fault'), disk(2 * GB, 1)]
    asked = []

    def ask(path):
        asked.append(path)
        answer = answers[len(asked) - 1]
        if isinstance(answer, OSError):
            raise answer
        return answer

    monkeypatch.setattr(diskspace, 'ask_disk', ask)
    watch = DiskWatch(tmp_path)

    for moment, expected, count in (
        (1000, answers[0], 1), (1019.9, answers[0], 1), (1020, None, 2), (1039.9, None, 2),
        (1040, answers[2], 3),
    ):
        clock.value = moment
        watch.refresh()
        settle(watch)
        assert (watch.read(), len(asked)) == (expected, count)


# While a slow disk is asked again its last number still shows, until that is 30 seconds old.
def test_a_slow_disk_keeps_its_number_meanwhile(monkeypatch, clock, tmp_path):
    release = threading.Event()
    release.set()
    asked = []

    def ask(path):
        asked.append(path)
        release.wait(20)
        return disk(len(asked) * GB, 1)

    monkeypatch.setattr(diskspace, 'ask_disk', ask)
    watch = DiskWatch(tmp_path)
    assert watch.read() == disk(GB, 1)

    release.clear()
    try:
        for moment, expected in ((1020, disk(GB, 1)), (1029.9, disk(GB, 1)), (1030, None)):
            clock.value = moment
            assert (watch.read(), len(asked)) == (expected, 2)
        waiting = watch.answered
    finally:
        release.set()
    assert waiting.wait(5) and watch.read() == disk(2 * GB, 1)


# Without a thread to spare the page loads without the line, and the next measurement works again.
def test_no_thread_to_measure_with(monkeypatch, clock, client):
    set_disks(monkeypatch, 412 * GB, 1800 * GB)

    class NoThread:
        def __init__(self, **kwargs):
            pass

        def start(self):
            raise RuntimeError("can't start new thread")

    with monkeypatch.context() as patch:
        patch.setattr(diskspace, 'threading', SimpleNamespace(Thread=NoThread, Event=threading.Event))
        page = client.get('/')
    assert page.status_code == 200 and 'data-space' not in page.text
    clock.value += diskspace.RENEW_SECONDS
    assert 'Free: 412 GB for downloads, 1.8 TB in the library<' in client.get('/').text


# A disk that hangs costs one short wait, whoever asks meanwhile gets an answer at once, and no
# second request piles up on it. Once it answers again, its number is back.
def test_a_hanging_disk_is_left_out(monkeypatch, client, library):
    set_disks(monkeypatch, 100 * GB, 200 * GB)
    release, asked = threading.Event(), []

    def hang(path):
        asked.append(path)
        release.wait(20)
        return disk(200 * GB, 2)

    monkeypatch.setattr(diskspace.LIBRARY, '_ask', hang)
    try:
        assert 'Free: 100 GB for downloads<' in client.get('/').text
        started = time.monotonic()
        for _ in range(5):
            assert client.get('/api/queue').json()['space'] == 'Free: 100 GB for downloads'
        assert time.monotonic() - started < 3 * diskspace.WAIT_SECONDS
        assert diskspace.LIBRARY.read() is None and len(asked) == 1
        waiting = diskspace.LIBRARY.answered
    finally:
        release.set()
    assert waiting.wait(5)
    assert client.get('/api/queue').json()['space'] == (
        'Free: 100 GB for downloads, 200 GB in the library')


# =======================================================
#                      THE START PAGE
# =======================================================

# The quiet line stands below the lists, also when they are empty, on the page and in the section it
# refreshes from. The poll carries the same text, so an open page notices a change.
def test_quiet_line_below_the_lists(monkeypatch, client, make_job):
    set_disks(monkeypatch, 412 * GB, 1800 * GB)
    text = 'Free: 412 GB for downloads, 1.8 TB in the library'

    assert f'<p class="space" data-space="{text}">{text}</p>' in client.get('/').text
    make_job(status='failed', title='Example video')
    for path in ('/', '/api/queue/section'):
        page = client.get(path).text
        assert page.count('data-space=') == 1 and 'Little space' not in page
        assert page.index('Example video') < page.index(text)
    assert client.get('/api/queue').json()['space'] == text


# The warning takes the line's place above the lists, with the same numbers.
def test_warning_above_the_lists(monkeypatch, client, make_job):
    set_disks(monkeypatch, 412 * GB, 12 * GB)
    make_job(status='downloading', title='Example video')

    for path in ('/', '/api/queue/section'):
        page = client.get(path).text
        assert page.count('data-space=') == 1
        warning = page.index('Little space is left in the library.')
        assert warning < page.index('412 GB for downloads, 12 GB in the library.') < page.index('Example video')
    shown = re.search('data-space="([^"]*)"', client.get('/').text).group(1)
    assert client.get('/api/queue').json()['space'] == shown


# It only warns: a download is still accepted.
def test_a_full_disk_refuses_no_download(monkeypatch, client):
    set_disks(monkeypatch, 0, 0, shared=True)
    client.post('/add', data={'url': 'https://www.youtube.com/watch?v=exampleVid1',
                              'request_type': 'video'})
    page = client.get('/').text
    assert 'Video queued.' in page or 'exampleVid1' in page
    assert 'Little space is left.</strong> 0 MB free.' in page


# Without an answer from either disk the page loads as before, without a line.
def test_no_line_without_an_answer(monkeypatch, client):
    set_disks(monkeypatch, None, None)

    page = client.get('/')
    assert page.status_code == 200 and 'data-space' not in page.text
    assert client.get('/api/queue').json()['space'] == ''


# Neither the page nor the poll names a folder.
@pytest.mark.parametrize('library_free', [TB, 0, None])
def test_no_path_on_the_page(monkeypatch, client, library_free):
    set_disks(monkeypatch, 412 * GB, library_free)
    for path in ('/', '/api/queue', '/api/queue/section'):
        text = client.get(path).text
        for folder in (diskspace.DOWNLOAD_PATH, diskspace.MEDIA_PATH):
            assert str(folder) not in text
