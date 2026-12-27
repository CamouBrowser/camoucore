"""new_context_options: what NewContext hands Playwright's new_context()."""

from camoucore.camoucat import fingerprints as fp
from camoucore.camoucat import utils
from camoucore.camoucat.coherence import WINDOW_FRAME

VIEWPORT = {'width': 1000, 'height': 700}


def test_a_callers_viewport_replaces_no_viewport():
    ident = {'context_options': {'no_viewport': True, 'user_agent': 'x'}}
    assert utils.new_context_options(ident, {'viewport': VIEWPORT}, None, None) == {
        'user_agent': 'x', 'viewport': VIEWPORT,
    }


def test_the_drawn_viewport_fits_the_drawn_screen():
    for seed in range(10):
        ident = fp.generate_context_fingerprint(os='linux')
        opts, config = ident['context_options'], ident['config']
        assert opts['viewport']['width'] <= config['screen.width']
        assert opts['viewport']['height'] <= config['screen.height']


def _context(monkeypatch, os, screen, dpr):
    drawn = fp.generate_fingerprint(os=os)
    drawn['screen'].update(screen, availLeft=0, availTop=0)
    drawn['window'].update(devicePixelRatio=dpr, outerWidth=screen['width'], outerHeight=screen['availHeight'])
    monkeypatch.setattr(fp, 'generate_fingerprint', lambda **_: drawn)
    return fp.generate_context_fingerprint(os=os)


def test_a_context_renders_at_the_drawn_display_scale(monkeypatch):
    # The context path dropped the ratio, so Playwright rendered every context at 1:
    # a MacBook's 1512x982, which only a Retina panel has, at devicePixelRatio 1.
    screen = {'width': 1512, 'height': 982, 'availWidth': 1512, 'availHeight': 906}
    ident = _context(monkeypatch, 'macos', screen, 2)
    assert ident['context_options']['device_scale_factor'] == 2
    assert ident['config']['screen.width'] == 1512


def test_a_context_undoes_a_browser_zoom_folded_into_the_scale(monkeypatch):
    # 1760x990 at 1.0909 is a 1920x1080 monitor at 110%, as on the launch path.
    screen = {'width': 1760, 'height': 990, 'availWidth': 1760, 'availHeight': 946}
    ident = _context(monkeypatch, 'windows', screen, 1.0909090909090908)
    assert ident['context_options']['device_scale_factor'] == 1
    assert (ident['config']['screen.width'], ident['config']['screen.height']) == (1920, 1080)


def test_the_drawn_scale_goes_with_the_viewport():
    # Playwright refuses a scale on a context without a viewport.
    ident = {'context_options': {'viewport': VIEWPORT, 'device_scale_factor': 2}}
    assert 'device_scale_factor' not in utils.new_context_options(ident, {'no_viewport': True}, None, None)
    assert utils.new_context_options(ident, {'device_scale_factor': 1}, None, None)['device_scale_factor'] == 1


def test_the_window_fits_the_drawn_available_screen(monkeypatch):
    # The viewport was the screen less 28, but the browser adds the claimed OS's
    # frame around it: a page read outerHeight 1040 on a 982 pixel screen.
    screen = {'width': 1920, 'height': 1080, 'availWidth': 1920, 'availHeight': 1032}
    viewport = _context(monkeypatch, 'windows', screen, 1)['context_options']['viewport']
    frame = WINDOW_FRAME['win']
    assert (viewport['width'] + frame[0], viewport['height'] + frame[1]) == (1920, 1032)


def test_an_overridden_scale_is_the_one_rendered():
    ident = fp.generate_context_fingerprint(os='windows', config_overrides={'window.devicePixelRatio': 1.5})
    assert ident['context_options']['device_scale_factor'] == 1.5


def test_a_context_without_a_drawn_scale_keeps_the_browsers(monkeypatch):
    drawn = fp.generate_fingerprint(os='windows')
    drawn['window'].pop('devicePixelRatio')
    monkeypatch.setattr(fp, 'generate_fingerprint', lambda **_: drawn)
    ident = fp.generate_context_fingerprint(os='windows')
    assert 'device_scale_factor' not in ident['context_options']
