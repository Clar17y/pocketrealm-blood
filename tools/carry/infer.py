"""Finds the type of every expression. The source compiles, so this only has to follow it, not to judge it."""

import copy

from program import parser_for
from syntax import Bad, Node

INTS = {"i8", "i16", "i32", "i64", "i128", "isize", "u8", "u16", "u32", "u64", "u128", "usize"}
FLOATS = {"f32", "f64"}
PRIMS = INTS | FLOATS | {"bool", "char", "str"}
UNSIGNED = {"i8": "u8", "i16": "u16", "i32": "u32", "i64": "u64", "isize": "usize", "i128": "u128"}
WIDTH = {"8": 1, "6": 2, "2": 4, "4": 8, "e": 8}


class Ty:
    __slots__ = ("k", "a", "d")

    def __init__(self, k, a=(), d=None):
        self.k, self.a, self.d = k, list(a), d

    def __repr__(self):
        return show(self)


class Var:
    __slots__ = ("ref", "kind", "k")

    def __init__(self, kind=None):
        self.ref, self.kind, self.k = None, kind, "var"

    def __repr__(self):
        return show(self)


def prim(n):
    return Ty("prim", (), n)


UNIT = Ty("tup")
NEVER = Ty("never")
UNKNOWN = Ty("unknown")
BOOL, STR, F64, USIZE, U8, CHAR, U32, I32, U64 = map(prim, ("bool", "str", "f64", "usize", "u8", "char", "u32", "i32", "u64"))


def ref(t, mut=False):
    return Ty("ref", [t], mut)


def short(t):
    """Follows solved variables."""
    while t.k == "var" and t.ref is not None:
        t = t.ref
    return t


def size(d):
    """The number of items of an array type, or the generic name that stands for it."""
    while isinstance(d, Var):
        if d.ref is None:
            return None
        d = d.ref
    return d.d if isinstance(d, Ty) else d


def show(t):
    t = short(t)
    k = t.k
    if k == "var":
        return {"int": "{int}", "float": "{float}", None: "_"}[t.kind]
    if k == "prim":
        return t.d
    if k == "adt":
        return t.d.name + (f"<{', '.join(map(show, t.a))}>" if t.a else "")
    if k == "ref":
        return ("&mut " if t.d else "&") + show(t.a[0])
    if k == "tup":
        return f"({', '.join(map(show, t.a))})"
    if k == "slice":
        return f"[{show(t.a[0])}]"
    if k == "array":
        return f"[{show(t.a[0])}; {size(t.d)}]"
    if k == "fn":
        return f"fn({', '.join(map(show, t.a[:-1]))}) -> {show(t.a[-1])}"
    if k == "param":
        return t.d
    if k == "assoc":
        return f"{show(t.a[0])}::{t.d}"
    if k == "dyn":
        return "dyn " + "+".join(d.name for d in t.d if d)
    return k


def strip(t):
    t = short(t)
    while t.k == "ref":
        t = short(t.a[0])
    return t


def is_adt(t, *names):
    t = short(t)
    return t.k == "adt" and t.d.name in names


class Scope:
    """Where a type is written: its module, its generic names and what Self is."""

    def __init__(self, mod, generics=None, me=None, bounds=None):
        self.mod, self.generics, self.me, self.bounds = mod, generics or {}, me, bounds or {}


SMART = ("Box", "Arc", "Rc", "MutexGuard", "Ref", "RefMut", "RwLockReadGuard", "RwLockWriteGuard", "LazyLock", "Cow")


