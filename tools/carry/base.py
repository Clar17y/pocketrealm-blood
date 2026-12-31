"""What the writers of Blood code share: pieces of text with their meaning, layout, and names."""

import re

from infer import INTS, short, show, strip
from syntax import Node

# Blood's own words. A name like these is written with `r#` in front.
WORDS = set(
    "_ namespace priv fn struct enum const test requires ensures view mut move let if else match loop for recur "
    "continue while return break region self true false assert fail try provide scope fork all race quote race_ok "
    "with_timeout dyn buf simd is as in where from needs fails catch extern service layer bundle default trait impl "
    "type linear defer copy errdefer shareable pub prop".split()
)

# Names that every Blood file knows without a path. Locals must not hide the lower-case ones.
KNOWN = {"Vec", "Box", "Option", "Result", "Map", "Set", "Ordering", "NotFound", "Eq", "Copy", "Shared", "Mutex", "Atomic",
         "realm", "std", "pg", "redis", "tls", "crypto"}

NUMS = {"usize": "u64", "isize": "i64"}


def is_param(t):
    """Whether a type is `&dyn ToParam`."""
    t = strip(t)
    return t.k == "dyn" and [d.name for d in t.d] == ["ToParam"]


class Stuck(Exception):
    """Something that has to be written by hand."""

    def __init__(self, node, why):
        super().__init__(why)
        self.node, self.why = node, why


class Hidden(Exception):
    """A pattern gives a name that hides another one which is still needed."""

    def __init__(self, p, name):
        super().__init__(name)
        self.p, self.name = p, name


class V:
    """A piece of Blood text and what may be done with it.

    `how` says who holds the value:
    lent  a place that belongs to someone else: owning it takes a copy
    mine  a place that may be moved from
    mut   a place that may be changed
    temp  a fresh value
    view  a fresh Option around a view
    fail  a call that gives the value or fails, still without its `?`
    held  a stored Result
    never does not come back

    `seen` marks what Blood knows as a `view`: a lent value that did not come from a name or a field,
    or a call that gives such an Option.
    """

    __slots__ = ("t", "how", "ty", "p", "parts", "bare", "loose", "seen")

    def __init__(self, t, how, ty, p=20, parts=None, bare=False, loose=False, seen=False):
        self.t, self.how, self.ty, self.p, self.parts = t, how, ty, p, parts
        # A literal or the like, which takes its type from where it stands.
        self.bare = bare
        # The text can fail by itself, inside.
        self.loose = loose
        self.seen = seen

    def __repr__(self):
        return f"<{self.how} {self.t!r}: {show(self.ty) if self.ty is not None else '?'}>"


class Apart(Exception):
    """A call changes two parts of a loop's item. Blood allows that only for an item with a number."""

    def __init__(self, p):
        super().__init__("two parts of one item")
        self.p = p


class Lent(Exception):
    """A view was found with the help of something that is given away while the view is still in use. In Blood such a
    view counts as one of both, so it has to be a copy."""

    def __init__(self, p):
        super().__init__("a view of something that is given away")
        self.p = p


class Early(Exception):
    """A value is used while a part of it is taken out. The part has to be back in its place before that statement."""

    def __init__(self, at, place):
        super().__init__(f"{place} is used while a part of it is taken out")
        self.at, self.place = at, place


# A variant whose owner may be left out where the type is known.
OPEN, SHUT = "\ue000", "\ue001"
# Behind a `?` that asks something stored. No `try` around it can catch that failure.
STORED = "\ue400"
OWNER = re.compile(OPEN + "([^" + SHUT + "]*)" + SHUT)


def variant(owner, name):
    return f"{OPEN}{owner}{SHUT}.{name}"


def brief(text):
    return OWNER.sub("", text)


def text_end(text, i):
    """The place behind the text literal that begins at i, with the values inside it."""
    i += 1
    while i < len(text) and text[i] != '"':
        if text[i] == "\\":
            i += 1
        elif text.startswith("$$", i):
            i += 1
        elif text.startswith("${", i):
            depth = 1
            i += 2
            while i < len(text) and depth:
                if text[i] == '"':
                    i = text_end(text, i) - 1
                elif text[i] in "{}":
                    depth += 1 if text[i] == "{" else -1
                i += 1
            continue
        i += 1
    return i + 1


