"""FastMCP server exposing the Ed Discussion API to LLM clients."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
from typing import Annotated, Any

from mcp.server.fastmcp import FastMCP
from pydantic import Field

from edstem_mcp.cache import TTLCache
from edstem_mcp.client import EdClient
from edstem_mcp.config import Settings
from edstem_mcp.content import (
    document_image_urls,
    document_to_markdown,
    ensure_document,
    markdown_to_document,
)
from edstem_mcp.errors import EdError, EdNotFoundError
from edstem_mcp.models import Comment, Lesson, Slide, Thread, UserResponse

log = logging.getLogger("edstem-mcp")

mcp = FastMCP(
    name="edstem",
    instructions=(
        "Ed Discussion (edstem.org) access. Use this server to look up course "
        "knowledge: enrolled courses, lessons (assignment specs, slides), "
        "discussion threads, and staff answers. Start with `get_user` or "
        "`list_courses` to discover course IDs, then `list_lessons` / "
        "`search_threads` to find what you need. Pass `verbose=true` for raw "
        "API payloads; the default returns compact, markdown-rendered output."
    ),
)


_settings: Settings | None = None
_client: EdClient | None = None
_user_cache: TTLCache[UserResponse] | None = None


def _init() -> tuple[Settings, EdClient, TTLCache[UserResponse]]:
    global _settings, _client, _user_cache
    if _settings is None:
        _settings = Settings()  # type: ignore[call-arg]
    if _client is None:
        _client = EdClient(
            api_token=_settings.api_token,
            base_url=_settings.resolved_base_url,
            timeout=_settings.timeout,
            max_retries=_settings.max_retries,
        )
    if _user_cache is None:
        _user_cache = TTLCache[UserResponse](_settings.cache_ttl)
    return _settings, _client, _user_cache


# ── Helpers ────────────────────────────────────────────────────────


async def _user() -> UserResponse:
    _, client, cache = _init()
    return await cache.get(client.get_user)


async def _resolve_course_id(name_or_id: int | str) -> int:
    """Accept a course ID, code, or partial name (case-insensitive)."""
    if isinstance(name_or_id, int):
        return name_or_id
    raw = str(name_or_id).strip()
    if raw.isdigit():
        return int(raw)
    user = await _user()
    needle = raw.lower()

    matches = [c.course for c in user.courses if c.course.code.lower() == needle]
    if matches:
        return matches[0].id
    matches = [
        c.course
        for c in user.courses
        if needle in c.course.code.lower() or needle in c.course.name.lower()
    ]
    if len(matches) == 1:
        return matches[0].id
    if len(matches) > 1:
        opts = ", ".join(f"{c.code} ({c.id})" for c in matches[:8])
        raise EdNotFoundError(f"Ambiguous course '{raw}'. Candidates: {opts}")
    raise EdNotFoundError(f"No enrolled course matches '{raw}'.")


def _thread_summary(t: Thread) -> dict[str, Any]:
    return {
        "id": t.id,
        "number": t.number,
        "type": str(t.type),
        "title": t.title,
        "category": t.category,
        "subcategory": t.subcategory,
        "is_answered": t.is_answered,
        "is_staff_answered": t.is_staff_answered,
        "is_pinned": t.is_pinned,
        "is_endorsed": t.is_endorsed,
        "reply_count": t.reply_count,
        "vote_count": t.vote_count,
        "created_at": t.created_at.isoformat() if t.created_at else None,
        "author": t.user.name if t.user else None,
    }


def _comment_summary(c: Comment) -> dict[str, Any]:
    return {
        "id": c.id,
        "type": str(c.type) if c.type else None,
        "parent_id": c.parent_id,
        "author": c.user.name if c.user else None,
        "role": c.user.role if c.user else None,
        "is_endorsed": c.is_endorsed,
        "is_resolved": c.is_resolved,
        "vote_count": c.vote_count,
        "created_at": c.created_at.isoformat() if c.created_at else None,
        "markdown": document_to_markdown(c.content or c.document),
        "replies": [_comment_summary(reply) for reply in c.comments],
    }


def _thread_detail(t: Thread, *, include_replies: bool = True) -> dict[str, Any]:
    out = _thread_summary(t)
    out["markdown"] = document_to_markdown(t.content or t.document)
    out["images"] = document_image_urls(t.content or t.document)
    if include_replies:
        out["answers"] = [_comment_summary(c) for c in t.answers]
        out["comments"] = [_comment_summary(c) for c in t.comments]
    return out


def _lesson_summary(le: Lesson) -> dict[str, Any]:
    return {
        "id": le.id,
        "title": le.title,
        "type": le.type,
        "status": le.status,
        "is_hidden": le.is_hidden,
        "available_at": le.available_at.isoformat() if le.available_at else None,
        "due_at": le.due_at.isoformat() if le.due_at else None,
        "slide_count": len(le.slides),
    }


def _slide_summary(s: Slide) -> dict[str, Any]:
    return {
        "id": s.id,
        "lesson_id": s.lesson_id,
        "title": s.title,
        "type": s.type,
        "index": s.index,
        "is_hidden": s.is_hidden,
    }


def _slide_detail(s: Slide) -> dict[str, Any]:
    out = _slide_summary(s)
    body = s.content or s.document
    out["markdown"] = document_to_markdown(body)
    out["images"] = document_image_urls(body)
    return out


# ── Tools: user & courses ─────────────────────────────────────────


@mcp.tool(description="Get the authenticated user and a summary of enrolled courses.")
async def get_user() -> dict[str, Any]:
    user = await _user()
    return {
        "user": {
            "id": user.user.id,
            "name": user.user.name,
            "email": user.user.email,
            "role": user.user.role,
        },
        "courses": [
            {
                "id": c.course.id,
                "code": c.course.code,
                "name": c.course.name,
                "year": c.course.year,
                "session": c.course.session,
                "status": c.course.status,
                "role": (c.role or {}).get("role"),
            }
            for c in user.courses
        ],
    }


@mcp.tool(description="List enrolled courses (compact). Use `get_user` for raw payload.")
async def list_courses() -> list[dict[str, Any]]:
    user = await _user()
    return [
        {
            "id": c.course.id,
            "code": c.course.code,
            "name": c.course.name,
            "year": c.course.year,
            "session": c.course.session,
            "status": c.course.status,
        }
        for c in user.courses
    ]


@mcp.tool(
    description=(
        "Resolve a course identifier (numeric ID, course code, or partial name) "
        "into a canonical course ID. Useful as a first step before other tools."
    )
)
async def resolve_course(
    course: Annotated[str, Field(description="Course ID, code (e.g. CS-552), or partial name.")],
) -> dict[str, Any]:
    course_id = await _resolve_course_id(course)
    user = await _user()
    info = next((c.course for c in user.courses if c.course.id == course_id), None)
    return {
        "id": course_id,
        "code": info.code if info else None,
        "name": info.name if info else None,
    }


# ── Tools: threads ─────────────────────────────────────────────────


@mcp.tool(description="List discussion threads in a course (paginated). Returns compact summaries.")
async def list_threads(
    course: Annotated[str, Field(description="Course ID, code, or name.")],
    limit: Annotated[int, Field(ge=1, le=100, description="Max threads.")] = 30,
    offset: Annotated[int, Field(ge=0)] = 0,
    sort: Annotated[str, Field(description="new | top | active | unanswered")] = "new",
    filter: Annotated[
        str | None,
        Field(description="Optional filter: unanswered | unresolved | unread | starred"),
    ] = None,
    thread_type: Annotated[
        str | None, Field(description="Optional: question | post | announcement")
    ] = None,
) -> dict[str, Any]:
    _, client, _ = _init()
    course_id = await _resolve_course_id(course)
    threads = await client.list_threads(
        course_id,
        limit=limit,
        offset=offset,
        sort=sort,
        filter=filter,
        thread_type=thread_type,
    )
    next_offset = offset + len(threads) if len(threads) == limit else None
    return {
        "course_id": course_id,
        "count": len(threads),
        "next_offset": next_offset,
        "threads": [_thread_summary(t) for t in threads],
    }


@mcp.tool(description="Get a thread (with comments) by global ID. Markdown-rendered by default.")
async def get_thread(
    thread_id: Annotated[int, Field(description="Global thread ID.")],
    verbose: Annotated[bool, Field(description="Return raw API payload.")] = False,
) -> dict[str, Any]:
    _, client, _ = _init()
    res = await client.get_thread(thread_id)
    if verbose:
        return res.model_dump(mode="json")
    return _thread_detail(res.thread)


@mcp.tool(
    description=(
        "Get a thread by its in-course number (the `#` shown in the Ed UI). "
        "Pass the human-friendly thread number, not the global ID."
    )
)
async def get_course_thread(
    course: Annotated[str, Field(description="Course ID, code, or name.")],
    thread_number: Annotated[int, Field(ge=1, description="Per-course thread number.")],
    verbose: Annotated[bool, Field(description="Return raw API payload.")] = False,
) -> dict[str, Any]:
    _, client, _ = _init()
    course_id = await _resolve_course_id(course)
    res = await client.get_course_thread(course_id, thread_number)
    if verbose:
        return res.model_dump(mode="json")
    return _thread_detail(res.thread)


@mcp.tool(
    description=(
        "Full-text search over a course (uses Ed's server-side search endpoint, "
        "falling back to a local listing scan if unavailable)."
    )
)
async def search_threads(
    course: Annotated[str, Field(description="Course ID, code, or name.")],
    query: Annotated[str, Field(min_length=1, description="Free-text query.")],
    limit: Annotated[int, Field(ge=1, le=100)] = 30,
) -> dict[str, Any]:
    _, client, _ = _init()
    course_id = await _resolve_course_id(course)
    try:
        result = await client.search(course_id, query, limit=limit)
        threads = result.threads
        if not threads and result.items:
            return {
                "course_id": course_id,
                "query": query,
                "hits": [hit.model_dump(mode="json", exclude_none=True) for hit in result.items],
            }
        return {
            "course_id": course_id,
            "query": query,
            "count": len(threads),
            "threads": [_thread_summary(t) for t in threads],
        }
    except (EdNotFoundError, EdError) as exc:
        log.warning("Server-side search failed (%s); falling back to local scan.", exc)
        fallback = await client.list_threads(course_id, limit=min(limit * 3, 100), sort="new")
        q = query.lower()
        hits = [
            t
            for t in fallback
            if q in t.title.lower()
            or q in (t.category or "").lower()
            or q in document_to_markdown(t.content or t.document).lower()
        ]
        return {
            "course_id": course_id,
            "query": query,
            "fallback": "local-scan",
            "count": len(hits),
            "threads": [_thread_summary(t) for t in hits[:limit]],
        }


@mcp.tool(description="Create a new thread. Content can be markdown — auto-converted to Ed XML.")
async def post_thread(
    course: Annotated[str, Field(description="Course ID, code, or name.")],
    title: Annotated[str, Field(min_length=1, max_length=300)],
    category: Annotated[str, Field(description="Top-level category (must exist in the course).")],
    content: Annotated[str, Field(description="Body (markdown or raw Ed XML).")],
    type: Annotated[str, Field(description="question | post | announcement")] = "post",
    subcategory: Annotated[str, Field(description="Optional subcategory.")] = "",
    is_private: bool = False,
    is_anonymous: bool = False,
    is_pinned: bool = False,
) -> dict[str, Any]:
    _, client, _ = _init()
    course_id = await _resolve_course_id(course)
    thread = await client.post_thread(
        course_id,
        {
            "type": type,
            "title": title,
            "category": category,
            "subcategory": subcategory,
            "content": ensure_document(content),
            "is_private": is_private,
            "is_anonymous": is_anonymous,
            "is_pinned": is_pinned,
            "is_megathread": False,
            "anonymous_comments": False,
        },
    )
    return _thread_summary(thread) | {"url_hint": f"/courses/{course_id}/discussion/{thread.id}"}


@mcp.tool(description="Partial-update a thread. Only fields you pass are sent to Ed.")
async def edit_thread(
    thread_id: int,
    title: str | None = None,
    content: str | None = None,
    category: str | None = None,
    subcategory: str | None = None,
    type: str | None = None,
    is_private: bool | None = None,
    is_pinned: bool | None = None,
) -> dict[str, Any]:
    _, client, _ = _init()
    payload: dict[str, Any] = {}
    if title is not None:
        payload["title"] = title
    if content is not None:
        payload["content"] = ensure_document(content)
    if category is not None:
        payload["category"] = category
    if subcategory is not None:
        payload["subcategory"] = subcategory
    if type is not None:
        payload["type"] = type
    if is_private is not None:
        payload["is_private"] = is_private
    if is_pinned is not None:
        payload["is_pinned"] = is_pinned
    if not payload:
        return {"ok": False, "error": "No fields to update."}
    thread = await client.edit_thread(thread_id, payload)
    return _thread_summary(thread)


# ── Thread actions registered in a loop ───────────────────────────


def _register_thread_action(action: str, doc: str) -> None:
    @mcp.tool(name=f"{action}_thread", description=doc)
    async def _action(thread_id: int) -> dict[str, Any]:
        _, client, _ = _init()
        await client.thread_action(thread_id, action)
        return {"ok": True, "thread_id": thread_id, "action": action}

    _action.__name__ = f"{action}_thread"


for _action, _doc in (
    ("lock", "Lock a thread (no new replies)."),
    ("unlock", "Unlock a previously locked thread."),
    ("pin", "Pin a thread to the top of its category."),
    ("unpin", "Unpin a thread."),
    ("endorse", "Endorse a thread (staff/admin)."),
    ("unendorse", "Remove endorsement from a thread."),
    ("star", "Star/bookmark a thread for yourself."),
    ("unstar", "Remove a star from a thread."),
):
    _register_thread_action(_action, _doc)


# ── Comments ──────────────────────────────────────────────────────


@mcp.tool(description="Post a comment or answer on a thread (markdown accepted).")
async def post_comment(
    thread_id: int,
    content: str,
    type: Annotated[str, Field(description="comment | answer")] = "comment",
    is_private: bool = False,
    is_anonymous: bool = False,
) -> dict[str, Any]:
    _, client, _ = _init()
    comment = await client.post_comment(
        thread_id,
        ensure_document(content),
        comment_type=type,
        is_private=is_private,
        is_anonymous=is_anonymous,
    )
    return _comment_summary(comment) | {"thread_id": thread_id}


@mcp.tool(description="Reply to an existing comment (markdown accepted).")
async def reply_to_comment(
    comment_id: int,
    content: str,
    is_private: bool = False,
    is_anonymous: bool = False,
) -> dict[str, Any]:
    _, client, _ = _init()
    reply = await client.reply_to_comment(
        comment_id,
        ensure_document(content),
        is_private=is_private,
        is_anonymous=is_anonymous,
    )
    return _comment_summary(reply) | {"parent_id": comment_id}


@mcp.tool(description="Endorse a comment (staff/admin).")
async def endorse_comment(comment_id: int) -> dict[str, Any]:
    _, client, _ = _init()
    await client.comment_action(comment_id, "endorse")
    return {"ok": True, "comment_id": comment_id}


@mcp.tool(description="Remove endorsement from a comment.")
async def unendorse_comment(comment_id: int) -> dict[str, Any]:
    _, client, _ = _init()
    await client.comment_action(comment_id, "unendorse")
    return {"ok": True, "comment_id": comment_id}


@mcp.tool(description="Accept a comment as the answer to its parent question thread.")
async def accept_answer(comment_id: int) -> dict[str, Any]:
    _, client, _ = _init()
    await client.accept_answer(comment_id)
    return {"ok": True, "comment_id": comment_id}


# ── Lessons (the headline knowledge tools) ────────────────────────


@mcp.tool(description="List lessons (assignments, slides, labs) in a course.")
async def list_lessons(
    course: Annotated[str, Field(description="Course ID, code, or name.")],
    include_hidden: bool = False,
) -> dict[str, Any]:
    _, client, _ = _init()
    course_id = await _resolve_course_id(course)
    lessons = await client.list_lessons(course_id)
    if not include_hidden:
        lessons = [le for le in lessons if not le.is_hidden]
    return {
        "course_id": course_id,
        "count": len(lessons),
        "lessons": [_lesson_summary(le) for le in lessons],
    }


@mcp.tool(
    description=(
        "Get a lesson with its slide list. Pass `include_slide_content=true` to also "
        "fetch each slide's body (markdown-rendered)."
    )
)
async def get_lesson(
    lesson_id: int,
    include_slide_content: bool = False,
    verbose: bool = False,
) -> dict[str, Any]:
    _, client, _ = _init()
    lesson = await client.get_lesson(lesson_id)
    if verbose:
        return lesson.model_dump(mode="json")
    summary = _lesson_summary(lesson) | {"outline": lesson.outline}
    if include_slide_content:
        full_slides = await asyncio.gather(
            *(client.get_slide(s.id) for s in lesson.slides),
            return_exceptions=True,
        )
        summary["slides"] = [
            _slide_detail(s) if isinstance(s, Slide) else {"error": str(s)} for s in full_slides
        ]
    else:
        summary["slides"] = [_slide_summary(s) for s in lesson.slides]
    return summary


@mcp.tool(description="Get a single slide's content (markdown-rendered by default).")
async def get_slide(
    slide_id: int,
    verbose: bool = False,
) -> dict[str, Any]:
    _, client, _ = _init()
    slide = await client.get_slide(slide_id)
    if verbose:
        return slide.model_dump(mode="json")
    return _slide_detail(slide)


@mcp.tool(
    description=(
        "Find a lesson in a course by name/keyword. Returns ranked matches "
        "(exact title > substring > token overlap)."
    )
)
async def find_lesson(
    course: Annotated[str, Field(description="Course ID, code, or name.")],
    query: Annotated[str, Field(min_length=1)],
    limit: Annotated[int, Field(ge=1, le=20)] = 5,
) -> dict[str, Any]:
    _, client, _ = _init()
    course_id = await _resolve_course_id(course)
    lessons = await client.list_lessons(course_id)
    q = query.lower().strip()
    tokens = {t for t in q.split() if t}

    scored: list[tuple[int, Lesson]] = []
    for le in lessons:
        title = le.title.lower()
        if title == q:
            scored.append((100, le))
        elif q in title:
            scored.append((50, le))
        else:
            overlap = len(tokens & set(title.split()))
            if overlap:
                scored.append((overlap, le))
    scored.sort(key=lambda x: -x[0])
    matches = [le for _, le in scored[:limit]]
    return {
        "course_id": course_id,
        "query": query,
        "matches": [_lesson_summary(le) for le in matches],
    }


# ── Users / activity ─────────────────────────────────────────────


@mcp.tool(description="List users enrolled in a course (requires staff/admin).")
async def list_course_users(
    course: Annotated[str, Field(description="Course ID, code, or name.")],
) -> dict[str, Any]:
    _, client, _ = _init()
    course_id = await _resolve_course_id(course)
    users = await client.list_course_users(course_id)
    return {"course_id": course_id, "count": len(users), "users": users}


@mcp.tool(description="List a user's recent threads and comments in a course.")
async def list_user_activity(
    user_id: int,
    course: Annotated[str, Field(description="Course ID, code, or name.")],
    limit: Annotated[int, Field(ge=1, le=50)] = 30,
    offset: Annotated[int, Field(ge=0)] = 0,
    filter: Annotated[str | None, Field(description="all | thread | answer | comment")] = None,
) -> dict[str, Any]:
    _, client, _ = _init()
    course_id = await _resolve_course_id(course)
    items = await client.list_user_activity(
        user_id, course_id, limit=limit, offset=offset, filter=filter
    )
    return {"user_id": user_id, "course_id": course_id, "count": len(items), "items": items}


# ── Files / helpers ──────────────────────────────────────────────


@mcp.tool(description="Upload a file to Ed from a public HTTPS URL. Returns stored file metadata.")
async def upload_file_from_url(url: str) -> dict[str, Any]:
    _, client, _ = _init()
    return await client.upload_file_from_url(url)


@mcp.tool(description="Preview the Ed XML produced from a markdown string (no API call).")
async def format_content(markdown: str) -> dict[str, Any]:
    return {"xml": markdown_to_document(markdown)}


@mcp.tool(description="Render an Ed XML document back to markdown (no API call).")
async def render_document(xml: str) -> dict[str, Any]:
    return {"markdown": document_to_markdown(xml)}


# ── Resources ────────────────────────────────────────────────────


@mcp.resource("edstem://user", description="Authenticated user details (cached).")
async def res_user() -> str:
    user = await _user()
    return user.model_dump_json(indent=2)


@mcp.resource("edstem://courses", description="Enrolled courses (compact).")
async def res_courses() -> str:
    user = await _user()
    return json.dumps(
        [
            {
                "id": c.course.id,
                "code": c.course.code,
                "name": c.course.name,
                "year": c.course.year,
                "session": c.course.session,
            }
            for c in user.courses
        ],
        indent=2,
    )


# ── Prompts ──────────────────────────────────────────────────────


@mcp.prompt(
    name="course_overview",
    description="Build a knowledge overview of a course: lessons + recent threads + categories.",
)
def prompt_course_overview(course: str) -> str:
    return (
        f"Build a knowledge overview of the Ed course '{course}'.\n\n"
        "Steps:\n"
        f"1. Call `resolve_course` with course='{course}' to get the course ID.\n"
        "2. Call `list_lessons` for the course — surface assignment titles, due dates, "
        "and lesson types.\n"
        "3. Call `list_threads` with sort='top' limit=15 — surface the highest-signal "
        "recent discussion.\n"
        "4. Synthesize a concise overview: what the course covers, what's due soon, "
        "which threads pin down recurring questions or staff clarifications. "
        "Cite thread IDs and lesson IDs so the user can click through."
    )


@mcp.prompt(
    name="find_assignment_spec",
    description="Find the spec for an assignment (lesson) and any staff clarifications.",
)
def prompt_find_assignment(course: str, assignment: str) -> str:
    return (
        f"Find the spec for assignment '{assignment}' in course '{course}' and "
        "any staff clarifications.\n\n"
        "Steps:\n"
        f"1. `resolve_course` with course='{course}'.\n"
        f"2. `find_lesson` with query='{assignment}'. If a clear match, call "
        "`get_lesson` with `include_slide_content=true` to read the full spec.\n"
        f"3. Also `search_threads` with query='{assignment}' — find Q&A threads "
        "where staff (`role: 'staff'` or `is_staff_answered: true`) clarified "
        "requirements, edge cases, or deadlines.\n"
        "4. Summarize: requirements, deliverables, deadline, submission format, "
        "and a bullet list of staff clarifications with citing thread IDs."
    )


@mcp.prompt(
    name="unanswered_questions",
    description="List unresolved questions in a course (newest first).",
)
def prompt_unanswered(course: str) -> str:
    return (
        f"Find unanswered questions in course '{course}'.\n\n"
        f"1. `resolve_course` with course='{course}'.\n"
        "2. `list_threads` with sort='new' filter='unanswered' thread_type='question' limit=30.\n"
        "3. Group by category and show each question's title, number, and reply count. "
        "Flag any that are >48h old."
    )


# ── Entry ────────────────────────────────────────────────────────


def run() -> None:
    """Start the MCP server on stdio."""
    logging.basicConfig(
        level=os.environ.get("ED_LOG_LEVEL", "WARNING"),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )
    _init()
    log.info("edstem-mcp server starting (region=%s)", _settings.region if _settings else "?")
    mcp.run()


if __name__ == "__main__":
    run()
