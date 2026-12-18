"""
Playwright server mode: a launcher's browser, served over a websocket endpoint.

There is no Python binding for Playwright's BrowserServer, so the server runs
in the Node runtime bundled with Playwright's driver: launchServer.js (beside
this module) reads the launch options as one base64 frame on stdin and calls
`playwright[<engine>].launchServer()` through the driver's entrypoint.
"""

import base64
import re
import shutil
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Dict, NoReturn, Optional, Tuple, Union

from playwright._impl._driver import compute_driver_executable

from camoucore.compact_json import dumps
from ..product import Product
from ..virtdisplay import VirtualDisplay

LAUNCH_SCRIPT: Path = Path(__file__).parent / "launchServer.js"


def camel_case(snake_str: str) -> str:
    """
    Convert a string to camelCase
    """
    if len(snake_str) < 2:
        return snake_str
    camel_case_str = ''.join(x.capitalize() for x in snake_str.lower().split('_'))
    return ("_" if snake_str[0] == "_" else "") + camel_case_str[0].lower() + camel_case_str[1:]


def to_camel_case_dict(data: Dict[str, Any]) -> Dict[str, Any]:
    """
    Convert a dictionary to camelCase
    """
    return {camel_case(key): value for key, value in data.items()}


def get_nodejs() -> str:
    """
    Get the bundled Node.js executable
    """
    # Note: Older versions of Playwright return a string rather than a tuple.
    _nodejs: Union[str, Tuple[str, ...]] = compute_driver_executable()[0]
    if isinstance(_nodejs, tuple):
        return _nodejs[0]
    return _nodejs


