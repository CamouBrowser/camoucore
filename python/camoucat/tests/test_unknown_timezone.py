"""A launch refuses a `timezone` the browser does not know, and names it.

The browser crashes on one, and Playwright then says only "Page crashed".
"""

import pytest

from camoucore.camoucat import utils
from camoucore.camoucat.exceptions import InvalidPropertyType


@pytest.mark.parametrize("zone", ["Mars/Base", "utc", ""])
def test_a_launch_names_an_unknown_timezone(monkeypatch, zone):
    monkeypatch.setattr(utils, "add_default_addons", lambda *args, **kwargs: None)
    monkeypatch.setattr(utils, "installed_verstr", lambda: "159.0-beta.43")
    monkeypatch.setattr(utils, "launch_path", lambda: "/test/camoucat")
    with pytest.raises(InvalidPropertyType, match=f"Invalid timezone {zone!r}"):
        utils.launch_options(config={"timezone": zone}, i_know_what_im_doing=True, headless=True)
