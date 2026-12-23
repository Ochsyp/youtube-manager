# -------------------------------------------------------
# Page head and static file tests
#
# The style, script and icons the app serves itself: their types and headers, no way out of their
# folder, and pages that load nothing from another site.
# -------------------------------------------------------

import json
import re
import struct

import pytest

from test_web_security import EXPECTED_HEADERS
from youtube_manager import VERSION
from youtube_manager.app import STATIC_DIR

FILES = {
    '/static/style.css': 'text/css',
    '/static/app.js': 'text/javascript',
    '/static/logo.svg': 'image/svg+xml',
    '/static/icon-180.png': 'image/png',
    '/static/icon-512.png': 'image/png',
    '/static/site.webmanifest': 'application/manifest+json',
    '/favicon.ico': 'image/',
}


# Each file is served with its type, since nosniff makes a browser refuse a wrong one, and with
# every security header.
@pytest.mark.parametrize(('path', 'content_type'), FILES.items())
def test_static_files_are_served(client, path, content_type):
    response = client.get(path)
    assert response.status_code == 200
    assert response.headers['content-type'].startswith(content_type)
    for name, value in EXPECTED_HEADERS.items():
        assert response.headers.get_list(name) == [value], name


# Nothing outside the folder is served, and the folder does not list itself.
@pytest.mark.parametrize('path', [
    '/static/', '/static/../app.py', '/static/%2e%2e/app.py', '/static/..%2fapp.py',
    '/static//etc/passwd', '/static/missing.css',
])
def test_static_serves_nothing_else(client, path):
    assert client.get(path).status_code == 404


# A page names its own files only, with the release in the address, so a browser never pairs a new
# page with an old style.
@pytest.mark.parametrize('path', ['/', '/history', '/subscriptions', '/job/{id}', '/job/{id}/log'])
def test_pages_load_only_their_own_files(client, make_job, path):
    job = make_job(status='failed', title='Example')
    page = client.get(path.format(id=job.id)).text
    loaded = re.findall(r'<(?:link|script|img)\b[^>]*?(?:href|src)="([^"]*)"', page)
    assert f'/static/style.css?v={VERSION}' in loaded
    assert f'/static/app.js?v={VERSION}' in loaded
    assert all(re.match(r'/(?!/)', source) for source in loaded), loaded
    assert 'YouTube Manager</title>' in page
    assert '<meta name="apple-mobile-web-app-title" content="YouTube Manager">' in page


# The menu marks the page it is on.
@pytest.mark.parametrize('path', ['/', '/history', '/subscriptions'])
def test_menu_marks_the_current_page(client, path):
    page = client.get(path).text
    assert re.findall(r'<a href="([^"]*)" aria-current="page"', page) == [path]


# The style and the script load nothing from elsewhere either.
def test_style_and_script_name_no_other_site():
    for name in ('style.css', 'app.js'):
        assert not re.search(r'https?://|url\(|@import', (STATIC_DIR / name).read_text('utf-8')), name


# The home-screen icons have the sizes their names say, and the manifest names files that exist.
def test_icons_and_manifest_match():
    for size in (180, 512):
        data = (STATIC_DIR / f'icon-{size}.png').read_bytes()
        assert struct.unpack('>II', data[16:24]) == (size, size)
    manifest = json.loads((STATIC_DIR / 'site.webmanifest').read_text('utf-8'))
    assert manifest['name'] == manifest['short_name'] == 'YouTube Manager'
    for icon in manifest['icons']:
        assert (STATIC_DIR / icon['src'].rsplit('/', 1)[1]).is_file()
