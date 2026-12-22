# -------------------------------------------------------
# yt-dlp plugin: fall back to a video's other server
#
# A media address on googlevideo.com names one server, and in its query the server group it belongs
# to and a second one: `mn=<group>,<other group>`, with `fvip=<n>` for the server's number in the
# other group. YouTube's players go there when the first server does not answer; yt-dlp only asks
# the first one again. Both serve the same file, so a partial download resumes on either.
#
# Runs as a postprocessor at `before_dl`: it asks each chosen format's server for one byte and
# rewrites the address only when that server failed every try and the other one served the byte.
# -------------------------------------------------------

import re
from urllib.parse import parse_qs, urlsplit

from yt_dlp.networking import Request
from yt_dlp.networking.exceptions import HTTPError, RequestError
from yt_dlp.postprocessor.common import PostProcessor

# How often a server may fail to answer before the other one is asked. Each try lasts up to
# yt-dlp's socket timeout, so a slow server that answers within it is kept.
TRIES = 2

MEDIA_HOST = re.compile(r'rr?\d+---(sn-[a-z0-9-]+)\.googlevideo\.com')
SERVER_GROUP = re.compile(r'sn-[a-z0-9-]+')


# The same address on the video's other server, or None when the address names none.
def other_server_url(url: str) -> str | None:
    parts = urlsplit(url)
    host = MEDIA_HOST.fullmatch(parts.hostname or '')
    if parts.scheme not in ('http', 'https') or not host:
        return None
    query = parse_qs(parts.query)
    number = query.get('fvip', [''])[0]
    groups = query.get('mn', [''])[0].split(',')
    other = next((g for g in groups if g != host[1] and SERVER_GROUP.fullmatch(g)), None)
    if not other or not re.fullmatch(r'[0-9]+', number):
        return None
    netloc = parts.netloc.replace(parts.hostname, f'rr{number}---{other}.googlevideo.com')
    return parts._replace(netloc=netloc).geturl()


class ServerFallbackPP(PostProcessor):
    # What the server behind `url` does with a request for one byte: 'serves' it, 'refuses' it with
    # an HTTP error, or stays 'silent'.
    def _ask(self, url: str, headers: dict) -> str:
        try:
            self._downloader.urlopen(Request(url, headers={**headers, 'Range': 'bytes=0-0'})).close()
        except HTTPError as exc:
            exc.close()
            return 'refuses'
        except RequestError as exc:
            self.write_debug(f'{urlsplit(url).hostname}: {exc}')
            return 'silent'
        return 'serves'

    def run(self, info):
        # One answer per server: a video's two streams usually come from the same one.
        use_other: dict[str, bool] = {}
        for media in info.get('requested_formats') or [info]:
            url = media.get('url') or ''
            other = other_server_url(url)
            if not other:
                continue
            host = urlsplit(url).hostname
            other_host = urlsplit(other).hostname
            if host not in use_other:
                headers = media.get('http_headers') or {}
                # A first server that refuses is kept: yt-dlp's own handling of the error decides.
                silent = all(self._ask(url, headers) == 'silent' for _ in range(TRIES))
                use_other[host] = silent and self._ask(other, headers) == 'serves'
                if use_other[host]:
                    self.to_screen(f'{host} does not answer; downloading from {other_host}')
                elif silent:
                    self.report_warning(f'{host} does not answer, and {other_host} does not serve the file')
            if use_other[host]:
                media['url'] = other
        return [], info
