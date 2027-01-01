"""Loads Rattle packages, expands their macros and finds what a name means."""

import os
import re
import shutil
import subprocess

from edits import edited
from syntax import Bad, Parser, Tok, parse


class Def:
    """Something with a name: mod, fn, struct, enum, variant, trait, const, type, macro, prim or param."""

    __slots__ = ("k", "name", "mod", "node", "owner", "extra")

    def __init__(self, k, name, mod, node=None, owner=None):
        self.k, self.name, self.mod, self.node, self.owner = k, name, mod, node, owner
        self.extra = {}

    def __repr__(self):
        return f"{self.k} {'::'.join(self.mod.path) if self.mod else ''}::{self.name}"


class Module:
    def __init__(self, pkg, path, file, parent):
        self.pkg, self.path, self.file, self.parent = pkg, path, file, parent
        self.kids = {}
        self.defs = {}
        self.uses = []
        self.globs = []
        self.impls = []
        self.items = []
        self.notes = []
        self.text = ""
        self.tests = False

    def add(self, d):
        self.defs.setdefault(d.name, []).append(d)

    def __repr__(self):
        return "::".join(self.path)

    def line(self, pos):
        return self.text.count("\n", 0, pos) + 1


class Package:
    def __init__(self, name, dir, root, deps, test_deps=()):
        self.name, self.dir, self.root, self.deps, self.test_deps = name, dir, root, deps, test_deps
        # Nothing but tests uses it.
        self.helps_tests = False
        self.label = name
        # What the names of other packages mean in this one.
        self.others = {}
        self.top = None


def bash():
    """On Windows the bash of Git, because the one in System32 belongs to WSL."""
    git = shutil.which("git")
    if os.name != "nt" or git is None:
        return "bash"
    top = os.path.dirname(os.path.dirname(git))
    return next(p for p in (os.path.join(x, "bin", "bash.exe") for x in (top, os.path.dirname(top))) if os.path.exists(p))


def make_sources(root, pkg, rule, made):
    """Runs a rule that derives sources from other files, with the results in our own folder."""
    outs = re.findall(r'"([^"]+)"', re.search(r"outs = \[(.*?)\]", rule, re.S).group(1))
    if not any(o.endswith(".rt") for o in outs):
        return None
    cmd = re.search(r'cmd = """(.*?)"""', rule, re.S).group(1).replace("\\\\", "\\")
    target = os.path.join(made, pkg.replace("/", "_")).replace("\\", "/")
    for o in outs:
        os.makedirs(os.path.dirname(os.path.join(target, o)), exist_ok=True)

    def place(m):
        x = m.group(1)
        if x in outs:
            return f"{target}/{x}"
        if x.startswith("//"):
            return x[2:].replace(":", "/")
        return f"{pkg}/{x}"

    cmd = re.sub(r"\$\(location ([^)]+)\)", place, cmd)
    cmd = cmd.replace("$(OUTS)", " ".join(f"{target}/{o}" for o in outs)).replace("$(RULEDIR)", target).replace("$$", "$")
    subprocess.run([bash(), "-e", "-c", cmd], cwd=root, check=True)
    return target


def read_builds(root, made=None):
    """Every library in the BUILD files, by its label. Derived sources go into the folder `made`."""
    out = {}
    for d, ds, fs in os.walk(root):
        ds[:] = [x for x in ds if x not in (".git", "node_modules", "deps", "game")]
        if "BUILD.bazel" not in fs:
            continue
        text = open(os.path.join(d, "BUILD.bazel"), encoding="utf8").read()
        pkg = os.path.relpath(d, root).replace("\\", "/")
        pkg = "" if pkg == "." else pkg
        for m in re.finditer(r"(rattle_library|rattle_binary)\((.*?)\n\)", text, re.S):
            b = m.group(2)
            name = re.search(r'name = "([^"]+)"', b).group(1)
            deps, test_deps = ([full(x, pkg) for m in re.finditer(rf"(?ms)^    {word} = \[(.*?)\]", b)
                                for x in re.findall(r'"([^"]+)"', m.group(1)) if not x.startswith("@")] for word in ("deps", "test_deps"))
            r = re.search(r'root = "([^"]+)"', b)
            root_file = r.group(1) if r else "src/main.rt" if m.group(1) == "rattle_binary" else "src/lib.rt"
            place = os.path.join(root, pkg)
            rule = re.search(r'genrule\((.*?)\n\)', text, re.S)
            if made and rule and not os.path.exists(os.path.join(place, root_file)):
                place = make_sources(root, pkg, rule.group(1), made) or place
            label = f"//{pkg}:{name}"
            out[label] = Package(name, place, root_file, deps, test_deps)
            out[label].label = label
    for label in {x for p in out.values() for x in p.test_deps} - {x for p in out.values() for x in p.deps}:
        if label in out:
            out[label].helps_tests = True
    return out


