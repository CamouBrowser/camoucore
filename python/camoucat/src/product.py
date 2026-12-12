"""What camoucore needs to know about this launcher."""

from pathlib import Path

from camoucore import FIREFOX, Product

PRODUCT = Product(
    'camoucat',
    'Camoucat',
    FIREFOX,
    package=Path(__file__).parent,
    # Camoucat was Camoufox: camoucore.camoufox is this launcher, and what an
    # install made under that name has (CAMOUFOX_* variables, the camoufox
    # folders, a camoufox-bin build) is still found.
    aliases=('camoufox',),
)
