"""
Per-channel humanized input, run by the driver, never by the browser: this
launcher's binding of camoucore.launcher.humanize, whose docstring says what
each setting does.

    from .humanize import myuri, raw

    Camouwolf(humanize=True)                     # myuri on every channel
    Camouwolf(humanize={
        "mouse": myuri(move=my_move),
        "scroll": raw(),
        "settings": {"typing": {"wpm": 70}},
        "seed": 1234,
    })
"""

from camoucore.launcher.humanize import (  # noqa: F401 -- part of this module's API
    CHANNEL_PARTS,
    CHANNELS,
    Engine,
    Humanize,
    Humanizer,
    HumanizeSetting,
    cursory,
    myuri,
    raw,
)

from ._warnings import WARNINGS_DATA
from .product import PRODUCT

HUMANIZE = Humanizer(PRODUCT, WARNINGS_DATA)

normalize = HUMANIZE.normalize
driven_channels = HUMANIZE.driven_channels
# Run the engines of `humanize` on a Browser or BrowserContext that this
# launcher did not launch in this process, e.g. one from `connect()`.
attach = HUMANIZE.attach
