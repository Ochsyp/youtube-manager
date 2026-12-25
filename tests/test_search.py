# -------------------------------------------------------
# History search tests
#
# What a search of the history finds, how words, accents and addresses compare, and that its address,
# its pages and every action for many downloads stay with what was found: a playlist found only
# through a video in it brings none of its other videos along.
# -------------------------------------------------------

import html
import re

import pytest

from youtube_manager.app import HISTORY_PAGE_SIZE
from youtube_manager.database import Channel, Download, Playlist, utcnow
from youtube_manager.search import SEARCH_LENGTH, address_parts, clean_search, find, search_words

VIDEO = 'exampleVid1'
OTHER = 'exampleVid2'
LIST = 'PLexample'
WATCH = f'https://www.youtube.com/watch?v={VIDEO}'
HOSTILE = '"\'><script>alert(1)</script>'


# A finished download that no database holds.
def row(title=None, url=WATCH, children=(), **fields) -> Download:
    values = {'status': 'completed', 'request_type': 'playlist' if children else 'video'} | fields
    return Download(title=title, url=url, children=list(children), **values)


# Whether `search` finds `job` itself.
def finds(job, search: str) -> bool:
    hit = find(job, search_words(clean_search(search)))
    return bool(hit and hit.itself)


# The titles of the rows on the history page for `search`, in their order.
def titles(client, search: str, **params) -> list[str]:
    page = client.get('/history', params={'q': search} | params).text
    return [html.unescape(title) for title in re.findall(r'<div class="text">\s*<a [^>]*>(.*?)</a>', page)]


# The ids of the rows of `page` that can be ticked.
def tickable(page: str) -> list[int]:
    return [int(number) for number in re.findall(r'name="job_ids" value="(\d+)"', page)]


# Insert a finished playlist with one video for each of `names`, each with its file.
def playlist(make_job, title: str, *names: str) -> tuple[Download, list[Download]]:
    parent = make_job(url=f'https://www.youtube.com/playlist?list={LIST}', request_type='playlist',
                      status='completed', title=title)
    return parent, [
        make_job(parent_id=parent.id, status='completed', title=name, filename=f'{number}.mkv',
                 playlist_index=number)
        for number, name in enumerate(names, 1)
    ]


# =======================================================
#                    WHAT IS FOUND
# =======================================================

# Every word has to occur, in any order and also inside a longer one. Capital letters, accents,
# umlauts and letter variants make no difference in either direction, and no character has a meaning.
@pytest.mark.parametrize(('title', 'search', 'found'), [
    ('Garden Tour in June', 'tour garden', True),
    ('Garden Tour in June', 'tour july', False),
    ('Garden Tour in June', 'ard', True),
    ('Über die Straße', 'uber strasse', True),
    ('Uber die Strasse', 'ÜBER Straße', True),
    ('Cafe\u0301 au lait', 'café', True),
    ('ΑΘΗΝΑ', 'Αθήνα', True),
    ('𝐆𝐚𝐫𝐝𝐞𝐧 tour', 'garden', True),
    ('東京の庭', '東京', True),
    ('100% organic', '100%', True),
    ('1000 ideas', '100%', False),
    ('snake_case', 'e_c', True),
    ('snakeXcase', 'e_c', False),
    ('What? [part 1] (a*b) \\d', '[part (a*b) \\d ?', True),
    ('Garden tour', '%', False),
])
def test_words(title, search, found):
    assert finds(row(title), search) is found


# The channel, the playlist and the id count like the title, but no word reaches across two of them.
def test_names_and_ids():
    job = row('Tour', channel=Channel(name='Night Trains'), playlist=Playlist(title='Summer'),
              youtube_id=VIDEO)

    for search in ('night', 'summer tour', VIDEO, VIDEO.upper(), 'trains tour summer'):
        assert finds(job, search), search
    assert not finds(job, 'tournight') and not finds(job, 'winter')


