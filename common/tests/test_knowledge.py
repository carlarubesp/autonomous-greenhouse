import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest
import requests

from greenhouse_common.knowledge import TIMEOUT, KnowledgeClient


class FakeResponse:
    def __init__(self, body: Any = None, status: int = 200):
        self._body = body
        self.status_code = status

    def json(self) -> Any:
        return self._body

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} error", response=self)  # type: ignore[arg-type]


class FakeSession:
    """Records requests and returns canned bodies."""

    def __init__(self, body: Any = None, status: int = 200):
        self.body = body
        self.status = status
        self.calls: list[tuple[str, str, Any]] = []
        self.timeouts: list[Any] = []

    def get(self, url: str, timeout: Any = None) -> FakeResponse:
        self.calls.append(("GET", url, None))
        self.timeouts.append(timeout)
        return FakeResponse(self.body, self.status)

    def post(self, url: str, json: Any = None, timeout: Any = None) -> FakeResponse:
        self.calls.append(("POST", url, json))
        self.timeouts.append(timeout)
        return FakeResponse(self.body, self.status)

    def put(self, url: str, json: Any = None, timeout: Any = None) -> FakeResponse:
        self.calls.append(("PUT", url, json))
        self.timeouts.append(timeout)
        return FakeResponse(self.body, self.status)


def make_client(
    body: Any = None, status: int = 200
) -> tuple[KnowledgeClient, FakeSession]:
    session = FakeSession(body, status)
    return KnowledgeClient("http://knowledge:5000/", session=session), session  # type: ignore[arg-type]


def call_every_endpoint(client: KnowledgeClient) -> None:
    client.add_reading({"clock": 1})
    client.get_short_term()
    client.reset_short_term()
    client.get_actuators()
    client.set_actuators(REPORT)


REPORT = {"run_id": "run-1", "seq": 3, "ts": "2026-12-08T10:00:00Z", "actuators": {}}


def test_add_reading_posts_to_sensors() -> None:
    client, session = make_client()

    client.add_reading({"clock": 1})

    assert session.calls == [("POST", "http://knowledge:5000/sensors", {"clock": 1})]


def test_get_short_term_returns_body() -> None:
    client, session = make_client([{"clock": 1}])

    assert client.get_short_term() == [{"clock": 1}]
    assert session.calls == [("GET", "http://knowledge:5000/short-term", None)]


def test_reset_short_term() -> None:
    client, session = make_client()

    client.reset_short_term()

    assert session.calls == [("POST", "http://knowledge:5000/short-term/reset", None)]


def test_get_actuators_returns_the_latest_report() -> None:
    client, session = make_client(REPORT)

    assert client.get_actuators() == REPORT
    assert session.calls == [("GET", "http://knowledge:5000/actuators", None)]


def test_get_actuators_is_none_before_the_first_report() -> None:
    client, _ = make_client({"detail": "No actuator state yet"}, status=404)

    assert client.get_actuators() is None


def test_set_actuators_puts_the_whole_report() -> None:
    client, session = make_client()

    client.set_actuators(REPORT)

    assert session.calls == [("PUT", "http://knowledge:5000/actuators", REPORT)]


def test_every_request_has_a_timeout() -> None:
    # Without one, a Knowledge that accepts the connection but never answers
    # blocks the service (and its MQTT loop) forever.
    client, session = make_client({})

    call_every_endpoint(client)

    assert session.timeouts == [TIMEOUT] * 5


def test_an_error_status_raises_instead_of_returning_the_error_body() -> None:
    client, _ = make_client({"detail": "Internal Server Error"}, status=500)

    with pytest.raises(requests.HTTPError):
        client.get_actuators()


# --- Against a real HTTP server -------------------------------------------


class Server:
    """A local HTTP server that answers each request from a script."""

    def __init__(self, script: list[int | str]) -> None:
        # Each entry is an HTTP status to answer with, or "hang" to accept
        # the request and never answer.
        self.script = script
        self.hits: list[tuple[str, str]] = []
        server = self

        class Handler(BaseHTTPRequestHandler):
            def _answer(self) -> None:
                server.hits.append((self.command, self.path))
                step = server.script.pop(0) if server.script else 200
                if step == "hang":
                    time.sleep(1)
                    return
                assert isinstance(step, int)
                body = b"[]" if step == 200 else b"{}"
                self.send_response(step)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:
                self._answer()

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", 0))
                self.rfile.read(length)
                self._answer()

            def log_message(self, *args: Any) -> None:
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def serve() -> Iterator[Any]:
    servers: list[Server] = []

    def start(script: list[int | str]) -> Server:
        server = Server(script)
        servers.append(server)
        return server

    yield start
    for server in servers:
        server.close()


def test_a_read_is_retried_when_knowledge_is_temporarily_unavailable(
    serve: Any,
) -> None:
    server = serve([503, 503])
    client = KnowledgeClient(server.url)

    assert client.get_short_term() == []
    assert len(server.hits) == 3


def test_a_read_gives_up_after_three_retries(serve: Any) -> None:
    server = serve([503, 503, 503, 503, 503])
    client = KnowledgeClient(server.url)

    with pytest.raises(requests.RequestException):
        client.get_short_term()
    assert len(server.hits) == 4


def test_a_new_reading_is_not_retried_so_it_is_never_stored_twice(
    serve: Any,
) -> None:
    # Knowledge may have stored the reading before failing; posting it again
    # would duplicate it in the short-term memory.
    server = serve([503])
    client = KnowledgeClient(server.url)

    with pytest.raises(requests.HTTPError):
        client.add_reading({"clock": 1})
    assert server.hits == [("POST", "/sensors")]


def test_a_request_that_gets_no_answer_times_out(serve: Any) -> None:
    server = serve(["hang"] * 10)
    client = KnowledgeClient(server.url, timeout=(1, 0.1))

    start = time.monotonic()
    with pytest.raises(requests.RequestException):
        client.get_actuators()
    assert time.monotonic() - start < 3


def test_a_connection_refused_is_retried_and_then_raises() -> None:
    # Port 1: nothing listens there.
    client = KnowledgeClient("http://127.0.0.1:1")

    with pytest.raises(requests.ConnectionError):
        client.get_actuators()
