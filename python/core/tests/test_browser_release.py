"""scripts/browser-release.py: the browser CI tests a launcher on, and the pin a release carries."""

import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / 'scripts' / 'browser-release.py'


@pytest.fixture
def script():
    spec = importlib.util.spec_from_file_location('browser_release', SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def release(tag: str) -> dict:
    asset = f'camouwolf-{tag[1:]}-lin.x86_64.zip'
    return {'tag_name': tag, 'assets': [{'name': asset, 'browser_download_url': f'https://example.com/{asset}'}]}


@pytest.mark.parametrize('build', ['alpha.2', 'beta.10', '1', '12'])
def test_the_newest_release_is_found_whatever_its_channel(script, monkeypatch, build):
    """Stable tags (`v158.0.8127.36-1`) were skipped, so camoucore was tested on,
    and stamped with, the last prerelease after a stable browser was out."""
    releases = [release(f'v158.0.8127.36-{build}'), release('v158.0.8127.36-alpha.1')]
    monkeypatch.setattr(script, 'github', lambda path: releases)
    found = script.newest_release('camouwolf')
    assert (found['version'], found['build']) == ('158.0.8127.36', build)


def test_a_stable_release_is_stamped(script, monkeypatch, tmp_path):
    monkeypatch.setattr(script, 'package_dir', lambda launcher: tmp_path)
    monkeypatch.setattr(script.pair, 'release_blocker', lambda root, launchers: '')
    archive = {'name': 'camouwolf-158.0.8127.36-1-lin.x86_64.zip', 'digest': 'sha256:' + 'a' * 64}
    monkeypatch.setattr(script, 'github', lambda path: {'assets': [archive, {'name': 'manifest.json'}]})
    path = script.stamp('camouwolf', 'CamouBrowser/camouwolf', 'v158.0.8127.36-1')
    assert json.loads(path.read_text()) == {
        'tag': 'v158.0.8127.36-1', 'repo': 'CamouBrowser/camouwolf', 'repo_name': 'Official',
        'version': '158.0.8127.36', 'build': '1', 'sha256': {archive['name']: 'a' * 64},
    }
    # The launcher would refuse to install it.
    del archive['digest']
    with pytest.raises(SystemExit, match='no sha256'):
        script.stamp('camouwolf', 'CamouBrowser/camouwolf', 'v158.0.8127.36-1')


@pytest.mark.parametrize('tag', ['lib-v0.2.0', 'v0.9.4', 'v158.0.8127.36-', 'v158.0.8127.36-alpha'])
def test_other_tags_are_not_browser_releases(script, tag):
    assert script.TAG_RE.match(tag) is None
