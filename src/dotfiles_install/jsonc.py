"""Merge JSONC objects while preserving comments and treating arrays as values."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import TypeVar

from .errors import InstallerError

TOKEN = re.compile(
    r'(?P<space>[ \t\r\n]+)|(?P<comment>//[^\r\n]*|/\*[\s\S]*?\*/)'
    r'|(?P<string>"(?:[^"\\\x00-\x1f]|\\(?:["\\/bfnrt]|u[0-9a-fA-F]{4}))*")'
    r'|(?P<literal>-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?|true|false|null)'
    r'|(?P<punctuation>[{}\[\],:])'
)

Comments = tuple[str, ...]
KeyPath = tuple[str, ...]
T = TypeVar("T")


@dataclass(frozen=True)
class Literal:
    tokens: tuple[str, ...]
    source: str = field(compare=False)


@dataclass(frozen=True)
class Member:
    value: Object | Literal
    before: Comments = ()
    inline: Comments = ()


@dataclass(frozen=True)
class Object:
    members: dict[str, Member] = field(default_factory=dict)
    footer: Comments = ()


@dataclass(frozen=True)
class Document:
    root: Object = field(default_factory=Object)
    before: Comments = ()
    after: Comments = ()


class Parser:
    def __init__(self, source: str, label: str):
        self.source = source
        self.label = label
        self.tokens = []
        self.index = 0
        position = 0
        while position < len(source):
            token = TOKEN.match(source, position)
            if token is None:
                self.fail(position, "unexpected character")
            if token.lastgroup != "space":
                self.tokens.append(token)
            position = token.end()

    def fail(self, position: int, reason: str) -> None:
        line = self.source.count("\n", 0, position) + 1
        raise InstallerError(f"Invalid JSONC in {self.label} at line {line}: {reason}")

    def peek(self) -> str:
        if self.index == len(self.tokens):
            return ""
        return self.tokens[self.index][0]

    def expect(self, value: str) -> None:
        if self.peek() != value:
            self.expected(repr(value))
        self.index += 1

    def expected(self, description: str) -> None:
        position = self.tokens[self.index].start() if self.peek() else len(self.source)
        self.fail(position, f"expected {description}")

    def comments(self, *, inline: bool = False) -> Comments:
        comments = []
        while self.peek().startswith(("//", "/*")):
            current = self.tokens[self.index]
            if inline:
                previous = self.tokens[self.index - 1]
                if "\n" in self.source[previous.end():current.start()]:
                    break
            comments.append(current[0])
            self.index += 1
        return tuple(comments)

    def document(self) -> Document:
        before = self.comments()
        root = self.object()
        after = self.comments()
        if self.peek():
            self.expected("end of file")
        return Document(root, before, after)

    def object(self) -> Object:
        self.expect("{")
        members = {}
        before = self.comments()
        while self.peek() != "}":
            if not self.peek().startswith('"'):
                self.expected("quoted property name")
            key = json.loads(self.peek())
            if key in members:
                self.expected("unique property name")
            self.index += 1
            before += self.comments()
            self.expect(":")
            before += self.comments()
            value = self.value()
            inline = self.comments(inline=True)
            following = self.comments()
            if self.peek() == ",":
                self.index += 1
                inline += self.comments(inline=True)
                following += self.comments()
            elif self.peek() != "}":
                self.expected("comma or closing brace")
            members[key] = Member(value, before, inline)
            before = following
        self.expect("}")
        return Object(members, before)

    def value(self) -> Object | Literal:
        if self.peek() == "{":
            return self.object()

        start = self.index
        if self.peek() == "[":
            self.index += 1
            self.comments()
            while self.peek() != "]":
                self.value()
                self.comments()
                if self.peek() == "]":
                    break
                self.expect(",")
                self.comments()
            self.expect("]")
        elif self.peek() and self.tokens[self.index].lastgroup in ("literal", "string"):
            self.index += 1
        else:
            self.expected("JSON value")
        tokens = self.tokens[start:self.index]
        return Literal(
            tuple(token[0] for token in tokens),
            self.source[tokens[0].start():tokens[-1].end()],
        )


def parse(source: str, label: str) -> Document:
    return Parser(source, label).document()


def merge_value(previous: T, local: T, shared: T, path: KeyPath) -> T:
    if shared == previous:
        return local
    if local in (previous, shared):
        return shared
    setting = "/".join(part.replace("~", "~0").replace("/", "~1") for part in path)
    raise InstallerError(f"OpenCode config conflict at /{setting}; reconcile the live file and basis")


def merge_comments(
    previous: Comments, local: Comments, shared: Comments, path: KeyPath, initial: bool,
) -> Comments:
    if initial:
        return tuple(dict.fromkeys((*local, *shared)))
    if shared != previous and local not in (previous, shared):
        # A local annotation can coexist with a later edit to the shared comment.
        index = 0
        local_only = []
        for comment in local:
            if index < len(previous) and comment == previous[index]:
                index += 1
            else:
                local_only.append(comment)
        if index == len(previous):
            return (*local_only, *shared)
    return merge_value(previous, local, shared, path)


def merge_member(
    previous: Member | None,
    local: Member | None,
    shared: Member | None,
    path: KeyPath,
    initial: bool,
) -> Member | None:
    if shared == previous:
        return local
    if local in (previous, shared):
        return shared
    if local is None:
        return merge_value(previous, local, shared, path)

    previous_value = previous.value if previous is not None else None
    shared_value = shared.value if shared is not None else None
    if isinstance(local.value, Object) and isinstance(previous_value, (Object, type(None))) and (
        isinstance(shared_value, Object) or shared is None
    ):
        value = merge_object(
            previous_value or Object(), local.value, shared_value or Object(), path, initial,
        )
    elif shared is not None:
        value = merge_value(previous_value, local.value, shared.value, path)
    else:
        return merge_value(previous, local, shared, path)

    before = merge_comments(
        previous.before if previous else (), local.before, shared.before if shared else (),
        path, initial,
    )
    inline = merge_comments(
        previous.inline if previous else (), local.inline, shared.inline if shared else (),
        path, initial,
    )
    if shared is None and value == Object() and not before and not inline:
        return None
    return Member(value, before, inline)


def merge_object(
    previous: Object, local: Object, shared: Object, path: KeyPath, initial: bool,
) -> Object:
    members = {}
    for key in dict.fromkeys((*local.members, *shared.members, *previous.members)):
        member = merge_member(
            previous.members.get(key), local.members.get(key), shared.members.get(key),
            (*path, key), initial,
        )
        if member is not None:
            members[key] = member
    return Object(members, merge_comments(previous.footer, local.footer, shared.footer, path, initial))


def merge(previous: Document | None, local: Document, shared: Document) -> Document:
    base = previous or Document()
    initial = previous is None
    return Document(
        merge_object(base.root, local.root, shared.root, (), initial),
        merge_comments(base.before, local.before, shared.before, (), initial),
        merge_comments(base.after, local.after, shared.after, (), initial),
    )


def overlay(lower: Document, upper: Document) -> Document:
    """Combine legacy config files in OpenCode's load order."""
    def combine(earlier: Object, later: Object) -> Object:
        members = earlier.members.copy()
        for key, new in later.members.items():
            old = members.get(key)
            if old is not None:
                value = new.value
                if isinstance(old.value, Object) and isinstance(value, Object):
                    value = combine(old.value, value)
                new = Member(
                    value,
                    tuple(dict.fromkeys((*old.before, *new.before))),
                    tuple(dict.fromkeys((*old.inline, *new.inline))),
                )
            members[key] = new
        return Object(members, tuple(dict.fromkeys((*earlier.footer, *later.footer))))

    return Document(
        combine(lower.root, upper.root),
        tuple(dict.fromkeys((*lower.before, *upper.before))),
        tuple(dict.fromkeys((*lower.after, *upper.after))),
    )


def render(document: Document) -> str:
    def render_object(node: Object, depth: int) -> str:
        if not node.members and not node.footer:
            return "{}"
        indent = "  " * (depth + 1)
        lines = ["{"]
        for index, (key, member) in enumerate(node.members.items(), start=1):
            lines.extend(indent + comment for comment in member.before)
            # Keep one inline line comment. Additional ones need their own lines.
            inline = list(member.inline)
            while any(comment.startswith("//") for comment in inline[:-1]):
                lines.append(indent + inline.pop(0))
            value = member.value
            content = render_object(value, depth + 1) if isinstance(value, Object) else value.source
            comma = "," if index < len(node.members) else ""
            suffix = " " + " ".join(inline) if inline else ""
            lines.append(f"{indent}{json.dumps(key)}: {content}{comma}{suffix}")
        lines.extend(indent + comment for comment in node.footer)
        lines.append("  " * depth + "}")
        return "\n".join(lines)

    return "\n".join((*document.before, render_object(document.root, 0), *document.after)) + "\n"
