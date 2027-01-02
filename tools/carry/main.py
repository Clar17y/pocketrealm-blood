"""Carries Rattle's rules over to Blood.

    python -B tools/carry/main.py [--rattle C:/dev/PocketRealm-Rattle/public] [--out server/src/carried] [NAMESPACE...]
    python -B tools/carry/main.py --tests
    python -B tools/carry/main.py --trials --out OUT/src/carried

Without names every module is written, and files of modules that no longer exist go away. Pieces that need a person are
listed and left out; the files in `by_hand` hold them, one file per namespace. With `--tests` it leaves the rules alone and
writes Rattle's own tests for them. With `--trials` it writes the rules together with the small programs that try single parts of
them against a real database. Those are only for tools/lab/helper.py, which builds a program of its own from them.

It also names every piece of Rattle that has changed and has its Blood version written by hand. After a person has brought that
up to date, `--seen` keeps the present state for the next comparison.
"""

import argparse
import gc
import json
import os
import re
import shutil
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from acts import acts_text, errands_text, find_acts, split  # noqa: E402
from base import Stuck, brief  # noqa: E402
from change import DESK  # noqa: E402
from emit import NEEDS, Writer  # noqa: E402
from infer import World, infer_module  # noqa: E402
from lost import lost  # noqa: E402
from program import Program, read_builds  # noqa: E402
from spell import CARRIED, HOMES, ROOT, file_of, namespace  # noqa: E402
from tests import Choice, is_test, test_modules  # noqa: E402
from used import used  # noqa: E402
import watch  # noqa: E402

NOTE = "// Carried over from the Rattle server by tools/carry. Change the rules there, not here.\n"
HAND = os.path.join(HERE, "by_hand")
SERVER = os.path.join(HERE, "..", "..", "server", "src")
FN = re.compile(r"^(?:pub |priv )*fn ([\w.#]+)", re.M)
KINDS = re.compile(r"^(?:@\S+\s+)*(?:pub |priv )*(?:fn|struct|enum|const|type|trait|(?:shareable )?service|layer) ([\w.#]+)", re.M)
# What else a hand-written file stands for.
PLACE = re.compile(r"^// In place of Rattle's ([^\n]+)\.$", re.M)
CALL = re.compile(r"\brealm\.[\w.#]+(?=\()")
MEMORY = ROOT + ".memory.Memory"
# Statements that Rattle keeps in files of their own, for example those that create the tables which all servers of this
# kind share. Each becomes a constant with the name of its file.
STATEMENTS = "realm/online/app/src/sql"
# What the original writes into its mails, recorded by Rattle. server/src/letters_tests.blood compares ours with it.
LETTERS = "realm/online/mail/letters.json.gz"
# Rattle tries these parts with small programs of their own. How each of them begins is written by hand, in tools/lab/helper.
TRIED = ("rows", "works", "parts/goods", "shared/events", "shared/fighters", "shared/ground", "shared/progress", "shared/settle", "shared/tax")
BEGINNINGS = {"main", "run", "run_phase", "report"}
HELPER = os.path.join(HERE, "..", "lab", "helper")


def by_hand(mod):
    """Whether a module has no translation: Blood's version of it is in `server/src`."""
    home = mod.pkg.dir.replace("\\", "/").split("/public/")[-1]
    return home in HOMES and not set(mod.path[1:2]) & set(CARRIED.get(home, ()))


def is_trial(mod):
    return mod.pkg.dir.replace("\\", "/").endswith("/trials")


def load(rattle, made, label="//realm/online/app:online", tests=(), trials=False):
    builds = read_builds(rattle, made)
    text = [open(os.path.join(HERE, x), encoding="utf8").read() for x in ("std.rt", "outside.rt")]
    prog = Program(*text)
    more = [x for x in builds if x.split(":")[0] in {f"//realm/online/{one}/trials" for one in TRIED}] if trials else []
    assert len(more) == (len(TRIED) if trials else 0), more
    for x in more:
        # The rows are tried through the connection of an action.
        builds[x].deps = sorted({*builds[x].deps, "//realm/online/works:onlineworks"})
    prog.load(builds, [label, *more], tests=tests)
    for m in prog.modules:
        if is_trial(m):
            m.items = [x for x in m.items if x.k != "fn" or x.name not in BEGINNINGS]
    return prog


