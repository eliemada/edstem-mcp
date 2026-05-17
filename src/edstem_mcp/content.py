"""Bidirectional conversion between Markdown and Ed Discussion XML.

Ed stores rich text as ``<document version="2.0">…</document>``. We expose
``markdown_to_document`` (for posting) and ``document_to_markdown`` (for
returning context-friendly content to the LLM).

The Markdown subset matches what the Ed editor supports: paragraphs, headings,
inline bold/italic/code, links, math, code blocks, bullet/numbered lists,
blockquotes, GitHub-style callouts (``> [!NOTE]``), and ``<details>`` spoilers.
"""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from typing import Final

import defusedxml.ElementTree as DefusedET

DOCUMENT_PREFIX: Final = "<document"

_LANG_MAP: Final[dict[str, str]] = {
    "python": "py",
    "javascript": "js",
    "typescript": "ts",
    "c++": "cpp",
    "c#": "csharp",
    "shell": "bash",
    "sh": "bash",
}

_CALLOUT_TYPE_MAP: Final[dict[str, str]] = {
    "NOTE": "info",
    "TIP": "info",
    "INFO": "info",
    "WARNING": "warning",
    "CAUTION": "warning",
    "IMPORTANT": "error",
    "ERROR": "error",
    "SUCCESS": "success",
}


# ── Markdown → Ed XML ────────────────────────────────────────────


def _map_language(lang: str) -> str:
    return _LANG_MAP.get(lang.lower(), lang.lower())


def _convert_inline(text: str) -> str:
    """Convert inline markdown (bold, italic, code, links, math) to Ed XML."""
    code_spans: list[str] = []

    def stash(m: re.Match[str]) -> str:
        idx = len(code_spans)
        code_spans.append(f"<code>{m.group(1)}</code>")
        return f"\x00CODE{idx}\x00"

    text = re.sub(r"`([^`]+)`", stash, text)
    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<link href="\2">\1</link>', text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"<bold>\1</bold>", text)
    text = re.sub(r"__([^_]+)__", r"<bold>\1</bold>", text)
    text = re.sub(r"\*([^*]+)\*", r"<italic>\1</italic>", text)
    text = re.sub(r"(?<![A-Za-z])_([^_]+)_(?![A-Za-z])", r"<italic>\1</italic>", text)
    text = re.sub(r"\$([^$]+)\$", r"<latex>\1</latex>", text)

    for idx, span in enumerate(code_spans):
        text = text.replace(f"\x00CODE{idx}\x00", span)
    return text


