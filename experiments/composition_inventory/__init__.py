"""Experimental rendering of validated composition metadata."""

from html import escape

from pymodulith.validation import CompiledApplication


def _label(token: type) -> str:
    return f"{token.__module__}.{token.__qualname__}"


def _code(value: str) -> str:
    text = "".join(
        f"&#{ord(char)};"
        if not char.isprintable() or char in "*_`[]!\\~"
        else escape(char)
        for char in value
    )
    return f"<code>{text}</code>"


def _node(name: str) -> str:
    return "m" + name.encode("utf-8", errors="surrogatepass").hex()


def _mermaid_label(value: str) -> str:
    return "".join(
        char if char.isalnum() or char in " ._-" else f"#{ord(char)};" for char in value
    )


def format_inventory(plan: CompiledApplication) -> str:
    """Render a validated plan, without resolving providers or entering lifecycles."""
    lines = [
        f"# Composition inventory: {_code(plan.name)}",
        "",
        "This is the declared composition, not a complete Python "
        "source-import architecture.",
        "",
        "## Modules",
    ]
    edges: set[tuple[str, str]] = set()
    for name, module in sorted(plan.modules.items()):
        lines.extend(["", f"### {_code(name)}", "", "Exports:"])
        exports = sorted(
            _label(plan.providers[key].token)
            for key in module.providers
            if plan.providers[key].export
        )
        lines.extend(f"- {_code(token)}" for token in exports)
        if not exports:
            lines.append("- None")
        lines.extend(["", "Declared dependencies:"])
        requirements = sorted(
            (
                _label(token),
                plan.providers[plan.exports[id(token)]].module,
            )
            for token in module.requires
        )
        for token, owner in requirements:
            lines.append(f"- {_code(token)} from {_code(owner)}")
            edges.add((name, owner))
        if not requirements:
            lines.append("- None")
    lines.extend(["", "## Declared module dependencies", ""])
    if not plan.modules:
        lines.extend(["No modules to diagram.", ""])
        return "\n".join(lines)
    lines.extend(
        ["Arrows point from consumer to owner.", "", "```mermaid", "flowchart LR"]
    )
    for name in sorted(plan.modules):
        lines.append(f'    {_node(name)}["{_mermaid_label(name)}"]')
    for consumer, owner in sorted(edges):
        lines.append(f"    {_node(consumer)} --> {_node(owner)}")
    lines.extend(["```", ""])
    return "\n".join(lines)
