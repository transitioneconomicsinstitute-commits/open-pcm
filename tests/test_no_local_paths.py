"""Nothing packaged may carry a path from the computer it was built on."""
import re
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1] / 'open_pcm'
LOCAL = re.compile(r'/(?:Users|Volumes|home|private)/[A-Za-z0-9._ -]+/|/root/|[A-Za-z]:\\\\?Users\\\\?')
TEXT = {'.md', '.json', '.csv', '.txt', '.py', '.html', '.toml', '.cff'}


def test_pattern_finds_local_paths():
    for text in ('from `/Users/someone/work/inputs`', '/home/someone/x', '/root/x', r'C:\Users\someone\x'):
        assert LOCAL.search(text), text


def test_package_has_no_local_paths():
    found = []
    for path in PACKAGE.rglob('*'):
        if path.is_file() and path.suffix.lower() in TEXT and '__pycache__' not in path.parts:
            for n, line in enumerate(path.read_text(encoding='utf-8', errors='replace').splitlines(), 1):
                if LOCAL.search(line):
                    found.append(f'{path.relative_to(PACKAGE)}:{n}')
    assert not found, found


def test_converter_does_not_write_the_full_source_path():
    source = (PACKAGE / 'convert.py').read_text(encoding='utf-8')
    assert '`{src}`' not in source and '`{src.name}`' in source