def full(label, pkg):
    if label.startswith(":"):
        return f"//{pkg}{label}"
    if ":" not in label:
        return f"{label}:{label.split('/')[-1]}"
    return label


# -- macros -------------------------------------------------------------------

OPEN = {"(": ")", "[": "]", "{": "}"}


def tree(toks):
    """Tokens with each bracketed group as one entry (open, inside, close)."""
    out, stack = [], []
    for t in toks:
        if t.k == "op" and t.t in OPEN:
            stack.append((out, t))
            out = []
        elif t.k == "op" and t.t in (")", "]", "}") and stack:
            outer, first = stack.pop()
            outer.append((first, out, t))
            out = outer
        else:
            out.append(t)
    return out


def flat(trees):
    out = []
    for t in trees:
        if isinstance(t, tuple):
            out.append(t[0])
            out += flat(t[1])
            out.append(t[2])
        else:
            out.append(t)
    return out


def parse_matcher(trees):
    """The pattern side of a macro rule."""
    out = []
    i = 0
    while i < len(trees):
        t = trees[i]
        if isinstance(t, Tok) and t.t == "$":
            n = trees[i + 1]
            if isinstance(n, tuple):
                sep, op, i = repeat_tail(trees, i + 2)
                out.append(("rep", parse_matcher(n[1]), sep, op))
                continue
            if i + 3 < len(trees) + 1 and isinstance(trees[i + 2], Tok) and trees[i + 2].t == ":":
                out.append(("var", n.t, trees[i + 3].t))
                i += 4
                continue
        if isinstance(t, tuple):
            out.append(("group", t[0].t, parse_matcher(t[1])))
        else:
            out.append(("tok", t.t))
        i += 1
    return out


def repeat_tail(trees, i):
    t = trees[i]
    if t.t in ("*", "+", "?"):
        return None, t.t, i + 1
    return t.t, trees[i + 1].t, i + 2


class NoMatch(Exception):
    pass


def match_rule(pattern, trees, name):
    """Binds the variables of a rule, or raises NoMatch. Gives the entries that are left over."""
    binds = {}
    i = 0
    for p in pattern:
        if p[0] == "tok":
            if i >= len(trees) or isinstance(trees[i], tuple) or trees[i].t != p[1]:
                raise NoMatch
            i += 1
        elif p[0] == "group":
            if i >= len(trees) or not isinstance(trees[i], tuple) or trees[i][0].t != p[1]:
                raise NoMatch
            b, rest = match_rule(p[2], trees[i][1], name)
            if rest:
                raise NoMatch
            binds.update(b)
            i += 1
        elif p[0] == "var":
            value, i = fragment(p[2], trees, i, name)
            binds[p[1]] = value
        else:
            rows = []
            while True:
                if i >= len(trees) or (p[3] == "?" and rows):
                    break
                j = i
                if rows and p[2]:
                    if isinstance(trees[j], tuple) or trees[j].t != p[2]:
                        break
                    j += 1
                try:
                    b, rest = match_rule(p[1], trees[j:], name)
                except NoMatch:
                    break
                if len(rest) == len(trees) - i:
                    break
                rows.append(b)
                i = len(trees) - len(rest)
            if p[3] == "+" and not rows:
                raise NoMatch
            for v in names_in(p[1]):
                binds[v] = [r[v] for r in rows]
            binds[("count", id(p))] = len(rows)
    return binds, trees[i:]


def names_in(pattern):
    out = []
    for p in pattern:
        if p[0] == "var":
            out.append(p[1])
        elif p[0] == "group":
            out += names_in(p[2])
        elif p[0] == "rep":
            out += names_in(p[1])
    return out


