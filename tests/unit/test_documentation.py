"""Keep local guide links usable in a source archive with no private workcopies."""
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[2]


def test_local_markdown_targets_exist():
    broken = []
    for folder in ("", "docs", "needs", "workflows", "examples", "examples/ife", ".github", ".github/workflows"):
        for page in (ROOT / folder).glob("*.md"):
            text = page.read_text(encoding="utf-8")
            for href in re.findall(r"\]\(([^)\n]+)\)", text):
                url = urlsplit(href)
                if url.scheme or not url.path:
                    continue
                target = (page.parent / unquote(url.path)).resolve()
                if not target.is_relative_to(ROOT) or not target.exists():
                    broken.append(f"{page.relative_to(ROOT)} -> {href}")
    assert not broken, "\n".join(broken)