def modules(prog):
    """What is carried over: everything but tests, hand-written packages and the start of the program."""
    return [m for m in prog.modules if m.pkg.name not in ("std", "online") and not m.tests and "tests" not in m.path and not by_hand(m)
            and not getattr(m.pkg, "missing", False)]


def read(path):
    with open(path, encoding="utf8") as f:
        return f.read()


def hand_text(space):
    path = os.path.join(HAND, space.replace("r#", "") + ".blood")
    return read(path) if os.path.exists(path) else ""


def services_of(space, text):
    """The services that hand-written functions ask for, by their full names."""
    out = {}
    for m in FN.finditer(text):
        head = text[m.start():]
        end = re.search(r"\{(?=\s*\n)|\n\n", re.sub(r"needs \{[^}]*\}|fails \{[^}]*\}", lambda x: "." * len(x.group(0)), head))
        needs = re.search(r"needs \{([^}]*)\}", head[:end.start() if end else len(head)])
        names = [x.strip() for x in needs.group(1).split(",") if x.strip()] if needs else []
        name = m.group(1)
        out[name if name.startswith(ROOT + ".") else f"{space}.{name}"] = {x if "." in x else f"{space}.{x}" for x in names}
    return out


def parameters(text):
    """The parameters of hand-written functions: for each its name and whether the function changes it."""
    out = {}
    for m in FN.finditer(text):
        at = text.index("(", m.end())
        end, depth = at, 0
        while True:
            depth += {"(": 1, ")": -1}.get(text[end], 0)
            end += 1
            if depth == 0:
                break
        params = split(text[at + 1:end - 1])
        out[m.group(1)] = {p.replace("mut ", "", 1).split(":")[0].strip() for p in params if p.startswith("mut ")}
    return out


def in_memory():
    """The services that keep something for the whole process."""
    text = read(os.path.join(SERVER, "memory.blood"))
    names = re.search(r"^layer Memory = \{(.*?)\}", text, re.M | re.S).group(1)
    return {x.strip().removesuffix(".Live") for x in names.split(",") if x.strip()}


def hand_files(folder):
    """The namespace and the text of each file here that a person wrote."""
    for path, _, files in os.walk(folder):
        for name in files:
            text = read(os.path.join(path, name)) if name.endswith(".blood") else NOTE
            space = re.search(r"^namespace ([\w.#]+)", text, re.M)
            space = space.group(1) if space else name.removesuffix(".blood") if folder == HAND else None
            if space and not text.startswith(NOTE):
                yield space, text


def written_by_hand(ours=(SERVER,)):
    """Every function that a person wrote, with its services."""
    out = {}
    for folder in (*ours, HAND):
        for space, text in hand_files(folder):
            out.update(services_of(space, text))
    return out


def fill_services(writer, ours):
    """Follows the calls of each function. Gives what puts the services that it needs into its head."""
    known, memory = written_by_hand(ours), in_memory()
    need = {name: x - {MEMORY} | (memory if MEMORY in x else set()) for name, x in known.items()}
    for name in writer.names:
        need.setdefault(name, set())
    again = True
    while again:
        again = False
        for name, f in writer.names.items():
            if name in known:
                continue
            for other in writer.calls.get(f, ()):
                more = need.get(other, set()) - need[name]
                if more:
                    need[name] |= more
                    again = True
    rows = {f: sorted(need[name] - memory | {MEMORY} if len(need[name] & memory) > 3 else need[name]) for name, f in writer.names.items()}

    def row(m):
        names = rows.get(writer.heads[int(m.group(1))], [])
        return f" needs {{ {', '.join(names)} }}" if names else ""

    def fill(text):
        out = []
        for line in text.split("\n"):
            if NEEDS in line:
                new = re.sub(NEEDS + r"(\d+)" + NEEDS, row, line)
                if len(new) > 110 and " needs {" in new:
                    a, b = new.split(" needs {", 1)
                    new = f"{a}\n    needs {{{b}"
                line = new
            out.append(line)
        return "\n".join(out)
    return fill