def _parse_blocks(text: str) -> list[tuple[str, str]]:
    """Parse markdown into ``(block_type, payload)`` tuples."""
    blocks: list[tuple[str, str]] = []
    lines = text.strip().split("\n")
    i = 0

    while i < len(lines):
        line = lines[i]

        if line.strip().startswith("<details"):
            inner: list[str] = []
            i += 1
            if i < len(lines) and "<summary" in lines[i]:
                i += 1
            while i < len(lines) and not lines[i].strip().startswith("</details"):
                inner.append(lines[i])
                i += 1
            if i < len(lines):
                i += 1
            blocks.append(("spoiler", "\n".join(inner).strip()))
            continue

        if line.startswith("```"):
            lang = line[3:].strip() or "text"
            code_lines: list[str] = []
            i += 1
            while i < len(lines) and not lines[i].startswith("```"):
                code_lines.append(lines[i])
                i += 1
            blocks.append(("code", f"{lang}\x01{chr(10).join(code_lines)}"))
            if i < len(lines):
                i += 1
            continue

        if m := re.match(r"^(#{1,6})\s+(.+)$", line):
            blocks.append(("heading", f"{len(m.group(1))}\x01{m.group(2)}"))
            i += 1
            continue

        if re.match(r"^-{3,}$", line.strip()):
            blocks.append(("hr", ""))
            i += 1
            continue

        if re.match(r"^[-*]\s+", line):
            items: list[str] = []
            while i < len(lines) and re.match(r"^[-*]\s+", lines[i]):
                items.append(re.sub(r"^[-*]\s+", "", lines[i]))
                i += 1
            blocks.append(("bullet", "\x01".join(items)))
            continue

        if re.match(r"^\d+\.\s+", line):
            items = []
            while i < len(lines) and re.match(r"^\d+\.\s+", lines[i]):
                items.append(re.sub(r"^\d+\.\s+", "", lines[i]))
                i += 1
            blocks.append(("numbered", "\x01".join(items)))
            continue

        callout = re.match(
            r"^>\s*\[!(NOTE|TIP|INFO|WARNING|CAUTION|IMPORTANT|ERROR|SUCCESS)\]\s*(.*)",
            line,
            re.IGNORECASE,
        )
        if callout:
            kind = callout.group(1).upper()
            content_lines: list[str] = []
            first = callout.group(2).strip()
            if first:
                content_lines.append(first)
            i += 1
            while i < len(lines) and re.match(r"^>\s?", lines[i]):
                if re.match(r"^>\s*\[!", lines[i], re.IGNORECASE):
                    break
                content_lines.append(re.sub(r"^>\s?", "", lines[i]))
                i += 1
            ed_type = _CALLOUT_TYPE_MAP.get(kind, "info")
            blocks.append(("callout", f"{ed_type}\x01{' '.join(content_lines)}"))
            continue

        if re.match(r"^>\s", line):
            quote_lines: list[str] = []
            while i < len(lines) and re.match(r"^>\s?", lines[i]):
                quote_lines.append(re.sub(r"^>\s?", "", lines[i]))
                i += 1
            blocks.append(("quote", " ".join(quote_lines)))
            continue

        if not line.strip():
            i += 1
            continue

        para: list[str] = []
        while i < len(lines):
            curr = lines[i]
            if (
                not curr.strip()
                or curr.startswith("```")
                or re.match(r"^#{1,6}\s+", curr)
                or re.match(r"^[-*]\s+", curr)
                or re.match(r"^\d+\.\s+", curr)
                or re.match(r"^-{3,}$", curr.strip())
                or re.match(r"^>\s", curr)
            ):
                break
            para.append(curr)
            i += 1
        if para:
            blocks.append(("paragraph", " ".join(para)))

    return blocks


def _render_block(kind: str, payload: str) -> str:
    if kind == "code":
        lang, code = payload.split("\x01", 1)
        return (
            f'<snippet language="{_map_language(lang)}" runnable="false" line-numbers="true">'
            f'<snippet-file id="code">{html.escape(code)}</snippet-file></snippet>'
        )
    if kind == "heading":
        level, text = payload.split("\x01", 1)
        return f'<heading level="{level}">{_convert_inline(html.escape(text))}</heading>'
    if kind in ("bullet", "numbered"):
        items = payload.split("\x01")
        rendered = "".join(
            f"<list-item><paragraph>{_convert_inline(html.escape(item))}</paragraph></list-item>"
            for item in items
        )
        style = "bullet" if kind == "bullet" else "number"
        return f'<list style="{style}">{rendered}</list>'
    if kind == "callout":
        ed_type, text = payload.split("\x01", 1)
        return (
            f'<callout type="{ed_type}"><paragraph>'
            f"{_convert_inline(html.escape(text))}"
            f"</paragraph></callout>"
        )
    if kind == "spoiler":
        inner = "".join(_render_block(k, p) for k, p in _parse_blocks(payload))
        return f"<spoiler>{inner}</spoiler>"
    if kind == "quote":
        inner = _convert_inline(html.escape(payload))
        return f"<blockquote><paragraph>{inner}</paragraph></blockquote>"
    if kind == "hr":
        return ""
    return f"<paragraph>{_convert_inline(html.escape(payload))}</paragraph>"


def markdown_to_document(text: str) -> str:
    """Convert markdown to Ed XML. Plain text without markdown still becomes valid XML."""
    blocks = _parse_blocks(text)
    if not blocks:
        escaped = html.escape(text.strip())
        return f'<document version="2.0"><paragraph>{escaped}</paragraph></document>'
    body = "".join(_render_block(kind, payload) for kind, payload in blocks)
    return f'<document version="2.0">{body}</document>'


def ensure_document(content: str) -> str:
    """Return Ed XML; pass through if already a document, else convert from markdown."""
    if content.lstrip().startswith(DOCUMENT_PREFIX):
        return content
    return markdown_to_document(content)


# ── Ed XML → Markdown ────────────────────────────────────────────


def _inline_to_md(elem: ET.Element) -> str:
    text = elem.text or ""
    tail_parts: list[str] = [text]

    for child in elem:
        rendered = _render_inline_node(child)
        tail_parts.append(rendered)
        if child.tail:
            tail_parts.append(child.tail)

    return "".join(tail_parts)