def fragment(kind, trees, i, name):
    if i >= len(trees):
        raise NoMatch
    t = trees[i]
    if kind == "ident":
        if isinstance(t, tuple) or t.k != "id":
            raise NoMatch
        return [t], i + 1
    if kind == "literal":
        if isinstance(t, tuple):
            raise NoMatch
        if t.k in ("num", "str", "rawstr", "byte", "bytestr", "char") or t.t in ("true", "false"):
            return [t], i + 1
        if t.t == "-":
            return [t, trees[i + 1]], i + 2
        raise NoMatch
    if kind == "tt":
        return [t], i + 1
    # A type, a pattern or an expression: parse it, then see how far it went.
    toks = flat(trees[i:])
    p = Parser.__new__(Parser)
    p.text, p.name, p.i = "", name, 0
    p.toks = toks + [Tok("end", "", 0, 0, [], False)]
    try:
        {"ty": p.type, "expr": p.expr, "pat": p.pattern, "path": p.type_path, "block": p.block}[kind]()
    except (Bad, IndexError):
        raise NoMatch
    used, j = 0, i
    while used < p.i:
        used += len(flat([trees[j]]))
        j += 1
    if used != p.i:
        raise NoMatch
    return trees[i:j], j


def fill(trees, binds, index=()):
    out = []
    i = 0
    while i < len(trees):
        t = trees[i]
        if isinstance(t, Tok) and t.t == "$" and i + 1 < len(trees):
            n = trees[i + 1]
            if isinstance(n, tuple):
                sep, op, i = repeat_tail(trees, i + 2)
                used = [v for v in used_names(n[1]) if v in binds and isinstance(binds[v], list) and depth(binds[v]) > 0]
                count = max((len(binds[v]) for v in used), default=0)
                for r in range(count):
                    inner = dict(binds)
                    for v in used:
                        inner[v] = binds[v][r] if r < len(binds[v]) else []
                    if r and sep:
                        out.append(Tok("op", sep, 0, 0, [], False))
                    out += fill(n[1], inner)
                continue
            if n.t == "crate":
                out.append(Tok("id", "$crate", 0, 0, [], False))
                i += 2
                continue
            if n.t in binds:
                out += plain(binds[n.t])
                i += 2
                continue
        if isinstance(t, tuple):
            out.append((t[0], fill(t[1], binds), t[2]))
        else:
            out.append(t)
        i += 1
    return out


def plain(v):
    return v


def depth(v):
    """Lists of token lists are repetitions; a token list itself has depth 0."""
    if v and isinstance(v[0], list):
        return 1 + depth(v[0])
    return 0 if v else 1


def used_names(trees):
    out = []
    i = 0
    while i < len(trees):
        t = trees[i]
        if isinstance(t, tuple):
            out += used_names(t[1])
        elif t.t == "$" and i + 1 < len(trees) and isinstance(trees[i + 1], Tok):
            out.append(trees[i + 1].t)
            i += 1
        i += 1
    return out


class Macro:
    def __init__(self, node, mod):
        self.name, self.mod, self.rules = node.name, mod, []
        parts = tree(node.toks)
        i = 0
        while i < len(parts):
            self.rules.append((parse_matcher(parts[i][1]), parts[i + 2][1]))
            i += 3
            if i < len(parts) and isinstance(parts[i], Tok) and parts[i].t == ";":
                i += 1

    def expand(self, toks, where):
        trees = tree(toks)
        for pattern, body in self.rules:
            try:
                binds, rest = match_rule(pattern, trees, where)
            except NoMatch:
                continue
            if not rest:
                return flat(fill(body, binds))
        raise Bad(f"{where}: no rule of {self.name}! fits")


def parser_for(toks, name):
    p = Parser.__new__(Parser)
    p.text, p.name, p.i = "", name, 0
    p.toks = toks + [Tok("end", "", 0, 0, [], False)]
    return p


# -- the program --------------------------------------------------------------


