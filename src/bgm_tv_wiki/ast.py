# cython: freethreading_compatible=True
from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import cython  # pyright: ignore[reportMissingImports]

prefix = "{{Infobox"
suffix = "}}"


@dataclasses.dataclass(frozen=True)
class Span:
    start: int
    end: int


@dataclasses.dataclass(frozen=True, kw_only=True)
class Item:
    key: str = ""
    value: str = ""


@dataclasses.dataclass(frozen=True, kw_only=True)
class Field:
    key: str
    value: str | tuple[Item, ...] | None = None

    def __lt__(self, other: Field) -> bool:
        if self.key != other.key:
            return self.key < other.key

        # None < str < list[Item]
        return self.__value_emp_key() < other.__value_emp_key()

    def semantically_equal(self, other: Field) -> bool:
        if self.key != other.key:
            return False

        if isinstance(self.value, tuple) or isinstance(other.value, tuple):
            return self.value == other.value

        if not self.value and not other.value:
            return True

        return self.value == other.value

    def __value_emp_key(self) -> int:
        if self.value is None:
            return 1
        if isinstance(self.value, str):
            return 2
        return 3


@dataclasses.dataclass(frozen=True)
class Node:
    span: Span
    text: str

    def __str__(self) -> str:
        return self._tree(0)

    def _tree(self, indent: int) -> str:
        pad = "  " * indent
        header = f"{type(self).__name__}({', '.join(self._repr_fields())})"
        lines = [pad + header]
        for child in getattr(self, "children", ()):
            lines.append(child._tree(indent + 1))
        return "\n".join(lines)

    def _repr_fields(self) -> list[str]:
        parts = [f"span={self.span}"]
        text = self.text
        shown = text[:20]
        parts.append(f"text={shown!r}" + ("..." if len(text) > 20 else ""))
        for field in dataclasses.fields(self):
            if field.name in ("span", "text", "children"):
                continue
            value = getattr(self, field.name)
            if field.name == "value":
                if value is None:
                    parts.append("value=None")
                elif isinstance(value, str):
                    parts.append(f"value={value!r}")
                elif isinstance(value, ArrayValueNode):
                    parts.append(f"value=ArrayValueNode({len(value.items)} items)")
                else:
                    parts.append(f"value=ScalarValueNode({value.value!r})")
            elif isinstance(value, tuple):
                parts.append(f"{field.name}=({len(value)})")
            else:
                parts.append(f"{field.name}={value!r}")
        return parts


@dataclasses.dataclass(frozen=True)
class WikiNode(Node):
    """Root node, text holds the whole input."""

    children: tuple[Node, ...]
    type: str | None
    fields: tuple[FieldNode, ...]


@dataclasses.dataclass(frozen=True)
class PrefixNode(Node):
    """The ``{{Infobox`` prefix."""


@dataclasses.dataclass(frozen=True)
class TypeNode(Node):
    name: str


@dataclasses.dataclass(frozen=True)
class EolNode(Node):
    """A single newline, ``text`` keeps the original form (``\\n`` or ``\\r\\n``)."""


@dataclasses.dataclass(frozen=True)
class FieldNode(Node):
    key: str
    key_span: Span
    value: ScalarValueNode | ArrayValueNode | None


@dataclasses.dataclass(frozen=True)
class ScalarValueNode(Node):
    value: str


@dataclasses.dataclass(frozen=True)
class ArrayValueNode(Node):
    children: tuple[Node, ...]
    items: tuple[ArrayItemNode, ...]


@dataclasses.dataclass(frozen=True)
class ArrayItemNode(Node):
    name: str
    value: str


@dataclasses.dataclass(frozen=True)
class SuffixNode(Node):
    """The trailing ``}}``."""


@dataclasses.dataclass(frozen=True)
class LeadingNode(Node):
    """Whitespace before the prefix."""


@dataclasses.dataclass(frozen=True)
class TrailingNode(Node):
    """Whitespace after the suffix line's eol."""


class WikiSyntaxError(Exception):
    lino: int | None
    line: str | None
    message: str

    def __init__(
        self, lino: int | None = None, line: str | None = None, message: str = ""
    ):
        if lino is not None:
            super().__init__(f"{lino}: {message}")
        else:
            super().__init__(message)

        self.line = line
        self.lino = lino
        self.message = message


class GlobalPrefixError(WikiSyntaxError):
    def __init__(self) -> None:
        super().__init__(message="missing prefix '{{Infobox' at the start")


class GlobalSuffixError(WikiSyntaxError):
    def __init__(self) -> None:
        super().__init__(message="missing '}}' at the end")


class ArrayNoCloseError(WikiSyntaxError):
    def __init__(
        self,
        lino: int | None = None,
        line: str | None = None,
        message: str = "array not close",
    ):
        super().__init__(lino, line, message)


class InvalidArrayItemError(WikiSyntaxError):
    def __init__(
        self,
        lino: int | None = None,
        line: str | None = None,
        message: str = "invalid array item",
    ):
        super().__init__(lino, line, message)