def closed(text, i):
    """The place behind the bracket that opens at i."""
    depth = 0
    while i < len(text):
        if text[i] == '"':
            i = text_end(text, i)
            continue
        depth += (text[i] in "([{") - (text[i] in ")]}")
        i += 1
        if not depth:
            break
    return i


def full(text):
    """With the owners of the variants that are the value of the text, for a place that does not know its type.

    That is the text itself or what its branches give. Inside brackets and calls the type is known.
    """
    if OPEN not in text:
        return text
    out, open_, i, first = [], [], 0, True
    while i < len(text):
        c = text[i]
        if c == OPEN:
            j = text.index(SHUT, i)
            if first and all(open_):
                # A pattern stands in the same place, but an arrow follows it.
                k = re.compile(r"\.[\w#]+").match(text, j + 1).end()
                if text.startswith("(", k) or text.startswith(" {", k) and not text.startswith(" {\n", k):
                    k = closed(text, k + (text[k] == " "))
                if not re.match(r"\s*(=>|\||if\b)", text[k:]):
                    out.append(text[i + 1:j])
            first = False
            i = j + 1
            continue
        if c == '"':
            j = text_end(text, i)
            out.append(text[i:j])
            i, first = j, False
            continue
        if c == "'":
            m = re.compile(r"'(\\.[^']*|[^'])'").match(text, i)
            if m:
                out.append(m.group(0))
                i, first = m.end(), False
                continue
        if c in "([{":
            # Curly brackets hold a block, round ones at the start of a value only hold it together.
            open_.append(c == "{" or c == "(" and first)
            first = open_[-1]
        elif c in ")]}":
            open_.pop()
            first = False
        elif c == ",":
            first = True
        elif c == "\n":
            first = True
        elif text.startswith("=> ", i):
            out.append("=> ")
            i, first = i + 3, True
            continue
        elif c != " ":
            first = False
        out.append(c)
        i += 1
    return "".join(out)


def can_fail(text):
    """Whether something in a text can fail that a `try` around it would catch."""
    text = re.sub(r'"(?:\\.|[^"\\$]|\$(?!\{))*"', "", text.replace("?" + STORED, "").replace("??", ""))
    return "?" in text or re.search(r"(?<![\w#.])fail\b", text) is not None


def width(text):
    """The length of the longest line, without the hidden owners."""
    return max(len(x) for x in brief(text).split("\n"))


def indent(text):
    return "\n".join("    " + x if x else x for x in text.split("\n"))


LINE = 112
# A place that can be mentioned twice.
PLAIN = re.compile(r"[\w.#]+(\[[\w.#]+\][\w.#]*)*")


def braces(lines, limit=76):
    lines = [x for x in lines if x is not None]
    if not lines:
        return "{}"
    text = "\n".join(lines)
    if len(lines) == 1 and "\n" not in text and width(text) <= limit and not text.lstrip().startswith("//"):
        return "{ " + text + " }"
    return "{\n" + indent(text) + "\n}"


def group(head, items, close, limit=LINE):
    """`head(a, b, c)`, over several lines when it is long."""
    one = head + ", ".join(items) + close
    if not items:
        return one
    if "\n" not in one:
        if width(one) <= limit:
            return one
    else:
        # One block at the end may stay open on the line.
        first, last = items[:-1], items[-1]
        if not any("\n" in x for x in first) and width(head + ", ".join(first)) <= limit - 20 and last[:1] in "{[(" or len(items) == 1:
            return one
    rows, row = [], ""
    for x in items:
        if "\n" in x or width(x) > limit - 30:
            if row:
                rows.append(row)
            rows.append(x + ",")
            row = ""
            continue
        more = (row + " " if row else "") + x + ","
        if width(more) > limit - 8:
            rows.append(row)
            row = x + ","
        else:
            row = more
    if row:
        rows.append(row)
    return head + "\n" + indent("\n".join(rows)) + "\n" + close


def apart(text):
    """The questions of a text joined by `&&`, as far as they are not inside brackets or texts."""
    out, depth, last, i, inside = [], 0, 0, 0, False
    while i < len(text):
        c = text[i]
        if inside:
            if c == "\\":
                i += 1
            elif c == '"':
                inside = False
        elif c == '"':
            inside = True
        elif c == "'" and re.match(r"'(\\.[^']*|[^'])'", text[i:]):
            i += re.match(r"'(\\.[^']*|[^'])'", text[i:]).end() - 1
        elif c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif depth == 0 and text.startswith(" || ", i):
            return [text]
        elif depth == 0 and text.startswith(" && ", i):
            out.append(text[last:i])
            last = i + 4
            i += 3
        i += 1
    return out + [text[last:]]