class World:
    """The types and methods of a loaded program."""

    def __init__(self, prog):
        self.prog = prog
        self.errors = []
        std = {}
        for m in prog.std.kids.values():
            for name, ds in m.defs.items():
                for d in ds:
                    if d.k in ("struct", "enum") and (name not in std or m.path[-1] == "prelude"):
                        std[name] = d
        self.s = std
        self.methods = {}
        for m in prog.modules:
            for imp in m.impls:
                self.add_impl(m, imp)
        self.consts = {}

    # -- types from source ------------------------------------------------

    def adt(self, name, *args):
        return Ty("adt", args, self.s[name])

    def option(self, t):
        return self.adt("Option", t)

    def result(self, t, e):
        return self.adt("Result", t, e)

    def vec(self, t):
        return self.adt("Vec", t)

    def iter(self, t):
        return self.adt("Iter", t)

    @property
    def string(self):
        return self.adt("String")

    def ty(self, n, sc):
        if n is None:
            return UNIT
        k = n.k
        if k == "ref":
            return ref(self.ty(n.ty, sc), n.mut)
        if k == "tuple":
            return Ty("tup", [self.ty(x, sc) for x in n.items])
        if k == "slice":
            return Ty("slice", [self.ty(n.ty, sc)])
        if k == "array":
            return Ty("array", [self.ty(n.ty, sc)], self.count(n.n, sc))
        if k == "never":
            return NEVER
        if k == "infer":
            return Var()
        if k == "fnty":
            return Ty("fn", [self.ty(x, sc) for x in n.ins] + [self.ty(n.out, sc)], n.bound)
        if k in ("impl", "dyn"):
            for b in n.bounds:
                if b.k == "fnty":
                    return self.ty(b, sc)
            first = n.bounds[0]
            name, args = first.segs[-1]
            if name in ("Iterator", "IntoIterator", "DoubleEndedIterator", "ExactSizeIterator"):
                item = next((a.ty for a in args or [] if a.k == "bind"), None)
                return self.iter(self.ty(item, sc) if item else Var())
            traits = [d for b in n.bounds for d in self.prog.path(sc.mod, [s for s, _ in b.segs], "type") if d.k == "trait"]
            # What becomes a T counts as a T: the caller turns it into one.
            return Ty("dyn", [self.ty(args[0], sc)] if name == "Into" and args else [], traits)
        if k == "ptr":
            return ref(self.ty(n.ty, sc), n.mut)
        if k == "assoc":
            return UNKNOWN
        if k == "path":
            return self.path_ty(n, sc)
        raise Bad(f"type {k}")

    def count(self, n, sc):
        if n.k == "num":
            return int(n.text.replace("_", ""), 0)
        if n.k == "path" and len(n.segs) == 1:
            name = n.segs[0][0]
            if name in sc.generics:
                g = sc.generics[name]
                return g if g.k == "var" else name
            for d in self.prog.path(sc.mod, [name], "value"):
                if d.k == "const" and d.node.value is not None:
                    return self.count(d.node.value, Scope(d.mod))
        if n.k == "path":
            for d in self.prog.path(sc.mod, [s for s, _ in n.segs], "value"):
                if d.k == "const" and d.node.value is not None:
                    return self.count(d.node.value, Scope(d.mod))
        if n.k == "as":
            return self.count(n.e, sc)
        if n.k == "binary":
            a, b = self.count(n.l, sc), self.count(n.r, sc)
            if isinstance(a, int) and isinstance(b, int):
                return {"+": a + b, "-": a - b, "*": a * b, "/": a // max(b, 1), "<<": a << b if b < 99 else 0}.get(n.op)
        return None

    def path_ty(self, n, sc):
        segs = n.segs
        name, args = segs[0]
        if len(segs) == 1:
            if name in sc.generics:
                return sc.generics[name]
            if name in PRIMS:
                return prim(name)
            if name == "Self" and sc.me is not None:
                return sc.me
        elif (name in sc.generics or name == "Self") and len(segs) == 2:
            base = sc.generics.get(name, sc.me)
            if base is not None:
                got = short(base)
                if name == "Self" and got.k == "adt" and got.d.k == "enum" and segs[1][0] in got.d.extra["variants"]:
                    return got
                return Ty("assoc", [base], segs[1][0])
        found = self.prog.path(sc.mod, [s for s, _ in segs], "type")
        found = [d for d in found if d.k != "mod"]
        if not found:
            return UNKNOWN
        d = found[0]
        args = segs[-1][1] or []
        if d.k == "assoc":
            return UNKNOWN
        given = [self.ty(a, sc) for a in args if a.k not in ("const", "bind")]
        if d.name == "Iter" and sc.mod.pkg.name != "std":
            given = [ref(x) for x in given]
        if d.name == "Peekable" and sc.mod.pkg.name != "std":
            given = [self.item_of(x) or UNKNOWN for x in given]
        return self.make(d, given)

    def make(self, d, given):
        if d.k == "type":
            names = [g[0] for g in d.node.gen]
            inner = Scope(d.mod, {g: (given[i] if i < len(given) else Var()) for i, g in enumerate(names)})
            return self.ty(d.node.ty, inner)
        if d.k == "trait":
            return Ty("dyn", [], [d])
        if d.name == "MaybeNan" and d.mod.pkg.name == "std":
            return given[0] if given else F64
        want = len([g for g in d.node.gen if g[2] is None])
        while len(given) < want:
            given.append(Var())
        return Ty("adt", given[:want], d)

    def generic_types(self, gen, where, sc, fresh):
        """What the generics of a function stand for. One that is only a function becomes that function type."""
        names = {g[0]: (Var() if fresh else Ty("param", [], g[0])) for g in gen}
        inner = Scope(sc.mod, {**sc.generics, **names}, sc.me, sc.bounds)
        given = [(g[0], g[1] or []) for g in gen] + [(t.segs[0][0], b) for t, b in where if t.k == "path" and len(t.segs) == 1]
        for name, bounds in given:
            for b in bounds:
                if b.k == "fnty" and name in names:
                    names[name] = self.ty(b, inner)
        return names

    # -- impls --------------------------------------------------------------

    def generics(self, gen, fresh=True):
        return {g[0]: (Var() if fresh else Ty("param", [], g[0])) for g in gen}

    def key(self, t):
        t = short(t)
        if t.k == "adt":
            return t.d
        if t.k == "prim":
            n = t.d
            return self.s["Int" if n in INTS else "Float" if n in FLOATS else "Bool" if n == "bool" else "Char" if n == "char" else "Str"]
        if t.k in ("slice", "array"):
            return self.s["Slice"]
        if t.k == "range":
            return self.s["Range"]
        if t.k == "var" and t.kind:
            return self.s["Int" if t.kind == "int" else "Float"]
        return None

    def add_impl(self, mod, imp):
        sc = Scope(mod, self.generic_types(imp.gen, imp.where, Scope(mod), False))
        me = self.ty(imp.ty, sc)
        key = self.key(strip(me)) if strip(me).k != "param" else None
        traits = []
        if imp.trait is not None:
            traits = [d for d in self.prog.path(mod, [s for s, _ in imp.trait.segs], "type") if d.k == "trait"]
        imp.traits = traits
        imp.key = key
        if key is None:
            return
        table = self.methods.setdefault(key, {})
        for item in imp.items:
            if item.k in ("fn", "constdef"):
                item.mod = mod
                table.setdefault(item.name, []).append((imp, item, mod))
        for t in traits:
            for name, d in t.extra.get("items", {}).items():
                if getattr(d.node, "body", None) is not None and name not in {i.name for i in imp.items if hasattr(i, "name")}:
                    table.setdefault(name, []).append((imp, d.node, d.mod))

    # -- solving --------------------------------------------------------------

    def norm(self, t):
        """Solves `T::Item` and the like once T is known."""
        t = short(t)
        if t.k == "assoc":
            base = self.norm(t.a[0])
            got = self.assoc(base, t.d)
            return short(got) if got is not None else t
        return t

    def assoc(self, base, name):
        b = short(base)
        if name == "Item":
            return self.item_of(b)
        if name == "Target":
            if is_adt(b, "String"):
                return STR
            if is_adt(b, "Vec"):
                return Ty("slice", [b.a[0]])
            if b.k == "adt" and b.d.name in SMART:
                return b.a[0]
            if b.k == "ref":
                return b.a[0]
        if name == "Unsigned" and b.k == "prim":
            return prim(UNSIGNED.get(b.d, b.d))
        if name in ("Bytes", "Bits") and b.k == "prim":
            if name == "Bits":
                return prim("u64" if b.d == "f64" else "u32")
            return Ty("array", [U8], {"8": 1, "6": 2, "2": 4, "4": 8, "e": 8}[b.d[-1]] if b.d not in ("u128", "i128") else 16)
        return None

    def item_of(self, t):
        t = short(t)
        if t.k == "adt":
            n = t.d.name
            if n in ("Vec", "Iter", "VecDeque", "BTreeSet", "HashSet", "Option", "Peekable"):
                return t.a[0]
            if n in ("BTreeMap", "HashMap"):
                return Ty("tup", t.a)
            if n == "Rows":
                return None
            if n in SMART:
                return self.item_of(t.a[0])
        if t.k == "array":
            return t.a[0]
        if t.k == "range":
            return t.a[0]
        if t.k == "ref":
            i = short(t.a[0])
            if i.k == "adt" and i.d.name in ("BTreeMap", "HashMap"):
                return Ty("tup", [ref(i.a[0]), ref(i.a[1], t.d)])
            if i.k == "adt" and i.d.name == "Iter":
                return i.a[0]
            if i.k == "adt" and i.d.name == "Rows":
                return ref(Ty("adt", [], self.row_def(i)))
            if i.k == "slice":
                return ref(i.a[0], t.d)
            if i.k == "ref" and i.k != "adt":
                return self.item_of(i)
            inner = self.item_of(i)
            return ref(inner, t.d) if inner is not None else None
        return None

    def row_def(self, t):
        return t.d.mod.defs["Row"][0]

    def occurs(self, v, t):
        t = short(t)
        if t is v:
            return True
        return t.k != "var" and any(self.occurs(v, x) for x in t.a if not isinstance(x, (str, int)))

    def unify(self, a, b):
        a, b = self.norm(a), self.norm(b)
        if a is b:
            return True
        if a.k == "var" or b.k == "var":
            if a.k != "var":
                a, b = b, a
            if b.k == "var":
                if a.kind and b.kind and a.kind != b.kind:
                    return False
                if a.kind and not b.kind:
                    a, b = b, a
                a.ref = b
                return True
            if b.k in ("never", "unknown"):
                return True
            if a.kind == "int" and not (b.k == "prim" and b.d in INTS):
                return False
            if a.kind == "float" and not (b.k == "prim" and b.d in FLOATS):
                return False
            if self.occurs(a, b):
                return False
            a.ref = b
            return True
        if "unknown" in (a.k, b.k) or "never" in (a.k, b.k) or "assoc" in (a.k, b.k):
            return True
        if a.k != b.k:
            return a.k == "dyn" or b.k == "dyn" or a.k == "param" or b.k == "param"
        if a.k == "prim":
            return a.d == b.d
        if a.k == "adt":
            if a.d is not b.d:
                return a.d.name == b.d.name and a.d.name in ("Entry",)
            return all([self.unify(x, y) for x, y in zip(a.a, b.a)])
        if a.k == "array":
            x, y = (Ty("num", [], size(t.d)) if size(t.d) is not None else t.d for t in (a, b))
            if x is not None and y is not None and "var" in (x.k, y.k):
                self.unify(x, y)
        if a.k in ("ref", "slice", "array", "range"):
            return self.unify(a.a[0], b.a[0])
        if a.k in ("tup", "fn"):
            return len(a.a) == len(b.a) and all([self.unify(x, y) for x, y in zip(a.a, b.a)])
        return True

    def subst(self, t, names):
        t = short(t)
        if t.k == "param":
            return names.get(t.d, t)
        if t.k in ("var", "prim", "never", "unknown"):
            return t
        return Ty(t.k, [self.subst(x, names) for x in t.a], t.d)

    def deref(self, t):
        """One step of what the dot does by itself."""
        t = self.norm(t)
        if t.k == "range":
            return self.iter(t.a[0])
        if t.k == "ref":
            return t.a[0]
        if t.k == "adt":
            if t.d.name == "String":
                return STR
            if t.d.name == "Vec":
                return Ty("slice", [t.a[0]])
            if t.d.name in SMART:
                return t.a[0]
        if t.k == "array":
            return Ty("slice", [t.a[0]])
        return None

    def steps(self, t):
        n = 0
        while t is not None and n < 12:
            t = self.norm(t)
            yield t
            t = self.deref(t)
            n += 1

    def const_ty(self, d):
        if d not in self.consts:
            self.consts[d] = self.ty(d.node.ty, Scope(d.mod))
        return self.consts[d]

    def fields(self, t):
        """The fields of a struct type, by name."""
        d = t.d
        names = {g[0]: t.a[i] for i, g in enumerate([g for g in d.node.gen if g[2] is None])}
        sc = Scope(d.mod, names, t)
        return {f.name: self.ty(f.ty, sc) for f in d.node.fields}

    def variant(self, t, v):
        """The types inside a variant, as pairs of name and type."""
        d = v.owner
        names = {g[0]: t.a[i] for i, g in enumerate(d.node.gen)}
        sc = Scope(d.mod, names, t)
        if v.node.fields is not None:
            return [(f.name, self.ty(f.ty, sc)) for f in v.node.fields]
        return [(str(i), self.ty(x, sc)) for i, x in enumerate(v.node.items or [])]


class Local:
    __slots__ = ("name", "ty", "mut", "node", "id")

    def __init__(self, name, ty, mut, node):
        self.name, self.ty, self.mut, self.node = name, ty, mut, node


ORD = ("max", "min", "clamp")


def is_text(t):
    return t.k == "prim" and t.d == "str" or is_adt(t, "String", "Cow")


COMPARE = ("eq", "ne", "lt", "le", "gt", "ge")


class Infer:
    def __init__(self, world, mod, me=None, generics=None, bounds=None):
        self.w = world
        self.mod = mod
        self.sc = Scope(mod, generics or {}, me, bounds)
        self.env = [{}]
        self.ret = UNIT
        self.loops = []
        self.where = None
        self.vars, self.casts, self.comparing = [], [], False

    def error(self, node, text):
        self.w.errors.append((self.mod, getattr(node, "pos", 0), self.where, text))

    def var(self, kind=None):
        v = Var(kind)
        if kind:
            self.vars.append(v)
        return v

    def ty(self, n):
        return self.w.ty(n, self.sc)

    # -- names -----------------------------------------------------------------

    def bind(self, name, ty, mut=False, node=None):
        x = Local(name, ty, mut, node)
        self.env[-1][name] = x
        if node is not None:
            node.local = x
            node.ty = ty
        return x

    def local(self, name):
        for e in reversed(self.env):
            if name in e:
                return e[name]
        return None

    # -- functions --------------------------------------------------------------

    def fn(self, f, imp=None):
        self.where = f.name
        gens = dict(self.sc.generics)
        gens.update(self.w.generic_types(f.gen, f.where, self.sc, False))
        self.sc = Scope(self.mod, gens, self.sc.me, dict(self.sc.bounds))
        for g in f.gen:
            self.sc.bounds[g[0]] = g[1]
        for t, b in f.where:
            if t.k == "path" and len(t.segs) == 1:
                self.sc.bounds[t.segs[0][0]] = self.sc.bounds.get(t.segs[0][0], []) + b
        f.scope = self.sc
        if f.me is not None:
            t = self.sc.me
            if f.me.ty is not None:
                t = self.ty(f.me.ty)
            elif f.me.ref:
                t = ref(t, f.me.mut)
            self.bind("self", t, f.me.mut, f.me)
        f.param_tys = []
        for p, t in f.params:
            t = self.ty(t)
            f.param_tys.append(t)
            self.pat(p, t)
        self.ret = self.ty(f.out)
        f.ret_ty = self.ret
        if f.body is not None:
            t = self.expr(f.body, self.ret)
            self.coerce(f.body, t, self.ret)
        self.finish()

    def finish(self):
        for s, t in self.casts:
            # A number that only a cast says something about.
            if short(s).k == "var":
                self.w.unify(short(s), t)
        for v in self.vars:
            s = short(v)
            if s.k == "var" and s.kind:
                s.ref = I32 if s.kind == "int" else F64

    # -- patterns ----------------------------------------------------------------

    def pat(self, p, t, mode=None):
        """`mode` is None, "ref" or "mut": how names bind below a reference."""
        t = self.w.norm(t)
        k = p.k
        if k == "pbind":
            d = self.pattern_const(p)
            if d is not None:
                p.k, p.path, p.const = "ppath", Node("path", p.pos, segs=[(p.name, None)]), d
                p.target = d
                p.ty = t
                return
            bt = ref(t, True) if mode == "mut" else ref(t) if mode == "ref" or p.ref else t
            self.bind(p.name, bt, p.mut, p)
            p.mode = mode or ("ref" if p.ref else None)
            if p.sub is not None:
                self.pat(p.sub, t, mode)
            return
        if k == "pwild" or k == "prest":
            p.ty = t
            return
        if k == "pref":
            p.ty = t
            self.pat(p.p, t.a[0] if t.k == "ref" else t, None)
            return
        if k == "por":
            for a in p.alts:
                self.pat(a, t, mode)
            p.ty = t
            return
        if k in ("plit", "prange"):
            while t.k == "ref" and not (k == "plit" and p.e.k in ("str", "bytes")):
                t = self.w.norm(t.a[0])
            p.ty = t
            for e in ([p.e] if k == "plit" else [x for x in (p.lo, p.hi) if x is not None]):
                self.expr(e, t)
                if e.k not in ("str", "bytes"):
                    self.w.unify(e.ty, t)
            return
        while t.k == "ref":
            mode = "mut" if t.d and mode != "ref" else "ref"
            t = self.w.norm(t.a[0])
        p.ty = t
        if k == "ptuple":
            items = p.items
            rest = next((i for i, x in enumerate(items) if x.k == "prest"), None)
            if t.k == "var":
                self.w.unify(t, Ty("tup", [Var() for _ in items]))
                t = short(t)
            if t.k != "tup":
                self.error(p, f"tuple pattern for {t}")
                t = Ty("tup", [UNKNOWN] * len(items))
            tys = t.a
            if rest is not None:
                tail = len(items) - rest - 1
                tys = tys[:rest] + [UNKNOWN] + (tys[len(tys) - tail:] if tail else [])
            for x, xt in zip(items, tys):
                self.pat(x, xt, mode)
            return
        if k == "pslice":
            el = t.a[0] if t.k in ("slice", "array") else t.a[0] if is_adt(t, "Vec") else UNKNOWN
            for x in p.items:
                if x.k == "pbind" and x.sub is not None and x.sub.k == "prest":
                    self.bind(x.name, ref(Ty("slice", [el]), mode == "mut"), False, x)
                    x.sub.ty = UNKNOWN
                else:
                    self.pat(x, el, mode)
            return
        if k in ("pts", "pstruct", "ppath"):
            d, own = self.pattern_path(p.path, t)
            p.target = d
            if d is None:
                self.error(p, f"unknown pattern {'::'.join(str(s) for s, _ in p.path.segs)}")
                return
            if own is not None:
                self.w.unify(own, t)
                t = short(t) if short(t).k == "adt" else own
            if k == "ppath":
                return
            if d.k == "variant":
                parts = self.w.variant(t, d)
            else:
                parts = list(self.w.fields(t).items())
            if k == "pts":
                items = p.items
                rest = next((i for i, x in enumerate(items) if x.k == "prest"), None)
                tys = [x for _, x in parts]
                if rest is not None:
                    tail = len(items) - rest - 1
                    tys = tys[:rest] + [UNKNOWN] + (tys[len(tys) - tail:] if tail else [])
                for x, xt in zip(items, tys):
                    self.pat(x, xt, mode)
            else:
                parts = dict(parts)
                for name, x in p.fields:
                    self.pat(x, parts.get(name, UNKNOWN), mode)
            return
        raise Bad(f"pattern {k}")

    def pattern_const(self, p):
        if p.mut or p.ref or p.sub is not None or not (p.name[0].isupper() or p.name == "_"):
            return None
        for d in self.w.prog.path(self.mod, [p.name], "value"):
            if d.k in ("const", "variant") or d.k == "struct" and d.node.unit:
                return d
        return None

    def pattern_path(self, path, t):
        names = [s for s, _ in path.segs]
        if names[0] == "Self":
            me = short(self.sc.me)
            if len(names) == 1:
                return me.d, me
            if me.d.k == "enum" and names[1] in me.d.extra["variants"]:
                return me.d.extra["variants"][names[1]], me
        ds = self.w.prog.path(self.mod, names, "value")
        ds = [d for d in ds if d.k != "fn"] or ds
        if ds and ds[0].k == "assoc":
            # An associated constant.
            return ds[0], None
        for d in ds:
            if d.k == "variant":
                return d, self.w.make(d.owner, [])
            if d.k == "struct":
                return d, self.w.make(d, [])
            if d.k == "const":
                return d, None
        return None, None

    # -- checks ----------------------------------------------------------------------

    def coerce(self, node, have, want):
        """Lets a value stand where another type is expected."""
        w = self.w
        have, want = w.norm(have), w.norm(want)
        if have.k in ("never", "unknown") or want.k == "unknown" or self.comparing and is_text(strip(have)) and is_text(strip(want)):
            return True
        if want.k == "ref" and have.k == "ref":
            target = w.norm(want.a[0])
            if target.k == "var":
                return w.unify(target, have.a[0])
            for step in w.steps(have.a[0]):
                if self.same_head(step, target):
                    ok = w.unify(step, target)
                    if not ok:
                        break
                    return True
            if target.k == "dyn":
                return True
        elif want.k == "ref" and want.a and have.k == "adt" and have.d.name in SMART:
            return True
        if is_adt(want, "Box") and is_adt(have, "Box") and w.norm(want.a[0]).k in ("dyn", "fn"):
            if w.norm(have.a[0]).k != "dyn" and w.norm(want.a[0]).k == "dyn":
                self.as_dyn(node, have.a[0])
            return True
        if want.k == "fn" and strip(have).k == "fn":
            return w.unify(strip(have), want)
        self.by_trait(node, have, want)
        ok = w.unify(have, want)
        if not ok:
            self.error(node, f"{show(have)} where {show(want)} is expected ({node.k})")
        return ok

    def by_trait(self, node, have, want):
        """Finds the values inside a fresh Option or Result that become something known by its trait."""
        w = self.w
        have, want = w.norm(have), w.norm(want)
        if have.k != "adt" or want.k != "adt" or have.d is not want.d or have.d.name not in ("Option", "Result", "Box"):
            return
        if have.d.name == "Box":
            if w.norm(want.a[0]).k == "dyn" and w.norm(have.a[0]).k not in ("dyn", "var"):
                self.as_dyn(node, w.norm(have.a[0]))
        elif node.k == "block" and node.tail is not None:
            self.by_trait(node.tail, have, want)
        elif node.k == "if" and node.other is not None:
            self.by_trait(node.then, have, want)
            self.by_trait(node.other, have, want)
        elif node.k == "match":
            for a in node.arms:
                self.by_trait(a.body, have, want)
        elif node.k == "call" and node.f.k == "path" and node.args and node.f.segs[-1][0] in ("Some", "Ok", "Err"):
            i = int(node.f.segs[-1][0] == "Err")
            self.by_trait(node.args[0], have.a[i], want.a[i])

    def as_dyn(self, node, t):
        """Notes where a concrete type becomes something that is known by its trait."""
        if node.k == "block" and node.tail is not None:
            self.as_dyn(node.tail, t)
        elif node.k == "if":
            self.as_dyn(node.then, t)
            self.as_dyn(node.other, t)
        elif node.k == "match":
            for a in node.arms:
                self.as_dyn(a.body, t)
        else:
            node.as_dyn = t

    def same_head(self, a, b):
        a, b = short(a), short(b)
        if a.k != b.k:
            return a.k == "var" and not a.kind or a.k == "var" and b.k == "prim"
        if a.k == "adt":
            return a.d is b.d
        if a.k == "prim":
            return a.d == b.d
        return True

    # -- expressions --------------------------------------------------------------------

    def expr(self, e, want=None):
        t = getattr(self, "x_" + e.k)(e, want)
        e.ty = t
        return t

    def x_num(self, e, want):
        if e.suffix:
            return prim(e.suffix)
        kind = "float" if e.float else "int"
        if want is not None:
            t = strip(want)
            if t.k == "prim" and t.d in (FLOATS if e.float else INTS):
                return t
            if t.k == "var" and t.kind == kind:
                return t
        return self.var(kind)

    def x_str(self, e, want):
        return ref(STR)

    def x_bytes(self, e, want):
        return ref(Ty("array", [U8], len(e.value)))

    def x_byte(self, e, want):
        return U8

    def x_char(self, e, want):
        return CHAR

    def x_bool(self, e, want):
        return BOOL

    def x_tuple(self, e, want):
        want = self.w.norm(want) if want is not None else None
        wants = want.a if want is not None and want.k == "tup" and len(want.a) == len(e.items) else [None] * len(e.items)
        out = []
        for x, wx in zip(e.items, wants):
            t = self.expr(x, wx)
            if wx is not None:
                self.coerce(x, t, wx)
                t = wx if self.w.norm(wx).k != "var" else t
            out.append(t)
        return Ty("tup", out) if e.items else UNIT

    def element(self, want):
        want = self.w.norm(want) if want is not None else None
        if want is not None:
            while want.k == "ref":
                want = self.w.norm(want.a[0])
            if want.k in ("slice", "array") or is_adt(want, "Vec"):
                return want.a[0]
        return None

    def x_array(self, e, want):
        el = self.element(want) or Var()
        for x in e.items:
            self.coerce(x, self.expr(x, el), el)
        return Ty("array", [el], len(e.items))

    def x_repeat(self, e, want):
        el = self.element(want) or Var()
        self.coerce(e.e, self.expr(e.e, el), el)
        self.coerce(e.n, self.expr(e.n, USIZE), USIZE)
        if getattr(e, "vec", False):
            return self.w.vec(el)
        return Ty("array", [el], self.w.count(e.n, self.sc))

    def x_block(self, e, want):
        self.env.append({})
        mod, sc = self.mod, self.sc
        diverges = False
        for s in e.stmts:
            if self.stmt(s):
                diverges = True
        if e.tail is not None:
            t = self.expr(e.tail, want)
        else:
            t = NEVER if diverges else UNIT
        self.env.pop()
        self.mod, self.sc = mod, sc
        return t

    x_unsafe = lambda self, e, want: self.expr(e.body, want)

    def stmt(self, s):
        """True if nothing runs after it."""
        if s.k == "let":
            t = self.ty(s.ty) if s.ty is not None else None
            if s.init is not None:
                got = self.expr(s.init, t)
                if t is None:
                    t = got
                else:
                    self.coerce(s.init, got, t)
            if s.other is not None:
                self.expr(s.other, None)
            s.declared = t if t is not None else Var()
            self.pat(s.pat, s.declared)
            return False
        if s.k == "expr":
            t = self.expr(s.e, UNIT if not s.semi and s.e.k not in ("match", "if") else None)
            return short(t).k == "never"
        if s.k == "item":
            item = s.item
            item.mod = self.mod
            if item.k == "constdef":
                t = self.ty(item.ty)
                self.coerce(item.value, self.expr(item.value, t), t)
                self.bind(item.name, t, False, item)
            elif item.k == "fn":
                self.nested(item)
            elif item.k == "use":
                self.overlay(item)
            elif item.k in ("structdef", "enumdef"):
                if not any(d.node is item for d in self.mod.defs.get(item.name, [])):
                    self.w.prog.place(self.mod, item)
            elif item.k == "impldef":
                self.w.prog.place(self.mod, item)
                self.w.add_impl(self.mod, item)
            else:
                self.error(s, f"inner item {item.k}")
            return False
        raise Bad(f"statement {s.k}")

    def overlay(self, item):
        """Names brought in inside a block hide those of the module until the block ends."""
        over = copy.copy(self.mod)
        names = {n for _, n in item.tree}
        over.defs = {k: v for k, v in over.defs.items() if k not in names}
        over.uses = [u for u in over.uses if u[1] not in names] + [(p, n, False) for p, n in item.tree if n != "*"]
        over.globs = over.globs + [(p, n, False) for p, n in item.tree if n == "*"]
        self.mod = over
        self.sc = Scope(over, self.sc.generics, self.sc.me, self.sc.bounds)

    def nested(self, f):
        inner = Infer(self.w, self.mod, self.sc.me, dict(self.sc.generics))
        inner.env = [dict((k, v) for e in self.env for k, v in e.items() if short(v.ty).k == "fn")]
        inner.fn(f)
        ins = f.param_tys
        x = self.bind(f.name, Ty("fn", ins + [f.ret_ty], "fn"), False, f)
        x.node = f

    def x_path(self, e, want):
        segs = e.segs
        if len(segs) == 1 and isinstance(segs[0][0], str):
            x = self.local(segs[0][0])
            if x is not None:
                e.local = x
                return x.ty
            if segs[0][0] in self.sc.generics:
                e.const_generic = segs[0][0]
                return USIZE
        return self.path_value(e, want)

    def path_value(self, e, want):
        w = self.w
        first = e.segs[0][0]
        names = [s for s, _ in e.segs]
        gens = [t for _, a in e.segs if a for t in a if t.k != "const"]
        if not isinstance(first, str):
            owner = self.ty(first.ty)
            return self.assoc_value(e, owner, names[1], gens)
        if first == "Self" and self.sc.me is not None:
            me = self.sc.me
            if len(names) == 1:
                return self.struct_value(e, short(me).d, me)
            m = short(me)
            if m.k == "adt" and m.d.k == "enum" and names[1] in m.d.extra["variants"]:
                return self.variant_value(e, m.d.extra["variants"][names[1]], m)
            return self.assoc_value(e, me, names[1], gens)
        if first in self.sc.generics and len(names) == 2:
            return self.assoc_value(e, self.sc.generics[first], names[1], gens)
        if first in PRIMS and len(names) == 2 and not self.w.prog.find(self.mod, first, "type"):
            return self.assoc_value(e, prim(first), names[1], gens)
        ds = w.prog.path(self.mod, names, "value")
        if not ds:
            self.error(e, f"unknown name {'::'.join(names)}")
            return UNKNOWN
        d = next((x for x in ds if x.k != "assoc"), ds[0])
        e.target = d
        if d.k == "const":
            return w.const_ty(d)
        if d.k == "fn":
            return self.fn_value(e, d, gens)
        if d.k == "variant":
            args = [self.ty(t) for s, a in e.segs[-2:-1] for t in (a or [])] or [self.ty(t) for t in (e.segs[-1][1] or [])]
            return self.variant_value(e, d, w.make(d.owner, args))
        if d.k == "struct":
            return self.struct_value(e, d, w.make(d, [self.ty(t) for t in gens]))
        if d.k == "assoc":
            o = d.owner
            args = [self.ty(t) for t in (e.segs[-2][1] or []) if t.k != "const"]
            fn_gens = [t for t in (e.segs[-1][1] or [])]
            if o.k == "trait":
                item = o.extra["items"].get(d.name)
                if item is None:
                    self.error(e, f"unknown {o.name}::{d.name}")
                    return UNKNOWN
                e.target = item
                names_ = {g[0]: Var() for g in item.node.gen}
                sc = Scope(item.mod, names_, Var())
                return self.signature(e, item.node, sc)
            return self.assoc_value(e, w.make(o, args), d.name, fn_gens)
        self.error(e, f"path to {d}")
        return UNKNOWN

    def fn_value(self, e, d, gens):
        names = self.w.generic_types(d.node.gen, d.node.where, Scope(d.mod), True)
        for g, t in zip([g for g in d.node.gen], gens):
            self.w.unify(names[g[0]], self.ty(t))
        numbers = [t for t in e.segs[-1][1] or [] if t.k == "const"]
        for g, t in zip([g for g in d.node.gen if g[2] is not None], numbers):
            self.w.unify(names[g[0]], Ty("num", [], self.w.count(t.value, self.sc)))
        return self.signature(e, d.node, Scope(d.mod, names))

    def signature(self, e, f, sc):
        ins = []
        if f.me is not None:
            t = sc.me
            ins.append(ref(t, f.me.mut) if f.me.ref else t)
        ins += [self.w.ty(t, sc) for _, t in f.params]
        e.fn = f
        e.fn_scope = sc
        return Ty("fn", ins + [self.w.ty(f.out, sc)], "fn")

    def variant_value(self, e, v, t):
        e.target = v
        parts = self.w.variant(t, v)
        if v.node.items is not None:
            return Ty("fn", [x for _, x in parts] + [t], "variant")
        return t

    def struct_value(self, e, d, t):
        e.target = d
        if d.node.tuple:
            return Ty("fn", list(self.w.fields(t).values()) + [t], "struct")
        return t

    def assoc_value(self, e, owner, name, gens):
        """`Type::name` as a value."""
        w = self.w
        owner = w.norm(owner)
        e.owner = owner
        if name == "from":
            e.convert = "from"
            v = Var()
            return Ty("fn", [v, owner], "from")
        if name == "try_from":
            e.convert = "try_from"
            return Ty("fn", [Var(), w.result(owner, w.adt("ParseError"))], "from")
        if name == "default":
            e.convert = "default"
            found = self.lookup(owner, "default")
            if found:
                e.fn = found[1]
                e.impl = found[0]
            return Ty("fn", [owner], "default")
        if name in ("to_string", "to_owned", "clone") and owner.k != "param":
            e.std_value = name
            return Ty("fn", [ref(owner), w.string if name == "to_string" or strip(owner).k == "prim" and strip(owner).d == "str" else owner], "fn")
        found = self.lookup(owner, name)
        if found is None:
            for step in list(w.steps(owner))[1:]:
                found = self.lookup(step, name)
                if found is not None:
                    owner = step
                    break
        if found is None:
            if owner.k == "param":
                for b in self.sc.bounds.get(owner.d, []):
                    for d in w.prog.path(self.mod, [s for s, _ in b.segs], "type"):
                        if d.k == "trait" and name in d.extra["items"]:
                            item = d.extra["items"][name]
                            e.target = item
                            return self.signature(e, item.node, Scope(item.mod, {g[0]: Var() for g in item.node.gen}, owner))
            self.error(e, f"unknown {show(owner)}::{name}")
            return UNKNOWN
        imp, item, mod = found
        names = {g[0]: Var() for g in imp.gen}
        me = w.ty(imp.ty, Scope(mod, names)) if imp.ty is not None else owner
        if self.pseudo(me):
            me = owner
        else:
            w.unify(me, owner)
        if item.k == "constdef":
            e.assoc_const = item
            e.impl = imp
            sc = Scope(mod, names, me)
            return w.ty(item.ty, sc)
        e.impl = imp
        names.update(w.generic_types(item.gen, item.where, Scope(mod, names, me), True))
        for g, t in zip(item.gen, gens):
            w.unify(names[g[0]], self.ty(t))
        return self.signature(e, item, Scope(mod, names, me))

    def pseudo(self, t):
        t = short(t)
        return t.k == "adt" and t.d.name in ("Int", "Float", "Bool", "Char", "Str", "Any", "Range")

    def lookup(self, t, name):
        """An inherent or trait method of exactly this type."""
        key = self.w.key(t)
        if key is None:
            return None
        found = self.w.methods.get(key, {}).get(name)
        if not found:
            return None
        if len(found) > 1:
            fitting = []
            for f in found:
                names = {g[0]: Var() for g in f[0].gen}
                me = self.w.ty(f[0].ty, Scope(f[2] if f[1].k != "fn" or f[0].trait is None else getattr(f[0], "mod", f[2]), names))
                if self.pseudo(me) or self.could(me, t):
                    fitting.append(f)
            found = fitting or found
            found = [f for f in found if f[0].trait is None] or found
        return found[0]

    def could(self, a, b):
        """Whether two types might be the same, without solving anything."""
        a, b = self.w.norm(a), self.w.norm(b)
        if a.k in ("var", "unknown", "assoc") or b.k in ("var", "unknown", "assoc"):
            return True
        if a.k != b.k:
            return False
        if a.k == "adt":
            return a.d is b.d and all(self.could(x, y) for x, y in zip(a.a, b.a))
        if a.k == "prim":
            return a.d == b.d
        if a.k == "param":
            return a.d == b.d
        if a.k in ("ref", "slice", "array"):
            return self.could(a.a[0], b.a[0])
        if a.k in ("tup", "fn"):
            return len(a.a) == len(b.a) and all(self.could(x, y) for x, y in zip(a.a, b.a))
        return True

    # -- calls ---------------------------------------------------------------------------

    def args(self, args, params):
        """Closures come last, when the other arguments have said what the generics are."""
        late = []
        for i, a in enumerate(args):
            p = params[i] if i < len(params) else None
            if a.k == "closure":
                late.append((a, p))
                continue
            t = self.expr(a, p)
            if p is not None:
                self.coerce(a, t, p)
        for a, p in late:
            t = self.expr(a, p)
            if p is not None:
                self.coerce(a, t, p)

    def x_call(self, e, want):
        f = e.f
        t = self.w.norm(self.expr(f))
        t = next((s for s in self.w.steps(t) if s.k == "fn"), t)
        if t.k != "fn":
            if t.k != "unknown":
                self.error(e, f"call of {show(t)}")
            for a in e.args:
                self.expr(a)
            return UNKNOWN
        if t.d == "default":
            return t.a[-1]
        if t.d == "from":
            x = self.expr(e.args[0], None)
            self.w.unify(t.a[0], x)
            target = self.w.norm(t.a[-1])
            if is_adt(target, "Vec", "BTreeMap", "HashMap", "BTreeSet", "HashSet") and self.item_from(x) is not None:
                self.fill_collection(target, self.item_from(x))
            return t.a[-1]
        params = t.a[:-1]
        e.params = params
        if want is not None and t.a[-1].k in ("adt", "tup", "ref") and not self.is_coercing(want):
            if self.could(t.a[-1], want):
                self.w.unify(t.a[-1], want)
        self.args(e.args, params)
        return t.a[-1]

    def is_coercing(self, want):
        want = self.w.norm(want)
        return want.k in ("ref", "dyn", "var", "unknown") or any(self.is_coercing_deep(x) for x in want.a)

    def is_coercing_deep(self, t):
        t = self.w.norm(t)
        return t.k == "dyn" or t.k not in ("var", "fn") and any(self.is_coercing_deep(x) for x in t.a)

    def item_from(self, t):
        return self.w.item_of(t)

    def fill_collection(self, target, item):
        """Ties the element types of a collection to what goes in."""
        w = self.w
        t = w.norm(target)
        item = w.norm(item)
        if is_adt(t, "Vec", "VecDeque", "BTreeSet", "HashSet"):
            w.unify(t.a[0], item)
        elif is_adt(t, "BTreeMap", "HashMap") and item.k == "tup" and len(item.a) == 2:
            w.unify(t.a[0], item.a[0])
            w.unify(t.a[1], item.a[1])
        elif is_adt(t, "Result") and is_adt(item, "Result"):
            w.unify(t.a[1], item.a[1])
            self.fill_collection(t.a[0], item.a[0])
        elif is_adt(t, "Option") and is_adt(item, "Option"):
            self.fill_collection(t.a[0], item.a[0])

    def x_method(self, e, want):
        w = self.w
        name = e.name
        recv = w.norm(self.expr(e.e))
        base = strip(recv)
        if name == "clone" and not e.args:
            e.std = "clone"
            return recv.a[0] if recv.k == "ref" else recv
        if name == "to_string" and not e.args:
            e.std = "to_string"
            return w.string
        if name == "to_owned" and not e.args:
            e.std = "to_owned"
            if base.k == "prim" and base.d == "str":
                return w.string
            if base.k == "slice":
                return w.vec(base.a[0])
            return recv.a[0] if recv.k == "ref" else recv
        if name in ("into", "try_into") and not e.args and not self.lookup(base, name):
            e.std = name
            out = want if want is not None and w.norm(want).k != "unknown" else Var()
            return out if name == "into" else (out if is_adt(out, "Result") else w.result(Var(), w.adt("ParseError")))
        if name == "borrow" and not self.lookup(base, "borrow"):
            e.std = "borrow"
            return recv
        if name in COMPARE and len(e.args) == 1 and not is_adt(base, "Iter") and not self.lookup(base, name):
            e.std = name
            self.expr(e.args[0], recv)
            return BOOL
        if name in ("cmp", "partial_cmp") and len(e.args) == 1 and not self.lookup(base, name):
            e.std = name
            self.expr(e.args[0], recv)
            o = w.adt("Ordering")
            return o if name == "cmp" else w.option(o)
        if name in ORD and e.args and not is_adt(base, "Iter") and not self.lookup(base, name):
            e.std = name
            ts = [self.expr(a, recv) for a in e.args]
            if base.k == "prim" and not all(w.norm(t).k == "ref" for t in ts):
                recv = base
            for a, t in zip(e.args, ts):
                self.coerce(a, t, recv)
            return recv
        found = None
        for depth, step in enumerate(w.steps(recv)):
            if step.k == "param":
                found = self.bound_method(step, name)
            elif step.k == "dyn":
                for d in step.d:
                    if name in d.extra.get("items", {}):
                        item = d.extra["items"][name]
                        found = (None, item.node, item.mod)
                        e.trait = d
            elif step.k == "fn":
                break
            else:
                found = self.lookup(step, name)
            if found:
                break
        if not found:
            if base.k not in ("unknown",):
                self.error(e, f"no method {name} on {show(recv)}")
            for a in e.args:
                self.expr(a)
            return UNKNOWN
        imp, item, mod = found
        e.fn, e.impl, e.fn_mod, e.depth, e.recv = item, imp, mod, depth, step
        names = {g[0]: Var() for g in imp.gen} if imp is not None else {}
        me = step
        if imp is not None:
            imod = getattr(imp, "mod", mod)
            shape = w.ty(imp.ty, Scope(imod, names))
            if not self.pseudo(shape):
                w.unify(shape, step)
                if is_adt(shape, "Slice"):
                    w.unify(shape.a[0], step.a[0])
            elif is_adt(shape, "Range") and step.k == "range":
                w.unify(shape.a[0], step.a[0])
        names.update(w.generic_types(item.gen, item.where, Scope(mod, names, me), True))
        sc = Scope(mod, names, me)
        for g, t in zip(item.gen, e.gen or []):
            w.unify(names[g[0]], self.ty(t))
        params = [w.ty(t, sc) for _, t in item.params]
        out = w.ty(item.out, sc)
        special = getattr(self, "m_" + name, None)
        if special is not None and mod.pkg.name == "std":
            got = special(e, step, params, out, names, want)
            if got is not None:
                return got
        e.params = params
        if want is not None and mod.pkg.name == "std" and name in ("unwrap_or", "unwrap_or_default", "unwrap", "unwrap_or_else"):
            o = w.norm(out)
            if o.k == "var":
                if o.kind and w.norm(want).k == "prim":
                    w.unify(o, want)
        self.args(e.args, params)
        out = self.settle(out)
        return out

    def settle(self, t):
        """Solves the associated types that are known now."""
        w = self.w
        t = w.norm(t)
        if t.k in ("var", "prim", "never", "unknown", "param", "assoc"):
            return t
        return Ty(t.k, [self.settle(x) for x in t.a], t.d)

    def bound_method(self, t, name):
        for b in self.sc.bounds.get(t.d, []):
            if b.k != "path":
                continue
            for d in self.w.prog.path(self.mod, [s for s, _ in b.segs], "type"):
                if d.k == "trait" and name in d.extra.get("items", {}):
                    item = d.extra["items"][name]
                    return None, item.node, item.mod
        return None

    # Methods of the library whose types depend on the arguments in a special way.

    def m_get(self, e, step, params, out, names, want):
        if step.k not in ("slice", "array"):
            return None
        i = self.w.norm(self.expr(e.args[0], USIZE))
        mut = e.name == "get_mut"
        if i.k == "range":
            self.w.unify(i.a[0], USIZE)
            return self.w.option(ref(Ty("slice", [step.a[0]]), mut))
        self.w.unify(i, USIZE)
        return self.w.option(ref(step.a[0], mut))

    m_get_mut = m_get

    def m_map(self, e, step, params, out, names, want):
        if step.k != "array":
            return None
        e.params = params
        self.args(e.args, params)
        return Ty("array", [self.settle(out).a[0]], step.d)

    def m_collect(self, e, step, params, out, names, want):
        w = self.w
        b = w.norm(out)
        if b.k == "var" and want is not None:
            t = w.norm(want)
            if t.k == "adt":
                w.unify(b, t)
        b = w.norm(out)
        if b.k == "var":
            e.open_collect = (b, step.a[0])
            return b
        self.fill_collection(b, step.a[0])
        return b

    def m_sum(self, e, step, params, out, names, want):
        w = self.w
        b = w.norm(out)
        if b.k == "var" and want is not None and w.norm(want).k in ("prim", "var"):
            w.unify(b, want)
            b = w.norm(out)
        if b.k == "var":
            w.unify(b, strip(step.a[0]))
        return w.norm(out)

    m_product = m_sum

    def m_partition(self, e, step, params, out, names, want):
        w = self.w
        if want is not None:
            w.unify(out, want)
        self.args(e.args, params)
        for x in w.norm(out).a:
            if w.norm(x).k == "var":
                w.unify(x, w.vec(step.a[0]))
            else:
                self.fill_collection(x, step.a[0])
        return out

    def m_unzip(self, e, step, params, out, names, want):
        w = self.w
        if want is not None:
            w.unify(out, want)
        item = w.norm(step.a[0])
        for x, i in zip(w.norm(out).a, item.a):
            if w.norm(x).k == "var":
                w.unify(x, w.vec(i))
            else:
                self.fill_collection(x, i)
        return out

    def m_extend(self, e, step, params, out, names, want):
        t = self.expr(e.args[0], None)
        item = self.w.item_of(t)
        if item is not None and is_adt(e.recv, "Vec", "VecDeque", "BTreeSet", "HashSet"):
            el = self.w.norm(e.recv.a[0])
            i = self.w.norm(item)
            if i.k == "ref" and el.k not in ("ref", "var"):
                i = i.a[0]
            self.w.unify(el, i)
        elif item is not None and e.recv.k == "adt" and len(e.recv.a) == 2:
            self.fill_collection(e.recv, item)
        return UNIT

    def m_zip(self, e, step, params, out, names, want):
        if not is_adt(e.recv, "Iter"):
            return None
        t = self.expr(e.args[0], None)
        item = self.w.item_of(t)
        if item is None:
            self.error(e, f"zip with {show(t)}")
            item = UNKNOWN
        return self.w.iter(Ty("tup", [step.a[0], item]))

    def m_chain(self, e, step, params, out, names, want):
        t = self.expr(e.args[0], None)
        item = self.w.item_of(t)
        if item is not None:
            self.w.unify(step.a[0], item)
        return self.w.iter(step.a[0])

    def m_flatten(self, e, step, params, out, names, want):
        if not is_adt(e.recv, "Iter"):
            return None
        item = self.w.item_of(step.a[0])
        return self.w.iter(item if item is not None else UNKNOWN)

    def m_flat_map(self, e, step, params, out, names, want):
        self.args(e.args, params)
        item = self.w.item_of(names["U"])
        if item is None:
            self.error(e, f"flat_map to {show(names['U'])}")
            item = UNKNOWN
        return self.w.iter(item)

    def m_parse(self, e, step, params, out, names, want):
        w = self.w
        if want is not None:
            t = w.norm(want)
            if is_adt(t, "Result") and w.norm(names["T"]).k == "var":
                w.unify(names["T"], t.a[0])
        return out

    def m_concat(self, e, step, params, out, names, want):
        el = strip(step.a[0])
        if el.k == "prim" and el.d == "str" or is_adt(el, "String"):
            return self.w.string
        return self.w.vec(el.a[0]) if el.k in ("slice", "array", "adt") else UNKNOWN

    def m_join(self, e, step, params, out, names, want):
        el = strip(step.a[0])
        if el.k == "prim" or is_adt(el, "String"):
            return None
        self.expr(e.args[0], None)
        return self.w.vec(el.a[0])

    def m_replace(self, e, step, params, out, names, want):
        return None

    # -- the other expressions -----------------------------------------------------------------

    def x_closure(self, e, want):
        w = self.w
        want = w.norm(want) if want is not None else None
        self.env.append({})
        ins = []
        wants = want.a[:-1] if want is not None and want.k == "fn" else []
        for i, (p, t) in enumerate(e.params):
            pt = wants[i] if i < len(wants) else Var()
            if t is not None:
                given = self.ty(t)
                w.unify(given, pt)
                pt = given
            ins.append(pt)
            self.pat(p, self.settle(pt))
        out = self.ty(e.out) if e.out is not None else (want.a[-1] if want is not None and want.k == "fn" else Var())
        save, self.ret = self.ret, out
        loops, self.loops = self.loops, []
        t = self.expr(e.body, out)
        self.coerce(e.body, t, out)
        self.ret, self.loops = save, loops
        self.env.pop()
        e.ret_ty = out if w.norm(out).k != "var" else t
        return Ty("fn", ins + [out], "closure")

    def x_try(self, e, want):
        w = self.w
        inner_want = None
        if want is not None and self.w.norm(want).k not in ("unknown",):
            r = short(self.ret)
            kind = None
            if is_adt(r, "Result"):
                kind = w.result(want, Var())
            inner_want = kind
        t = w.norm(self.expr(e.e, inner_want if e.e.k in ("call", "method") else None))
        if is_adt(t, "Result"):
            e.kind = "result"
            r = w.norm(self.ret)
            if r.k == "var":
                w.unify(r, w.result(Var(), t.a[1]))
            return t.a[0]
        if is_adt(t, "Option"):
            e.kind = "option"
            r = w.norm(self.ret)
            if r.k == "var":
                w.unify(r, w.option(Var()))
            return t.a[0]
        if t.k != "unknown":
            self.error(e, f"? on {show(t)}")
        e.kind = None
        return UNKNOWN

    def x_unary(self, e, want):
        if e.op == "*":
            t = self.w.norm(self.expr(e.e, None))
            d = self.w.deref(t)
            if d is None:
                if t.k != "unknown":
                    self.error(e, f"* on {show(t)}")
                return UNKNOWN
            return self.w.norm(d)
        t = self.expr(e.e, want)
        return strip(t)

    def x_ref(self, e, want):
        w = self.w
        inner = None
        if want is not None:
            t = w.norm(want)
            if t.k == "ref":
                inner = t.a[0]
        return ref(self.expr(e.e, inner), e.mut)

    def x_as(self, e, want):
        t = self.ty(e.ty)
        e.to = t
        got = self.expr(e.e, None)
        s = short(got)
        if s.k == "var" and s.kind == "int" and short(t).k == "prim" and short(t).d in INTS:
            self.casts.append((s, t))
        return t

    def x_binary(self, e, want):
        w = self.w
        op = e.op
        if op in ("&&", "||"):
            self.expr(e.l, BOOL)
            self.expr(e.r, BOOL)
            return BOOL
        if op in ("==", "!=", "<", ">", "<=", ">="):
            a = self.expr(e.l, None)
            # Texts of any kind may be compared, also inside lists.
            old, self.comparing = self.comparing, True
            b = self.expr(e.r, a)
            self.comparing = old
            x, y = strip(a), strip(b)
            if not self.text_like(x, y):
                w.unify(x, y)
            return BOOL
        a = self.expr(e.l, want if op not in ("<<", ">>") else want)
        x = strip(a)
        b = self.expr(e.r, x if op not in ("<<", ">>") else None)
        y = strip(b)
        if op in ("<<", ">>"):
            return x
        if x.k == "adt":
            if x.d.name == "Instant" and op == "-" and is_adt(y, "Instant"):
                return w.adt("Duration")
            if x.d.name == "SystemTime" and op == "-" and is_adt(y, "SystemTime"):
                return w.adt("Duration")
            return x
        if y.k == "adt" and y.d.name == "Duration":
            return y
        if not w.unify(x, y):
            self.error(e, f"{show(x)} {op} {show(y)}")
        return x

    def text_like(self, a, b):
        def seq(t):
            return t.k in ("slice", "array") or is_adt(t, "Vec")

        if seq(a) and seq(b):
            if not (is_text(strip(a.a[0])) and is_text(strip(b.a[0]))):
                self.w.unify(a.a[0], b.a[0])
            return True
        return is_text(a) and is_text(b)

    def x_assign(self, e, want):
        t = self.expr(e.l, None)
        r = self.expr(e.r, t if e.op not in ("<<=", ">>=") else None)
        if e.op == "=":
            self.coerce(e.r, r, t)
        elif e.op not in ("<<=", ">>=") and strip(t).k != "adt":
            if not self.w.unify(strip(t), strip(r)):
                self.error(e, f"{show(t)} {e.op} {show(r)}")
        return UNIT

    def x_range(self, e, want):
        v = Var()
        for x in (e.lo, e.hi):
            if x is not None:
                t = self.expr(x, v)
                self.w.unify(strip(t), v)
        return Ty("range", [v], e.closed)

    def x_index(self, e, want):
        w = self.w
        t = w.norm(self.expr(e.e, None))
        for step in w.steps(t):
            if step.k == "slice":
                i = w.norm(self.expr(e.i, USIZE))
                if i.k == "range":
                    w.unify(i.a[0], USIZE)
                    return step
                w.unify(i, USIZE)
                return w.norm(step.a[0])
            if step.k == "prim" and step.d == "str":
                i = w.norm(self.expr(e.i, None))
                if i.k == "range":
                    w.unify(i.a[0], USIZE)
                return step
            if step.k == "adt" and step.d.name in ("BTreeMap", "HashMap"):
                self.expr(e.i, None)
                return step.a[1]
            if step.k == "adt" and step.d.name == "VecDeque":
                self.expr(e.i, USIZE)
                return step.a[0]
        self.expr(e.i, None)
        if t.k != "unknown":
            self.error(e, f"index of {show(t)}")
        return UNKNOWN

    def x_field(self, e, want):
        w = self.w
        t = w.norm(self.expr(e.e, None))
        for step in w.steps(t):
            if step.k == "tup" and e.name.isdigit() and int(e.name) < len(step.a):
                return w.norm(step.a[int(e.name)])
            if step.k == "adt" and step.d.k == "struct":
                f = w.fields(step)
                if e.name in f:
                    e.of = step
                    return w.norm(f[e.name])
        if t.k != "unknown":
            self.error(e, f"no field {e.name} in {show(t)}")
        return UNKNOWN

    def branch(self, node, t, out):
        """Joins the type of one branch into the result."""
        w = self.w
        t = w.norm(t)
        o = w.norm(out)
        if t.k == "never":
            return
        if o.k == "var" and not o.kind:
            w.unify(o, t)
        else:
            self.coerce(node, t, o)

    def result_ty(self, want):
        if want is not None and self.w.norm(want).k != "unknown":
            return want
        return Var()

    def x_if(self, e, want):
        self.env.append({})
        self.expr(e.cond, BOOL)
        if e.other is None:
            self.expr(e.then, UNIT)
            self.env.pop()
            return UNIT
        out = self.result_ty(want)
        a = self.expr(e.then, want)
        self.env.pop()
        b = self.expr(e.other, want if want is not None else (a if self.w.norm(a).k != "never" else None))
        if self.w.norm(a).k == "never" and self.w.norm(b).k == "never":
            return NEVER
        self.branch(e.then, a, out)
        self.branch(e.other, b, out)
        return self.w.norm(out)

    def x_is(self, e, want):
        t = self.expr(e.e, None)
        self.pat(e.pat, t)
        return BOOL

    def x_match(self, e, want):
        t = self.expr(e.e, None)
        out = self.result_ty(want)
        all_never = True
        for a in e.arms:
            self.env.append({})
            self.pat(a.pat, t)
            if a.guard is not None:
                self.expr(a.guard, BOOL)
            o = self.w.norm(out)
            got = self.expr(a.body, want if want is not None else (o if o.k != "var" or o.kind else None))
            if self.w.norm(got).k != "never":
                all_never = False
            self.branch(a.body, got, out)
            self.env.pop()
        return NEVER if all_never else self.w.norm(out)

    def x_for(self, e, want):
        t = self.w.norm(self.expr(e.it, None))
        item = self.w.item_of(t)
        if item is None:
            if t.k != "unknown":
                self.error(e, f"for over {show(t)}")
            item = UNKNOWN
        self.env.append({})
        self.pat(e.pat, item)
        self.loops.append((e, None))
        self.expr(e.body, UNIT)
        self.loops.pop()
        self.env.pop()
        return UNIT

    def x_while(self, e, want):
        self.env.append({})
        self.expr(e.cond, BOOL)
        self.loops.append((e, None))
        self.expr(e.body, UNIT)
        self.loops.pop()
        self.env.pop()
        return UNIT

    def x_loop(self, e, want):
        v = want if want is not None else Var()
        e.breaks = 0
        self.loops.append((e, v))
        self.expr(e.body, UNIT)
        self.loops.pop()
        if not e.breaks:
            return NEVER
        t = self.w.norm(v)
        return UNIT if t.k == "var" and not t.kind else t

    def x_break(self, e, want):
        target = None
        for node, v in reversed(self.loops):
            if e.label is None or getattr(node, "label", None) == e.label:
                target = (node, v)
                break
        if target is not None:
            node, v = target
            node.breaks = getattr(node, "breaks", 0) + 1
            if e.e is not None:
                self.branch(e.e, self.expr(e.e, v), v)
        elif e.e is not None:
            self.expr(e.e, None)
        return NEVER

    def x_continue(self, e, want):
        return NEVER

    def x_return(self, e, want):
        if e.e is not None:
            t = self.expr(e.e, self.ret)
            self.coerce(e.e, t, self.ret)
        e.fn_ret = self.ret
        return NEVER

    def x_struct(self, e, want):
        w = self.w
        names = [s for s, _ in e.path.segs]
        own = None
        if names[0] == "Self":
            me = short(self.sc.me)
            if len(names) == 1:
                d, own = me.d, me
            else:
                d, own = me.d.extra["variants"][names[1]], me
        else:
            ds = [d for d in w.prog.path(self.mod, names, "type") if d.k in ("struct", "type")] + [
                d for d in w.prog.path(self.mod, names, "value") if d.k == "variant"]
            if not ds:
                self.error(e, f"unknown struct {'::'.join(names)}")
                return UNKNOWN
            d = ds[0]
            given = [self.ty(t) for t in (e.path.segs[-1][1] or [])]
            if d.k == "variant":
                own = w.make(d.owner, given)
            else:
                own = w.make(d, given)
                d = own.d
        e.target = d
        if want is not None and not self.is_coercing(want) and self.could(own, want):
            w.unify(own, want)
        parts = dict(w.variant(own, d)) if d.k == "variant" else w.fields(own)
        e.field_tys = parts
        for name, x in e.fields:
            p = parts.get(name)
            if p is None:
                self.error(e, f"no field {name} in {show(own)}")
                p = UNKNOWN
            self.coerce(x, self.expr(x, p), p)
        if e.base is not None:
            self.coerce(e.base, self.expr(e.base, own), own)
        return own

    def x_mac(self, e, want):
        w = self.w
        n = e.name
        if n == "vec":
            el = self.element(want) or Var()
            for x in e.items:
                self.coerce(x, self.expr(x, el), el)
            return w.vec(el)
        if n == "matches":
            t = self.expr(e.e, None)
            self.env.append({})
            self.pat(e.pat, t)
            if e.guard is not None:
                self.expr(e.guard, BOOL)
            self.env.pop()
            return BOOL
        if n == "object":
            for _, x in e.members:
                self.expr(x, None)
            j = w.prog.packages["//realm/json:json"].top
            return Ty("adt", [], w.prog.find(j, "Json", "type")[0])
        if n in ("format", "println", "eprintln", "print", "eprint", "panic", "write", "writeln", "unreachable", "todo",
                 "assert", "assert_eq", "assert_ne", "debug_assert", "debug_assert_eq", "concat", "include_str",
                 "include_bytes", "stringify", "env"):
            if n == "stringify":
                return ref(STR)
            if n in ("assert_eq", "assert_ne", "debug_assert_eq"):
                a = self.expr(e.items[0], None)
                old, self.comparing = self.comparing, True
                b = self.expr(e.items[1], a)
                self.comparing = old
                x, y = strip(a), strip(b)
                if not self.text_like(x, y):
                    w.unify(x, y)
                rest = e.items[2:]
            else:
                rest = e.items
            for x in rest:
                self.expr(x, BOOL if n in ("assert", "debug_assert") and x is e.items[0] else None)
            e.holes = self.holes(rest) if n not in ("concat", "include_str", "stringify", "env") else None
            if n == "format":
                return w.string
            if n in ("panic", "unreachable", "todo"):
                return NEVER
            if n in ("write", "writeln"):
                return w.result(UNIT, w.adt("FmtError"))
            if n in ("concat", "include_str", "stringify", "env"):
                return ref(STR)
            if n == "include_bytes":
                return ref(Ty("slice", [U8]))
            return UNIT
        macro = w.prog.macros.get(n)
        if macro is None:
            self.error(e, f"macro {n}!")
            return UNKNOWN
        p = parser_for(macro.expand(e.toks, self.mod.file), self.mod.file)
        e.expanded = p.expr()
        return self.expr(e.expanded, want)

    def holes(self, items):
        """The parts of a format text: plain text and (expression, options)."""
        at = next((i for i, x in enumerate(items) if x.k == "str" or x.k == "mac" and x.name == "concat"), None)
        if at is None:
            return None
        lit = items[at]
        if lit.k != "str":
            return None
        args = items[at + 1:]
        out, text, i, n = [], "", 0, 0
        s = lit.value
        while i < len(s):
            c = s[i]
            if s.startswith(("{{", "}}"), i):
                text += c
                i += 2
                continue
            if c != "{":
                text += c
                i += 1
                continue
            j = s.index("}", i)
            body = s[i + 1 : j]
            name, _, spec = body.partition(":")
            if name == "":
                x = [a for a in args if not hasattr(a, "argname")][n] if n < len(args) else None
                n += 1
            elif name.isdigit():
                x = args[int(name)]
            else:
                x = next((a for a in args if getattr(a, "argname", None) == name), None)
                if x is None:
                    x = Node("path", lit.pos, segs=[(name, None)])
                    self.expr(x, None)
            if text:
                out.append(text)
                text = ""
            out.append((x, spec))
            i = j + 1
        if text:
            out.append(text)
        return out


def infer_module(world, mod):
    """Types for every function and constant of a module."""
    for item in mod.items:
        infer_item(world, mod, item)
    for imp in mod.impls:
        generics = world.generic_types(imp.gen, imp.where, Scope(mod), False)
        bounds = {g[0]: g[1] for g in imp.gen}
        for t, b in imp.where:
            if t.k == "path" and len(t.segs) == 1:
                bounds[t.segs[0][0]] = bounds.get(t.segs[0][0], []) + b
        me = world.ty(imp.ty, Scope(mod, generics))
        imp.me_ty = me
        for item in imp.items:
            if item.k == "fn":
                Infer(world, mod, me, generics, bounds).fn(item, imp)
            elif item.k == "constdef" and item.value is not None:
                constant(world, mod, item, me)


def infer_item(world, mod, item):
    if item.k == "fn":
        Infer(world, mod).fn(item)
    elif item.k == "constdef" and item.value is not None:
        constant(world, mod, item, None)


def constant(world, mod, item, me):
    i = Infer(world, mod, me)
    i.where = item.name
    t = i.ty(item.ty)
    item.const_ty = t
    i.coerce(item.value, i.expr(item.value, t), t)
    i.finish()
