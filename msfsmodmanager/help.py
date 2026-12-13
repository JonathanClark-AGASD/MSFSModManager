"""The in-app Help: the manual-install guide (data/help/*.md) split into pages.

Only the small piece of Markdown the guide uses is understood: headings, paragraphs, bullet and
numbered lists (with indented continuation lines), fenced code blocks, `code`, **bold**, *italic*
and [links](https://…).
"""
import html
import os
import re

HELP_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "help")
GUIDE = os.path.join(HELP_DIR, "manual-install.md")


def inline(text):
    """Markdown inline → Pango markup."""
    out, pos = [], 0
    for m in re.finditer(r"`([^`]+)`|\*\*([^*]+)\*\*|\[([^\]]+)\]\((https?://[^)\s]+)\)"
                         r"|(?<![\w*])\*([^*\s][^*]*?)\*(?![\w*])", text):
        out.append(html.escape(text[pos:m.start()], quote=False))
        if m.group(1) is not None:
            out.append(f"<tt>{html.escape(m.group(1), quote=False)}</tt>")
        elif m.group(2) is not None:
            out.append(f"<b>{html.escape(m.group(2), quote=False)}</b>")
        elif m.group(5) is not None:
            out.append(f"<i>{html.escape(m.group(5), quote=False)}</i>")
        else:
            out.append(f'<a href="{html.escape(m.group(4))}">{html.escape(m.group(3), quote=False)}</a>')
        pos = m.end()
    out.append(html.escape(text[pos:], quote=False))
    return "".join(out)


def parse(text):
    """→ (title, intro blocks, [(section title, blocks)]). A block is (kind, value):
    ("h", markup) · ("p", markup) · ("li", (marker, markup, depth)) · ("code", text)."""
    title, intro, sections = "", [], []
    cur = intro
    para = []
    lines = text.splitlines()
    i = 0

    def flush():
        if para:
            cur.append(("p", inline(" ".join(para))))
            para.clear()

    while i < len(lines):
        line = lines[i]
        s = line.strip()
        if s.startswith("```"):
            flush()
            body = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                body.append(lines[i])
                i += 1
            cur.append(("code", "\n".join(body)))
        elif line.startswith("# "):
            flush()
            title = line[2:].strip()
        elif line.startswith("## "):
            flush()
            cur = []
            sections.append((line[3:].strip(), cur))
        elif line.startswith("### "):
            flush()
            cur.append(("h", inline(line[4:].strip())))
        elif re.match(r"^\s*([-*]|\d+\.)\s", line):
            flush()
            m = re.match(r"^(\s*)([-*]|\d+\.)\s+(.*)$", line)
            depth = len(m.group(1)) // 2
            item = [m.group(3)]
            while i + 1 < len(lines) and lines[i + 1].startswith(" " * (len(m.group(1)) + 2)) \
                    and lines[i + 1].strip() and not re.match(r"^\s*([-*]|\d+\.)\s", lines[i + 1]):
                i += 1
                item.append(lines[i].strip())
            marker = "•" if m.group(2) in "-*" else m.group(2)
            cur.append(("li", (marker, inline(" ".join(item)), depth)))
        elif not s:
            flush()
        else:
            para.append(s)
        i += 1
    flush()
    return title, intro, sections


def load(path=GUIDE):
    with open(path, encoding="utf-8") as fh:
        return parse(fh.read())
