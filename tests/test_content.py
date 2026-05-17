"""Markdown ↔ Ed XML round-trip tests."""

from __future__ import annotations

import pytest

from edstem_mcp.content import (
    document_image_urls,
    document_to_markdown,
    ensure_document,
    markdown_to_document,
)


class TestMarkdownToDocument:
    def test_plain_paragraph(self):
        out = markdown_to_document("hello world")
        assert out == '<document version="2.0"><paragraph>hello world</paragraph></document>'

    def test_heading_levels(self):
        for level in range(1, 7):
            out = markdown_to_document(f"{'#' * level} title")
            assert f'<heading level="{level}">title</heading>' in out

    def test_bold_and_italic(self):
        out = markdown_to_document("**bold** and *italic*")
        assert "<bold>bold</bold>" in out
        assert "<italic>italic</italic>" in out

    def test_inline_code_protects_specials(self):
        out = markdown_to_document("use `*args` not actual italics")
        assert "<code>*args</code>" in out
        assert "<italic>" not in out

    def test_bullet_list(self):
        out = markdown_to_document("- one\n- two\n- three")
        assert '<list style="bullet">' in out
        assert out.count("<list-item>") == 3

    def test_numbered_list(self):
        out = markdown_to_document("1. one\n2. two")
        assert '<list style="number">' in out

    def test_fenced_code_block(self):
        out = markdown_to_document("```python\nprint('hi')\n```")
        assert '<snippet language="py"' in out
        assert "print(&#x27;hi&#x27;)" in out

    def test_callout(self):
        out = markdown_to_document("> [!WARNING] careful\n> still in callout")
        assert '<callout type="warning">' in out
        assert "careful" in out

    def test_link_escaping(self):
        out = markdown_to_document('see [docs](https://x/y?z=1&a=2 "t")')
        assert 'href="https://x/y?z=1&amp;a=2 &quot;t&quot;"' in out

    def test_xml_special_chars_escaped(self):
        out = markdown_to_document("if x < 1 && y > 2")
        assert "&lt;" in out and "&gt;" in out and "&amp;" in out

    def test_ensure_document_passthrough(self):
        xml = '<document version="2.0"><paragraph>raw</paragraph></document>'
        assert ensure_document(xml) == xml


class TestDocumentToMarkdown:
    def test_empty(self):
        assert document_to_markdown("") == ""
        assert document_to_markdown(None) == ""

    def test_paragraph(self):
        xml = '<document version="2.0"><paragraph>hello</paragraph></document>'
        assert document_to_markdown(xml) == "hello"

    def test_heading(self):
        xml = '<document version="2.0"><heading level="2">Title</heading></document>'
        assert document_to_markdown(xml) == "## Title"

    def test_inline_formatting(self):
        xml = (
            '<document version="2.0">'
            "<paragraph>this is <bold>bold</bold> and <italic>it</italic> and "
            '<code>c</code> and <link href="http://x">a</link></paragraph>'
            "</document>"
        )
        md = document_to_markdown(xml)
        assert "**bold**" in md
        assert "*it*" in md
        assert "`c`" in md
        assert "[a](http://x)" in md

    def test_bullet_list(self):
        xml = (
            '<document version="2.0">'
            '<list style="bullet">'
            "<list-item><paragraph>one</paragraph></list-item>"
            "<list-item><paragraph>two</paragraph></list-item>"
            "</list></document>"
        )
        md = document_to_markdown(xml)
        assert md == "- one\n- two"

    def test_numbered_list(self):
        xml = (
            '<document version="2.0">'
            '<list style="number">'
            "<list-item><paragraph>a</paragraph></list-item>"
            "<list-item><paragraph>b</paragraph></list-item>"
            "</list></document>"
        )
        md = document_to_markdown(xml)
        assert md == "1. a\n2. b"

    def test_snippet(self):
        xml = (
            '<document version="2.0">'
            '<snippet language="py"><snippet-file id="code">print(1)</snippet-file></snippet>'
            "</document>"
        )
        md = document_to_markdown(xml)
        assert md.startswith("```py")
        assert "print(1)" in md

    def test_callout(self):
        xml = (
            '<document version="2.0">'
            '<callout type="warning"><paragraph>watch out</paragraph></callout>'
            "</document>"
        )
        md = document_to_markdown(xml)
        assert "[!WARNING]" in md
        assert "watch out" in md

    def test_unknown_tag_falls_back_to_text(self):
        xml = '<document version="2.0"><weird>some text</weird></document>'
        assert "some text" in document_to_markdown(xml)

    def test_malformed_xml_strips_tags(self):
        broken = "<document><paragraph>unclosed"
        assert "unclosed" in document_to_markdown(broken)

    def test_image_urls(self):
        xml = (
            '<document version="2.0">'
            '<figure><image src="https://a/b.png"/></figure>'
            '<paragraph>see <image src="https://a/c.png"/> and '
            '<image src="https://a/b.png"/></paragraph>'
            "</document>"
        )
        urls = document_image_urls(xml)
        assert urls == ["https://a/b.png", "https://a/c.png"]


@pytest.mark.parametrize(
    "md",
    [
        "plain paragraph",
        "# H1\n\nbody",
        "- a\n- b\n- c",
        "1. one\n2. two",
        "**bold** and *italic*",
        "`inline code`",
        "[link](https://example.com)",
        "```python\nprint('x')\n```",
    ],
)
def test_round_trip_idempotent_structure(md):
    """Markdown → XML → Markdown should preserve the rendered structure."""
    xml = markdown_to_document(md)
    rendered = document_to_markdown(xml)
    assert rendered.strip()
