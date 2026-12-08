"""HTTP client for the Knowledge service."""

from typing import Any

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# (connect, read) timeouts in seconds for every request.
TIMEOUT: tuple[float, float] = (2, 3)

# Up to three retries, waiting 0.2, 0.4 and 0.8 s. Connection failures are
# retried for every request (nothing reached Knowledge). Read timeouts and
# 502/503/504 answers are retried only for GET: a POST may already have been
# applied, and posting a reading again would store it twice.
RETRY = Retry(
    total=3,
    backoff_factor=0.2,
    status_forcelist=(502, 503, 504),
    allowed_methods=frozenset({"GET"}),
    raise_on_status=False,
)


def _session_with_retries() -> requests.Session:
    session = requests.Session()
    adapter = HTTPAdapter(max_retries=RETRY)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    return session


class KnowledgeClient:
    """Thin wrapper over the Knowledge REST API.

    Every request has a timeout and is retried as described in ``RETRY``.
    A request that still fails raises a ``requests.RequestException``,
    including an error status (4xx or 5xx).
    """

    def __init__(
        self,
        base_url: str,
        session: requests.Session | None = None,
        timeout: tuple[float, float] = TIMEOUT,
    ):
        self.base_url = base_url.rstrip("/")
        self._session = session or _session_with_retries()
        self._timeout = timeout

    def _url(self, path: str) -> str:
        return f"{self.base_url}{path}"

    def _get(self, path: str) -> Any:
        response = self._session.get(self._url(path), timeout=self._timeout)
        response.raise_for_status()
        return response.json()

    def _post(self, path: str, body: Any = None) -> requests.Response:
        response = self._session.post(self._url(path), json=body, timeout=self._timeout)
        response.raise_for_status()
        return response

    def add_reading(self, reading: dict[str, Any]) -> None:
        """Append a sensor reading to the short-term memory."""
        self._post("/sensors", reading)

    def get_short_term(self) -> list[dict[str, Any]]:
        """Return the readings in the short-term memory, oldest first."""
        readings: list[dict[str, Any]] = self._get("/short-term")
        return readings

    def reset_short_term(self) -> None:
        """Empty the short-term memory."""
        self._post("/short-term/reset")

    def get_actuators(self) -> dict[str, Any] | None:
        """Return the latest actuator report, or None if there is none yet."""
        try:
            report: dict[str, Any] = self._get("/actuators")
        except requests.HTTPError as error:
            if error.response is not None and error.response.status_code == 404:
                return None
            raise
        return report

    def set_actuators(self, report: dict[str, Any]) -> None:
        """Replace the actuator state with a new report."""
        response = self._session.put(
            self._url("/actuators"), json=report, timeout=self._timeout
        )
        response.raise_for_status()

    def update_actuators(self, changes: dict[str, bool]) -> dict[str, bool]:
        """Update the given actuators and return the full new state."""
        state: dict[str, bool] = self._post("/actuators", changes).json()
        return state
