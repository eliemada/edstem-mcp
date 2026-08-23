"""HTTP client behavior: retries, error mapping, partial updates, SSRF guard."""

from __future__ import annotations

import httpx
import pytest
import respx

from edstem_mcp.client import EdClient
from edstem_mcp.errors import (
    EdApiError,
    EdAuthError,
    EdBadRequestError,
    EdNotFoundError,
    EdPermissionError,
    EdServerError,
)

BASE = "https://us.edstem.org"


@pytest.fixture
async def client():
    c = EdClient("test-token", BASE, timeout=5.0, max_retries=2)
    try:
        yield c
    finally:
        await c.aclose()


@respx.mock
async def test_get_user_parses_response(client):
    respx.get(f"{BASE}/api/user").mock(
        return_value=httpx.Response(
            200,
            json={
                "user": {"id": 1, "name": "Elie", "email": "e@x.io", "role": "student"},
                "courses": [
                    {
                        "course": {"id": 42, "code": "CS-552", "name": "NLP"},
                        "role": {"role": "student"},
                    }
                ],
            },
        )
    )
    res = await client.get_user()
    assert res.user.name == "Elie"
    assert res.courses[0].course.id == 42


@respx.mock
async def test_auth_error(client):
    respx.get(f"{BASE}/api/user").mock(return_value=httpx.Response(401, text="bad token"))
    with pytest.raises(EdAuthError):
        await client.get_user()


@respx.mock
async def test_permission_error(client):
    respx.get(f"{BASE}/api/courses/1/analytics/users").mock(
        return_value=httpx.Response(403, text="nope")
    )
    with pytest.raises(EdPermissionError):
        await client.list_course_users(1)


@respx.mock
async def test_not_found(client):
    respx.get(f"{BASE}/api/threads/9999").mock(return_value=httpx.Response(404))
    with pytest.raises(EdNotFoundError):
        await client.get_thread(9999)


@respx.mock
async def test_bad_request(client):
    respx.post(f"{BASE}/api/courses/1/threads").mock(
        return_value=httpx.Response(400, text="missing title")
    )
    with pytest.raises(EdBadRequestError):
        await client.post_thread(1, {"type": "post"})


@respx.mock
async def test_redirect_raises_actionable_error(client):
    respx.get(f"{BASE}/api/user").mock(
        return_value=httpx.Response(302, headers={"Location": "https://edstem.org/"})
    )
    with pytest.raises(EdApiError) as exc_info:
        await client.get_user()
    msg = str(exc_info.value)
    assert "https://edstem.org/" in msg
    assert "ED_BASE_URL" in msg


@respx.mock
async def test_retries_on_503_then_success(client):
    route = respx.get(f"{BASE}/api/user").mock(
        side_effect=[
            httpx.Response(503, text="busy"),
            httpx.Response(200, json={"user": {"id": 1, "name": "x"}, "courses": []}),
        ]
    )
    res = await client.get_user()
    assert route.call_count == 2
    assert res.user.id == 1


@respx.mock
async def test_retries_exhausted_raises_server_error(client):
    respx.get(f"{BASE}/api/user").mock(return_value=httpx.Response(500, text="boom"))
    with pytest.raises(EdServerError):
        await client.get_user()


@respx.mock
async def test_edit_thread_sends_only_provided_fields(client):
    route = respx.put(f"{BASE}/api/threads/77").mock(
        return_value=httpx.Response(
            200,
            json={
                "thread": {
                    "id": 77,
                    "courseId": 1,
                    "title": "new",
                    "type": "post",
                }
            },
        )
    )
    out = await client.edit_thread(77, {"title": "new"})
    assert out.title == "new"
    body = route.calls.last.request.content.decode()
    assert '"title":"new"' in body
    assert "view_count" not in body
    assert "vote_count" not in body


@respx.mock
async def test_thread_action_no_body(client):
    route = respx.post(f"{BASE}/api/threads/5/lock").mock(return_value=httpx.Response(204))
    result = await client.thread_action(5, "lock")
    assert result is None
    assert route.called


@respx.mock
async def test_search_uses_query_param(client):
    route = respx.get(f"{BASE}/api/courses/1/search").mock(
        return_value=httpx.Response(200, json={"threads": [], "items": [], "users": []})
    )
    await client.search(1, "midterm", limit=10)
    assert "q=midterm" in str(route.calls.last.request.url)


@respx.mock
async def test_lessons_list(client):
    respx.get(f"{BASE}/api/courses/1/lessons").mock(
        return_value=httpx.Response(
            200,
            json={
                "lessons": [
                    {"id": 100, "courseId": 1, "title": "Lab 1", "type": "lab"},
                    {"id": 101, "courseId": 1, "title": "Lab 2", "type": "lab"},
                ]
            },
        )
    )
    lessons = await client.list_lessons(1)
    assert [le.id for le in lessons] == [100, 101]


@respx.mock
async def test_post_comment_includes_parent(client):
    route = respx.post(f"{BASE}/api/threads/5/comments").mock(
        return_value=httpx.Response(
            200,
            json={
                "comment": {
                    "id": 99,
                    "threadId": 5,
                    "parentId": 7,
                    "type": "comment",
                    "content": "<document/>",
                    "createdAt": "2026-01-01T00:00:00Z",
                }
            },
        )
    )
    await client.post_comment(5, "<document/>", parent_id=7)
    body = route.calls.last.request.content.decode()
    assert '"parent_id":7' in body


def test_token_redaction_in_error_messages():
    secret = "abc123secretXYZ"
    c = EdClient(secret, BASE)
    msg = c._handle_response  # type: ignore[attr-defined]
    # Synthesize a 400 with the token echoed
    response = httpx.Response(400, text=f"Bearer {secret} failed")
    with pytest.raises(EdBadRequestError) as exc_info:
        msg(response, "POST", "/api/x", expect_json=False)
    assert secret not in str(exc_info.value)
    assert "[REDACTED]" in str(exc_info.value)


def test_ssrf_guard_rejects_http():
    c = EdClient("t", BASE)
    with pytest.raises(EdBadRequestError):
        c._guard_upload_url("http://example.com/x.png")


def test_ssrf_guard_rejects_loopback():
    c = EdClient("t", BASE)
    with pytest.raises(EdBadRequestError):
        c._guard_upload_url("https://localhost/x.png")
    with pytest.raises(EdBadRequestError):
        c._guard_upload_url("https://127.0.0.1/x.png")
