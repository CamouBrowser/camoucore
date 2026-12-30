"""
Camouwolf Pro: the lease a Pro build starts with, and the render farm GPU it names.

A Pro build draws WebGL on a render farm GPU and on nothing else, and a page may
read the GPU as soon as there is a browser. So which one is settled first: the
identity claims a GPU the farm serves, the lease is minted for that GPU, and
only then is the browser started, with both files. Whatever is missing on the
way refuses the launch. The lease itself is camoucore.launcher.pro, bound to
this launcher here.
"""

from typing import AbstractSet, Any, Dict, FrozenSet, Optional

from camoucore.launcher import pro as core

from .exceptions import GpuUnavailable
from .gpudisplay import GpuDisplay
from .pkgman import build_file
from .product import PRODUCT
from .webgl import chrome_gpus

# The file a Pro build reads its GPU from, beside the lease's (core.LEASE_FILE_ENV).
RENDER_FILE_ENV = 'CAMOUWOLF_RENDER_FILE'

PRO = core.Pro(PRODUCT, sign_in=f"set {PRODUCT.env_var('PRO_KEY')}")


def read_build(executable: str) -> Optional[core.ProBuild]:
    """The Pro build at `executable`, None for a standard one."""
    return core.read_build(str(build_file(executable, 'pro-build.json')))


def refuse_local_rendering(rendering: Optional[str], passthrough: Optional[bool], display: Any) -> None:
    """Raise for an option that asks a Pro build to draw on this machine."""
    asked = (
        f'rendering={rendering!r}' if rendering in ('host', 'spoofed')
        else 'passthrough=True' if passthrough
        else "headless='virtual-gpu'" if isinstance(display, GpuDisplay)
        else None
    )
    if asked:
        raise ValueError(
            f'{asked} draws on this machine, and a Camouwolf Pro build draws on a render farm GPU only: '
            'it does not start without one. Leave the option out, or launch a standard build.'
        )


def served_gpus(build: core.ProBuild) -> FrozenSet[str]:
    """The WebGL renderers the render farm serves, one of which the identity claims."""
    served = PRO.served_gpus(build, 'win')
    if not served & {renderer for _vendor, renderer in chrome_gpus('win')}:
        raise GpuUnavailable(
            'The render farm serves no GPU a Windows identity can claim now, and Camouwolf Pro draws on nothing else.'
        )
    return served


def check_served(renderer: Optional[str], served: AbstractSet[str]) -> None:
    """Raise ValueError unless the farm serves the GPU an identity claims."""
    if renderer not in served:
        raise ValueError(
            f'The identity claims the GPU {renderer!r}, which the render farm does not serve. '
            f'It serves: {sorted(served)}'
        )


def take_lease(build: core.ProBuild, config: Dict[str, Any]) -> Dict[str, str]:
    """Mint the lease for the identity in `config`, on the GPU it claims, and
    return the environment that gives the browser its two files."""
    persona = [config['webGl:vendor'], config['webGl:renderer']]
    lease = PRO.acquire(build, 'win', request={'persona': persona})
    gpu = lease.grants.get('gpu') or {}
    if lease.render_path is None or gpu.get('renderer') != persona[1]:
        lease.release('error')
        raise GpuUnavailable(
            f'The lease does not grant the render farm GPU the identity claims ({persona[1]}), '
            'and Camouwolf Pro draws on nothing else.'
        )
    # The browser reads its GPU once, so a lease minted for it later, when the API
    # dropped this one, only keeps it running: a second GPU would stay unused.
    lease.request['gpu'] = False
    return {core.LEASE_FILE_ENV: str(lease.path), RENDER_FILE_ENV: str(lease.render_path)}
