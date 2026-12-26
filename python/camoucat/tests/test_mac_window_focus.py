"""A headed launch on macOS leaves the app the user is in at the front.

Juggler focuses a page's window before each of its actions, and Gecko then calls
[NSApp activateIgnoringOtherApps:YES]: every new page and every click took the
keyboard and mouse from the user's app, also without Playwright's -foreground
(daijro/camoucat#739). The pref turns that off, and only that.
"""

import pytest

from camoucore.camoucat import utils

from test_identity_salt import host

RAISE = 'mozilla.widget.raise-on-setfocus'


def prefs(monkeypatch, host_os, **kwargs):
    monkeypatch.setattr(utils, '_host_os_key', lambda: host_os)
    kwargs = {'headless': False, 'exclude_addons': ['UBO'], 'i_know_what_im_doing': True, **kwargs}
    with host():
        return utils.launch_options(**kwargs)['firefox_user_prefs']


@pytest.mark.parametrize('identity', [{'os': 'macos'}, {'passthrough': True}])
def test_a_mac_window_does_not_take_the_focus(monkeypatch, identity):
    assert prefs(monkeypatch, 'mac', **identity)[RAISE] is False


def test_the_callers_pref_wins(monkeypatch):
    assert prefs(monkeypatch, 'mac', os='macos', firefox_user_prefs={RAISE: True})[RAISE] is True


@pytest.mark.parametrize('host_os, headless', [('lin', False), ('win', False), ('mac', True)])
def test_other_launches_keep_the_stock_pref(monkeypatch, host_os, headless):
    assert RAISE not in prefs(monkeypatch, host_os, headless=headless, os='windows')
