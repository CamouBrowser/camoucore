"""Which OS a standard launch may claim: this machine's, unless the caller accepts the leaks of another."""

import warnings
from pathlib import Path

import pytest
import yaml

from camoucore.exceptions import UnsupportedOSSpoof
from camoucore.launcher import identity_os
from camoucore.launcher._warnings import SHARED_MESSAGES
from camoucore.launcher.identity_os import is_pro_build, pro_renders, standard_identity_os
from camoucore._warnings import LeakWarning

MESSAGES = {k: v.replace('{title}', 'Camoucat') for k, v in yaml.safe_load(Path(SHARED_MESSAGES).read_text()).items()}


def choose(os, host, accepted=False, asked=True):
    return standard_identity_os(os, host, MESSAGES, accepted, asked)


@pytest.mark.parametrize('host', ['linux', 'windows', 'macos'])
@pytest.mark.parametrize('accepted', [False, True])
def test_with_nothing_asked_it_is_this_machines_and_says_nothing(host, accepted):
    with warnings.catch_warnings():
        warnings.simplefilter('error')
        assert choose(None, host, accepted, asked=False) == host
        assert choose(host, host, accepted) == host


def test_another_os_says_what_it_needs_and_how_to_accept_it():
    with pytest.raises(UnsupportedOSSpoof) as refused:
        choose('windows', 'linux')
    message = str(refused.value)
    assert 'a Windows identity on this Linux machine' in message
    assert 'only supported with Camoucat Pro' in message and 'real rendering' in message
    assert 'leaks' in message and '`i_know_what_im_doing=True`' in message and 'upgrade to Pro' in message


@pytest.mark.parametrize('os, host', [
    ('macos', 'linux'), ('macos', 'windows'), ('linux', 'windows'), ('windows', 'macos'), ('linux', 'macos'),
])
def test_a_pair_pro_does_not_render_is_not_sold_as_pro(os, host):
    with pytest.raises(UnsupportedOSSpoof) as refused:
        choose(os, host)
    assert 'upgrade' not in str(refused.value) and 'i_know_what_im_doing=True' in str(refused.value)
    assert os not in pro_renders(host)


def test_a_mixed_list_says_which_of_them_pro_renders():
    with pytest.raises(UnsupportedOSSpoof, match=r'\(a Windows identity on this Linux machine\) is only supported'):
        choose(['windows', 'macos'], 'linux')


def test_an_accepted_os_is_the_one_asked_for():
    assert choose('windows', 'linux', accepted=True) == 'windows'
    assert choose(['windows', 'linux'], 'linux', accepted=True) == ['windows', 'linux']


def test_a_list_with_this_machines_os_is_narrowed_to_it_and_says_so():
    with pytest.warns(LeakWarning, match='this launch uses Linux'):
        assert choose(['windows', 'macos', 'linux'], 'linux') == 'linux'
    with pytest.raises(UnsupportedOSSpoof):
        choose(['windows', 'macos'], 'linux')


def test_what_other_options_allow_is_narrowed_in_silence():
    with warnings.catch_warnings():
        warnings.simplefilter('error')
        assert choose(['windows', 'linux'], 'linux', asked=False) == 'linux'
    with pytest.raises(UnsupportedOSSpoof):
        choose('macos', 'linux', asked=False)
    assert choose('macos', 'linux', accepted=True, asked=False) == 'macos'


def test_an_unknown_host_is_left_alone():
    assert choose(None, None) is None and choose('windows', None) == 'windows'


def test_a_pro_build_is_known_by_its_file(tmp_path):
    (tmp_path / 'MacOS').mkdir()
    (tmp_path / 'Resources').mkdir()
    assert not is_pro_build(tmp_path / 'browser')
    (tmp_path / 'pro-build.json').write_text('{}')
    (tmp_path / 'Resources' / 'pro-build.json').write_text('{}')
    assert is_pro_build(tmp_path / 'browser') and is_pro_build(tmp_path / 'MacOS' / 'browser')
    assert identity_os.pro_renders('linux') == ['linux', 'windows']
