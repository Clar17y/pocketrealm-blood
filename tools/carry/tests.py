"""Rattle's own tests, carried over like the rules. They ask whether the translated rules still give the same results.

A test stays out if it needs what isn't here: a rule that only the game on one computer uses, the insides of a part that
is written by hand, or connections of its own.
"""

import copy
import re

from infer import infer_item, infer_module
from spell import ROOT
from used import PATH, pieces, reached, together

TEST = re.compile(r"^fn ([\w#]+)\(\)(?: -> [^\n{]*?)?(?:\s+needs \{([^}]*)\})?(?:\s+fails \{[^}]*\})? \{", re.M)
# Services that have no layer `Live`, or a better one for tests.
LAYERS = {"std.sys.Stdio": "std.sys.Stdio.Null", ROOT + ".link.Redis": ROOT + ".link.Redis.Absent", ROOT + ".memory.Memory": ROOT + ".memory.Memory"}
# Who needs one of these talks to a real database or website.
OUTSIDE = {ROOT + ".sql.Database", ROOT + ".door.System", ROOT + ".door.Bell", "std.sys.Net", "std.sys.Poll"}


def is_test(item):
    return item.k == "fn" and "test" in item.attrs


def test_modules(world, prog, mods, by_hand):
    """The modules with tests for these ones, and what has no translation as (module, item, why)."""
    out = [m for m in prog.modules if m.pkg.name not in ("std", "online") and (m.tests or "tests" in m.path) and not by_hand(m)
           and not getattr(m.pkg, "missing", False)]
    for m in mods:
        # Some tests stand among the rules.
        own = [x for x in m.items if is_test(x)]
        if own:
            m.items = [x for x in m.items if not is_test(x)]
            twin = copy.copy(m)
            twin.items, twin.impls = own, []
            out.append(twin)
    bad = []
    for m in out:
        good = []
        for item in m.items:
            before = len(world.errors)
            try:
                infer_item(world, m, item)
            except (AttributeError, IndexError, KeyError, TypeError, ValueError) as e:
                bad.append((m, item, f"{type(e).__name__} {e}"))
                continue
            if len(world.errors) == before:
                good.append(item)
            else:
                bad.append((m, item, str(world.errors[before][3])))
        m.items = []
        infer_module(world, m)
        m.items = good
    return out, bad


def place(space):
    """`realm.arena.tests` stands beside `realm.arena`, in `arena_tests.blood`."""
    parts = [x.replace("r#", "") for x in space.split(".")[1:] if x != "tests"]
    return "/".join(parts).removesuffix("_tests") + "_tests.blood"


def indented(body):
    out, quoted = [], False
    for line in body.split("\n"):
        out.append("    " + line if line and not quoted else line)
        quoted ^= line.count('"""') % 2 == 1
    return "\n".join(out)


def services(text):
    found = TEST.search(text)
    return [x.strip() for x in (found.group(2) or "").split(",") if x.strip()] if found else []


def as_test(text):
    """A function without parameters as a test, with what it needs."""
    head = TEST.search(text)
    needs = services(text)
    body = text[head.end():text.rindex("}")]
    if needs:
        if "\n" not in body:
            body = f"\n    {body.strip()}\n"
        body = f"\n    provide {{ {', '.join(LAYERS.get(x) or x + '.Live' for x in needs)} }} {{{indented(body)}    }}\n"
    return f'{text[:head.start()]}test "{head.group(1).replace("r#", "").replace("_", " ")}" {{{body}}}'


class Choice:
    """Which tests can run here. `texts` holds the test modules, `tests` the full names of the tests, `rules` every translated
    module, `ours` the hand-written files as (namespace, text), `calls` what each function calls, `lost` the names of what
    has no translation, with the reason, and `helpers` the namespaces that Rattle has only for its tests."""

    # A test may bring along so many lines of rules that the server itself leaves out. More would be a test of those.
    MOST = 50

    def __init__(self, texts, tests, rules, ours, calls, lost, helpers=()):
        self.parts = {space: pieces(space, text) for space, text in texts.items()}
        self.spare = {space: pieces(space, text) for space, text in rules.items()}
        kept = reached([p for some in self.spare.values() for p in some], ours)
        self.here = {p.name or p.owner for p in kept} | {p.name or p.owner for space, text in ours for p in pieces(space, text)}
        self.tests, self.calls, self.lost, self.helpers = tests, calls, lost, helpers
        # Everything that a test may bring along, by its name.
        self.more = {}
        for groups in (self.parts, self.spare):
            for p in (p for some in groups.values() for p in some if p not in kept):
                self.more.setdefault(p.name or p.owner, []).append(p)

    def named(self, p):
        """The full names of ours that this definition uses. Local names may be among them."""
        out = set()
        for path in PATH.findall(re.sub(r"//.*", "", p.text)) + [x for x in self.calls.get(p.name, ()) if x.startswith(ROOT + ".")]:
            words = path.split(".")
            names = [".".join(words[:i]) for i in range(1, len(words) + 1)]
            if path == ROOT:
                # A field has this name too.
                continue
            if words[0] == ROOT:
                # What follows a known name is a field, or a method that Blood writes itself.
                known = [x for x in names if x in self.here or x in self.more or x in self.lost]
                out.add(known[-1] if known else path)
            else:
                out |= {x for x in (f"{p.space}.{n}" for n in names) if x in self.more or x in self.lost}
        return out

    def follow(self, p):
        """What this test needs beside the server, or why it can't run."""
        seen, todo, lines = set(), [p], 0
        while todo:
            p = todo.pop()
            if set(services(p.text)) & OUTSIDE:
                return "needs a database or a website"
            for x in sorted(self.named(p) - seen):
                seen.add(x)
                if x in self.lost and x not in self.here:
                    return f"{x}: {self.lost[x]}"
                if x in self.more:
                    todo += self.more[x]
                    lines += sum(q.text.count("\n") + 1 for q in self.more[x]
                                 if q.space in self.spare and q.space not in self.helpers and q not in self.parts.get(q.space, ()))
                elif x not in self.here and x.rpartition(".")[0] not in self.here:
                    return f"nothing here is {x}"
        if lines > self.MOST:
            return f"needs {lines} lines that the server leaves out"
        return {q for x in seen for q in self.more.get(x, ())}

    def files(self):
        """The files as {name: (namespace, text)}, and why the other tests stay out as {test: why}."""
        good, out = set(), {name: why for name, why in self.lost.items() if name in self.tests}
        for p in (p for some in self.parts.values() for p in some if p.name in self.tests):
            got = self.follow(p)
            if isinstance(got, str):
                out[p.name] = got
            else:
                good |= {p} | got
                p.text = as_test(p.text)
        files = {}
        for space, some in self.parts.items():
            if text := together(some, good):
                name = place(space)
                if name in files:
                    # A module can have tests of its own beside those in its module `tests`.
                    name = name.replace("_tests.blood", "_own_tests.blood")
                files[name] = (space, text)
        for space, some in self.spare.items():
            if text := together(some, good):
                name = place(space).replace("_tests.blood", "_left_out_tests.blood")
                files[name] = (space, "// The server leaves this out, but tests need it.\n\n" + text)
        return files, out
