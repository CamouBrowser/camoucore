"""A launcher's messages: camoucore's shared ones in its title, then its own
(camoucore.launcher._warnings)."""

import pytest

from camoucore import CHROMIUM, FIREFOX, Product
from camoucore.exceptions import BrowserNotInstalled
from camoucore.launcher._warnings import FallbackWarning, LauncherWarnings

OWN = """\
fallback: |-
    {what} failed, so this identity uses {instead} instead.
    Report it with:
    {report}

own_message: >-
    Only {title_kept} here.
"""


@pytest.fixture(params=[('camoutestfox', FIREFOX), ('camoutestwolf', CHROMIUM)], ids=['firefox', 'chromium'])
def product(request, tmp_path):
    name, engine = request.param
    package = tmp_path / name
    package.mkdir()
    (package / 'warnings.yml').write_text(OWN)
    return Product(name, name.title(), engine, package=package)


def test_shared_messages_name_the_launcher(product):
    data = LauncherWarnings(product, lambda: '1.0').data
    assert data['locale'] == f'Use the `locale` parameter in {product.title} instead of setting the config manually.'
    assert '{title}' not in ''.join(data.values())
    # A launcher's own message is kept as written, its fields for the caller to fill.
    assert data['own_message'] == 'Only {title_kept} here.'


def test_a_message_worded_twice_is_refused(product):
    (product.package / 'warnings.yml').write_text(OWN + '\nlocale: >-\n    again\n')
    with pytest.raises(KeyError, match='locale'):
        LauncherWarnings(product, lambda: '1.0')


@pytest.mark.parametrize('installed, reported', [('150.0-beta.1', '150.0-beta.1'), (None, 'not installed')])
def test_a_fallback_reports_the_launcher_and_its_browser(product, installed, reported):
    def installed_version():
        if installed is None:
            raise BrowserNotInstalled('no browser')
        return installed

    class Fallback(FallbackWarning):
        messages = LauncherWarnings(product, installed_version)

    with pytest.warns(Fallback) as record:
        Fallback.warn('Drawing fonts', 'no fonts', OSError('fonts.json missing'), identity='seed 1')
    text = str(record[0].message)
    assert text.startswith('Drawing fonts failed, so this identity uses no fonts instead.\nReport it with:\n')
    assert '    camoucore: ' in text
    assert f'    browser: {reported}\n' in text
    assert '    error: OSError: fonts.json missing\n' in text
    assert text.endswith('    identity: seed 1')


def _fallback_report(product, monkeypatch, versions):
    """The report a fallback gives with only `versions`, {distribution: version}, installed."""
    from importlib import metadata

    def version(name):
        if name not in versions:
            raise metadata.PackageNotFoundError(name)
        return versions[name]

    monkeypatch.setattr(metadata, 'version', version)

    class Fallback(FallbackWarning):
        messages = LauncherWarnings(product, lambda: '150.0-beta.1')

    with pytest.warns(Fallback) as record:
        Fallback.warn('Drawing fonts', 'no fonts', OSError('fonts.json missing'))
    return str(record[0].message)


def test_a_fallback_names_the_installed_package_and_camoucore_apart(product, monkeypatch):
    """The launcher's line is the package the user installed, not camoucore (#63)."""
    text = _fallback_report(product, monkeypatch, {product.name: '0.5.11', 'camoucore': '0.8.1'})
    assert f'    {product.name}: 0.5.11\n    camoucore: 0.8.1\n' in text


def test_a_fallback_without_a_wrapper_names_camoucore_alone(product, monkeypatch):
    text = _fallback_report(product, monkeypatch, {'camoucore': '0.8.1'})
    assert f'    {product.name}: ' not in text
    assert '    camoucore: 0.8.1\n' in text
