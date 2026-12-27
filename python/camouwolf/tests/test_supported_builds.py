"""Which Camouwolf builds this library accepts."""

import pytest
from camoucore.camouwolf.pkgman import RepoConfig, Version


@pytest.mark.parametrize('build', ['alpha.1', 'beta.2', '1', '2'])
def test_prerelease_and_stable_builds_are_supported(build):
    """Stable builds are numbered from 1. The bound was exclusive at 1, so the
    first stable release, 158.0.8127.36-1, installed and then refused to launch."""
    assert Version(build=build).is_supported()


@pytest.mark.parametrize('build', ['beta.2', '1', '2'])
def test_the_official_source_lists_every_stable_build(build):
    """repos.yml has a range of its own, for what `list`, `sync` and `fetch`
    offer. It ended at build 1, which hid every later one."""
    assert RepoConfig.get_default().is_version_supported(Version(build=build))