class Server:
    """A launcher's launch_server(), bound to its Product and its own modules."""

    def __init__(
        self,
        product: Product,
        *,
        launch_options: Callable[..., Dict[str, Any]],
        start_virtual_display: Callable[..., Tuple[Optional[VirtualDisplay], Any]],
        driven_channels: Callable[[Any], Any],
        gpu_display: type,
        prove_gpu: Callable[[Any, Any], None],
        prepare: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None,
        check_display: Optional[Callable[[Optional[VirtualDisplay], Dict[str, Any]], None]] = None,
        claim: Optional[Callable[[Dict[str, Any], Optional[VirtualDisplay]], Any]] = None,
    ) -> None:
        self.product = product
        # The launcher's utils.launch_options and utils.start_virtual_display.
        self.launch_options = launch_options
        self.start_virtual_display = start_virtual_display
        # The launcher's humanize.driven_channels.
        self.driven_channels = driven_channels
        # The launcher's gpudisplay.GpuDisplay and prove_gpu.
        self.gpu_display = gpu_display
        self.prove_gpu = prove_gpu
        # What the launcher does to the caller's options before anything reads
        # them (filling its defaults, dropping what a server does not use).
        self.prepare = prepare
        # What the launcher says about the display it started, once the launch
        # options name the build (a deprecation warning).
        self.check_display = check_display
        # What the launch options opened beside the browser and the server
        # holds while it serves (a lease), taken once the options are built:
        # an object with release(), or None. Released when serving stops.
        self.claim = claim
        self.script = LAUNCH_SCRIPT

    def launch_server(self, **kwargs: Any) -> NoReturn:
        """
        Launch a Playwright server. Takes the same arguments as the launcher's
        browser class. Prints the websocket endpoint to the console.

        Note: persistent contexts are not servable. Playwright's `launchServer`
        routes through `BrowserType.launch()`, and its `PlaywrightServer` only
        accepts a `preLaunchedBrowser` -- there is no way to expose a persistent
        `BrowserContext` over a websocket endpoint. Reject those options up front
        rather than accepting them and silently launching a throwaway profile.
        """
        if self.prepare:
            kwargs = self.prepare(kwargs)
        for unsupported in ('persistent_context', 'user_data_dir'):
            if kwargs.get(unsupported):
                raise ValueError(
                    f"launch_server() does not support {unsupported!r}: Playwright cannot "
                    "serve a persistent context over a websocket endpoint. Use "
                    f"{self.product.title}(persistent_context=True, ...) in-process instead."
                )
            kwargs.pop(unsupported, None)

        if self.driven_channels(kwargs.get('humanize')):
            raise ValueError(
                "launch_server() cannot run humanize engines: they run in the process that drives "
                "the page. Serve without humanize, and on the client call "
                f"{self.product.name}.humanize.attach(browser, humanize, os) on the connected browser."
            )

        virtual_display, kwargs['headless'] = self.start_virtual_display(
            kwargs.get('headless'), kwargs.get('debug'), kwargs
        )
        held = None
        try:
            config = self.launch_options(**kwargs)
            if self.check_display:
                self.check_display(virtual_display, config)
            if self.claim:
                held = self.claim(config, virtual_display)
            self._serve(config, virtual_display)
        finally:
            if held is not None:
                held.release()
            if virtual_display:
                virtual_display.kill()

    def _prove_served_gpu(self, process: subprocess.Popen, display: Any) -> None:
        """Pass the server's output through, and once it prints its endpoint, check
        that its browser renders on the GPU."""
        from playwright.sync_api import sync_playwright

        def prove(endpoint: str) -> None:
            with sync_playwright() as playwright:
                browser = getattr(playwright, self.product.engine.name).connect(endpoint)
                try:
                    self.prove_gpu(browser, display)
                finally:
                    browser.close()

        assert process.stdout is not None
        for line in process.stdout:
            sys.stdout.write(line)
            sys.stdout.flush()
            endpoint = re.search(r'ws://\S+', line)
            if endpoint:
                # The sync API refuses to start inside a running asyncio loop.
                with ThreadPoolExecutor(max_workers=1) as pool:
                    pool.submit(prove, endpoint.group(0)).result()
                break
        threading.Thread(target=shutil.copyfileobj, args=(process.stdout, sys.stdout), daemon=True).start()

    def _serve(self, config: Dict[str, Any], virtual_display: Optional[VirtualDisplay] = None) -> NoReturn:
        """Run launchServer.js with `config` until the Node process exits."""
        nodejs = get_nodejs()
        gpu_display = virtual_display if isinstance(virtual_display, self.gpu_display) else None

        data = dumps(to_camel_case_dict(config)).encode('utf-8')

        # The Playwright driver's package directory, which bundles playwright-core.
        driver_package = Path(nodejs).parent / "package"

        process = subprocess.Popen(  # nosec
            [
                nodejs,
                str(self.script),
                str(driver_package),
                self.product.engine.name,
            ],
            cwd=driver_package,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE if gpu_display else None,
            text=True,
        )
        # Send one newline-delimited configuration frame, then keep the pipe open.
        # The Node process treats EOF as a shutdown request and can close Playwright
        # cleanly before exiting, which removes its temporary browser profile.
        assert process.stdin is not None
        stdin = process.stdin
        encoded_config = base64.b64encode(data).decode() + '\n'

        def close_stdin() -> None:
            if stdin.closed:
                return
            try:
                stdin.close()
            except OSError:
                pass

        def shutdown_process() -> None:
            """Ask Node to close BrowserServer, then reap it with bounded fallbacks."""
            close_stdin()
            if process.poll() is not None:
                process.wait()
                return
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()

        try:
            stdin.write(encoded_config)
            stdin.flush()
            if gpu_display:
                self._prove_served_gpu(process, gpu_display)
            process.wait()
        except OSError as error:
            # If Node failed before reading the frame, preserve its exit status
            # instead of masking the original failure with a pipe exception.
            shutdown_process()
            raise RuntimeError(
                f"Server process terminated unexpectedly with exit code {process.returncode}"
            ) from error
        except BaseException:
            shutdown_process()
            raise
        finally:
            close_stdin()

        # Add an explicit exception to satisfy the NoReturn type hint.
        raise RuntimeError(
            f"Server process terminated unexpectedly with exit code {process.returncode}"
        )
