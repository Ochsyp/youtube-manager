# -------------------------------------------------------
# Media server fallback tests
#
# Runs the real yt-dlp with this app's plugin against a stand-in proxy that plays the media servers.
# A server that accepts and hangs up is left for the other one its address names; a server that
# answers, even slowly or with an HTTP error, is kept, and a partial file is resumed.
# -------------------------------------------------------

import json
import re
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

import pytest

from youtube_manager import worker

FIRST = 'rr2---sn-example1.googlevideo.com'
OTHER = 'rr4---sn-example2.googlevideo.com'
QUERY = 'mn=sn-example1%2Csn-example2&fvip=4&itag=18'
CONTENT = bytes(range(256)) * 400


# The media servers, reached as a proxy. Each host's behaviour is 'serve' (the default), 'hang up',
# 'slow' or 'forbid'; every request is recorded as (host, Range header).
class MediaServers(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(('127.0.0.1', 0), MediaHandler)
        self.behaviour: dict[str, str] = {}
        self.requests: list[tuple[str, str | None]] = []

    def hosts(self) -> list[str]:
        return [host for host, _ in self.requests]


class MediaHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        host = urlsplit(self.path).hostname
        self.server.requests.append((host, self.headers.get('Range')))
        behaviour = self.server.behaviour.get(host, 'serve')
        if behaviour == 'hang up':
            self.close_connection = True
            return
        if behaviour == 'forbid':
            self.send_error(403)
            return
        if behaviour == 'slow':
            time.sleep(1)
        asked = re.fullmatch(r'bytes=(\d+)-(\d*)', self.headers.get('Range') or 'bytes=0-')
        start = int(asked[1])
        body = CONTENT[start:int(asked[2]) + 1 if asked[2] else None]
        self.send_response(206)
        self.send_header('Content-Range', f'bytes {start}-{start + len(body) - 1}/{len(CONTENT)}')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def servers():
    with MediaServers() as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield server
        server.shutdown()


# Download one video whose address is on FIRST, or the one given, with the download command's
# plugin arguments.
def download(servers, tmp_path, url: str = f'http://{FIRST}/videoplayback?{QUERY}'):
    info = tmp_path / 'video.info.json'
    info.write_text(json.dumps({
        'id': 'exampleVid1', 'title': 'Example', 'extractor': 'youtube', 'extractor_key': 'Youtube',
        'webpage_url': 'https://www.youtube.com/watch?v=exampleVid1',
        'formats': [{'format_id': '18', 'url': url, 'ext': 'mp4', 'protocol': 'http',
                     'vcodec': 'avc1', 'acodec': 'mp4a'}],
    }), encoding='utf-8')
    return subprocess.run(
        [
            sys.executable, '-m', 'yt_dlp', '--ignore-config', *worker.SERVER_FALLBACK_ARGS,
            '--proxy', f'http://127.0.0.1:{servers.server_port}', '--fixup', 'never',
            '--load-info-json', str(info), '-o', str(tmp_path / 'video.%(ext)s'),
        ],
        capture_output=True, text=True, encoding='utf-8', timeout=120,
    )


# The first server accepts every connection and closes it unanswered: after two tries the download
# goes to the other server, and says so.
def test_server_that_hangs_up_is_left_for_the_other(servers, tmp_path):
    servers.behaviour[FIRST] = 'hang up'

    result = download(servers, tmp_path)

    assert result.returncode == 0, result.stderr
    assert (tmp_path / 'video.mp4').read_bytes() == CONTENT
    assert servers.hosts().count(FIRST) == 2
    assert f'{FIRST} does not answer; downloading from {OTHER}' in result.stdout


# What an earlier attempt got from the first server stays: the other one is asked for the rest.
def test_partial_file_is_resumed_on_the_other_server(servers, tmp_path):
    servers.behaviour[FIRST] = 'hang up'
    (tmp_path / 'video.mp4.part').write_bytes(CONTENT[:50000])

    result = download(servers, tmp_path)

    assert result.returncode == 0, result.stderr
    assert (tmp_path / 'video.mp4').read_bytes() == CONTENT
    assert servers.requests[-1] == (OTHER, 'bytes=50000-')


# A server that answers is kept, and the other one is never asked: a slow one, and one whose
# answer is an HTTP error, which yt-dlp handles itself.
@pytest.mark.parametrize(('behaviour', 'returncode'), [('slow', 0), ('forbid', 1)])
def test_server_that_answers_is_kept(servers, tmp_path, behaviour, returncode):
    servers.behaviour[FIRST] = behaviour

    result = download(servers, tmp_path)

    assert result.returncode == returncode, result.stderr
    assert set(servers.hosts()) == {FIRST}


# When the other server is silent too, or refuses the file, the address stays, and yt-dlp's own
# retries go on with it.
@pytest.mark.parametrize('behaviour', ['hang up', 'forbid'])
def test_other_server_must_serve_the_file(servers, tmp_path, behaviour):
    servers.behaviour.update({FIRST: 'hang up', OTHER: behaviour})

    result = download(servers, tmp_path)

    assert result.returncode == 1
    assert f'{FIRST} does not answer, and {OTHER} does not serve the file' in result.stderr
    assert servers.hosts().count(OTHER) == 1
    assert servers.hosts()[-1] == FIRST


# An address that names no other server is downloaded as it is, with no extra request.
@pytest.mark.parametrize('url', [
    f'http://{FIRST}/videoplayback?itag=18',
    f'http://{FIRST}/videoplayback?mn=sn-example1&fvip=4',
    f'http://{FIRST}/videoplayback?mn=sn-example1%2Csn-example2',
    f'http://{FIRST}/videoplayback?mn=sn-example1%2Cexample.net%2F&fvip=4',
    f'http://media.example.net/videoplayback?{QUERY}',
])
def test_address_without_another_server_is_left_alone(servers, tmp_path, url):
    result = download(servers, tmp_path, url)

    assert result.returncode == 0, result.stderr
    assert servers.hosts() == [urlsplit(url).hostname]


# Both streams of a video move together, after one round of tries for the server they share.
def test_both_streams_move_to_the_other_server(servers):
    script = (
        'import json, sys, yt_dlp\n'
        'from yt_dlp import globals, plugins\n'
        'parsed = yt_dlp.parse_options(sys.argv[1:])\n'
        'options, globals.plugin_dirs.value = parsed.ydl_opts, parsed.options.plugin_dirs\n'
        'plugins.load_all_plugins()\n'
        'with yt_dlp.YoutubeDL(options) as ydl:\n'
        '    info = json.load(sys.stdin)\n'
        '    print(json.dumps(ydl.pre_process(info, "before_dl")[0]["requested_formats"]))\n'
    )
    servers.behaviour[FIRST] = 'hang up'
    streams = [{'url': f'http://{FIRST}/{name}?{QUERY}'} for name in ('video', 'audio')]

    result = subprocess.run(
        [sys.executable, '-c', script, '--quiet', *worker.SERVER_FALLBACK_ARGS,
         '--proxy', f'http://127.0.0.1:{servers.server_port}'],
        input=json.dumps({'requested_formats': streams}),
        capture_output=True, text=True, encoding='utf-8', timeout=60,
    )

    assert result.returncode == 0, result.stderr
    assert [urlsplit(s['url']).hostname for s in json.loads(result.stdout)] == [OTHER, OTHER]
    assert servers.hosts() == [FIRST, FIRST, OTHER]


# The download command loads the plugin, and yt-dlp keeps the installed plugins beside it.
def test_download_command_loads_the_plugin_beside_the_installed_ones():
    command = worker.build_download_command('https://example.test/', worker.OUTPUT_TEMPLATE_FLAT, 1)
    at = command.index('--plugin-dirs')
    assert command[at:at + 4] == worker.SERVER_FALLBACK_ARGS

    result = subprocess.run(
        [sys.executable, '-m', 'yt_dlp', '--ignore-config', '--verbose', *worker.SERVER_FALLBACK_ARGS],
        capture_output=True, text=True, encoding='utf-8', timeout=60,
    )

    plugins = next(line for line in result.stderr.splitlines() if 'Plugin directories' in line)
    assert str(worker.YTDLP_PLUGIN_DIR) in plugins and plugins.count('yt_dlp_plugins') > 1
