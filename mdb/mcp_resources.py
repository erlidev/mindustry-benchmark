"""MCP resources: read-only mirrors of reference tools.

Many clients ignore resources, so every resource here has an identical tool equivalent (docs/spec.md "Transport");
reading a resource simply runs that tool and returns its text rendering. To mirror a new reference tool, add a row to
``TEMPLATES`` (one argument in the URI) or ``fixed_resources`` (no argument).
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import unquote

from . import manual


@dataclass(frozen=True)
class Template:
    scheme_path: str  # e.g. "mdb://manual/" - the argument is the remainder of the URI
    arg: str  # tool argument name
    tool: str
    description: str


TEMPLATES: tuple[Template, ...] = (
    Template("mdb://manual/", "topic", "api_manual", "API manual topic; same as api_manual(topic)"),
    Template("mdb://mlog/", "instruction", "mlog_reference", "mlog instruction syntax; same as mlog_reference(instruction)"),
    Template("mdb://lookup/", "name", "lookup", "block/item/unit stats; same as lookup(name)"),
)  # fmt: skip


def fixed_resources() -> list[tuple[str, str, str, str, dict[str, str]]]:
    """(uri, name, description, tool, args) for every resource that can be listed without arguments."""
    rows = [
        ("mdb://manual", "api_manual", "Manual topic list; same as api_manual()", "api_manual", {}),
        (
            "mdb://mlog",
            "mlog_reference",
            "All mlog instructions; same as mlog_reference()",
            "mlog_reference",
            {},
        ),
    ]
    for topic in manual.TOPICS:
        rows.append(
            (
                f"mdb://manual/{topic}",
                f"manual_{topic}",
                f"Same as api_manual('{topic}')",
                "api_manual",
                {"topic": topic},
            )
        )
    return rows


def resolve(uri: str) -> tuple[str, dict[str, str]] | None:
    """Map a resource URI to (tool name, arguments), or None if it is not one of ours."""
    for _uri, _name, _desc, tool, args in fixed_resources():
        if uri == _uri:
            return tool, dict(args)
    for t in TEMPLATES:
        if uri.startswith(t.scheme_path) and len(uri) > len(t.scheme_path):
            return t.tool, {t.arg: unquote(uri[len(t.scheme_path) :])}
    return None
