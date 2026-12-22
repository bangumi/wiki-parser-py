# cython: freethreading_compatible=True
from __future__ import annotations

import dataclasses
from cython.dataclasses import dataclass

prefix = "{{Infobox"
suffix = "}}"


@dataclass(frozen=True)
cdef class Span:
    cdef readonly Py_ssize_t start
    cdef readonly Py_ssize_t end


@dataclass(frozen=True, kw_only=True)
cdef class Item:
    cdef readonly str key
    cdef readonly str value

    def __init__(self, *, str key="", str value=""):
        self.key = key
        self.value = value


@dataclass(frozen=True, kw_only=True)
cdef class Field:
    cdef readonly str key
    cdef readonly object value

    def __init__(self, *, str key, object value=None):
        self.key = key
        self.value = value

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


@dataclass(frozen=True)
cdef class Node:
    cdef readonly Span span
    cdef readonly str text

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


@dataclass(frozen=True)
cdef class WikiNode(Node):
    """Root node, text holds the whole input."""

    cdef readonly tuple children
    cdef readonly object type
    cdef readonly tuple fields


@dataclass(frozen=True)
cdef class PrefixNode(Node):
    """The ``{{Infobox`` prefix."""


@dataclass(frozen=True)
cdef class TypeNode(Node):
    cdef readonly str name


@dataclass(frozen=True)
cdef class EolNode(Node):
    """A single newline, ``text`` keeps the original form (``\\n`` or ``\\r\\n``)."""


@dataclass(frozen=True)
cdef class FieldNode(Node):
    cdef readonly str key
    cdef readonly Span key_span
    cdef readonly object value


@dataclass(frozen=True)
cdef class ScalarValueNode(Node):
    cdef readonly str value


@dataclass(frozen=True)
cdef class ArrayValueNode(Node):
    cdef readonly tuple children
    cdef readonly tuple items


@dataclass(frozen=True)
cdef class ArrayItemNode(Node):
    cdef readonly str name
    cdef readonly str value


@dataclass(frozen=True)
cdef class SuffixNode(Node):
    """The trailing ``}}``."""


@dataclass(frozen=True)
cdef class LeadingNode(Node):
    """Whitespace before the prefix."""


@dataclass(frozen=True)
cdef class TrailingNode(Node):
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


def _ast_to_fields(WikiNode node):
    cdef list fields = []
    cdef FieldNode f
    cdef ScalarValueNode scalar
    cdef ArrayValueNode array
    cdef ArrayItemNode item
    cdef list items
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


def parse_ast(str s) -> WikiNode:
    cdef Py_ssize_t start = 0
    cdef Py_ssize_t line_offset = 1
    cdef str c
    cdef Py_ssize_t stripped_end
    cdef list lines
    cdef Py_ssize_t n
    cdef str first_text
    cdef Py_ssize_t first_start
    cdef Py_ssize_t first_end
    cdef object first_eol
    cdef PrefixNode prefix_node
    cdef str type_raw
    cdef str type_name
    cdef TypeNode type_node
    cdef list children
    cdef list fields
    cdef bint in_array
    cdef str array_key
    cdef Span array_key_span
    cdef Py_ssize_t array_value_start
    cdef Py_ssize_t array_field_start
    cdef list array_items
    cdef list array_children
    cdef Py_ssize_t idx
    cdef str line_text
    cdef Py_ssize_t line_start
    cdef Py_ssize_t line_end
    cdef object line_eol
    cdef Py_ssize_t lino
    cdef str lstripped
    cdef Py_ssize_t lstrip_len
    cdef str stripped_line
    cdef EolNode eol_node
    cdef Py_ssize_t eq
    cdef str key_raw
    cdef str key_lstripped
    cdef str key
    cdef Py_ssize_t key_base
    cdef Py_ssize_t key_start
    cdef Span key_span
    cdef str value_raw
    cdef str value_lstripped
    cdef str value
    cdef Py_ssize_t value_base
    cdef Py_ssize_t value_start
    cdef FieldNode field_node
    cdef Py_ssize_t rbrace_start
    cdef ArrayValueNode value_node
    cdef str inner
    cdef str name_raw
    cdef str sep
    cdef str item_value_raw
    cdef str name
    cdef str item_value
    cdef ArrayItemNode item_node
    cdef str suffix_line_text
    cdef Py_ssize_t suffix_line_start
    cdef Py_ssize_t suffix_line_end
    cdef Py_ssize_t after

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

    stripped_end = len(s.rstrip())
    if stripped_end < 2 or not s.startswith(suffix, stripped_end - 2):
        raise GlobalSuffixError

    lines = _split_lines(s, start, stripped_end)

    n = len(lines)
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

    children = [prefix_node, type_node]
    fields = []

    if n == 1:
        children.append(SuffixNode(Span(first_end - 2, first_end), suffix))
    else:
        if first_eol is not None:
            children.append(
                EolNode(Span(first_end, first_end + len(first_eol)), first_eol)
            )

        in_array = False
        array_key = ""
        array_key_span = Span(0, 0)
        array_value_start = 0
        array_field_start = 0
        array_items = []
        array_children = []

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

                eq = line_text.find("=", lstrip_len + 1)
                if eq == -1:
                    raise ExpectingSignEqualError(lino, stripped_line)

                key_raw = line_text[lstrip_len + 1 : eq]
                key_lstripped = key_raw.lstrip()
                key = key_lstripped.rstrip()
                key_base = line_start + lstrip_len + 1
                key_start = (
                    key_base
                    if not key
                    else key_base + len(key_raw) - len(key_lstripped)
                )
                key_span = Span(key_start, key_start + len(key))

                value_raw = line_text[eq + 1 : line_end]
                value_lstripped = value_raw.lstrip()
                value = value_lstripped.rstrip()
                value_base = line_start + eq + 1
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
                rbrace_start = line_start + lstrip_len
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

            inner = stripped_line[1:-1]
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

    after = stripped_end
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


cdef list _split_lines(str s, Py_ssize_t start, Py_ssize_t end):
    cdef list lines = []
    cdef list parts
    cdef Py_ssize_t nparts
    cdef Py_ssize_t i
    cdef str part
    cdef Py_ssize_t plen
    cdef Py_ssize_t pos = start
    cdef Py_ssize_t last
    if start >= end:
        return lines
    parts = s[start:end].split("\n")
    nparts = len(parts)
    last = nparts - 1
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