class ExpectingNewFieldError(WikiSyntaxError):
    def __init__(
        self,
        lino: int | None = None,
        line: str | None = None,
        message: str = "missing '|' at the beginning of line",
    ):
        super().__init__(lino, line, message)


class ExpectingSignEqualError(WikiSyntaxError):
    def __init__(
        self,
        lino: int | None = None,
        line: str | None = None,
        message: str = "missing '=' in line",
    ):
        super().__init__(lino, line, message)


def unparse(node: WikiNode) -> str:
    return node.text


def ast_to_text(node: WikiNode) -> str:
    """Render the AST back to text from its structure.

    Unlike `unparse` (which returns the exact original text), this rebuilds
    from node structure in a normalized format, so edits to nodes are reflected.
    """
    return "".join(_render_node(child) for child in node.children)


def _render_node(node: Node) -> str:
    if isinstance(node, FieldNode):
        return _render_field(node)
    return node.text


def _render_field(field: FieldNode) -> str:
    if isinstance(field.value, ArrayValueNode):
        lines = [f"|{field.key}={{"]
        lines.extend(_render_item(item) for item in field.value.items)
        lines.append("}")
        return "\n".join(lines)
    if field.value is None:
        return f"|{field.key}="
    return f"|{field.key}= {field.value.value}"


def _render_item(item: ArrayItemNode) -> str:
    if item.name:
        return f"[{item.name}|{item.value}]"
    return f"[{item.value}]"


def _ast_to_fields(node: WikiNode) -> tuple[Field, ...]:
    fields: list[Field] = []
    f: FieldNode
    scalar: ScalarValueNode
    array: ArrayValueNode
    item: ArrayItemNode
    items: list[Item]
    for f in node.fields:
        if f.value is None:
            fields.append(Field(key=f.key))
        elif isinstance(f.value, ScalarValueNode):
            scalar = f.value
            fields.append(Field(key=f.key, value=scalar.value or None))
        else:
            array = f.value
            items = []
            for item in array.items:
                items.append(Item(key=item.name, value=item.value))
            fields.append(Field(key=f.key, value=tuple(items)))
    return tuple(fields)


