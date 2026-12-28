"""Which OS a launch claims: this machine's on a standard build, Windows on Linux too on a Pro one."""

import warnings

import pytest

from camoucore.camouwolf import utils
from camoucore.camouwolf._warnings import LeakWarning
from camoucore.camouwolf.exceptions import UnsupportedOSSpoof

WINDOWS_UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/152.0.0.0 Safari/537.36'


@pytest.fixture(autouse=True)
def linux_host(monkeypatch):
    monkeypatch.setattr(utils, 'OS_NAME', 'lin')


@pytest.fixture
def launch(options):
    """A launch whose caller accepted nothing, and the OS it claims."""
    return lambda **kwargs: utils.launch_os(options(**{'allow_os_mismatch': None, **kwargs}))


def test_a_plain_launch_claims_this_machines_os_without_a_word(launch):
    with warnings.catch_warnings():
        warnings.simplefilter('error', LeakWarning)
        assert {launch() for _ in range(6)} == {'linux'}


@pytest.mark.parametrize('kwargs', [
    {'os': 'windows'},
    {'os': ['windows', 'macos']},
    {'config': {'navigator.userAgent': WINDOWS_UA}},
], ids=['os', 'list', 'user agent'])
def test_another_os_is_refused_however_it_is_asked_for(launch, kwargs):
    with warnings.catch_warnings(), pytest.raises(UnsupportedOSSpoof, match='Camouwolf Pro'):
        warnings.simplefilter('ignore')
        launch(**kwargs)


def test_a_fingerprint_of_another_os_is_refused(launch):
    fingerprint = utils.draw_fingerprint('windows', None, None, None)
    with pytest.warns(LeakWarning), pytest.raises(UnsupportedOSSpoof):
        launch(fingerprint=fingerprint)


@pytest.mark.parametrize('accept', ['i_know_what_im_doing', 'allow_os_mismatch'])
def test_an_accepted_os_is_launched(launch, accept):
    assert launch(os='windows', **{accept: True}) == 'windows'
    assert launch(os='macos', **{accept: True}) == 'macos'


def test_a_list_with_this_machines_os_uses_it(launch):
    with pytest.warns(LeakWarning, match='this launch uses Linux'):
        assert launch(os=['windows', 'linux']) == 'linux'


def test_a_pro_build_also_claims_windows(launch, bundle):
    (bundle.parent / 'pro-build.json').write_text('{}')
    assert launch(os='windows') == 'windows'
    assert {launch() for _ in range(20)} == {'linux', 'windows'}
    with pytest.raises(UnsupportedOSSpoof):
        launch(os='macos')
