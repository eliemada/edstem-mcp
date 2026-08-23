"""Async HTTP client for the Ed API.

Highlights:
- Retries with jittered exponential backoff on 429 / 5xx (honors ``Retry-After``).
- True partial updates for ``edit_thread`` (no GET/merge/PUT race).
- Strict response validation via Pydantic models.
- Bearer token redaction in error messages.
- SSRF guard on ``upload_file_from_url`` (HTTPS only, blocks loopback/link-local).
"""

from __future__ import annotations

import asyncio
import ipaddress
import random
import re
import socket
from typing import Any, Self
from urllib.parse import urlparse

import httpx
from pydantic import ValidationError

from edstem_mcp.errors import (
    EdApiError,
    EdAuthError,
    EdBadRequestError,
    EdNetworkError,
    EdNotFoundError,
    EdPermissionError,
    EdRateLimitError,
    EdServerError,
)
from edstem_mcp.models import (
    Comment,
    CommentResponse,
    Lesson,
    LessonResponse,
    LessonsResponse,
    SearchResponse,
    Slide,
    SlideResponse,
    Thread,
    ThreadListResponse,
    ThreadResponse,
    UserResponse,
)


def _redact(text: str, token: str) -> str:
    safe = re.sub(r"Bearer\s+[^\s\"']+", "Bearer [REDACTED]", text)
    if token and len(token) > 8:
        safe = safe.replace(token, "[REDACTED]")
    return safe


def _retry_delay(attempt: int, base: float = 0.5, cap: float = 8.0) -> float:
    return min(cap, base * (2**attempt)) + random.uniform(0, 0.25)  # noqa: S311


