"""How the names and types of Rattle are spelled in Blood.

References disappear: a value that Rattle borrows is borrowed in a parameter and copied where it is kept. That gives the
same results, because nothing changes a value while it is borrowed. Texts that come from the program itself cost
nothing to copy.
"""

import os
import re

from base import NUMS, Stuck, cat, word
from infer import INTS, Scope, is_adt, short, show, size, strip

ROOT = "realm"
KIT = ROOT + ".carry"

# Rust's cells and locks change behind a shared reference. In Blood they are plain values, and whoever changes them
# borrows them with `mut`. The ones that are filled once hold an Option.
ONCE = {"std OnceLock", "std OnceCell"}
SLOTS = ONCE | {"std Cell", "std RefCell", "std Mutex", "std AtomicBool", "std AtomicU64", "std AtomicUsize", "std AtomicU32"}
ATOMS = {"AtomicBool": "bool", "AtomicU64": "u64", "AtomicUsize": "u64", "AtomicU32": "u32"}

# Packages that are written by hand for Blood, or that Rattle took from elsewhere, and their namespaces.
HOMES = {
    "realm/json": "json", "realm/online/works": "works", "realm/online/base": "sql",
    "realm/online/link": "link", "realm/online/door": "door", "realm/online/https": "https",
    "realm/online/limits/waits": "waits", "realm/online/push": "push", "realm/online/mail": "post",
    "realm/foreign/openrattle/postgres": "sql", "realm/foreign/openrattle/crypto": "crypto", "realm/online/app": "app",
}

# Modules of these packages that are carried over all the same.
CARRIED = {"realm/online/link": ("address", "queue"), "realm/online/door": ("wire",),
           "realm/online/app": ("entry", "log", "chat", "messages", "schedule", "settings")}

# The hand-written modules of these packages keep their own names too.
WHOLE = {"realm/online/app"}

# Packages whose folder has the same name as another one.
OWN_NAMES = {"chamber": "chamber", "discorddesk": "parts.discord.rules"}

# What stands for "something that can …" in Rattle, and for the connection in its different roles.
ROLES = {"Session": ROOT + ".works.Tx", "Rounds": ROOT + ".works.Tx", "Store": ROOT + ".link.Store", "Act": ROOT + ".acts.Act", "ToParam": "Option<str>"}
CONNECTION = {("sql", "Base"), ("works", "Tx"), ("waits", "Desk")}

# Error types that are no structs or enums in Rattle, with the struct that stands for them and its field.
PLAIN_ERRORS = {"str": (KIT + ".Why", "text"), "u16": (KIT + ".Code", "code"), "u32": (KIT + ".Reason", "reason"),
                "u64": (KIT + ".Place", "place")}


# The tables that belong to one server and not to the game. The Rattle server keeps its own in the schema `rattle`.
PRIVATE = re.compile(r"\brattle\.(?=(?:receipts|attempts|cooldowns|room_fights|expedition_fights|roulette_phase|merge_failures|"
                     r"season_board|week_jobs|week_scores|pending_loot)\b)")


def ours(text):
    """A text of the program. Statements ask our own private tables."""
    return PRIVATE.sub("blood.", text)


def namespace(mod):
    """`realm/online/shared/settle` and its module `book` become `realm.shared.settle.book`."""
    d = mod.pkg.dir.replace("\\", "/")
    if mod.pkg.name in OWN_NAMES:
        return ".".join([ROOT, OWN_NAMES[mod.pkg.name]] + [word(x) for x in mod.path[1:]])
    if "/deps/made/" in d:
        parts = d.split("/deps/made/")[1].split("_")
    else:
        d = d.split("/public/", 1)[-1]
        if d in HOMES:
            own = mod.path[1:2] if d in WHOLE or set(mod.path[1:2]) & set(CARRIED.get(d, ())) else []
            return ".".join([ROOT, HOMES[d], *map(word, own)])
        parts = d.split("/")
    parts = [x for x in parts if x]
    if parts and parts[0] == "realm":
        parts = parts[1:]
    if len(parts) > 1 and parts[0] == "online" and parts[1] in ("parts", "shared", "rows", "app", "push"):
        parts = parts[1:]
    if not parts:
        parts = [mod.pkg.name]
    return ".".join([ROOT] + [word(x) for x in parts + list(mod.path[1:])])


