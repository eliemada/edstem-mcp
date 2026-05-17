"""Pydantic models for Ed API responses.

These mirror the JSON shapes returned by Ed's REST API. Field names use
``snake_case``; aliases handle Ed's mix of snake_case and camelCase.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ThreadType(StrEnum):
    QUESTION = "question"
    POST = "post"
    ANNOUNCEMENT = "announcement"


class CommentType(StrEnum):
    ANSWER = "answer"
    COMMENT = "comment"


class _EdModel(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="ignore")


class User(_EdModel):
    id: int
    name: str
    email: str | None = None
    role: str | None = None
    course_role: str | None = Field(default=None, alias="courseRole")
    avatar: str | None = None


class Course(_EdModel):
    id: int
    code: str
    name: str
    year: str | None = None
    session: str | None = None
    status: str | None = None
    features: dict[str, Any] | None = None


class CourseEnrollment(_EdModel):
    course: Course
    role: dict[str, Any] | None = None


class UserResponse(_EdModel):
    user: User
    courses: list[CourseEnrollment] = Field(default_factory=list)


class Comment(_EdModel):
    id: int
    user_id: int | None = Field(default=None, alias="userId")
    course_id: int | None = Field(default=None, alias="courseId")
    thread_id: int | None = Field(default=None, alias="threadId")
    parent_id: int | None = Field(default=None, alias="parentId")
    type: CommentType | None = None
    content: str | None = None
    document: str | None = None
    vote_count: int = Field(default=0, alias="voteCount")
    is_endorsed: bool = Field(default=False, alias="isEndorsed")
    is_anonymous: bool = Field(default=False, alias="isAnonymous")
    is_private: bool = Field(default=False, alias="isPrivate")
    is_resolved: bool = Field(default=False, alias="isResolved")
    created_at: datetime | None = Field(default=None, alias="createdAt")
    user: User | None = None
    comments: list[Comment] = Field(default_factory=list)


class Thread(_EdModel):
    id: int
    number: int | None = None
    course_id: int = Field(alias="courseId")
    user_id: int | None = Field(default=None, alias="userId")
    title: str
    type: ThreadType
    category: str | None = None
    subcategory: str | None = None
    subsubcategory: str | None = None
    content: str | None = None
    document: str | None = None
    is_answered: bool = Field(default=False, alias="isAnswered")
    is_private: bool = Field(default=False, alias="isPrivate")
    is_anonymous: bool = Field(default=False, alias="isAnonymous")
    is_pinned: bool = Field(default=False, alias="isPinned")
    is_locked: bool = Field(default=False, alias="isLocked")
    is_endorsed: bool = Field(default=False, alias="isEndorsed")
    is_staff_answered: bool = Field(default=False, alias="isStaffAnswered")
    vote_count: int = Field(default=0, alias="voteCount")
    view_count: int = Field(default=0, alias="viewCount")
    unique_view_count: int = Field(default=0, alias="uniqueViewCount")
    reply_count: int = Field(default=0, alias="replyCount")
    answer_count: int = Field(default=0, alias="answerCount")
    created_at: datetime | None = Field(default=None, alias="createdAt")
    updated_at: datetime | None = Field(default=None, alias="updatedAt")
    user: User | None = None
    answers: list[Comment] = Field(default_factory=list)
    comments: list[Comment] = Field(default_factory=list)


Comment.model_rebuild()
Thread.model_rebuild()


class ThreadListResponse(_EdModel):
    threads: list[Thread] = Field(default_factory=list)
    users: list[User] = Field(default_factory=list)


class ThreadResponse(_EdModel):
    thread: Thread
    users: list[User] = Field(default_factory=list)


class CommentResponse(_EdModel):
    comment: Comment


# ── Lessons ─────────────────────────────────────────────────────


class Slide(_EdModel):
    id: int
    lesson_id: int | None = Field(default=None, alias="lessonId")
    title: str | None = None
    type: str | None = None
    index: int | None = None
    is_hidden: bool = Field(default=False, alias="isHidden")
    points: float | None = None
    content: str | None = None
    document: str | None = None
    created_at: datetime | None = Field(default=None, alias="createdAt")
    updated_at: datetime | None = Field(default=None, alias="updatedAt")


class Lesson(_EdModel):
    id: int
    course_id: int | None = Field(default=None, alias="courseId")
    title: str
    type: str | None = None
    status: str | None = None
    index: int | None = None
    is_hidden: bool = Field(default=False, alias="isHidden")
    is_unlisted: bool = Field(default=False, alias="isUnlisted")
    outline: str | None = None
    available_at: datetime | None = Field(default=None, alias="availableAt")
    due_at: datetime | None = Field(default=None, alias="dueAt")
    locked_at: datetime | None = Field(default=None, alias="lockedAt")
    solutions_at: datetime | None = Field(default=None, alias="solutionsAt")
    created_at: datetime | None = Field(default=None, alias="createdAt")
    updated_at: datetime | None = Field(default=None, alias="updatedAt")
    slides: list[Slide] = Field(default_factory=list)
    modules: list[dict[str, Any]] = Field(default_factory=list)


class LessonsResponse(_EdModel):
    lessons: list[Lesson] = Field(default_factory=list)
    modules: list[dict[str, Any]] = Field(default_factory=list)


class LessonResponse(_EdModel):
    lesson: Lesson


class SlideResponse(_EdModel):
    slide: Slide


# ── Search & activity ──────────────────────────────────────────


class SearchHit(_EdModel):
    id: int
    type: str | None = None
    title: str | None = None
    snippet: str | None = None
    course_id: int | None = Field(default=None, alias="courseId")
    thread_id: int | None = Field(default=None, alias="threadId")
    created_at: datetime | None = Field(default=None, alias="createdAt")


class SearchResponse(_EdModel):
    threads: list[Thread] = Field(default_factory=list)
    items: list[SearchHit] = Field(default_factory=list)
    users: list[User] = Field(default_factory=list)


class ActivityItem(_EdModel):
    type: str
    value: dict[str, Any]
