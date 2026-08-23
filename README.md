# edstem-mcp

A **Model Context Protocol** server for [Ed Discussion](https://edstem.org). Gives Claude (and any other MCP client) first-class access to your Ed courses: lessons, assignments, slides, discussion threads, and staff answers — so the model can actually answer "what's the spec for PS3?" from the source instead of guessing.

[![CI](https://github.com/eliemada/edstem-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/eliemada/edstem-mcp/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

## Why this exists

Existing Ed MCP servers expose the discussion API but ignore **Lessons** — which is where assignment specs actually live. This server covers both, plus the things that make an MCP server pleasant to use:

- **Lessons API** — `list_lessons`, `get_lesson`, `get_slide`, `find_lesson`. The full assignment spec, not just the Q&A about it.
- **Server-side search** with a graceful fallback to a local scan.
- **Partial `edit_thread`** — only the fields you pass are sent (no GET/merge/PUT race).
- **Auto-retry** with jittered backoff on 429/5xx, honoring `Retry-After`.
- **Auto-pagination cursors** — every list returns `next_offset` when more is available.
- **Markdown ↔ Ed XML round-trip** — `get_thread` returns readable markdown, not 5 KB of raw XML.
- **Course resolution** — pass a course ID, code (`CS-552`), or partial name; the server figures it out.
- **TTL cache** for `get_user` / courses (coalesced under contention).
- **Bearer-token redaction** and an SSRF guard on URL uploads.
- **Pydantic v2** models, **httpx** async transport, **ruff**-clean, tested.

## Install

```bash
# clone + sync
git clone https://github.com/eliemada/edstem-mcp.git
cd edstem-mcp
uv sync
```

Get an Ed API token at <https://edstem.org/us/settings/api-tokens>.

```bash
export ED_API_TOKEN="..."
export ED_REGION="eu"  # us | eu | au — default: us
uv run edstem-mcp
```

## Use with Claude Code

Add the server to Claude Code with one command:

```bash
claude mcp add edstem \
  -e ED_API_TOKEN=your-token-here \
  -e ED_REGION=eu \
  -- uv --directory /absolute/path/to/edstem-mcp run edstem-mcp
```

Or edit `~/.claude.json` directly:

```json
{
  "mcpServers": {
    "edstem": {
      "command": "uv",
      "args": ["--directory", "/absolute/path/to/edstem-mcp", "run", "edstem-mcp"],
      "env": {
        "ED_API_TOKEN": "your-token-here",
        "ED_REGION": "eu"
      }
    }
  }
}
```

Then in Claude: *"What's the spec for the next lab in CS-552?"* — and watch it resolve the course, find the lesson, and read the slides.

## Use with Claude Desktop

Edit `~/Library/Application Support/Claude/claude_desktop_config.json` (macOS) with the same JSON block as above, then restart Claude Desktop.

## Tools

### Knowledge (the main use case)

| Tool | Description |
|---|---|
| `list_courses` | Enrolled courses (compact). |
| `resolve_course` | Course ID, code, or name → canonical course ID. |
| `list_lessons` | All lessons in a course (assignments, slides, labs). |
| `find_lesson` | Search lessons by title/keyword (ranked matches). |
| `get_lesson` | Lesson + slide list; `include_slide_content=true` to fetch each slide body. |
| `get_slide` | A single slide, rendered as markdown. |
| `list_threads` | Threads in a course (paginated, with `next_offset`). |
| `get_thread` / `get_course_thread` | Full thread with comments, rendered as markdown. |
| `search_threads` | Server-side search, falls back to local scan. |
| `list_user_activity` | A user's recent posts/comments in a course. |
| `list_course_users` | Course roster (staff/admin only). |

### Writing (when you want Claude to participate)

| Tool | Description |
|---|---|
| `post_thread`, `edit_thread` | Create / partially update threads. Markdown auto-converted. |
| `post_comment`, `reply_to_comment` | Comment or answer on a thread; reply nested. |
| `endorse_comment`, `unendorse_comment` | Staff endorsement. |
| `accept_answer` | Accept a comment as the thread's answer. |
| `lock`/`unlock`/`pin`/`unpin`/`endorse`/`unendorse`/`star`/`unstar`_thread | Thread actions. |

### Helpers

| Tool | Description |
|---|---|
| `get_user` | Current user + raw course list. |
| `format_content` | Preview markdown → Ed XML (no API call). |
| `render_document` | Ed XML → markdown (no API call). |
| `upload_file_from_url` | Upload a file to Ed from a public HTTPS URL (SSRF-guarded). |

## Resources

- `edstem://user` — authenticated user details.
- `edstem://courses` — enrolled courses.

## Prompts

- `course_overview(course)` — lessons + recent top threads + categories.
- `find_assignment_spec(course, assignment)` — find the lesson + any staff clarifications.
- `unanswered_questions(course)` — newest unanswered questions, grouped by category.

## Configuration

| Variable | Default | Description |
|---|---|---|
| `ED_API_TOKEN` | — | **Required.** Ed API token. |
| `ED_REGION` | `us` | `us`, `eu`, or `au`. `us`/`au` resolve to `https://edstem.org`; `eu` to `https://eu.edstem.org`. |
| `ED_BASE_URL` | — | Override the full base URL (takes precedence over `ED_REGION`). |
| `ED_TIMEOUT` | `30` | HTTP timeout in seconds. |
| `ED_MAX_RETRIES` | `3` | Retries on 429/5xx (jittered exponential backoff). |
| `ED_CACHE_TTL` | `60` | TTL (seconds) for the user/courses cache. |
| `ED_LOG_LEVEL` | `WARNING` | Python log level. |

## Development

```bash
uv sync --dev
uv run pytest        # tests
uv run ruff check .  # lint
uv run ruff format . # format
```

`tests/` covers the markdown↔XML round-trip, the retry/backoff loop, error mapping, partial `edit_thread`, the SSRF guard, and token redaction. All HTTP is mocked with [`respx`](https://lundberg.github.io/respx/).

## Limitations

- The Ed API isn't officially documented; field shapes are reverse-engineered. Unknown fields are dropped (Pydantic `extra="ignore"`) rather than crashing.
- Tables aren't part of the Ed XML grammar, so markdown tables are flattened to paragraphs.
- `list_course_users` requires staff/admin role.

## License

MIT — see [LICENSE](LICENSE).
