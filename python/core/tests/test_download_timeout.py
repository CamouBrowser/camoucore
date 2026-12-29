"""A download that stops arriving fails instead of holding the launch.

webdl() asked for the file with no timeout, so a server that accepted the
connection and then sent nothing, or stopped partway through the body, kept a
launch waiting on its GeoIP refresh forever (daijro/camoucat#1145).
"""

import socket
import threading

import pytest
import requests

from camoucore import download


@pytest.fixture
def stalling_server():
    """A server that answers with `response` and then sends nothing more,
    holding the connection open until the test is over."""
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    done = threading.Event()

    def start(response: bytes) -> str:
        def serve():
            connection, _ = listener.accept()
            connection.recv(65536)
            connection.sendall(response)
            # Bounded, so a webdl() with no timeout fails this test instead of hanging it.
            done.wait(30)
            connection.close()

        threading.Thread(target=serve, daemon=True).start()
        return f"http://127.0.0.1:{listener.getsockname()[1]}/geoip.mmdb"

    yield start
    done.set()
    listener.close()


@pytest.mark.parametrize(
    "response",
    [b"", b"HTTP/1.1 200 OK\r\nContent-Length: 1000\r\n\r\n" + b"x" * 10],
    ids=["no response", "a body that stops"],
)
def test_a_download_that_stops_arriving_times_out(stalling_server, monkeypatch, response):
    monkeypatch.setattr(download, "READ_TIMEOUT_S", 0.5)
    with pytest.raises(requests.exceptions.RequestException, match="Read timed out|no answer within"):
        download.webdl(stalling_server(response), bar=False)