def _render_inline_node(elem: ET.Element) -> str:
    tag = elem.tag.lower()
    inner = _inline_to_md(elem)

    if tag == "bold":
        return f"**{inner}**"
    if tag == "italic":
        return f"*{inner}*"
    if tag == "code":
        return f"`{inner}`"
    if tag == "link":
        href = elem.attrib.get("href", "")
        return f"[{inner}]({href})" if href else inner
    if tag in ("latex", "math"):
        return f"${inner}$"
    if tag == "break":
        return "\n"
    if tag == "image":
        src = elem.attrib.get("src", "")
        alt = elem.attrib.get("alt", "")
        return f"![{alt}]({src})" if src else ""
    return inner


def _render_block_node(elem: ET.Element) -> str:
    tag = elem.tag.lower()

    if tag == "paragraph":
        return _inline_to_md(elem).strip()

    if tag == "heading":
        level = int(elem.attrib.get("level", "1"))
        level = max(1, min(level, 6))
        return f"{'#' * level} {_inline_to_md(elem).strip()}"

    if tag == "list":
        style = elem.attrib.get("style", "bullet")
        out: list[str] = []
        for idx, item in enumerate(elem.findall("list-item"), start=1):
            marker = f"{idx}." if style == "number" else "-"
            inner_md = "\n".join(_render_block_node(c) for c in item if c.tag).strip()
            if not inner_md:
                inner_md = _inline_to_md(item).strip()
            out.append(f"{marker} {inner_md}")
        return "\n".join(out)

    if tag in ("snippet", "pre"):
        lang_attr = elem.attrib.get("language", "")
        file_el = elem.find("snippet-file")
        has_file_text = file_el is not None and file_el.text is not None
        code = file_el.text if has_file_text else (elem.text or "")
        fence = f"```{lang_attr}" if lang_attr else "```"
        return f"{fence}\n{code}\n```"

    if tag == "callout":
        kind = elem.attrib.get("type", "info").upper()
        body_md = "\n".join(_render_block_node(c) for c in elem if c.tag).strip()
        if not body_md:
            body_md = _inline_to_md(elem).strip()
        lines = body_md.splitlines() or [""]
        prefixed = "\n".join(f"> {line}" for line in lines)
        kind_label = {
            "INFO": "NOTE",
            "WARNING": "WARNING",
            "ERROR": "IMPORTANT",
            "SUCCESS": "TIP",
        }.get(kind, "NOTE")
        return f"> [!{kind_label}]\n{prefixed}"

    if tag == "blockquote":
        body_md = "\n".join(_render_block_node(c) for c in elem if c.tag).strip()
        if not body_md:
            body_md = _inline_to_md(elem).strip()
        return "\n".join(f"> {line}" for line in body_md.splitlines())

    if tag == "spoiler":
        body_md = "\n".join(_render_block_node(c) for c in elem if c.tag).strip()
        return f"<details>\n<summary>Details</summary>\n\n{body_md}\n\n</details>"

    if tag == "figure":
        return "\n".join(_render_block_node(c) for c in elem if c.tag).strip()

    if tag == "image":
        return _render_inline_node(elem)

    if tag in ("horizontal-rule", "hr"):
        return "---"

    inner = _inline_to_md(elem).strip()
    if inner:
        return inner
    return ""


def document_to_markdown(xml: str | None) -> str:
    """Convert an Ed XML document to readable markdown. Returns ``""`` on empty input."""
    if not xml:
        return ""
    if not xml.lstrip().startswith("<"):
        return xml.strip()
    try:
        root = DefusedET.fromstring(xml)
    except ET.ParseError:
        return _strip_tags(xml)
    blocks = [_render_block_node(child) for child in root]
    return "\n\n".join(b for b in blocks if b).strip()


def document_image_urls(xml: str | None) -> list[str]:
    """Extract image src URLs from an Ed XML document (deduplicated, ordered)."""
    if not xml:
        return []
    try:
        root = DefusedET.fromstring(xml)
    except ET.ParseError:
        return []
    seen: list[str] = []
    for img in root.iter("image"):
        src = img.attrib.get("src")
        if src and src not in seen:
            seen.append(src)
    return seen


def _strip_tags(text: str) -> str:
    return re.sub(r"<[^>]+>", "", text).strip()
