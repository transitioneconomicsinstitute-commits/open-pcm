import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / 'open_pcm' / 'examples'


def _dirty():
    out = subprocess.run(['git', 'status', '--porcelain', '--', str(EXAMPLES)], cwd=ROOT,
                         capture_output=True, text=True)
    return out.stdout if out.returncode == 0 else ''


def pytest_sessionstart(session):
    session.config._examples_dirty_before = _dirty()


def pytest_sessionfinish(session, exitstatus):
    """Fail the session if a test left packaged example data modified."""
    after = _dirty()
    if after != getattr(session.config, '_examples_dirty_before', after):
        print('\nTests modified packaged example data:\n' + after)
        session.exitstatus = 1