class EdClient:
    """Async client for the Ed REST API."""

    def __init__(
        self,
        api_token: str,
        base_url: str,
        *,
        timeout: float = 30.0,
        max_retries: int = 3,
    ) -> None:
        self._token = api_token
        self._max_retries = max(0, max_retries)
        self._http = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers={
                "Authorization": api_token,
                "Accept": "application/json",
                "User-Agent": "edstem-mcp/0.1",
            },
            timeout=timeout,
        )

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()

    # ── Core request ────────────────────────────────────────────

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any | None = None,
        expect_json: bool = True,
    ) -> Any:
        url = path if path.startswith("/") else f"/api/{path}"
        clean_params = {k: v for k, v in (params or {}).items() if v is not None}

        last_exc: Exception | None = None
        for attempt in range(self._max_retries + 1):
            try:
                response = await self._http.request(
                    method, url, params=clean_params or None, json=json
                )
            except httpx.TimeoutException as exc:
                last_exc = EdNetworkError(f"Request timed out: {method} {url}")
                if attempt < self._max_retries:
                    await asyncio.sleep(_retry_delay(attempt))
                    continue
                raise last_exc from exc
            except httpx.HTTPError as exc:
                last_exc = EdNetworkError(f"Transport error on {method} {url}: {exc}")
                if attempt < self._max_retries:
                    await asyncio.sleep(_retry_delay(attempt))
                    continue
                raise last_exc from exc

            if response.status_code in (429, 500, 502, 503, 504) and attempt < self._max_retries:
                retry_after_hdr = response.headers.get("Retry-After")
                try:
                    delay = float(retry_after_hdr) if retry_after_hdr else _retry_delay(attempt)
                except ValueError:
                    delay = _retry_delay(attempt)
                await asyncio.sleep(min(delay, 30.0))
                continue

            return self._handle_response(response, method, url, expect_json=expect_json)

        if last_exc is not None:
            raise last_exc
        raise EdApiError(0, "retry loop exited without a response")

    def _handle_response(
        self, response: httpx.Response, method: str, url: str, *, expect_json: bool
    ) -> Any:
        status = response.status_code
        body_preview = _redact(response.text[:500] if response.text else "", self._token)

        # Redirects are not followed: cross-origin hops drop the Authorization
        # header (and Ed's redirects drop the /api path), so surface the move.
        if 300 <= status < 400:
            location = response.headers.get("Location", "<no Location header>")
            raise EdApiError(
                status,
                body_preview,
                f"Ed redirected ({status}) to {location} — the API host for your "
                "region has likely moved. Set ED_BASE_URL to the new host "
                "(e.g. https://edstem.org) or update ED_REGION.",
            )

        if status >= 400:
            if status == 401:
                raise EdAuthError(
                    f"Authentication failed (token invalid or expired). {body_preview}"
                )
            if status == 403:
                raise EdPermissionError(f"Forbidden on {method} {url}. {body_preview}")
            if status == 404:
                raise EdNotFoundError(f"Not found: {url}")
            if status == 400:
                raise EdBadRequestError(f"Bad request on {method} {url}: {body_preview}")
            if status == 429:
                raise EdRateLimitError(f"Rate limited: {body_preview}")
            if status >= 500:
                raise EdServerError(f"Server error {status} on {method} {url}: {body_preview}")
            raise EdApiError(status, body_preview)

        if not expect_json or not response.content:
            return None
        try:
            return response.json()
        except ValueError as exc:
            raise EdApiError(status, body_preview, "Invalid JSON in response") from exc

    @staticmethod
    def _validate(model: type, data: Any) -> Any:
        try:
            return model.model_validate(data)
        except ValidationError as exc:
            raise EdApiError(200, str(exc)[:500], "Response did not match expected schema") from exc

    # ── User & courses ─────────────────────────────────────────

    async def get_user(self) -> UserResponse:
        data = await self._request("GET", "user")
        return self._validate(UserResponse, data)

    # ── Threads ────────────────────────────────────────────────

    async def list_threads(
        self,
        course_id: int,
        *,
        limit: int = 30,
        offset: int = 0,
        sort: str = "new",
        filter: str | None = None,
        thread_type: str | None = None,
    ) -> list[Thread]:
        params = {
            "limit": limit,
            "offset": offset,
            "sort": sort,
            "filter": filter,
            "type": thread_type,
        }
        data = await self._request("GET", f"courses/{course_id}/threads", params=params)
        return self._validate(ThreadListResponse, data).threads

    async def get_thread(self, thread_id: int) -> ThreadResponse:
        data = await self._request("GET", f"threads/{thread_id}")
        return self._validate(ThreadResponse, data)

    async def get_course_thread(self, course_id: int, thread_number: int) -> ThreadResponse:
        data = await self._request("GET", f"courses/{course_id}/threads/{thread_number}")
        return self._validate(ThreadResponse, data)

    async def post_thread(self, course_id: int, params: dict[str, Any]) -> Thread:
        data = await self._request("POST", f"courses/{course_id}/threads", json={"thread": params})
        return self._validate(ThreadResponse, data).thread

    async def edit_thread(self, thread_id: int, params: dict[str, Any]) -> Thread:
        data = await self._request("PUT", f"threads/{thread_id}", json={"thread": params})
        return self._validate(ThreadResponse, data).thread

    async def thread_action(self, thread_id: int, action: str) -> None:
        await self._request("POST", f"threads/{thread_id}/{action}", expect_json=False)

    # ── Comments ───────────────────────────────────────────────

    async def post_comment(
        self,
        thread_id: int,
        content: str,
        *,
        comment_type: str = "comment",
        parent_id: int | None = None,
        is_private: bool = False,
        is_anonymous: bool = False,
    ) -> Comment:
        payload: dict[str, Any] = {
            "comment": {
                "type": comment_type,
                "content": content,
                "is_private": is_private,
                "is_anonymous": is_anonymous,
            }
        }
        if parent_id is not None:
            payload["comment"]["parent_id"] = parent_id
        data = await self._request("POST", f"threads/{thread_id}/comments", json=payload)
        return self._validate(CommentResponse, data).comment

    async def reply_to_comment(
        self,
        comment_id: int,
        content: str,
        *,
        is_private: bool = False,
        is_anonymous: bool = False,
    ) -> Comment:
        payload = {
            "comment": {
                "type": "comment",
                "content": content,
                "is_private": is_private,
                "is_anonymous": is_anonymous,
            }
        }
        data = await self._request("POST", f"comments/{comment_id}/comments", json=payload)
        return self._validate(CommentResponse, data).comment

    async def comment_action(self, comment_id: int, action: str) -> None:
        await self._request("POST", f"comments/{comment_id}/{action}", expect_json=False)

    async def accept_answer(self, comment_id: int) -> None:
        await self._request("POST", f"comments/{comment_id}/accept", expect_json=False)

    # ── Search ─────────────────────────────────────────────────

    async def search(self, course_id: int, query: str, *, limit: int = 30) -> SearchResponse:
        params = {"q": query, "limit": limit}
        data = await self._request("GET", f"courses/{course_id}/search", params=params)
        return self._validate(SearchResponse, data)

    # ── Lessons ────────────────────────────────────────────────

    async def list_lessons(self, course_id: int) -> list[Lesson]:
        data = await self._request("GET", f"courses/{course_id}/lessons")
        return self._validate(LessonsResponse, data).lessons

    async def get_lesson(self, lesson_id: int) -> Lesson:
        data = await self._request("GET", f"lessons/{lesson_id}")
        return self._validate(LessonResponse, data).lesson

    async def get_slide(self, slide_id: int) -> Slide:
        data = await self._request("GET", f"lessons/slides/{slide_id}")
        return self._validate(SlideResponse, data).slide

    # ── Users / activity ───────────────────────────────────────

    async def list_course_users(self, course_id: int) -> list[dict[str, Any]]:
        data = await self._request("GET", f"courses/{course_id}/analytics/users")
        return list(data.get("users", [])) if isinstance(data, dict) else []

    async def list_user_activity(
        self,
        user_id: int,
        course_id: int,
        *,
        limit: int = 30,
        offset: int = 0,
        filter: str | None = None,
    ) -> list[dict[str, Any]]:
        params = {"courseID": course_id, "limit": limit, "offset": offset, "filter": filter}
        data = await self._request("GET", f"users/{user_id}/profile/activity", params=params)
        return list(data.get("items", [])) if isinstance(data, dict) else []

    # ── Files ──────────────────────────────────────────────────

    async def upload_file_from_url(self, url: str) -> dict[str, Any]:
        self._guard_upload_url(url)
        data = await self._request("POST", "files/url", json={"url": url})
        return data if isinstance(data, dict) else {}

    @staticmethod
    def _guard_upload_url(url: str) -> None:
        parsed = urlparse(url)
        if parsed.scheme != "https":
            msg = "Only https:// URLs are accepted"
            raise EdBadRequestError(msg)
        host = parsed.hostname
        if not host:
            raise EdBadRequestError("URL has no hostname")
        try:
            addrs = {info[4][0] for info in socket.getaddrinfo(host, None)}
        except socket.gaierror as exc:
            raise EdBadRequestError(f"Could not resolve host: {host}") from exc
        for addr in addrs:
            try:
                ip = ipaddress.ip_address(addr)
            except ValueError:
                continue
            if (
                ip.is_private
                or ip.is_loopback
                or ip.is_link_local
                or ip.is_multicast
                or ip.is_reserved
            ):
                raise EdBadRequestError(f"Refusing to upload from non-public host: {host}")