# Every form of an address finds the same video, a list and a channel too. The parts that all
# addresses share find nothing, so "watch" does not list every video.
def test_addresses():
    job = row('Tour')

    for search in (WATCH, f'youtu.be/{VIDEO}?si=share', f'https://m.youtube.com/shorts/{VIDEO}',
                   f'www.youtube.com/watch?v={VIDEO}&list={LIST}',
                   f'HTTPS://www.youtube.com/watch?v={VIDEO}'):
        assert finds(job, search), search
    for search in ('watch', 'https', 'www.youtube.com', f'youtu.be/{OTHER}', 'https://example.net/x'):
        assert not finds(job, search), search
    assert finds(row(url=f'https://www.youtube.com/playlist?list={LIST}'), f'youtube.com/playlist?list={LIST}')
    assert finds(row(url='https://www.youtube.com/@Example/videos'), 'example')
    assert address_parts('https://www.youtube.com/channel/UCexample') == ['UCexample']
    assert address_parts('https://www.youtube.com/watch?v=short') == []
    for other in ('https://[', '[part', 'youtube.com', 'https://youtube.com.example.net/@x',
                  'https://notyoutube.com/@x', 'https://youtube.com@example.net/@x'):
        assert address_parts(other) == [], other


# A playlist is found through its videos too. The words may stand partly in its own name, and a
# removed video is on no list. Its own name finds the playlist itself, with no video named.
def test_videos_of_a_playlist():
    first, second = row('Spring: sowing'), row('Summer: tour')
    gone = row('Autumn: tour', status='deleted')
    parent = row('Garden year', children=[first, second, gone])

    assert find(parent, search_words('tour')) == (False, [second])
    assert find(parent, search_words('garden tour')) == (False, [second])
    assert find(parent, search_words('garden')) == (True, [])
    assert find(parent, search_words('sowing summer')) is None
    assert find(parent, search_words('autumn')) is None


# A search in which no letter is left, such as a lone accent, finds nothing instead of everything.
def test_nothing_to_compare_finds_nothing(client, make_job):
    make_job(status='completed', title='Tour', filename='tour.mkv')

    assert search_words('\u0301') == []
    assert titles(client, '\u0301') == []
    assert 'Nothing to refresh.' in client.post('/history/redownload-all', data={'q': '\u0301'}).text


# =======================================================
#                       THE PAGE
# =======================================================

# The page lists what was found, says how many and for what, and keeps the search in its field. Only
# spaces are no search.
def test_page_of_a_search(client, make_job):
    make_job(status='completed', title='Garden tour')
    make_job(status='failed', title='Workshop tour')
    make_job(status='completed', title='Orchids')
    make_job(status='downloading', title='Running tour')
    page = client.get('/history', params={'q': '  tour '}).text

    assert sorted(titles(client, 'tour')) == ['Garden tour', 'Workshop tour']
    assert '<h1>2 downloads found</h1>' in page and '<title>“tour”: 2 found · History' in page
    assert 'name="q" value="tour"' in page and 'name="return_to" value="/history?q=tour"' in page
    assert '<h1>1 download found</h1>' in client.get('/history?q=orch').text
    assert '<h1>3 past downloads</h1>' in client.get('/history?q=+++').text


# Nothing found names the search and leads back to the whole history. An empty history has no field.
def test_page_without_a_hit(client, make_job):
    assert 'role="search"' not in client.get('/history').text
    make_job(status='completed', title='Garden tour')
    page = client.get('/history?q=zeppelin').text

    assert 'Nothing found for “zeppelin”' in page and 'Nothing has finished yet' not in page
    assert 'name="q" value="zeppelin"' in page and '<a href="/history">Show the whole history</a>' in page
    assert '/history/redownload-all' not in page and 'Select several' not in page