def write(writer, mod, stuck, stubs, hand):
    space = namespace(mod)
    skip = set(KINDS.findall(hand)) | {x.strip() for row in PLACE.findall(hand) for x in row.split(",")}
    skip |= {"Action.run"} if space == DESK else set()
    writer.current = mod
    writer.by_hand = parameters(hand)
    parts = writer.module(mod, skip | {space + "." + s for s in skip})
    text = []
    for name, item, got in parts:
        if isinstance(got, Stuck):
            at = got.node.pos if got.node is not None and got.node.pos else item.pos
            stuck.append((space, name, f"{mod.file}:{mod.line(at)}", got.why))
            text.append(f"// BY HAND: {name}: {got.why}" + ("\n" + got.stub if stubs and hasattr(got, "stub") else ""))
        else:
            text.append(got)
            if item.k == "fn":
                calls = writer.calls.setdefault(item, set())
                calls.update(CALL.findall(got))
                if ".elapsed()" in got:
                    calls.add(ROOT + ".carry.Instant.elapsed")
                writer.missed += [f"{space} {name} {mod.file}:{mod.line(item.pos)} | {x}" for x in lost(item, got)]
    if not text and not hand:
        return None
    if re.search(r"^namespace ", hand, re.M):
        hand = re.sub(r"\A(?:.*\n)*?namespace .*\n+", "", hand, count=1)
    body = joined(parts, text)
    if hand:
        body += "\n// By hand, from tools/carry/by_hand.\n\n" + hand.strip() + "\n"
    return space, brief(body)


def joined(parts, text):
    """Constants stay together, everything else has an empty line around it."""
    out = ""
    last = None
    for (_, item, _), t in zip(parts, text):
        small = "\n" not in t and item.k == "constdef"
        if out and not (small and last):
            out += "\n"
        out += t + "\n"
        last = small
    return out


def functions(mods):
    """Every function by its place in Rattle."""
    return {(m.file, f.pos): f for m in mods for x in m.items for f in ([x] if x.k == "fn" else getattr(x, "items", None) or []) if f.k == "fn"}


def recall(writer, mods, path):
    """What the last run found out about the functions saves this one some rounds."""
    fns = functions(mods)
    if os.path.exists(path):
        old = json.loads(read(path))
        writer.changes |= {(fns[f, pos], at) for f, pos, at in old["changes"] if (f, pos) in fns}
        for f, pos, n in old["sizes"]:
            if (f, pos) in fns:
                writer.sizes.setdefault(fns[f, pos], set()).add(n)


def remember(writer, mods, path):
    places = {f: at for at, f in functions(mods).items()}
    rows = {"changes": [[*places[f], at] for f, at in writer.changes if f in places],
            "sizes": [[*places[f], n] for f, x in writer.sizes.items() if f in places for n in x]}
    with open(path, "w", encoding="utf8") as f:
        json.dump(rows, f)


def write_all(world, mods, stubs=False, notes=None, tests=(), ours=(SERVER,)):
    """Every module as text, and those with tests. It takes a few rounds until it is clear which functions change what they
    only borrow."""
    writer = Writer(world)
    impls = find_acts(world, mods, writer)
    if notes:
        recall(writer, mods, notes)
    for _ in range(9):
        before = writer.learned()
        writer.restart()
        writer.missed = []
        texts, stuck, theirs, lost = {}, [], {}, []
        for m in [*mods, *tests]:
            here, left = (theirs, lost) if m in tests else (texts, stuck)
            got = write(writer, m, left, stubs, "" if m in tests else hand_text(namespace(m)))
            if got is None:
                continue
            space, body = got
            if space in here:
                raise SystemExit(f"two modules want to be {space}")
            here[space] = notices(m.text) + body
        if writer.learned() == before:
            break
    else:
        raise SystemExit("the changes behind shared references don't settle")
    if notes:
        remember(writer, mods, notes)
    if writer.errands:
        texts[DESK] += errands_text(writer)
    if impls:
        texts[ROOT + ".acts"] = acts_text(writer, impls, written_by_hand(ours))
    fill = fill_services(writer, ours)
    texts, theirs = ({space: fill(text) for space, text in x.items()} for x in (texts, theirs))
    return writer, texts, stuck, theirs, lost


