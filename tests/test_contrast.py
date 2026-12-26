"""WCAG AA contrast (4.5:1) for muted text in the GUI page and the HTML report."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / 'open_pcm'

def lum(h):
    h = h.lstrip('#')
    if len(h) == 3:
        h = ''.join(c * 2 for c in h)
    c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    c = [x / 12.92 if x <= .03928 else ((x + .055) / 1.055) ** 2.4 for x in c]
    return .2126 * c[0] + .7152 * c[1] + .0722 * c[2]

def ratio(a, b):
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + .05) / (lo + .05)

def var(block, name):
    return re.search(r'--%s:(#[0-9a-fA-F]{3,6})' % name, block).group(1)

def test_gui_muted_text_contrast():
    html = (ROOT / 'gui_page.html').read_text(encoding='utf-8')
    light = re.search(r':root\{(.*?)\}', html, re.S).group(1)
    dark = re.search(r'prefers-color-scheme:dark\)\{:root\{(.*?)\}', html, re.S).group(1)
    for theme in (light, dark):
        for fg in ('mute', 'warn', 'ok'):
            for bg in ('bg', 'panel', 'soft'):
                assert ratio(var(theme, fg), var(theme, bg)) >= 4.5, (fg, bg)

def test_report_muted_text_contrast():
    src = (ROOT / 'report.py').read_text(encoding='utf-8')
    css = src[src.index("css=('body{"):]
    css = css[:css.index("')\n") + 1]
    body_bg = re.search(r'body\{[^}]*background:(#[0-9a-fA-F]{3,6})', css).group(1)
    muted = re.search(r'svg text\{[^}]*fill:(#[0-9a-fA-F]{3,6})', css).group(1)
    note = re.search(r'\.note\{color:(#[0-9a-fA-F]{3,6})', css).group(1)
    dark = css[css.index('prefers-color-scheme:dark'):]
    dark_bg = re.search(r'body\{background:(#[0-9a-fA-F]{3,6})', dark).group(1)
    dark_svg = re.search(r'svg text\{fill:(#[0-9a-fA-F]{3,6})', dark).group(1)
    dark_note = re.search(r'\.note\{color:(#[0-9a-fA-F]{3,6})', dark).group(1)
    assert ratio(muted, body_bg) >= 4.5 and ratio(note, body_bg) >= 4.5
    assert ratio(dark_svg, dark_bg) >= 4.5 and ratio(dark_note, dark_bg) >= 4.5

def test_gui_narrow_layout():
    html = (ROOT / 'gui_page.html').read_text(encoding='utf-8')
    assert re.search(r'@media \(max-width:480px\)\{[^@]*min-height:32px', html)
    for m in re.finditer(r'<table', html):
        div = html.rfind('<div', 0, m.start())
        tag = html[div:html.index('>', div)]
        assert 'class="scroll"' in tag and 'tabindex="0"' in tag and 'role="region"' in tag and 'aria-label=' in tag, tag
