# -------------------------------------------------------
# Searching the history
#
# Which downloads a search finds. Compared here and not in SQL: SQLite's LIKE ignores case for A to Z
# only and gives % and _ a meaning, and the history page has loaded every entry anyway (app.history).
# -------------------------------------------------------

import unicodedata
from typing import NamedTuple, Optional
from urllib.parse import parse_qs, urlsplit

from youtube_manager.jobstate import ordered_videos
from youtube_manager.media import extract_youtube_id

# The longest search the page takes; the rest is cut off.
SEARCH_LENGTH = 200

# Compared with a dot before the host, so that no other name that merely ends like one passes.
YOUTUBE_HOSTS = ('.youtube.com', '.youtube-nocookie.com', '.youtu.be')


# What a search finds in one download: the download itself, or only `videos` in that playlist or
# channel.
class Hit(NamedTuple):
    itself: bool
    videos: list


# `text` without what a search ignores: upper and lower case, accents and umlauts.
def fold(text: str) -> str:
    if text.isascii():
        return text.lower()
    # Compatibility forms first, since some letters only have a lower case once they are resolved.
    letters = unicodedata.normalize('NFKD', unicodedata.normalize('NFKD', text).casefold())
    return ''.join(letter for letter in letters if not unicodedata.combining(letter))


# The parts of a YouTube address that tell one from another: the ids of its video and its list, or
# else its path, such as "@example". Its fixed parts are left out, or the word "watch" would find
# every video. Empty for anything that is no YouTube address.
def address_parts(address: str) -> list[str]:
    has_scheme = address.lower().startswith(('http://', 'https://'))
    try:
        parsed = urlsplit(address if has_scheme else f'https://{address}')
        host = parsed.hostname or ''
    except ValueError:
        # Such as an unclosed bracket, which a search may well hold.
        return []
    if not f'.{host}'.endswith(YOUTUBE_HOSTS):
        return []
    ids = [part for part in (extract_youtube_id(address), *parse_qs(parsed.query).get('list', [])) if part]
    path = parsed.path.strip('/').removeprefix('channel/')
    return ids or [path] * (path not in ('', 'watch', 'playlist'))


# A search as the page shows it and its address carries it: one space between words, not too long.
def clean_search(text: str) -> str:
    return ' '.join(text.split())[:SEARCH_LENGTH].strip()


# The words of `search` as find() compares them. A pasted address counts as the id in it, so every
# form of an address finds the same video.
def search_words(search: str) -> list[str]:
    words = [fold((address_parts(word) or [word])[0]) for word in search.split()]
    return [word for word in words if word]


# What is searched of one download, folded; a line each, so no word matches across two of them.
def searched_text(*texts: Optional[str]) -> str:
    return fold('\n'.join(text for text in texts if text))


# Whether every one of `words` stands in the title, the names or the address of `job`, or in those of
# one video together with its playlist or channel. A removed video is on no list, so it is not found.
# No words find nothing.
def find(job, words: list[str]) -> Optional[Hit]:
    if not words:
        return None
    own = searched_text(
        job.title, job.channel and job.channel.name, job.playlist and job.playlist.title,
        job.youtube_id, *address_parts(job.url or ''))
    missing = [word for word in words if word not in own]
    if not missing:
        return Hit(True, [])

    videos = []
    for video in ordered_videos(job):
        text = searched_text(video.title, video.youtube_id, *address_parts(video.url or ''))
        if video.status != 'deleted' and all(word in text for word in missing):
            videos.append(video)
    return Hit(False, videos) if videos else None
