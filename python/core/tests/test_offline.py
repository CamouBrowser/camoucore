"""With no network a launch does not wait for one, and what needs the internet says so.

Two kinds of offline: the network is unreachable, which fails at once, and one that
swallows what it is sent, where a name lookup hangs for 20 seconds or more and no
timeout of requests or urllib covers it.
"""

import os
import socket
import subprocess
import sys
import threading
import time
import types

import pytest
import requests

from camoucore import download, geolocation, ip, telemetry
from camoucore.exceptions import BrowserNotInstalled, InvalidIP

HANG_S = 5


@pytest.fixture
def dead_resolver(monkeypatch):
    """A resolver that never answers, within a test's patience."""
    over = threading.Event()

    def getaddrinfo(*args, **kwargs):
        over.wait(HANG_S)
        raise socket.gaierror(socket.EAI_AGAIN, 'Temporary failure in name resolution')

    monkeypatch.setattr(socket, 'getaddrinfo', getaddrinfo)
    yield
    over.set()


@pytest.fixture(autouse=True)
def fresh_lookups():
    yield
    for lookup in (ip.public_ip, ip.public_ipv6):
        lookup.cache_clear()


def quick(started: float) -> bool:
    return time.monotonic() - started < HANG_S / 2


# ---------------------------------------------------------------- telemetry


def reporter(send=None) -> telemetry.Telemetry:
    product = types.SimpleNamespace(name='camoutest', getenv=lambda name: None)
    launch = telemetry.Telemetry(
        product, version='1', browser_version='1', cross_os=False, passthrough=False, proxy=None, send=send, interval=0,
    )
    launch.tally.observe(1, 'shop.example', ('datadome', 'block', False, True))
    return launch


def test_closing_never_waits_for_a_report_and_reports_share_one_thread(monkeypatch):
    monkeypatch.setattr(telemetry, '_OUTBOX', telemetry._Outbox())
    release, senders, tried = threading.Event(), set(), []

    def send(url, payload):
        tried.append(payload)
        senders.add(threading.current_thread())
        release.wait(HANG_S)
        raise OSError('unreachable')

    before, started = threading.active_count(), time.monotonic()
    for _ in range(20):
        reporter(send).close()
    assert quick(started)
    assert threading.active_count() == before + 1
    release.set()
    telemetry._OUTBOX.wait(HANG_S)
    # The rest were going the same way: dropped, not each tried in turn.
    assert len(tried) == 1 and len(senders) == 1
    assert threading.active_count() == before

    # A network that is back is used again.
    sent = []
    reporter(lambda url, payload: sent.append(payload)).close()
    telemetry._OUTBOX.wait(HANG_S)
    assert len(sent) == 1


@pytest.mark.parametrize('closed', [True, False], ids=['closed', 'left open'])
def test_a_process_exits_without_a_word_when_its_report_cannot_be_sent(closed):
    script = (
        'import socket, sys, time\n'
        f'sys.path.insert(0, {os.path.dirname(__file__)!r})\n'
        f'socket.getaddrinfo = lambda *a, **k: time.sleep({HANG_S * 2})\n'
        'import test_offline\n'
        'launch = test_offline.reporter()\n' + ('launch.close()\n' if closed else '') +
        'print(time.time(), flush=True)\n'
    )
    done = subprocess.run([sys.executable, '-c', script], capture_output=True, text=True, timeout=60)
    waited = time.time() - float(done.stdout)
    assert (done.returncode, done.stderr) == (0, '')
    assert waited < telemetry.SEND_TIMEOUT + 2


# ---------------------------------------------------------------- what needs the internet


@pytest.mark.parametrize('proxy', [None, 'http://proxy.example.com:8080'])
def test_the_public_ip_lookup_gives_up_as_a_whole(dead_resolver, monkeypatch, proxy):
    monkeypatch.setattr(ip, 'DIRECT_LOOKUP_LIMIT', 0.3)
    monkeypatch.setattr(ip, 'PROXIED_LOOKUP_LIMIT', 0.3)
    started = time.monotonic()
    with pytest.raises(InvalidIP, match='no answer within.*needs the internet'):
        ip.public_ip(proxy)
    assert quick(started)


def test_where_a_proxy_exits_is_an_error_when_nothing_answers(dead_resolver, monkeypatch):
    monkeypatch.setattr(ip, 'PROXIED_LOOKUP_LIMIT', 0.3)
    started = time.monotonic()
    with pytest.raises(InvalidIP, match='Could not look up where the proxy exits.*no answer within'):
        ip.proxy_exit_geo('http://proxy.example.com:8080')
    assert quick(started)


def test_a_host_with_no_answer_has_no_public_ipv6(dead_resolver, monkeypatch):
    monkeypatch.setattr(ip, 'DIRECT_IP_TIMEOUT', 0.3)
    started = time.monotonic()
    assert ip.public_ipv6() is None
    assert quick(started)


def test_a_download_whose_server_cannot_be_looked_up_names_what_it_was(dead_resolver):
    started = time.monotonic()
    with pytest.raises(requests.ConnectionError, match='Could not download https://files.example/a.zip: no answer'):
        download.webdl('https://files.example/a.zip', bar=False, start_timeout=0.3)
    assert quick(started)


def test_a_refresh_waits_less_than_a_first_download(monkeypatch, tmp_path):
    asked = []
    monkeypatch.setattr(geolocation, 'get_mmdb_path', lambda *a: tmp_path)
    monkeypatch.setattr(geolocation, 'needs_update', lambda config: True)
    monkeypatch.setattr(geolocation, '_mark_checked', lambda config: None)

    def download_mmdb(source, **kwargs):
        asked.append(kwargs.get('start_timeout'))
        raise ConnectionError('offline')

    monkeypatch.setattr(geolocation, 'download_mmdb', download_mmdb)
    with pytest.warns(RuntimeWarning, match='offline'), pytest.raises(RuntimeError):  # not a database
        geolocation.get_geolocation('203.0.113.7')
    monkeypatch.setattr(geolocation, 'get_mmdb_path', lambda *a: tmp_path / 'none')
    with pytest.raises(ConnectionError):
        geolocation.get_geolocation('203.0.113.7')
    assert asked == [geolocation.REFRESH_START_S, None]
    assert geolocation.REFRESH_START_S < download.READ_TIMEOUT_S


def test_a_browser_that_is_neither_installed_nor_downloadable_says_so(launcher, monkeypatch):
    def get(*args, **kwargs):
        raise requests.ConnectionError('Network is unreachable')

    monkeypatch.setattr(requests, 'get', get)
    with pytest.raises(BrowserNotInstalled, match='is not installed, and it could not be downloaded.*api.github.com'):
        launcher.pkgman.browser_path()
