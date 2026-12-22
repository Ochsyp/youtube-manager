#!/usr/bin/env python3
# -------------------------------------------------------
# Fake yt-dlp
#
# Stands in for yt-dlp in worker tests, so a download runs end to end with no network and no video.
# Honours -P home:/temp:, -o and --print-to-file like yt-dlp, and answers --get-filename and
# --dump-single-json. YTDLP_FAKE_MODE picks the outcome of a download, or of any call when it hangs.
# -------------------------------------------------------

import json
import os
import re
import signal
import subprocess
import sys
import time
from urllib.parse import parse_qs, urlparse

# 'complete' writes the media and its .info.json and reports the final path; 'fragment-then-fail'
# leaves one format stream under the temp path and exits 1, as a download cut off mid-way does.
# The hanging modes apply to every call, lookups included, and print nothing: 'stall' sleeps,
# 'ignore-sigterm' sleeps through SIGTERM, and 'spawn-child' starts a sleeping child, as yt-dlp
# starts ffmpeg or deno, and writes its pid to YTDLP_FAKE_CHILD_PID_FILE. 'close-output-hang' applies
# to a download only: it finishes the file, closes stdout and stderr, and never exits.
# 'hang-tree-lookup' hangs in every call and 'hang-tree-download' only in a download; both start a
# child and write marker files to YTDLP_FAKE_MARKER_DIR, so a caller can see that SIGTERM reached
# each process (see hang_tree). The image smoke test mounts this file as the image's yt-dlp.
# The stubborn modes start a child that ignores SIGTERM (see start_stubborn_child): in every call
# then hang ('stubborn-child'), only in a download then hang ('stubborn-child-download'), or in
# every call and then go on as 'complete' and exit 0, leaving the child behind
# ('stubborn-child-exit').
MODES = (
    'complete', 'fragment-then-fail', 'stall', 'ignore-sigterm', 'spawn-child', 'close-output-hang',
    'hang-tree-lookup', 'hang-tree-download',
    'stubborn-child', 'stubborn-child-download', 'stubborn-child-exit',
)

# How long a hanging mode sleeps: far longer than any test waits.
HANG_SECONDS = 3600

# Options that consume the next argument; every other dashed argument is a flag.
VALUE_OPTIONS = {
    '-P', '--paths', '-o', '--output', '--extractor-args', '--convert-thumbnails', '--proxy',
    '--parse-metadata', '--plugin-dirs', '--use-postprocessor',
}

# An output-template field, "%(title)s", or one cut to N bytes, "%(title).150B"; either may name
# alternatives, "%(fn_title,title)s", of which the first the info holds counts.
TEMPLATE_FIELD = re.compile(r'%\(([\w,]+)\)(?:s|\.(\d+)B)')


# The video's info dictionary: the id comes from the URL, the title from YTDLP_FAKE_TITLE.
def video_info(url: str) -> dict:
    parsed = urlparse(url)
    video_id = parse_qs(parsed.query).get('v', [parsed.path.rstrip('/').split('/')[-1]])[0]
    return {
        'id': video_id,
        'title': os.environ.get('YTDLP_FAKE_TITLE', 'Fake Video'),
        'uploader': 'Fake Uploader',
        'ext': 'mp4',
    }


# Fill an output template from `info`, writing NA for a missing field as yt-dlp does. The fake
# ignores --parse-metadata, so a field it would have added falls back to its alternative. A field
# with .NB is cut to N bytes of UTF-8 at a whole character, as yt-dlp cuts it.
def render(template: str, info: dict) -> str:
    def field(match: re.Match) -> str:
        names = [name for name in match.group(1).split(',') if name in info]
        value = str(info[names[0]]) if names else 'NA'
        if match.group(2):
            value = value.encode('utf-8')[:int(match.group(2))].decode('utf-8', 'ignore')
        return value

    return TEMPLATE_FIELD.sub(field, template)


# Split argv into options and the URL. -P values accumulate by type ('home' unless prefixed), and
# --print-to-file entries are (when, template, file) triples, WHEN defaulting to 'video'.
def parse_args(argv: list[str]) -> tuple[dict, dict, list, set, str]:
    paths, options, prints, flags, url = {}, {}, [], set(), ''
    args = iter(argv)
    for arg in args:
        if arg == '--print-to-file':
            spec, file_template = next(args), next(args)
            when, _, field = spec.rpartition(':')
            prints.append((when or 'video', field, file_template))
        elif arg in ('-P', '--paths'):
            value = next(args)
            key, sep, path = value.partition(':')
            if sep and key in ('home', 'temp'):
                paths[key] = path
            else:
                paths['home'] = value
        elif arg in VALUE_OPTIONS:
            options[arg] = next(args)
        elif arg.startswith('-'):
            flags.add(arg)
        else:
            url = arg
    return paths, options, prints, flags, url


# Append each after_move field to its file, as yt-dlp does once the media sits at `final_path`.
def print_after_move(prints: list, info: dict, final_path: str) -> None:
    fields = {**info, 'filepath': final_path}
    for when, field, file_template in prints:
        if when != 'after_move':
            continue
        with open(render(file_template, fields), 'a', encoding='utf-8', newline='') as fh:
            fh.write(str(fields.get(field, 'NA')) + os.linesep)


# Write `content` to `path`, creating its folder first.
def write_file(path: str, content: str) -> None:
    os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
    with open(path, 'w', encoding='utf-8') as fh:
        fh.write(content)


