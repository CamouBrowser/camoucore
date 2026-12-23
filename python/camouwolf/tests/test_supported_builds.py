"""Which Camouwolf builds this library accepts."""

import pytest
from camoucore.camouwolf.pkgman import Version


@pytest.mark.parametrize('build', ['alpha.1', 'beta.2', '1', '2'])
def test_prerelease_and_stable_builds_are_supported(build):
    """Stable builds are numbered from 1. The bound was exclusive at 1, so the
    first stable release, 158.0.8127.36-1, installed and then refused to launch."""
    assert Version(build=build).is_supported()