def parse_ast(s: str) -> WikiNode:
    start: cython.Py_ssize_t = 0
    line_offset: cython.Py_ssize_t = 1
    c: str
    while start < len(s):
        c = s[start]
        if c == "\n":
            line_offset += 1
            start += 1
        elif c == "\r" and start + 1 < len(s) and s[start + 1] == "\n":
            line_offset += 1
            start += 2
        elif c in " \t":
            start += 1
        else:
            break

    if start == len(s):
        return WikiNode(Span(0, len(s)), s, (), None, ())

    if not s.startswith(prefix, start):
        raise GlobalPrefixError

    stripped_end: cython.Py_ssize_t = len(s.rstrip())
    if stripped_end < 2 or not s.startswith(suffix, stripped_end - 2):
        raise GlobalSuffixError

    lines = _split_lines(s, start, stripped_end)

    n: cython.Py_ssize_t = len(lines)
    first_text: str
    first_start: cython.Py_ssize_t
    first_end: cython.Py_ssize_t
    first_eol: str | None
    first_text, first_start, first_end, first_eol = lines[0]

    prefix_node = PrefixNode(Span(first_start, first_start + len(prefix)), prefix)

    if first_text.endswith(suffix):
        type_raw = first_text[len(prefix) : -len(suffix)]
    else:
        type_raw = first_text[len(prefix) :]
    type_name = type_raw.strip()
    type_node = TypeNode(
        Span(first_start + len(prefix), first_start + len(prefix) + len(type_raw)),
        type_raw,
        type_name,
    )

    children: list[Node] = [prefix_node, type_node]
    fields: list[FieldNode] = []

    if n == 1:
        children.append(SuffixNode(Span(first_end - 2, first_end), suffix))
    else:
        if first_eol is not None:
            children.append(
                EolNode(Span(first_end, first_end + len(first_eol)), first_eol)
            )

        in_array: cython.bint = False
        array_key: str = ""
        array_key_span = Span(0, 0)
        array_value_start: cython.Py_ssize_t = 0
        array_field_start: cython.Py_ssize_t = 0
        array_items: list[ArrayItemNode] = []
        array_children: list[Node] = []

        idx: cython.Py_ssize_t
        line_text: str
        line_start: cython.Py_ssize_t
        line_end: cython.Py_ssize_t
        line_eol: str | None
        lino: cython.Py_ssize_t
        lstripped: str
        lstrip_len: cython.Py_ssize_t
        stripped_line: str
        for idx in range(1, n - 1):
            line_text, line_start, line_end, line_eol = lines[idx]
            lino = line_offset + idx

            lstripped = line_text.lstrip()
            lstrip_len = len(line_text) - len(lstripped)
            stripped_line = lstripped.rstrip()
            if not stripped_line:
                if line_eol is not None:
                    eol_node = EolNode(
                        Span(line_end, line_end + len(line_eol)), line_eol
                    )
                    (array_children if in_array else children).append(eol_node)
                continue

            if stripped_line[0] == "|":
                if in_array:
                    raise ArrayNoCloseError(lino, stripped_line)

                eq: cython.Py_ssize_t = line_text.find("=", lstrip_len + 1)
                if eq == -1:
                    raise ExpectingSignEqualError(lino, stripped_line)

                key_raw: str = line_text[lstrip_len + 1 : eq]
                key_lstripped: str = key_raw.lstrip()
                key: str = key_lstripped.rstrip()
                key_base: cython.Py_ssize_t = line_start + lstrip_len + 1
                key_start: cython.Py_ssize_t
                key_start = (
                    key_base
                    if not key
                    else key_base + len(key_raw) - len(key_lstripped)
                )
                key_span = Span(key_start, key_start + len(key))

                value_raw: str = line_text[eq + 1 : line_end]
                value_lstripped: str = value_raw.lstrip()
                value: str = value_lstripped.rstrip()
                value_base: cython.Py_ssize_t = line_start + eq + 1
                value_start: cython.Py_ssize_t
                value_start = (
                    value_base
                    if not value
                    else value_base + len(value_raw) - len(value_lstripped)
                )

                if value == "{":
                    in_array = True
                    array_key = key
                    array_key_span = key_span
                    array_value_start = value_start
                    array_field_start = line_start
                    array_items = []
                    array_children = []
                    if line_eol is not None:
                        array_children.append(
                            EolNode(Span(line_end, line_end + len(line_eol)), line_eol)
                        )
                    continue

                field_node = FieldNode(
                    Span(line_start, line_end),
                    line_text,
                    key,
                    key_span,
                    ScalarValueNode(
                        Span(value_start, value_start + len(value)), value, value
                    ),
                )
                fields.append(field_node)
                children.append(field_node)
                if line_eol is not None:
                    children.append(
                        EolNode(Span(line_end, line_end + len(line_eol)), line_eol)
                    )
                continue

            if not in_array:
                raise ExpectingNewFieldError(lino, stripped_line)

            if stripped_line == "}":
                in_array = False
                rbrace_start: cython.Py_ssize_t = line_start + lstrip_len
                value_node = ArrayValueNode(
                    Span(array_value_start, rbrace_start + 1),
                    s[array_value_start : rbrace_start + 1],
                    tuple(array_children),
                    tuple(array_items),
                )
                field_node = FieldNode(
                    Span(array_field_start, line_end),
                    s[array_field_start:line_end],
                    array_key,
                    array_key_span,
                    value_node,
                )
                fields.append(field_node)
                children.append(field_node)
                if line_eol is not None:
                    children.append(
                        EolNode(Span(line_end, line_end + len(line_eol)), line_eol)
                    )
                continue

            if stripped_line[0] != "[" or stripped_line[-1] != "]":
                raise InvalidArrayItemError(lino, stripped_line)

            inner: str = stripped_line[1:-1]
            name_raw: str
            sep: str
            item_value_raw: str
            name: str
            item_value: str
            name_raw, sep, item_value_raw = inner.partition("|")
            if sep:
                name = name_raw.strip()
                item_value = item_value_raw.strip()
            else:
                name = ""
                item_value = inner.strip()

            item_node = ArrayItemNode(
                Span(line_start, line_end), line_text, name, item_value
            )
            array_items.append(item_node)
            array_children.append(item_node)
            if line_eol is not None:
                array_children.append(
                    EolNode(Span(line_end, line_end + len(line_eol)), line_eol)
                )

        if in_array:
            raise ArrayNoCloseError(n - 1 + line_offset, lines[-2][0])

        suffix_line_text, suffix_line_start, suffix_line_end, _ = lines[-1]
        children.append(
            SuffixNode(Span(suffix_line_start, suffix_line_end), suffix_line_text)
        )

    after: cython.Py_ssize_t = stripped_end
    if s.startswith("\r\n", after):
        children.append(EolNode(Span(after, after + 2), "\r\n"))
        after += 2
    elif after < len(s) and s[after] == "\n":
        children.append(EolNode(Span(after, after + 1), "\n"))
        after += 1

    if after < len(s):
        children.append(TrailingNode(Span(after, len(s)), s[after:]))

    if start > 0:
        children.insert(0, LeadingNode(Span(0, start), s[:start]))

    return WikiNode(Span(0, len(s)), s, tuple(children), type_name, tuple(fields))


def _split_lines(
    s: str, start: cython.Py_ssize_t, end: cython.Py_ssize_t
) -> list[tuple[str, int, int, str | None]]:
    lines: list[tuple[str, int, int, str | None]] = []
    if start >= end:
        return lines
    parts: list[str] = s[start:end].split("\n")
    nparts: cython.Py_ssize_t = len(parts)
    i: cython.Py_ssize_t
    part: str
    plen: cython.Py_ssize_t
    pos: cython.Py_ssize_t = start
    last: cython.Py_ssize_t = nparts - 1
    for i in range(nparts):
        part = parts[i]
        plen = len(part)
        if i == last:
            lines.append((part, pos, end, None))
        elif plen > 0 and part[plen - 1] == "\r":
            lines.append((part[: plen - 1], pos, pos + plen - 1, "\r\n"))
            pos += plen + 1
        else:
            lines.append((part, pos, pos + plen, "\n"))
            pos += plen + 1
    return lines
