"""
The launcher code every launcher on camoucore shares.

The launchers (camoucore.<launcher>) started as copies of one launcher.
What they have in common lives here once; each launcher keeps what is its own
(its engine's prefs or switches, its fingerprint model) and, for each shared
module, a thin module of its own, so every public module of
camoucore.<launcher> still exists and exports the names it always has.

Where a difference between launchers comes from
-----------------------------------------------

Code here never names a launcher. What differs comes in one of three ways:

- The launcher's `Product` (camoucore.product): `name` for the CLI, cache
  and environment variables, `title` for messages, `engine` (FIREFOX or
  CHROMIUM: Playwright's browser type, the Xvfb screen), `package`, the
  directory holding the launcher's data files, and `aliases`, the other names
  it is published under (alias.py). A difference that is a fact
  about the launcher or its engine belongs on Product or Engine, as data.
- Hooks: the launcher's own functions, passed to a binding as ordinary
  callables (`launch_options`, `start_virtual_display`, `prove_gpu`, ...).
  A hook is a function the launcher has not handed to camoucore yet, or one
  that really is its own. Where the launcher module that holds it imports
  the binding's module, the hook is a small function in the binding module
  that imports it when called.
- Data files: a shared one lives here (warnings.yml, launchServer.js), the
  launcher's own beside its modules (Product.package).

How a launcher binds a shared module
------------------------------------

Shared code that only computes is a plain function. Shared code that needs
the launcher, or keeps state per launcher (a warning issued once per process,
a test seam), is a class the launcher instantiates once with its Product and
hooks, in its module of the same name:

    # camoucore/<launcher>/browser_pin.py
    from camoucore.launcher.browser_pin import BrowserPin, BrowserPins, matches
    PINS = BrowserPins(PRODUCT, load_config=_load_config)
    pin_file = PINS.pin_file
    load_pin = PINS.load_pin

The launcher module re-exports the bound methods and shared names under the
names it always exported, so callers, the launcher's other modules and the
browser repositories' wrapper packages see no change, and type checkers and
IDEs follow every name to its definition here. A bound method adds no stack
frame, so `stacklevel` and warning attribution are what they were.

A class the launcher's users instantiate themselves (FallbackWarning,
GpuDisplay) is subclassed in the launcher with its binding as a class
attribute (`messages = MESSAGES`, `virtual_gpu = VIRTUAL_GPU`).

Exceptions shared by the launchers are in camoucore.exceptions; one a
launcher's users catch by its own name (`<Title>NotInstalled`) stays in the
launcher and subclasses a core base the shared code catches
(BrowserNotInstalled).

Tests of shared behavior live in python/core/tests, run against a Firefox and
a Chromium test product. A launcher's tests patch the bound object
(`browser_pin.PINS`, `server.SERVER`, `pkgman.PKGMAN`: its `install_dir`
and `os_name` too) where they used to patch a module global, or the shared
module's own global (`camoucore.launcher.gpudisplay.enumerate_gpus`), and
keep only what exercises the launcher's own modules.

The TypeScript twin is typescript/core/src/launcher/, built the same way.
"""
