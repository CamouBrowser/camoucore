"""A Product names the launcher; two launchers in one process keep their own
names, and a renamed launcher still finds what its old name set up."""

import warnings
from pathlib import Path

import pytest

import camoucore.product
from camoucore import CHROMIUM, FIREFOX, Product
from camoucore._warnings import _warn_from_caller
from camoucore.exceptions import VirtualDisplayNotSupported
from camoucore.virtdisplay import VirtualDisplay

FOX = Product('camoufox', 'Camoufox', FIREFOX, package=Path('/nonexistent/camoufox'))
WOLF = Product('camouwolf', 'Camouwolf', CHROMIUM, package=Path('/nonexistent/camouwolf'))


@pytest.fixture(autouse=True)
def no_overrides(monkeypatch):
    for product in (FOX, WOLF):
        monkeypatch.delenv(product.env_var('VIRTUAL_DISPLAY_SIZE'), raising=False)


def test_each_engine_gets_its_own_virtual_screen():
    assert VirtualDisplay(FOX).screen == '1x1x24'
    assert VirtualDisplay(WOLF).screen == '3840x2160x24'


def test_a_launcher_reads_only_its_own_environment(monkeypatch):
    monkeypatch.setenv('CAMOUWOLF_VIRTUAL_DISPLAY_SIZE', '1920x1080')
    assert VirtualDisplay(WOLF).screen == '1920x1080x24'
    assert VirtualDisplay(FOX).screen == '1x1x24'


def test_a_bad_override_names_the_launchers_variable(monkeypatch):
    monkeypatch.setenv('CAMOUFOX_VIRTUAL_DISPLAY_SIZE', 'big')
    with pytest.raises(VirtualDisplayNotSupported, match='CAMOUFOX_VIRTUAL_DISPLAY_SIZE'):
        VirtualDisplay(FOX)


def test_cache_directories_are_per_launcher():
    assert FOX.cache_dir.name == 'camoufox'
    assert WOLF.cache_dir.name == 'camouwolf'


def test_a_warning_skips_a_registered_launchers_frames(tmp_path):
    """A warning raised from inside a launcher points at the user's call."""
    package = tmp_path / 'launcher'
    package.mkdir()
    Product('inner', 'Inner', CHROMIUM, package=package)
    inner = package / 'inner.py'
    inner.write_text('from camoucore._warnings import _warn_from_caller\n'
                     'def go():\n    _warn_from_caller("leak", RuntimeWarning)\n')
    namespace: dict = {}
    exec(compile(inner.read_text(), str(inner), 'exec'), namespace)

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always')
        namespace['go']()
    assert [Path(w.filename) for w in caught] == [Path(__file__)]
    assert _warn_from_caller  # the import above is the one the launcher uses


def test_fit_resizes_only_a_display_nobody_sized(monkeypatch):
    drawn = VirtualDisplay(WOLF)
    drawn.fit(2880, 1800)
    assert drawn.screen == '2880x1800x24'

    chosen = VirtualDisplay(WOLF, screen='1920x1080x24')
    chosen.fit(2880, 1800)
    assert chosen.screen == '1920x1080x24'

    monkeypatch.setenv('CAMOUWOLF_VIRTUAL_DISPLAY_SIZE', '1600x900')
    fixed = VirtualDisplay(WOLF)
    fixed.fit(2880, 1800)
    assert fixed.screen == '1600x900x24'


CAT = Product('camoucat', 'Camoucat', FIREFOX, package=Path('/nonexistent/camoucat'), aliases=('camoufox',))


def test_an_alias_is_the_launcher_under_its_old_name():
    assert CAT.names == ('camoucat', 'camoufox')
    (old,) = CAT.alias_products
    assert (old.name, old.title, old.aliases) == ('camoufox', 'Camoufox', ())
    assert old.launch_files['lin'] == 'camoufox-bin'
    assert old.mac_app == 'Camoufox.app'


def test_the_new_variable_wins_and_the_old_one_is_still_read(monkeypatch):
    monkeypatch.delenv('CAMOUCAT_GPU', raising=False)
    monkeypatch.delenv('CAMOUFOX_GPU', raising=False)
    assert CAT.getenv('GPU') is None
    monkeypatch.setenv('CAMOUFOX_GPU', 'old')
    assert CAT.getenv('GPU') == 'old'
    monkeypatch.setenv('CAMOUCAT_GPU', 'new')
    assert CAT.getenv('GPU') == 'new'
    # Messages name the new one.
    assert CAT.env_var('GPU') == 'CAMOUCAT_GPU'


@pytest.mark.parametrize('base, attribute', [('user_cache_dir', 'cache_dir'), ('user_config_dir', 'config_dir')])
def test_an_install_made_under_the_old_name_is_still_used(tmp_path, monkeypatch, base, attribute):
    monkeypatch.setattr(camoucore.product, base, lambda name: str(tmp_path / name))
    # Nothing yet: a new install goes under the new name.
    assert getattr(CAT, attribute) == tmp_path / 'camoucat'
    (tmp_path / 'camoufox').mkdir()
    assert getattr(CAT, attribute) == tmp_path / 'camoufox'
    # Once the new name's folder exists, it wins.
    (tmp_path / 'camoucat').mkdir()
    assert getattr(CAT, attribute) == tmp_path / 'camoucat'


def test_the_browsers_own_cache_folder_does_not_take_over_an_install(tmp_path, monkeypatch):
    """The browser, named after the launcher, creates its own cache folder under
    the new name on its first run. An install under the old name (marked by the
    versioned layout's flag) stays the install: switching to the browser's folder
    deleted it as pre-versioned data and downloaded the browser again."""
    monkeypatch.setattr(camoucore.product, 'user_cache_dir', lambda name: str(tmp_path / name))
    old = tmp_path / 'camoufox'
    old.mkdir()
    (old / '.0.5_FLAG').write_text('')
    (tmp_path / 'camoucat' / 'startupCache').mkdir(parents=True)
    assert CAT.cache_dir == old
    # An install under the new name wins once it is one.
    (tmp_path / 'camoucat' / '.0.5_FLAG').write_text('')
    assert CAT.cache_dir == tmp_path / 'camoucat'
