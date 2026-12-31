"""Leaves out what the server never uses.

Rattle's packages also hold rules for the game on one computer and readers for columns that nobody asks for. A definition
stays if a hand-written file or another one that stays names it. Names are compared as text, so a few stay without need.
If something were missing, the compiler would say so.
"""

import re

# A definition with its comments and attributes. It ends where the next one begins.
HEAD = re.compile(r"(?:pub |priv |linear |shareable |view )*(fn|struct|enum|const|type|trait|service|layer|impl)\b(?:<[^>]*>)? ?([\w.#]*)(?:.*? for ([\w.#]+))?")
# Two dots begin the end of a range or the rest of a struct.
PATH = re.compile(r"(?:(?<=\.\.)|(?<![\w.#]))[A-Za-z_][\w#]*(?:\.[A-Za-z_][\w#]*)*")
METHOD = re.compile(r"\.([a-z_][\w#]*)")


class Piece:
    def __init__(self, space, lines):
        self.space = space
        text = "\n".join(lines)
        self.text = text.strip("\n")
        # Whether an empty line follows.
        self.gap = text.endswith("\n")
        head = next(m for m in map(HEAD.match, lines) if m)
        kind, name, target = head.groups()
        # An implementation of a trait belongs to its type.
        self.name = self.full(target if kind == "impl" else name)
        self.owner = self.method = None
        if kind == "impl":
            self.owner, self.name = self.name, None
        elif kind in ("fn", "const"):
            before, _, last = self.name.rpartition(".")
            if before.rpartition(".")[2][:1].isupper():
                self.owner, self.method = before, last if kind == "fn" else None

    def full(self, name):
        return name if name.startswith("realm.") else f"{self.space}.{name}"


def pieces(space, text):
    out, lines, complete, quoted = [], [], False, False
    for line in text.split("\n"):
        starts = not quoted and re.match("[a-z@/]", line) is not None
        quoted ^= line.count('"""') % 2 == 1
        if starts and complete:
            out.append(Piece(space, lines))
            lines, complete = [], False
        # Comments and attributes stand before the line that they belong to.
        complete = complete or starts and HEAD.match(line) is not None
        lines.append(line)
    return out + ([Piece(space, lines)] if complete else [])


def names(space, text):
    """What this text may name: definitions by their full names, and methods."""
    text = re.sub(r"^\s*//.*$", "", text, flags=re.M)
    found = set()
    for path in set(PATH.findall(text)):
        parts = path.split(".")
        for i in range(1, len(parts) + 1):
            name = ".".join(parts[:i])
            found.add(name if name.startswith("realm.") else f"{space}.{name}")
    return found, set(METHOD.findall(text))


def reached(every, start):
    """The pieces that these texts need, given as (namespace, text)."""
    carried = {p.name for p in every}
    kept, known, called, new = set(), set(), set(), list(start)
    while new:
        for space, text in new:
            found, methods = names(space, text)
            known |= found
            called |= methods
        more = {p for p in every if p not in kept and (
            p.name in known or p.name is None and p.owner in known
            or p.method in called and (p.owner in known or p.owner not in carried))}
        kept |= more
        new = [(p.space, p.text) for p in more]
    return kept


def together(some, kept):
    """A text of those pieces that stay."""
    text, gap = [], False
    for p in some:
        if p in kept:
            text += ([""] if gap and text else []) + [p.text]
            gap = False
        gap = gap or p.gap
    return "\n".join(text) + "\n" if text else ""


def used(texts, ours):
    """The texts without what nobody uses, and how many lines that saves. `ours` has the hand-written files as (namespace, text)."""
    parts = {space: pieces(space, text) for space, text in texts.items()}
    every = [p for some in parts.values() for p in some]
    kept = reached(every, ours)
    out = {space: text for space, some in parts.items() if (text := together(some, kept))}
    return out, sum(p.text.count("\n") + 1 for p in every if p not in kept)
