"""The runner API under /api/runner (runner D5).

Runner bearer tokens only: no token or an unknown one is 401, a human or
agent token 403. Refusals answer ``{"error": ...}`` with the JobError's status.
"""

from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, FastAPI, Header, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from refinery.auth.tokens import Principal, Role
from refinery.factoryd.workflow import Json, Workflow
from refinery.jobs.service import JobError


class ClaimBody(BaseModel):
    """POST /api/runner/claim: the jobs the runner is running."""

    holding: list[str] = []


class FinishBody(BaseModel):
    """POST /api/runner/jobs/{job}/finish."""

    outcome: str
    exit_code: int | None = None
    log: str = ""


def build_runner_api(workflow: Callable[[], Workflow]) -> FastAPI:
    """A FastAPI app, mounted at /api/runner: runner tokens only."""

    async def runner(
        authorization: Annotated[str | None, Header()] = None,
    ) -> Principal:
        token = (authorization or "").removeprefix("Bearer ").strip()
        principal = workflow().authenticate(token) if token else None
        if principal is None:
            raise JobError(401, "a valid runner token is required")
        if principal.role is not Role.RUNNER:
            raise JobError(403, f"this API is for runners, not {principal.role} tokens")
        return principal

    api = FastAPI(title="Refinery runner API", docs_url=None, redoc_url=None)

    @api.exception_handler(JobError)
    async def job_error(request: Request, exc: JobError) -> JSONResponse:
        return JSONResponse({"error": exc.message}, status_code=exc.status)

    @api.post("/hello")
    async def hello(who: Annotated[Principal, Depends(runner)]) -> Json:
        return await workflow().jobs.hello(who.token_id)

    @api.post("/claim", response_model=None)
    async def claim(
        who: Annotated[Principal, Depends(runner)],
        request: Request,
        body: ClaimBody | None = None,
    ) -> Json | Response:
        # The URL the runner reached factoryd at, so the agent reaches it too
        # (factoryd may listen on another port than its configured one).
        mcp_url = f"{request.url.scheme}://{request.url.netloc}/mcp"
        holding = [] if body is None else body.holding
        job = await workflow().jobs.claim(who.token_id, holding, mcp_url)
        return Response(status_code=204) if job is None else job

    @api.post("/jobs/{job}/poll")
    async def poll(who: Annotated[Principal, Depends(runner)], job: str) -> Json:
        return await workflow().jobs.poll(who.token_id, job)

    @api.post("/jobs/{job}/finish")
    async def finish(
        who: Annotated[Principal, Depends(runner)], job: str, body: FinishBody
    ) -> Json:
        return await workflow().jobs.finish(
            who.token_id, job, body.outcome, body.exit_code, body.log
        )

    @api.post("/jobs/{job}/release")
    async def release(who: Annotated[Principal, Depends(runner)], job: str) -> Json:
        return await workflow().jobs.release(who.token_id, job)

    return api