# The pages of a search are counted over what it finds and keep it, whatever it holds.
def test_pages_of_a_search(client, make_job):
    for number in range(HISTORY_PAGE_SIZE + 1):
        make_job(status='completed', title=f'100% & part {number}', completed_at=utcnow())
        make_job(status='completed', title=f'Other {number}', completed_at=utcnow())
    first = html.unescape(client.get('/history', params={'q': '100% &'}).text)
    second = html.unescape(client.get('/history', params={'q': '100% &', 'page': 2}).text)

    assert 'Page 1 of 2' in first and 'href="/history?q=100%25+%26&page=2">Older' in first
    assert 'href="/history?q=100%25+%26">Newer' in second
    assert 'name="return_to" value="/history?q=100%25+%26&page=2"' in second
    assert len(titles(client, '100% &', page=2)) == 1


# What was typed never ends the markup around it, and a very long one is cut.
def test_page_escapes_the_search(client, make_job):
    make_job(status='completed', title=f'Tour {HOSTILE}', filename='tour.mkv')

    for search in (HOSTILE, f'nothing {HOSTILE}'):
        page = client.get('/history', params={'q': search}).text
        field = re.search(r'name="q" value="([^"]*)"', page)[1]
        assert '<script>alert(1)' not in page and html.unescape(field) == search
    long = client.get('/history', params={'q': 'x' * 5000}).text
    assert f'value="{"x" * SEARCH_LENGTH}"' in long and 'x' * (SEARCH_LENGTH + 1) not in long


# =======================================================
#                    MANY AT ONCE
# =======================================================

# A playlist found only through a video links to it and takes no tick, so a bulk action cannot
# delete its other videos. One found by its own name can be ticked.
def test_found_video_brings_no_other_along(client, make_job):
    parent, videos = playlist(make_job, 'Garden year', 'Tour 1', 'Tour 2', 'Tour 3', 'Tour 4', 'Sowing')
    single = make_job(status='completed', title='Tour alone', filename='tour.mkv')
    page = client.get('/history?q=tour').text
    text = ' '.join(html.unescape(re.sub(r'<[^>]+>', ' ', page)).split())

    assert tickable(page) == [single.id]
    assert 'Found in it: Tour 1 , Tour 2 , Tour 3 and 1 more' in text and 'Sowing' not in text
    assert all(f'href="/job/{video.id}"' in page for video in videos[:3])

    named = client.get('/history?q=garden').text
    assert tickable(named) == [parent.id] and 'Found in it' not in named
    assert 'Select several' not in client.get('/history?q=sowing').text
    assert sorted(tickable(client.get('/history').text)) == sorted([parent.id, single.id])


# "Refresh details of all found" names how many it takes, on all pages, takes exactly those, and
# comes back to the search. Without one it still takes the whole history.
def test_refresh_of_all_found(client, db, make_job):
    found = [make_job(status='completed', title=f'Tour {number}', filename=f'{number}.mkv')
             for number in range(HISTORY_PAGE_SIZE + 1)]
    without_file = make_job(status='failed', title='Tour that failed')
    other = make_job(status='completed', title='Orchids', filename='orchids.mkv')
    parent, videos = playlist(make_job, 'Garden year', 'Tour in it', 'Sowing')

    # The ids that a refresh was asked for.
    def asked() -> set[int]:
        with db() as session:
            return {job.id for job in session.query(Download).filter_by(status='redownload')}

    page = html.unescape(client.get('/history?q=tour').text)
    number = HISTORY_PAGE_SIZE + 1
    assert f'Refresh the details of the {number} downloads found that have a file?' in page
    assert 'Refresh details of all found' in page

    # What the button on the page sends, not what it should send.
    form = re.search(r'<form action="/history/redownload-all".*?</form>', page, re.DOTALL)[0]
    fields = dict(re.findall(r'<input type="hidden" name="(\w+)" value="([^"]*)">', form))
    after = client.post('/history/redownload-all', data=fields, follow_redirects=False)
    assert after.headers['location'] == '/history?q=tour'
    assert asked() == {job.id for job in found}

    client.post('/history/redownload-all')
    assert asked() == {job.id for job in [*found, other, parent, *videos]}
    assert without_file.id not in asked()