def gives_names(pattern):
    """Whether a finished pattern binds anything."""
    t = re.sub(r'"(?:\\.|[^"\\])*"|\'(?:\\.[^\']*|[^\'])\'', "", pattern)
    t = re.sub(r"[\w#]*\.[\w.#]+", "", t)
    t = re.sub(r"\b\w+: ", "", t)
    return re.search(r"\b(?!true\b|false\b)(r#)?[a-z]\w*", t) is not None


def quote(s):
    out = []
    i = 0
    while i < len(s):
        c = s[i]
        if c == "$" and i + 1 < len(s) and (s[i + 1].isalpha() or s[i + 1] in "_{$"):
            out.append("$$")
        elif c == "\\":
            out.append("\\\\")
        elif c == '"':
            out.append('\\"')
        elif c == "\n":
            out.append("\\n")
        elif c == "\r":
            out.append("\\r")
        elif c == "\t":
            out.append("\\t")
        elif c == "\0":
            out.append("\\0")
        elif ord(c) < 32 or ord(c) == 127 or 0xE000 <= ord(c) <= 0xF8FF:
            out.append("\\u{%x}" % ord(c))
        else:
            out.append(c)
        i += 1
    return '"' + "".join(out) + '"'


def word(name):
    return "r#" + name if name in WORDS else name


def notes(node, out):
    """The comments before a node."""
    lines = list(getattr(node, "notes", None) or [])
    while lines and not lines[-1]:
        lines.pop()
    for x in lines:
        x = x.strip()
        if x.startswith("//!"):
            x = "//" + x[3:]
        out.append(x)


def cat(t):
    """The kind of library type, by the methods it has."""
    t = strip(t)
    if t.k == "prim":
        if t.d == "str":
            return "str"
        if t.d in INTS:
            return "int"
        if t.d in ("f32", "f64"):
            return "float"
        return t.d
    if t.k in ("slice", "array"):
        return "vec"
    if t.k == "range":
        return "range"
    if t.k == "tup":
        return "tuple"
    if t.k == "adt" and t.d.mod is not None and t.d.mod.pkg.name in ("std", "alloc", "core"):
        return {
            "String": "str", "Vec": "vec", "Option": "opt", "Result": "res", "Iter": "iter", "Peekable": "iter",
            "BTreeMap": "map", "HashMap": "map", "BTreeSet": "set", "HashSet": "set", "VecDeque": "deque",
            "Ordering": "ordering",
        }.get(t.d.name, "std " + t.d.name)
    if t.k == "adt":
        return "own"
    return t.k


def is_ref(t):
    return short(t).k == "ref"


def is_unit(t):
    t = short(t)
    return t.k == "tup" and not t.a


def is_never(t):
    return short(t).k == "never"


def only_numbers(n):
    """Whether something is calculated from written-out numbers alone."""
    n = peel(n)
    return n.k == "num" or n.k == "unary" and only_numbers(n.e) or n.k == "binary" and only_numbers(n.l) and only_numbers(n.r)


def peel(n):
    """Without the parentheses and references around an expression."""
    while n.k == "ref" or n.k == "unary" and n.op == "*" or n.k == "block" and not n.stmts and n.tail is not None and not getattr(n, "last", None):
        n = n.tail if n.k == "block" else n.e
    return n


def plain(p):
    """Without the references around a pattern."""
    while p is not None and p.k == "pref":
        p = p.p
    return p


def nodes(n):
    """All nodes below one, itself included, with the insides of macros."""
    todo = [n]
    while todo:
        x = todo.pop()
        if isinstance(x, Node):
            yield x
            for _, v in x.parts():
                if isinstance(v, (Node, list, tuple)):
                    todo.append(v)
            e = getattr(x, "expanded", None)
            if e is not None:
                todo.append(e)
            for h in getattr(x, "holes", None) or []:
                if not isinstance(h, str):
                    todo.append(h[0])
        elif isinstance(x, (list, tuple)):
            todo.extend(x)