class Program:
    def __init__(self, std_text, outside_text=""):
        self.packages = {}
        self.outsiders = {}
        self.macros = {}
        self.cache = {}
        self.modules = []
        self.std = self.package_from_text("std", std_text)
        self.prelude = {}
        for m in self.std.kids.values():
            for name, ds in m.defs.items():
                self.prelude.setdefault(name, []).extend(ds)
            for name in ("Option", "Result"):
                for d in m.defs.get(name, []):
                    for v in d.extra.get("variants", {}).values():
                        self.prelude.setdefault(v.name, []).append(v)
        for item in parse(outside_text, "outside").items:
            self.outsiders[item.name] = item

    def package_from_text(self, name, text):
        node = parse(text, name)
        pkg = Package(name, "", "", [])
        top = pkg.top = Module(pkg, (name,), name, None)
        top.text = text
        self.packages[name] = pkg
        self.modules.append(top)
        self.fill(top, node.items)
        return top

    def load(self, builds, start, tests=()):
        """Loads the packages behind these labels. Those in `tests` keep their tests."""
        order = []

        def visit(label):
            p = builds.get(label)
            if p is None:
                raise Bad(f"no package {label}")
            if label in self.packages:
                return
            self.packages[label] = p
            for d in p.deps:
                visit(d)
                p.others[builds[d].name] = builds[d]
            order.append(p)

        for label in start:
            visit(label)
        for p in list(order) if tests == "all" else ():
            for d in p.test_deps:
                visit(d)
                p.others.setdefault(builds[d].name, builds[d])
        for p in order:
            file = os.path.join(p.dir, p.root)
            p.top = Module(p, (p.name,), file, None)
            p.top.is_root = True
            self.modules.append(p.top)
            if os.path.exists(file):
                self.read(p.top, file, tests == "all" or p.name in tests)
            else:
                p.missing = True
                if p.name in self.outsiders:
                    self.fill(p.top, self.outsiders[p.name].items)

    def read(self, mod, file, tests):
        mod.text = edited(file, open(file, encoding="utf8").read())
        node = parse(mod.text, file)
        mod.notes = node.notes
        mod.keep_tests = tests
        self.fill(mod, node.items)

    def fill(self, mod, items):
        for item in items:
            self.place(mod, item)

    def place(self, mod, item):
        self.cache.clear()
        attrs = " ".join(item.attrs)
        is_test = "cfg(test)" in attrs or item.k == "fn" and "test" in item.attrs
        if is_test and not getattr(mod, "keep_tests", False):
            return
        item.mod = mod
        k = item.k
        if k == "moddef":
            kid = Module(mod.pkg, mod.path + (item.name,), mod.file, mod)
            kid.tests = is_test or mod.tests
            kid.keep_tests = getattr(mod, "keep_tests", False)
            kid.notes = item.notes
            mod.kids[item.name] = kid
            mod.add(Def("mod", item.name, kid, item))
            self.modules.append(kid)
            if item.items is not None:
                kid.text = mod.text
                self.fill(kid, item.items)
                return
            here = os.path.dirname(mod.file)
            stem = os.path.splitext(os.path.basename(mod.file))[0]
            if not (getattr(mod, "is_root", False) or stem == "mod"):
                here = os.path.join(here, stem)
            for f in (os.path.join(here, item.name + ".rt"), os.path.join(here, item.name, "mod.rt")):
                if os.path.exists(f):
                    kid.file = f
                    self.read(kid, f, kid.keep_tests)
                    return
            raise Bad(f"{mod.file}: no file for mod {item.name}")
        if k == "use":
            for path, name in item.tree:
                (mod.globs if name == "*" else mod.uses).append((path, name, item.public))
            return
        if k == "macrodef":
            self.macros[item.name] = Macro(item, mod)
            return
        if k == "macitem":
            macro = self.macros.get(item.name)
            if macro is None:
                raise Bad(f"{mod.file}: unknown macro {item.name}!")
            item.expanded = []
            mod.items.append(item)
            p = parser_for(macro.expand(item.toks, mod.file), mod.file)
            while p.tok.k != "end":
                a = p.attrs()
                sub = p.item(a)
                sub.notes = []
                sub.from_macro = item
                sub.macro_mod = macro.mod
                item.expanded.append(sub)
                self.place(mod, sub)
            return
        mod.items.append(item)
        if k == "fn":
            mod.add(Def("fn", item.name, mod, item))
        elif k == "structdef":
            mod.add(Def("struct", item.name, mod, item))
        elif k == "enumdef":
            d = Def("enum", item.name, mod, item)
            d.extra["variants"] = {v.name: Def("variant", v.name, mod, v, d) for v in item.variants}
            mod.add(d)
        elif k == "traitdef":
            d = Def("trait", item.name, mod, item)
            d.extra["items"] = {m.name: Def("fn", m.name, mod, m, d) for m in item.items if m.k in ("fn", "constdef", "typedef")}
            mod.add(d)
        elif k == "constdef":
            if item.name != "_":
                mod.add(Def("const", item.name, mod, item))
        elif k == "typedef":
            mod.add(Def("type", item.name, mod, item))
        elif k == "impldef":
            mod.impls.append(item)
        elif k in ("extern", "externcrate"):
            pass
        else:
            raise Bad(f"{mod.file}: item {k}")

    # -- names ------------------------------------------------------------

    TYPES = ("struct", "enum", "trait", "type", "prim", "param")

    def find(self, mod, name, want, seen=None):
        """What a single name means in a module. `want` is type, value or any."""
        if not seen:
            known = self.cache.get((mod, name, want))
            if known is None:
                known = self.cache[(mod, name, want)] = self.search(mod, name, want, set())
            return known
        return self.search(mod, name, want, seen)

    def search(self, mod, name, want, seen):
        key = (mod, name, want)
        if key in seen:
            return []
        seen.add(key)
        out = [d for d in mod.defs.get(name, []) if self.fits(d, want)]
        if out:
            return out
        for path in self.used(mod).get(name, ()):
            out += [d for d in self.path(mod, path, want, seen) if d not in out]
        if out:
            return out
        for base in self.opened(mod, seen):
            if base.k == "mod":
                out += [d for d in self.find(base.mod, name, want, seen) if d not in out]
            elif base.k == "enum" and name in base.extra["variants"]:
                v = base.extra["variants"][name]
                if self.fits(v, want):
                    out.append(v)
        return out

    def used(self, mod):
        """The paths behind each name that a module brings in."""
        known = self.cache.get(("used", mod))
        if known is None:
            known = self.cache[("used", mod)] = {}
            for path, shown, _ in mod.uses:
                known.setdefault(shown, []).append(path)
        return known

    def opened(self, mod, seen):
        """The modules and enums that a module brings in as a whole."""
        known = self.cache.get(("opened", mod))
        if known is None:
            # A module that opens itself in a circle finds nothing on the second round.
            self.cache[("opened", mod)] = []
            known = [d for path, _, _ in mod.globs for d in self.path(mod, path, "type", set()) if d.k in ("mod", "enum")]
            self.cache[("opened", mod)] = known
        return known

    def fits(self, d, want):
        if want == "any":
            return True
        if want == "type":
            return d.k == "mod" or d.k in self.TYPES
        return d.k in ("fn", "const", "variant") or d.k == "struct"

    def outside(self, mod, name, want):
        """Other packages and the names that are always there."""
        if want != "value":
            p = self.std.pkg if name == "std" else mod.pkg.others.get(name)
            if p is not None:
                return [Def("mod", name, p.top)]
        if name in ("core", "alloc"):
            return [Def("mod", "std", self.std)]
        return [d for d in self.prelude.get(name, []) if self.fits(d, want)]

    def path(self, mod, segs, want, seen=None, scope=None):
        """The definitions that a path of plain names means."""
        first, rest = segs[0], segs[1:]
        if first.startswith("::"):
            here = self.outside(mod, first[2:], "type")
        elif first == "crate" or first == "$crate":
            here = [Def("mod", "crate", mod.pkg.top)]
        elif first == "self":
            here = [Def("mod", "self", mod)]
        elif first == "super":
            here = [Def("mod", "super", mod.parent)]
        else:
            w = "type" if rest else want
            here = self.find(mod, first, w, seen)
            if not here or (rest and not any(d.k == "mod" or d.k in self.TYPES for d in here)):
                here = here + self.outside(mod, first, w)
        for i, name in enumerate(rest):
            last = i == len(rest) - 1
            w = want if last else "type"
            nxt = []
            for d in here:
                if d.k == "mod":
                    if name == "super":
                        nxt.append(Def("mod", "super", d.mod.parent))
                        continue
                    nxt += [x for x in self.find(d.mod, name, w, set() if seen is None else seen) if x not in nxt]
                elif d.k == "enum" and name in d.extra["variants"]:
                    nxt.append(d.extra["variants"][name])
                elif d.k in self.TYPES:
                    nxt.append(Def("assoc", name, d.mod, None, d))
            here = nxt
        return here
