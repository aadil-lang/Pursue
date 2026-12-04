"""Safe HTML sanitization and structured section extraction using Python stdlib."""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser

_SKIP_TAGS = frozenset({"script", "style", "noscript", "svg"})
_BLOCK_TAGS = frozenset(
    {"p", "div", "section", "article", "h1", "h2", "h3", "h4", "h5", "h6", "br", "li", "tr"}
)
_HEADING_TAGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6", "strong", "b"})


class _SafeTextHTMLParser(HTMLParser):
    """Extract readable text and structured list items without executing scripts."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._in_li = False
        self._in_heading = False
        self._heading_buf: list[str] = []
        self._li_buf: list[str] = []
        self._text_parts: list[str] = []
        self.current_section = "general"
        self.sections: dict[str, list[str]] = {
            "responsibilities": [],
            "qualifications": [],
        }

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        if lower in _SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        if lower in _BLOCK_TAGS:
            self._text_parts.append("\n")
        if lower in _HEADING_TAGS:
            self._in_heading = True
            self._heading_buf.clear()
        if lower == "li":
            self._in_li = True
            self._li_buf.clear()

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if lower in _SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if self._skip_depth > 0:
            return
        if lower in _HEADING_TAGS and self._in_heading:
            self._in_heading = False
            heading = re.sub(r"\s+", " ", "".join(self._heading_buf)).strip().lower()
            if any(k in heading for k in ("responsibilit", "what you'll do", "what you will do", "the role")):
                self.current_section = "responsibilities"
            elif any(k in heading for k in ("qualificat", "requirement", "what you bring", "about you", "skills")):
                self.current_section = "qualifications"
            elif len(heading) > 3:
                self.current_section = "general"
        if lower == "li" and self._in_li:
            self._in_li = False
            bullet = re.sub(r"\s+", " ", "".join(self._li_buf)).strip()
            if bullet and self.current_section in self.sections:
                self.sections[self.current_section].append(bullet)
        if lower in _BLOCK_TAGS:
            self._text_parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        self._text_parts.append(data)
        if self._in_heading:
            self._heading_buf.append(data)
        if self._in_li:
            self._li_buf.append(data)

    def get_plain_text(self) -> str:
        joined = "".join(self._text_parts)
        lines = [re.sub(r"[ \t]+", " ", line).strip() for line in joined.splitlines()]
        collapsed = "\n".join(line for line in lines if line or False)
        return re.sub(r"\n{3,}", "\n\n", collapsed).strip()


def extract_text_and_lists_from_html(
    raw_html: str | None,
) -> tuple[str | None, list[str], list[str]]:
    """Safely unescape, strip HTML tags/scripts, and extract labeled bullets."""
    if not raw_html or not raw_html.strip():
        return None, [], []
    # Greenhouse returns entity-escaped HTML (e.g. &lt;p&gt;...&lt;/p&gt;).
    unescaped = html.unescape(raw_html)
    parser = _SafeTextHTMLParser()
    parser.feed(unescaped)
    parser.close()
    text = parser.get_plain_text()
    return (
        text if text else None,
        parser.sections["responsibilities"],
        parser.sections["qualifications"],
    )


def infer_work_arrangement(
    *hints: str | None,
) -> str:
    """Conservatively normalize explicit remote/hybrid/onsite indicators."""
    combined = " ".join(h for h in hints if h).lower()
    if not combined:
        return "unknown"
    if "hybrid" in combined:
        return "hybrid"
    if "remote" in combined or "telecommute" in combined:
        return "remote"
    if "onsite" in combined or "on-site" in combined or "in-office" in combined:
        return "onsite"
    if "flexible" in combined:
        return "flexible"
    return "unknown"