def notices(text):
    """What the beginning of a file says about others who have written it. That has to stay with every copy."""
    lines = re.match(r"(?:\s*//[^\n]*\n)*", text).group().split("\n")
    return "".join(x.strip().replace("../CONTRACT.md", "THIRD_PARTY.md") + "\n\n" for x in lines if "Copyright" in x)


def statements(folder):
    """The SQL files of this folder as constants."""
    out = []
    for name in sorted(os.listdir(folder)):
        text = read(os.path.join(folder, name)).replace("$", "$$").rstrip()
        out.append(f'const {name.removesuffix(".sql").upper()}: str = """\n{text}\n"""\n')
    return "\n".join(out)


def named(space, names):
    return any(space == x or x.endswith("*") and space.startswith(x[:-1]) for x in names)


def put_down(out, texts, names, end=".blood"):
    """Writes the files, given as {path: (namespace, text)}. It replaces or removes only what an earlier run has written."""
    tests = "_tests.blood"
    old = {os.path.join(path, x) for path, _, files in os.walk(out) for x in files if x.endswith(tests) == (end == tests)}
    for path in old:
        if not read(path).startswith(NOTE):
            raise SystemExit(f"{path} is no file of this program, so {out} is the wrong folder")
    for name, (space, text) in texts.items():
        if names and not named(space, names):
            continue
        path = os.path.normpath(os.path.join(out, name))
        old.discard(path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf8", newline="\n") as f:
            f.write(NOTE + f"namespace {space}\n\n" + text)
    if not names:
        for path in old:
            os.remove(path)


def write_tests(a, writer, rules, theirs, mods, strange, stuck, helpers):
    full = lambda m, x: f"{namespace(m)}.{getattr(x, 'name', x.k)}"
    every = {full(m, x) for m in mods for x in m.items if is_test(x)} | {full(m, x) for m, x, _ in strange if is_test(x)}
    lost = {full(m, x): why for m, x, why in strange} | {f"{s[0]}.{s[1]}": s[3] for s in stuck}
    # A made-up Redis or database. Here both are layers.
    lost |= {f"{namespace(m)}.{x.ty.segs[-1][0]}": "stands in for a service" for m in mods for x in m.impls
             if x.trait is not None and x.trait.segs[-1][0] in ("Session", "Store")}
    for space, text in [*hand_files(HAND), *hand_files(SERVER)]:
        there = [x.strip() for row in PLACE.findall(text) for x in row.split(",")]
        lost |= {x if x.startswith(ROOT + ".") else f"{space}.{x}": "written in another way" for x in there}
    calls = {name: writer.calls.get(f, ()) for name, f in writer.names.items()}
    # The list tells better why something is missing.
    theirs = {space: re.sub(r"^// BY HAND: .*\n+", "", text, flags=re.M) for space, text in theirs.items()}
    files, out = Choice(theirs, every, rules, list(hand_files(SERVER)), calls, lost, helpers).files()
    put_down(os.path.abspath(a.out), files, a.names, "_tests.blood")
    shutil.copyfile(os.path.join(a.rattle, LETTERS), os.path.join(SERVER, "..", "letters.json.gz"))
    print(f"wrote {len(files)} files with {len(every) - len(out)} of {len(every)} tests")
    rows = [f"{name} | {why}" for name, why in sorted(out.items())]
    if a.list:
        with open(a.list, "w", encoding="utf8", newline="\n") as f:
            f.write("\n".join(rows) + "\n")
    else:
        print("\n".join("  " + x for x in rows))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rattle", default="C:/dev/PocketRealm-Rattle/public", help="Rattle's source, a folder named public")
    ap.add_argument("--made", default=os.path.join(HERE, "../../deps/made"))
    ap.add_argument("--out", default=os.path.join(SERVER, "carried"))
    ap.add_argument("--list", help="a file for the pieces that need a person")
    ap.add_argument("--stubs", action="store_true", help="write the heads of those pieces, for a look at everything else")
    ap.add_argument("--notes", help="a file in which a run leaves for the next one what it found out")
    ap.add_argument("--lost", help="a file for what the written text may have lost")
    ap.add_argument("--without", nargs="*", default=[], help="leave these modules out")
    ap.add_argument("--tests", action="store_true", help="write Rattle's own tests instead of the rules")
    ap.add_argument("--trials", action="store_true", help="write the rules with Rattle's trials of single parts, into another folder")
    ap.add_argument("--seen", action="store_true", help="what is written by hand fits to this Rattle")
    ap.add_argument("names", nargs="*")
    a = ap.parse_args()
    if os.path.basename(os.path.abspath(a.rattle)) != "public":
        ap.error("--rattle needs a folder named public. Our edits are found by what follows this name")
    ours = [SERVER, HELPER] if a.trials else [SERVER]
    if a.trials and os.path.abspath(a.out) == os.path.abspath(os.path.join(SERVER, "carried")):
        ap.error("--trials needs a folder of its own, --out")
    gc.disable()
    t = time.time()
    prog = load(a.rattle, os.path.abspath(a.made), tests="all" if a.tests else (), trials=a.trials)
    world = World(prog)
    mods = modules(prog)
    tests, strange = test_modules(world, prog, mods, by_hand) if a.tests else ([], [])
    for m in mods:
        infer_module(world, m)
    mods = [m for m in mods if not named(namespace(m), a.without)]
    for e in world.errors[:0 if a.tests else 20]:
        print("type:", e[0], e[2], e[3])
    print(f"read {len(mods)} modules in {time.time() - t:.0f} s", flush=True)
    t = time.time()
    writer, texts, stuck, theirs, lost_tests = write_all(world, mods, a.stubs, a.notes, tests, ours)
    texts[ROOT + ".app.statements"] = statements(os.path.join(a.rattle, STATEMENTS))
    if a.tests:
        helpers = {namespace(m) for m in mods if m.pkg.helps_tests}
        return write_tests(a, writer, texts, theirs, tests, strange, lost_tests, helpers)
    originals = {} if a.trials else watch.prints([m for m in prog.modules if not m.tests and (by_hand(m) or m.pkg.name == "online")], writer.left)
    if a.seen:
        watch.write(originals)
    for line in [] if a.trials else watch.changed(originals):
        print(f"written by hand here: {line}")
    texts, saved = used(texts, [x for folder in ours for x in hand_files(folder)])
    put_down(os.path.abspath(a.out), {file_of(space): (space, text) for space, text in texts.items()}, a.names)
    print(f"wrote {len(texts)} files in {time.time() - t:.0f} s without {saved} lines that nothing uses, {len(stuck)} pieces left for a person")
    rows = [f"{s[0]} {s[1]} {s[2].replace(chr(92), '/').split('/public/')[-1]} | {s[3]}" for s in stuck]
    for here, fn, name, other in sorted(set(writer.renamed)):
        print(f"renamed: {here} {fn}: {name} -> {other}")
    if a.lost:
        with open(a.lost, "w", encoding="utf8", newline="\n") as f:
            f.write("\n".join(x.replace(chr(92), "/").replace(a.rattle, "") for x in writer.missed) + "\n")
    if a.list:
        with open(a.list, "w", encoding="utf8", newline="\n") as f:
            f.write("\n".join(rows) + "\n")
    else:
        print("\n".join("  " + x for x in rows))


if __name__ == "__main__":
    main()