class Speller:
    """Types and names, seen from one namespace."""

    def __init__(self, world):
        self.w = world
        self.spaces = {}
        self.copies = {}
        self.here = None

    # -- names ----------------------------------------------------------------

    def space(self, mod):
        got = self.spaces.get(mod)
        if got is None:
            got = self.spaces[mod] = namespace(mod)
        return got

    def name(self, d):
        """A type, constant or function."""
        s = self.space(d.mod)
        n = word(d.name)
        return n if s == self.here else f"{s}.{n}"

    def camel(self, name):
        """The name of a variant. Some of Rattle's begin with a small letter."""
        if name[0].isupper():
            return word(name)
        return "".join(x[:1].upper() + x[1:] for x in name.replace("r#", "").split("_"))

    def variant_name(self, d):
        return self.camel(d.name)

    # -- properties of types ----------------------------------------------------

    def derives(self, d, what):
        return any(a.startswith("derive(") and what in [x.strip().split("::")[-1] for x in a[7:-1].split(",")] for a in getattr(d.node, "attrs", None) or [])

    def rust_copy(self, t):
        """Whether Rattle may use the value again after giving it away."""
        t = short(t)
        if t.k == "prim":
            return t.d != "str"
        if t.k == "ref":
            return not t.d
        if t.k == "tup":
            return all(self.rust_copy(x) for x in t.a)
        if t.k == "array" or t.k == "dyn" and t.a:
            return self.rust_copy(t.a[0])
        if t.k == "adt":
            if t.d.name in ("Option", "Result", "Ordering", "Instant", "Duration", "Int", "Float") and t.d.mod.pkg.name == "std":
                return all(self.rust_copy(x) for x in t.a)
            return self.derives(t.d, "Copy")
        return t.k in ("never", "fn", "var")

    def blood_copy(self, t):
        """Whether Blood copies the value by itself."""
        t = strip(t)
        if t.k == "prim":
            return t.d != "str"
        if t.k in ("tup", "array") or t.k == "dyn" and t.a:
            return all(self.blood_copy(x) for x in t.a)
        if t.k == "adt":
            if cat(t) in ("opt", "ordering") or cat(t) in SLOTS or t.d.name == "Box":
                return all(self.blood_copy(x) for x in t.a)
            if t.d.mod.pkg.name == "std":
                return t.d.name in ("Instant", "Duration")
            if t.d in self.copies:
                return self.copies[t.d]
            self.copies[t.d] = False
            ok = self.derives(t.d, "Copy") and not t.a
            if ok:
                sc = Scope(t.d.mod, {}, t)
                if t.d.k == "struct":
                    inner = [f.ty for f in t.d.node.fields]
                else:
                    inner = [x for v in t.d.node.variants for x in (v.items or [])] + [f.ty for v in t.d.node.variants for f in (v.fields or [])]
                ok = all(self.blood_copy(self.w.ty(x, sc)) for x in inner)
            self.copies[t.d] = ok
            return ok
        return t.k in ("never", "fn")

    # -- types --------------------------------------------------------------------

    def args(self, t):
        return "<" + ", ".join(self.ty(x) for x in t.a) + ">" if t.a else ""

    def size(self, t):
        """The number of items of an array type."""
        n = size(strip(t).d)
        return self.number_of.get(n, n)

    def ty(self, t, param=False):
        """The type in Blood. A slice stays one only as a parameter."""
        t = strip(t)
        k = t.k
        if k == "prim":
            if t.d == "u128":
                # An address. Nothing that is carried over calculates with one.
                return KIT + ".Wide"
            if t.d == "i128":
                raise Stuck(None, "128-bit numbers")
            return "std.text.Char" if t.d == "char" else NUMS.get(t.d, t.d)
        if k == "tup":
            return "()" if not t.a else "(" + ", ".join(self.ty(x) for x in t.a) + ")"
        if k == "slice":
            return f"[{self.ty(t.a[0])}]" if param else f"Vec<{self.ty(t.a[0])}>"
        if k == "array":
            n = self.size(t)
            if not isinstance(n, int):
                raise Stuck(None, f"array of unknown size {n}")
            return f"[{self.ty(t.a[0])}; {n}]"
        if k == "param":
            return t.d
        if k == "never":
            return "()"
        if k == "range":
            return f"({self.ty(t.a[0])}, {self.ty(t.a[0])})"
        if k == "dyn":
            if t.a:
                return self.ty(t.a[0], param)
            for d in t.d:
                if d.name in ROLES:
                    return ROLES[d.name]
        if k == "fn":
            return "fn(" + ", ".join(self.conv(x) + self.ty(x, True) for x in t.a[:-1]) + ") -> " + self.ty(t.a[-1])
        if k == "adt":
            c = cat(t)
            if c == "str":
                return "str"
            if c == "opt" and self.is_connection(t):
                return ROLES["Session"]
            if c in ("opt", "vec"):
                return ("Option" if c == "opt" else "Vec") + self.args(t)
            if c == "res":
                return f"Result<{self.ty(t.a[0])}, {self.error(t.a[1])[0]}>"
            if c == "map":
                return f"{KIT}.TreeMap{self.args(t)}"
            if c == "set":
                return f"{KIT}.TreeSet{self.args(t)}"
            if c == "deque":
                return "std.VecDeque" + self.args(t)
            if c == "iter":
                return f"{KIT}.Walk{self.args(t)}"
            if c == "ordering":
                return "Ordering"
            if c.startswith("std "):
                n = t.d.name
                if n in ("Box", "Cow"):
                    return self.ty(t.a[0])
                if n == "Arc" and cat(t.a[0]) not in SLOTS and strip(t.a[0]).k != "fn":
                    return self.ty(t.a[0])
                if c in ONCE:
                    return f"Option<{self.ty(t.a[0])}>"
                if c in SLOTS:
                    return ATOMS.get(n) or self.ty(t.a[0])
                if n == "Instant":
                    return KIT + ".Instant"
                if n == "Duration":
                    return KIT + ".Span"
                raise Stuck(None, f"type {show(t)}")
            if (self.space(t.d.mod)[len(ROOT) + 1:], t.d.name) in CONNECTION:
                return ROLES["Session"]
            return self.name(t.d) + self.args(t)
        raise Stuck(None, f"type {show(t)}")

    def conv(self, t):
        """How a parameter of this type is passed: `mut `, `move ` or borrowed."""
        s = short(t)
        if s.k == "ref":
            return "mut " if s.d else ""
        return "" if self.rust_copy(s) else "move "

    def error(self, t):
        """The failure type for an error type, and the field that holds the error if it had to be wrapped."""
        s = strip(t)
        c = cat(s)
        key = "str" if c == "str" else NUMS.get(s.d, s.d) if s.k == "prim" else None
        if key is not None:
            if key not in PLAIN_ERRORS:
                raise Stuck(None, f"error type {show(t)}")
            return PLAIN_ERRORS[key]
        if s.k == "adt" and s.d.name == "Trouble" and self.space(s.d.mod) == ROOT + ".sql":
            # A statement fails in one way only.
            return ROOT + ".works.Fault", None
        if s.k == "adt" and s.d.mod.pkg.name != "std":
            return self.ty(s), None
        if s.k == "adt" and s.d.name in ("ParseError", "Utf8Error", "FmtError"):
            return KIT + ".Unreadable", None
        raise Stuck(None, f"error type {show(t)}")

    def path_of(self, t):
        """The name in front of the methods and variants of a type."""
        t = strip(t)
        if t.k == "adt" and t.d.mod.pkg.name != "std":
            if (self.space(t.d.mod)[len(ROOT) + 1:], t.d.name) in CONNECTION:
                return ROLES["Session"]
            return self.name(t.d)
        if t.k == "dyn":
            for d in t.d:
                if d.name in ROLES and d.name != "ToParam":
                    return ROLES[d.name]
        if t.k == "prim":
            return "std." + NUMS.get(t.d, t.d)
        if cat(t) == "opt":
            return "Option"
        if cat(t) == "ordering":
            return "Ordering"
        raise Stuck(None, f"methods of {show(t)}")


def file_of(space):
    """Where a namespace is kept below the source folder."""
    parts = space.split(".")[1:]
    return os.path.join(*[x.replace("r#", "") for x in parts]) + ".blood"


__all__ = ["Speller", "namespace", "file_of", "ours", "KIT", "ROOT", "INTS", "is_adt"]