# The child hang_tree starts, run as `python -c CHILD_CODE MARKER_DIR`: it writes 'child-ready'
# once its SIGTERM handler is in place, and 'child-stopped' when SIGTERM arrives, then exits.
CHILD_CODE = '''
import os, signal, sys, time
marker_dir = sys.argv[1]
def stop(signum, frame):
    open(os.path.join(marker_dir, 'child-stopped'), 'w').close()
    sys.exit(0)
signal.signal(signal.SIGTERM, stop)
open(os.path.join(marker_dir, 'child-ready'), 'w').close()
time.sleep(3600)
'''


# Start a child, as yt-dlp starts ffmpeg, write 'started' once both run, and sleep. On SIGTERM, wait
# for the child, write 'parent-stopped' and exit 143. SIGTERM is not passed on: the child stops only
# on a process-group signal, and then both markers exist before the caller sees this process end.
def hang_tree() -> None:
    marker_dir = os.environ['YTDLP_FAKE_MARKER_DIR']
    child = subprocess.Popen([sys.executable, '-c', CHILD_CODE, marker_dir])

    def stop(signum, _frame) -> None:
        child.wait()
        write_file(os.path.join(marker_dir, 'parent-stopped'), '')
        os._exit(128 + signum)

    signal.signal(signal.SIGTERM, stop)
    while not os.path.exists(os.path.join(marker_dir, 'child-ready')):
        time.sleep(0.05)
    write_file(os.path.join(marker_dir, 'started'), '')
    time.sleep(HANG_SECONDS)


# Start a child that ignores SIGTERM and sleeps, with no stdin, stdout or stderr of ours, as
# yt-dlp runs ffmpeg on pipes of its own. Its pid is appended as one line to
# YTDLP_FAKE_CHILD_PID_FILE, so a test sees every child its calls left.
def start_stubborn_child() -> None:
    code = f'import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep({HANG_SECONDS})'
    child = subprocess.Popen(
        [sys.executable, '-c', code],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    with open(os.environ['YTDLP_FAKE_CHILD_PID_FILE'], 'a', encoding='utf-8') as fh:
        fh.write(f'{child.pid}\n')


# Sleep as hanging `mode` says, printing nothing.
def hang(mode: str) -> None:
    if mode == 'ignore-sigterm':
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    if mode == 'spawn-child':
        child = subprocess.Popen([sys.executable, '-c', f'import time; time.sleep({HANG_SECONDS})'])
        write_file(os.environ['YTDLP_FAKE_CHILD_PID_FILE'], str(child.pid))
    time.sleep(HANG_SECONDS)


# Run one fake yt-dlp invocation and return its exit code.
def main(argv: list[str]) -> int:
    paths, options, prints, flags, url = parse_args(argv)
    mode = os.environ.get('YTDLP_FAKE_MODE', 'complete')
    if mode not in MODES:
        print(f'ERROR: unknown YTDLP_FAKE_MODE {mode!r}', file=sys.stderr)
        return 2

    if mode in ('stall', 'ignore-sigterm', 'spawn-child'):
        hang(mode)
        return 0
    if mode == 'hang-tree-lookup':
        hang_tree()
        return 0
    if mode == 'stubborn-child':
        start_stubborn_child()
        time.sleep(HANG_SECONDS)
        return 0
    if mode == 'stubborn-child-exit':
        start_stubborn_child()

    info = video_info(url)
    if '--dump-single-json' in flags:
        print(json.dumps(info))
        return 0

    relative = render(options.get('-o') or options.get('--output') or '%(title)s [%(id)s].%(ext)s', info)
    home = paths.get('home', '')
    # os.path.join drops everything before an absolute part, which is how yt-dlp ignores -P
    # when -o is absolute, and how an absolute temp path escapes the home path.
    final_path = os.path.join(home, relative)
    temp_path = os.path.join(home, paths.get('temp', ''), relative)
    stem = os.path.splitext(final_path)[0]
    temp_stem = os.path.splitext(temp_path)[0]

    if '--get-filename' in flags:
        print(final_path)
        return 0

    # yt-dlp writes the .info.json into the home path before it fetches a single byte.
    write_file(stem + '.info.json', json.dumps(info))
    print(f'[info] Writing video metadata as JSON to: {stem}.info.json')

    if mode == 'hang-tree-download':
        sys.stdout.flush()
        hang_tree()
        return 0

    if mode == 'stubborn-child-download':
        sys.stdout.flush()
        start_stubborn_child()
        time.sleep(HANG_SECONDS)
        return 0

    if mode == 'fragment-then-fail':
        fragment = f'{temp_stem}.f137.{info["ext"]}'
        write_file(fragment, 'video stream')
        print(f'[download] Destination: {fragment}')
        print('[download]  40.0% of    1.00KiB at    1.00KiB/s ETA 00:01')
        print('ERROR: [download] fake failure after one format stream', file=sys.stderr)
        return 1

    write_file(temp_path, 'merged video')
    print(f'[download] Destination: {temp_path}')
    print('[download] 100% of    1.00KiB in 00:00:01 at    1.00KiB/s')
    os.makedirs(os.path.dirname(final_path) or '.', exist_ok=True)
    os.replace(temp_path, final_path)
    print(f'Moving file "{temp_path}" to "{final_path}"')
    print_after_move(prints, info, final_path)
    if mode == 'close-output-hang':
        sys.stdout.flush()
        sys.stderr.flush()
        os.close(sys.stdout.fileno())
        os.close(sys.stderr.fileno())
        time.sleep(HANG_SECONDS)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
