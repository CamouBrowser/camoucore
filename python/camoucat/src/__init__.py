from .managed import Managed, ProxyDimension, ProxyNetwork, ProxyProvider, ProxyType
from .addons import DefaultAddons
from .async_api import AsyncCamoucat, AsyncCamoufox, AsyncNewBrowser, AsyncNewContext
from .sync_api import Camoucat, Camoufox, NewBrowser, NewContext
from .utils import launch_options

__all__ = [
    "Camoucat",
    "NewBrowser",
    "NewContext",
    "AsyncCamoucat",
    "AsyncNewBrowser",
    "AsyncNewContext",
    "DefaultAddons",
    "Managed",
    "ProxyDimension",
    "ProxyNetwork",
    "ProxyProvider",
    "ProxyType",
    # Their names before Camoufox became Camoucat.
    "Camoufox",
    "AsyncCamoufox",
    "launch_options",
]
