"""A page's HTML as a small tree, so tests can ask for what a reader sees."""

import re
from dataclasses import dataclass, field
from html.parser import HTMLParser

_VOID = frozenset({"br", "hr", "img", "input", "link", "meta"})
_UNSEEN = frozenset({"visually-hidden", "narrow", "when-open"})


@dataclass
class Node:
    tag: str
    attrs: dict[str, str] = field(default_factory=dict)
    children: list["Node | str"] = field(default_factory=list)

    @property
    def classes(self) -> list[str]:
        return self.attrs.get("class", "").split()

    def _is(self, selector: str) -> bool:
        if selector.startswith("#"):
            return self.attrs.get("id") == selector[1:]
        tag, *classes = selector.split(".")
        return tag in ("", self.tag) and set(classes) <= set(self.classes)

    def all(self, selector: str) -> list["Node"]:
        """Descendants matching `tag`, `.class`, `tag.class` or `#id`, in order."""
        found: list[Node] = []
        for child in self.children:
            if isinstance(child, Node):
                found += [child] if child._is(selector) else []
                found += child.all(selector)
        return found

    def everything(self) -> list["Node"]:
        nodes = [child for child in self.children if isinstance(child, Node)]
        return [n for node in nodes for n in (node, *node.everything())]

    def one(self, selector: str) -> "Node":
        (node,) = self.all(selector)
        return node

    def text(self) -> str:
        return self._text(everything=True)

    def shown(self) -> str:
        """Text on a wide page before anything is opened."""
        return self._text(everything=False)

    def _text(self, *, everything: bool) -> str:
        parts = [
            c if isinstance(c, str) else c._part(everything) for c in self.children
        ]
        return re.sub(r"\s+", " ", "".join(parts)).strip()

    def _part(self, everything: bool) -> str:
        if not everything and (self.tag == "title" or _UNSEEN & set(self.classes)):
            return ""
        if not everything and self.tag == "details" and "open" not in self.attrs:
            return " ".join(s.shown() for s in self.all("summary")[:1])
        inner = self._text(everything=everything)
        return inner if self.tag in ("b", "code", "span", "a") else f" {inner} "


class _Reader(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.open = [Node("")]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        node = Node(tag, {name: value or "" for name, value in attrs})
        self.open[-1].children.append(node)
        if tag not in _VOID:
            self.open.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.open[-1].children.append(Node(tag, {n: v or "" for n, v in attrs}))

    def handle_endtag(self, tag: str) -> None:
        assert self.open[-1].tag == tag, f"</{tag}> closes <{self.open[-1].tag}>"
        self.open.pop()

    def handle_data(self, data: str) -> None:
        self.open[-1].children.append(data)


def parse(html: str) -> Node:
    reader = _Reader()
    reader.feed(html)
    reader.close()
    assert len(reader.open) == 1, f"<{reader.open[-1].tag}> is never closed"
    return reader.open[0]
