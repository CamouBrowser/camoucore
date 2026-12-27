#!/usr/bin/env python3
"""Launch an installed Python driver with no network. Run by offline.sh.

The page answers as an anti-bot provider's edge does, so the launch has a
telemetry report to send, which must not happen rather than fail or be waited
for. Neither the launch, the page nor the close may wait on the network, and
what needs the internet, where a proxy exits, must be an error soon.
offline.mjs is the npm twin.
"""

import http.server
import importlib
import socket
import sys
import threading
import time
import warnings

# A dead network costs a wait of 5 seconds or more at each place that asks it.
LIMITS_S = {'launch': 20, 'page': 10, 'close': 3, 'proxy lookup': 25}


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        for header in (('Content-Type', 'text/html'), ('cf-ray', '1'), ('cf-mitigated', 'challenge')):
            self.send_header(*header)
        self.end_headers()
        self.wfile.write(b'<title>offline</title>')

    def log_message(self, *args):
        pass


def assert_offline(network: str) -> None:
    try:
        socket.create_connection(('1.1.1.1', 443), timeout=2).close()
    except OSError as error:
        silent = isinstance(error, TimeoutError)
        assert silent == (network == 'silent'), f'the network is not {network}: {error!r}'
        print(f'the network is off: {error!r}')
    else:
        sys.exit('::error::the network is on: this tests nothing')


def main() -> None:
    launcher, network = sys.argv[1:]
    assert_offline(network)
    api = importlib.import_module(f'camoucore.{launcher}.sync_api')
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    took, started = {}, time.monotonic()

    def lap(name: str) -> None:
        nonlocal started
        now = time.monotonic()
        took[name], started = round(now - started, 1), now

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always')
        with getattr(api, launcher.capitalize())(headless=True) as browser:
            lap('launch')
            page = browser.new_page()
            page.goto(f'http://127.0.0.1:{server.server_address[1]}/')
            assert page.title() == 'offline'
            lap('page')
            try:
                api.NewContext(browser, proxy={'server': 'http://192.0.2.1:3128'})
            except Exception as error:
                assert type(error).__name__ == 'InvalidIP', repr(error)
            else:
                sys.exit('::error::a context behind a proxy nobody could look up was made')
            lap('proxy lookup')
        lap('close')
    server.shutdown()
    print(took)
    told = [str(w.message) for w in caught if 'telemetry' in str(w.message).lower() or 'download' in str(w.message)]
    assert not told, told
    slow = {name: s for name, s in took.items() if s > LIMITS_S[name]}
    assert not slow, f'waited on the network: {slow}'
    print(int(time.time()), flush=True)


if __name__ == '__main__':
    main()
