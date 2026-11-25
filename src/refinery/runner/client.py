"""The runner's HTTP client of factoryd's /api/runner (runner D5)."""

from collections.abc import Sequence
from types import TracebackType
from typing import Self, cast

import httpx2

type Json = dict[str, object]


class FactorydUnreachableError(Exception):
    """factoryd did not answer (down, or the connection failed)."""


class FactorydRefusedError(Exception):
    """factoryd answered with an error status."""

    def __init__(self, status: int, message: str) -> None:
        """The HTTP status and the API's error."""
        super().__init__(f"{status}: {message}")
        self.status = status
        self.message = message


class FactorydClient:
    """One runner's calls to factoryd, authenticated with its runner token."""

    def __init__(self, url: str, token: str, timeout_s: float = 30.0) -> None:
        """``url`` is factoryd's base URL (REFINE_URL)."""
        self.url = url
        self.token = token
        self.timeout_s = timeout_s
        self._http: httpx2.AsyncClient | None = None

    async def __aenter__(self) -> Self:
        """Open the HTTP client."""
        self._http = httpx2.AsyncClient(
            base_url=self.url.rstrip("/"),
            headers={"Authorization": f"Bearer {self.token}"},
            timeout=self.timeout_s,
        )
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """Close the HTTP client."""
        if self._http is not None:
            await self._http.aclose()
            self._http = None

    async def hello(self) -> Json:
        """POST hello."""
        return _required(await self._post("/hello"))

    async def claim(self, holding: Sequence[str]) -> Json | None:
        """POST claim; None on 204."""
        return await self._post("/claim", {"holding": list(holding)})

    async def poll(self, job: str) -> Json:
        """POST jobs/{job}/poll."""
        return _required(await self._post(f"/jobs/{job}/poll"))

    async def finish(
        self, job: str, outcome: str, exit_code: int | None, log: str
    ) -> Json:
        """POST jobs/{job}/finish."""
        body: Json = {"outcome": outcome, "exit_code": exit_code, "log": log}
        return _required(await self._post(f"/jobs/{job}/finish", body))

    async def release(self, job: str) -> Json:
        """POST jobs/{job}/release."""
        return _required(await self._post(f"/jobs/{job}/release"))

    async def _post(self, path: str, body: Json | None = None) -> Json | None:
        if self._http is None:
            raise RuntimeError("FactorydClient is not open")
        try:
            response = await self._http.post(f"/api/runner{path}", json=body)
        except httpx2.HTTPError as exc:
            # Refused connections, timeouts, and keep-alive connections that a
            # restarted factoryd closed: all mean "try again later".
            raise FactorydUnreachableError(f"{self.url}: {exc!r}") from exc
        if response.status_code == 204:
            return None
        try:
            payload: object = response.json()
        except ValueError:
            payload = {"error": response.text}
        if not isinstance(payload, dict):
            payload = {"error": repr(payload)}
        answer = cast(Json, payload)
        if response.status_code >= 400:
            raise FactorydRefusedError(
                response.status_code, str(answer.get("error", answer))
            )
        return answer


def _required(answer: Json | None) -> Json:
    if answer is None:
        raise FactorydRefusedError(204, "factoryd answered with no body")
    return answer
