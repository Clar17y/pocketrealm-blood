"""Writes a module of Rattle's rules in Blood, from its typed tree."""

import re
from contextlib import contextmanager, nullcontext

from base import (
    KNOWN, NUMS, PLAIN, STORED, Apart, Early, Hidden, Lent, Stuck, V, apart, braces, brief, can_fail, cat, full, gives_names, group, indent, is_never,
    is_param, is_ref, is_unit, nodes, notes, only_numbers, peel, plain, quote, variant, width, word,
)
from chains import Chains, leaves
from change import DESK, Changes, Out
from infer import FLOATS, INTS, UNIT, Scope, Ty, is_adt, ref, short, show, size, strip
from lens import Lenses
from library import Library
from program import Def
from spell import KIT, ONCE, ROOT, SLOTS, Speller
from syntax import Node

PRIORITY = {"||": 1, "&&": 2, "==": 3, "!=": 3, "<": 3, ">": 3, "<=": 3, ">=": 3, "|": 4, "^": 5, "&": 6, "<<": 7, ">>": 7,
            "+": 8, "-": 8, "*": 9, "/": 9, "%": 9}
# Stands in a function's head until it is known which services the function needs.
NEEDS = "\ue300"
ATOM = 20
SIGN = 15
COMPARED = 3
# A piece of a list or text at the end of a value.
PIECE = re.compile(r"\[[^\[\]]*\.\.[^\[\]]*\]$")


def crash(item, e):
    """A mistake of the translator itself, reported like a piece that is left for a person."""
    import traceback
    at = traceback.extract_tb(e.__traceback__)[-1]
    return Stuck(item, f"CRASH {type(e).__name__} {e} at {at.name}:{at.lineno}")


class Writer(Speller, Changes, Lenses, Chains, Library):
    def __init__(self, world):
        super().__init__(world)
        self.vars = {}
        self.taken = set()
        self.pre = []
        self.fails = None
        self.ret = UNIT
        self.extra = []
        self.fn_name = None
        self.lifted, self.own_inner = {}, {}
        self.from_view = False
        self.gives_result = False
        self.after = []
        # What a changed cell means for its function: (function, number of the parameter), 0 for `self`.
        self.changes = set()
        # The array sizes that functions are asked for, and what a generic number stands for right now.
        self.sizes, self.number_of = {}, {}
        self.node = None
        self.params = {}
        self.roots = {}
        # Values that are taken apart to change them, with the lines that put them back.
        self.open, self.puts, self.loops, self.level = [], [], [], None
        self.acts = {}
        # The hand-written functions of the present module, with the names of the parameters that they change.
        self.by_hand = {}
        # Structs with a reference to something to change, and what they change in the present function.
        self.lenses, self.lens, self.lens_from, self.lens_own, self.lens_users = {}, {}, {}, None, set()
        self.looking = False
        # Literals that say their type, because their place doesn't. Loops that count the items they change.
        self.loud, self.counting, self.items = set(), set(), set()
        # Patterns of names that have to be copies, and the views of the present function with the names in their text.
        self.kept_apart, self.found, self.early = set(), [], set()
        # Names of which something later still looks at a part.
        self.looked_at = set()
        # Which pattern gives a name that can be seen now, and what the names in the text of a local stood for.
        self.other_names, self.visible, self.meant, self.renamed = {}, {}, {}, []
        self.restart()

    def learned(self):
        """How much is known about the functions. A round that adds nothing to it was the last one."""
        return len(self.changes) + len(self.lens_users) + sum(len(x) for x in self.sizes.values())

    def restart(self):
        """Before every round over all modules."""
        self.heads, self.calls, self.names, self.errands, self.count = [], {}, {}, [], 0
        # The originals of what is written by hand, as (module, name, item).
        self.left = []
        self.renamed = []

    # -- names of locals ---------------------------------------------------------

    def fresh(self, *wishes):
        """A name that nothing in this function uses."""
        for w in wishes:
            if w not in self.taken:
                self.taken.add(w)
                return w
        i = 2
        while f"{wishes[0]}{i}" in self.taken:
            i += 1
        name = f"{wishes[0]}{i}"
        self.taken.add(name)
        return name

    def let_name(self, p):
        """The Blood name of a new local, bound under its own name."""
        name = self.other_names.get(p) or (p.name + "_" if p.name in KNOWN else word(p.name))
        self.visible[name] = p
        return name

    def hold(self, local, v):
        self.vars[local] = v
        if v.t is not None and isinstance(v.t, str):
            self.meant[local] = self.meaning(v)

    def meaning(self, v):
        """What the names in the text of a value stand for now."""
        if v.t is None:
            return {w: p for x in v.parts or () for w, p in self.meaning(x).items()}
        text = re.sub(r'"(?:\\.|[^"\\])*"', "", v.t)
        return {w: self.visible.get(w) for w in re.findall(r"(?<![\w.#])[a-z_]\w*", text)}

    @contextmanager
    def aside(self):
        """For a look at something that is written later: its lines and names don't stay."""
        lines, taken, visible = len(self.pre), set(self.taken), dict(self.visible)
        yield
        del self.pre[lines:]
        self.taken, self.visible = taken, visible

    def attempt(self, form, *args):
        """What this form gives, or None. A form that doesn't fit leaves nothing behind."""
        lines, taken, visible = len(self.pre), set(self.taken), dict(self.visible)
        got = form(*args)
        if got is None:
            del self.pre[lines:]
            self.taken, self.visible = taken, visible
        return got

    @contextmanager
    def scope(self):
        """Names that are given inside are gone afterwards."""
        kept = dict(self.visible)
        try:
            yield
        finally:
            self.visible = kept

    @contextmanager
    def captured(self):
        """Inside a closure that stays one, nothing from outside can be given away, only copied."""
        def look(v):
            return V(v.t, "lent" if v.how == "mine" else v.how, v.ty, v.p, [look(x) for x in v.parts] if v.parts is not None else None, v.bare,
                     v.loose, v.seen)
        kept = {local: v for local, v in self.vars.items() if v.how != "closure"}
        self.vars.update((local, look(v)) for local, v in kept.items())
        try:
            yield
        finally:
            self.vars.update(kept)

    def still_shown(self, meant):
        """A closure that is written out gives its names to more lines than in Rust. One that hides another needs a new name."""
        for name, p in meant.items():
            now = self.visible.get(name)
            if now is not None and now is not p:
                raise Hidden(now, name)

    # -- text of values --------------------------------------------------------------

    def text(self, v):
        if v.parts is not None and v.t is None:
            return "(" + ", ".join(self.owned(x) for x in v.parts) + ")"
        return v.t

    def paren(self, v, p):
        """The text of an operand, in parentheses if it binds weaker than its surroundings."""
        t = full(self.text(v))
        return f"({t})" if v.p < p else t

    def owned(self, v, move=True):
        """The value itself, to keep."""
        if v.parts is not None and v.t is None:
            return "(" + ", ".join(self.in_tuple(x) for x in v.parts) + ")"
        t = v.t
        if v.how in ("lent", "mut", "mine", "view", "views") and self.to_change(v.ty):
            raise Stuck(None, "a copy of something to change")
        if v.how in ("temp", "never"):
            return t
        if v.how == "fail":
            if cat(v.ty) == "opt":
                return f"(try {full(t)}).ok()"
            return self.tried(v)
        if v.how in ("view", "views"):
            if v.t.startswith(f"{KIT}.at(") and strip(self.payload(v.ty)).k == "param":
                # Blood can't copy something of any type out of a view.
                return v.t.replace(".at(", ".pick(", 1)
            return self.paren(v, ATOM) + ".cloned()"
        if v.seen and v.how == "lent":
            return self.copied(v)
        if v.how == "held":
            return ("move " if move and re.fullmatch(r"(r#)?\w+", t) else "") + t
        if self.blood_copy(v.ty):
            return t
        if v.how == "mine":
            return ("move " if move else "") + t
        return self.copied(v)

    def to_change(self, t):
        """Whether a type is a reference to something to change. A copy would take the changes and nobody would see them."""
        t = short(t) if t is not None else None
        if t is None or self.looking:
            return False
        if is_adt(t, "Option"):
            t = short(t.a[0])
        return t.k == "ref" and bool(t.d) and not self.is_connection(t)

    def copied(self, v):
        """A copy of a value that stays where it is."""
        if self.blood_copy(v.ty):
            return self.paren(v, ATOM) + ".to_owned()" if v.seen is True and v.how == "lent" and strip(v.ty).k != "prim" else v.t
        if strip(v.ty).k == "slice":
            return f"{KIT}.list({brief(v.t)})"
        return self.paren(v, ATOM) + (".to_owned()" if v.seen is True and v.how == "lent" else ".clone()")

    def in_tuple(self, v):
        """A part of a tuple. Here even a number has to be said to be no view."""
        t = self.owned(v)
        return t + ".to_owned()" if v.seen is True and v.how == "lent" and t == v.t and v.ty is not None and self.blood_copy(v.ty) else t

    def lent(self, v):
        """The value to look at only."""
        if v.parts is not None and v.t is None:
            return self.owned(v)
        if v.how == "fail":
            return self.owned(v)
        if v.how in ("view", "views"):
            return self.owned(v)
        return v.t

    # -- failing ------------------------------------------------------------------------

    def tried(self, v):
        """A failing call as a stored Result."""
        if v.how == "fail":
            return f"try {full(v.t)}"
        if v.how == "held":
            return v.t
        if v.loose and self.can_fail(v.t):
            return "try " + (v.t if v.t.startswith("{") else "{ " + v.t + " }")
        return variant("Result", "Ok") + f"({self.owned(v)})"

    def can_fail(self, text):
        """Whether a `try` around a text has something to catch.

        A question to a stored Result leaves a function that gives a Result itself, whatever stands around it.
        """
        return can_fail(text if self.gives_result else text.replace(STORED, ""))

    def fail_text(self, v, ty=None):
        """`fail` with an error value of Rattle's type."""
        kind, field = self.error(ty if ty is not None else v.ty)
        if v.how == "never":
            return v.t
        if field is not None:
            return f"fail {kind} {{ {field}: {self.owned(v)} }}"
        t = self.owned(v)
        return "fail " + t

    def error_name(self, ty, name):
        """What stands for a caught error."""
        field = self.error(ty)[1]
        if field is not None:
            return V(f"{name}.{field}", "lent", ty)
        return V(name, "mine", strip(ty))

    # -- functions -------------------------------------------------------------------------

    def start(self, f, name):
        self.vars = {}
        self.pre = []
        self.after = []
        self.fn_name = name
        self.taken = set(self.other_names.values())
        self.hiding = set()
        self.visible, self.meant = {}, {}
        self.params, self.roots, self.open, self.puts, self.loops, self.found, self.level = {}, {}, [], [], [], [], None
        self.lens, self.lens_from, self.lens_own, self.looking = {}, {}, None, False
        # Names for a piece of a list, and those of them that move on. As long as every new value is such a piece too,
        # nothing is copied.
        self.pieces, self.sliding = set(), {}
        self.lens_sources(f)
        for n in nodes(f):
            if n.k == "pbind":
                self.taken.add(n.name)
                self.hiding.add(n.name)
            elif n.k == "path" and len(n.segs) == 1 and isinstance(n.segs[0][0], str):
                self.taken.add(n.segs[0][0])

    def result_of(self, t):
        """The type a function gives and the errors it can fail with."""
        s = short(t)
        if is_adt(s, "Result"):
            return s.a[0], s.a[1]
        return s, None

    def header(self, f, name):
        params, first = [], []
        if f.me is not None:
            local = f.me.local
            t = local.ty
            me = "me" if "me" not in self.taken else "this"
            how = "mut " if (f, 0) in self.changes else self.conv(t)
            self.params[local] = 0
            text = f"{how}{me}: {self.ty(t, True)}"
            params.append(text)
            self.hold(local, V(me, "mut" if how == "mut " else "mine" if how == "move " else "lent", t))
        plains = [plain(p) for p, _ in f.params]
        params += self.lens_parameter(([f.me.local.ty] if f.me is not None else []) + list(f.param_tys),
                                      ([f.me.local] if f.me is not None else []) + [p.local if p.k == "pbind" else None for p in plains], f)
        seen = 0
        alone = self.beside(f.param_tys)
        for at, ((p, _), t) in enumerate(zip(f.params, f.param_tys)):
            p = plain(p)
            if alone and self.is_side(t):
                continue
            how = "mut " if (f, at + 1) in self.changes else self.conv(t)
            if p.k == "pbind":
                self.params[p.local] = at + 1
            if short(t).k == "fn":
                kind = self.fn_param(t)
                params.append(f"{self.let_name(p)}: {kind}")
                self.hold(p.local, V(self.let_name(p), "lent", t))
                continue
            if p.k == "pbind" and p.name != "_":
                n = self.let_name(p)
                params.append(f"{how}{n}: {self.ty(t, True)}")
                held = "mut" if how == "mut " else "mine" if how == "move " else "lent"
                self.hold(p.local, V(n, held, t))
                if p.mut and how == "":
                    v = V(n, "lent", t)
                    slides = self.can_slide(p)
                    first.append(f"let {n} = {self.whole_piece(v) if slides else self.copied(v)}")
                    self.hold(p.local, V(n, "lent" if slides else "mine", t))
                continue
            seen += 1
            if p.k == "pwild" or p.k == "pbind":
                params.append(f"{how}_{'abcdefgh'[seen - 1]}: {self.ty(t, True)}")
                continue
            n = self.fresh("given", "pair")
            params.append(f"{how}{n}: {self.ty(t, True)}")
            first += self.bind(p, V(n, "mut" if how == "mut " else "mine" if how == "move " else "lent", t))
        value, error = self.result_of(f.ret_ty)
        gens = [g for g in f.gen if g[2] is None and short(f.scope.generics[g[0]]).k != "fn"]
        gen = "<" + ", ".join(f"{g[0]}: std.Clone" for g in gens) + ">" if gens else ""
        out = "" if is_unit(value) or is_never(value) else f" -> {self.ty(value)}"
        out += f"{NEEDS}{len(self.heads)}{NEEDS}"
        self.heads.append(f)
        if error is not None:
            out += f" fails {{ {self.error(error)[0]} }}"
        head = group(f"fn {name}{gen}(", params, ")" + out)
        return head, first

    def fn_param(self, t):
        t = short(t)
        # A closure that can fail gives a Result, so that whoever calls it can look at the failure.
        i = self.lens_in(t.a[:-1])
        more = [] if i is None else ["mut " + self.ty(self.lens_of(t.a[i])[1], True)]
        return "(" + ", ".join(more + [self.conv(x) + self.ty(x, True) for x in t.a[:-1]]) + ") -> " + self.ty(t.a[-1])

    def fn(self, f, name, owner=None):
        """A function. Blood has no numbers as parameters of types, so there is one for each number that is asked for."""
        number = next((g[0] for g in f.gen if g[2] is not None), None)
        if number is None:
            return self.one_fn(f, name, owner)
        out = []
        for n in sorted(self.sizes.get(f, ())):
            self.number_of = {number: n}
            try:
                out.append(self.one_fn(f, f"{name}_{n}", owner))
            finally:
                self.number_of = {}
        return "\n\n".join(out)

    def one_fn(self, f, name, owner):
        """One function. Where a name would hide another that is still needed it starts again with a new name."""
        self.other_names = {}
        while True:
            try:
                return self.whole_fn(f, name, owner)
            except Apart as e:
                if e.p in self.counting:
                    raise Stuck(f, "two parts of one item in one call") from e
                self.counting.add(e.p)
            except Lent as e:
                self.kept_apart.add(e.p)
            except Early as e:
                if e.at is None or (e.at, e.place) in self.early:
                    raise Stuck(f, str(e)) from e
                self.early.add((e.at, e.place))
            except Hidden as e:
                if e.p in self.other_names:
                    raise Stuck(f, f"the name {e.name} hides another") from e
                i = 2
                while f"{e.name}{i}" in self.taken:
                    i += 1
                self.other_names[e.p] = f"{e.name}{i}"
                self.renamed.append((self.here, name, e.name, f"{e.name}{i}"))

    def whole_fn(self, f, name, owner):
        self.node = f
        self.calls[f] = set()
        self.names[f"{self.here}.{name}" if not name.startswith(ROOT + ".") else name] = f
        self.start(f, name)
        head, first = self.header(f, name)
        value, error = self.result_of(f.ret_ty)
        self.ret, self.fails = value, error
        self.gives_result = is_adt(short(value), "Result")
        mode = "try" if error is not None else "unit" if is_unit(value) else "own"
        try:
            lines = first + self.lines(f.body, mode)
            if self.open or self.puts:
                raise Stuck(f, "something taken apart that is not put together again")
        except Stuck as e:
            e.stub = brief(head) + " { assert false }"
            raise
        text = self.finish_text(head + " " + braces(lines, 88))
        for p, name, names in self.found:
            at = re.search(rf"\blet {re.escape(name)}\b", text)
            if at and any(re.search(rf"\bmove {re.escape(x)}\b", text[at.end():]) for x in names):
                raise Lent(p)
        return text

    def finish_text(self, text):
        """Parts that nobody names get a `_`, or a name after all if somebody asks for them."""
        text = brief(text).replace(STORED, "")
        for m in sorted(set(re.findall(r"\bunnamed\d+x\b", text))):
            text = re.sub(rf"\b{m}\b", "_" if len(re.findall(rf"\b{m}\b", text)) == 1 else self.fresh("other", "rest"), text)
        return text

    def unnamed(self):
        self.count = getattr(self, "count", 0) + 1
        return f"unnamed{self.count}x"

    # -- blocks ----------------------------------------------------------------------------

    def fresh_pre(self):
        old, self.pre = self.pre, []
        return old

    def lines(self, n, mode):
        """The lines of a body. The last one is its value, unless nobody wants it."""
        with self.scope():
            return self.body_lines(n, mode)

    def body_lines(self, n, mode):
        depth = len(self.open)
        level, self.level = depth if self.level is None else self.level, None
        if n.k != "block":
            return self.ready(n, level) + self.in_place(self.value_lines(n, mode), depth)
        out = []
        for s in n.stmts:
            if getattr(s, "gap", False) and out:
                out.append("")
            notes(s, out)
            out += self.ready(s, level)
            count = len(self.open)
            out += self.in_place(self.stmt(s), count)
        if n.tail is not None:
            if getattr(n.tail, "gap", False) and out:
                out.append("")
            notes(n.tail, out)
            out += self.ready(n.tail, level)
            out += self.in_place(self.value_lines(n.tail, mode), len(self.open))
        out = self.finish(out, depth, n, mode)
        notes(Node("last", 0, notes=n.last), out)
        return out

    def value_lines(self, n, mode):
        old = self.fresh_pre()
        try:
            got = self.value_text(n, mode)
            return self.pre + got
        finally:
            self.pre = old

    def value_text(self, n, mode):
        """Lines for one expression in the place of a value."""
        if n.k == "block":
            return [braces(self.lines(n, mode))] if n.stmts else self.lines(n, mode)
        if mode == "unit":
            return self.effect(n)
        if n.k in ("return", "break", "continue"):
            return self.effect(n)
        t = getattr(n, "ty", None)
        if mode == "try":
            if n.k == "call" and self.is_unit_ok(n):
                return []
            made = self.built(n, "try")
            if made is not None:
                return made
            v = self.trying(n)
            if is_unit(self.result_of(n.ty)[0]) if t is not None and is_adt(t, "Result") else False:
                text = self.raised(v)
                return [] if text == "()" else [text]
            return [self.raised(v)]
        made = self.built(n, "own")
        if made is not None:
            return made
        v = self.ex(n)
        if t is not None and is_unit(t) and v.how == "never":
            return [v.t]
        return [self.owned(v, move=False)]

    def is_unit_ok(self, n):
        f = n.f
        return f.k == "path" and getattr(f, "target", None) is not None and f.target.name == "Ok" and n.args[0].k == "tuple" and not n.args[0].items

    def branch(self, n, mode, limit=76):
        return braces(self.lines(n, mode), limit)

    # -- statements ---------------------------------------------------------------------------

    def stmt(self, s):
        old = self.fresh_pre()
        try:
            if s.k == "let":
                got = self.let(s)
            elif s.k == "expr":
                got = self.effect(s.e)
            else:
                got = self.inner(s.item)
            return self.pre + got
        finally:
            self.pre = old

    def inner(self, item):
        if item.k == "use":
            return []
        if item.k == "constdef":
            # A value that is only worked out once may be worked out each time.
            if item.static and cat(item.local.ty) in SLOTS - ONCE:
                raise Stuck(item, f"the calls share {item.name}")
            self.vars[item.local] = V(word(item.name), "lent", item.local.ty)
            v = self.ex(item.value)
            return [f"let {word(item.name)}: {self.ty(item.local.ty)} = {brief(self.owned(v))}"]
        if item.k == "fn":
            name = f"{self.fn_name.split('.')[-1]}_{item.name}".replace("r#", "")
            self.lifted[item] = name
            if all(x is not item for x, _ in self.extra):
                self.extra.append((item, name))
            self.vars[item.local] = V(name, "temp", item.local.ty)
            self.own_inner[item.local] = item
            return []
        if item.k in ("structdef", "enumdef"):
            # It stands among the items of the module.
            return []
        raise Stuck(item, f"inner {item.k}")

    def let(self, s):
        p = plain(s.pat)
        if s.init is None:
            if p.k == "pbind":
                self.vars[p.local] = V(self.let_name(p), "mine", p.local.ty)
                return [f"let {self.let_name(p)}: {self.ty(p.local.ty)} = {self.default(p.local.ty)}"]
            raise Stuck(s, "let without a value")
        if s.other is not None:
            return self.let_else(s, p)
        if s.init.k == "closure":
            self.vars[p.local] = V(None, "closure", s.init.ty, parts=None)
            self.vars[p.local].t = s.init
            return []
        if p.k == "pwild":
            if s.init.k == "mac" and s.init.name in ("write", "writeln"):
                return self.effect(s.init)
            v = self.ex(s.init)
            if v.how == "fail":
                return [f"let _ = {self.tried(v)}"]
            return [f"let _ = {brief(self.lent(v))}"]
        if p.k == "pbind" and self.is_connection(p.local.ty):
            v = self.ex(s.init)
            if v.how not in ("temp", "fail"):
                self.hold(p.local, V(v.t, "mut", p.local.ty, v.p))
                self.roots[p.local] = self.root(s.init)
                return []
        if p.k == "pbind" and s.init.k == "ref":
            self.roots[p.local] = self.root(s.init)
        for form in (self.spot_let, self.chosen_let, self.open_let):
            lines = self.attempt(form, s, p)
            if lines is not None:
                return lines
        if p.k == "pbind":
            made = self.attempt(self.built_let, s, p)
            if made is not None:
                if p.local in self.vars and self.vars[p.local].how == "views":
                    self.still_looks("\n".join(made))
                return made
            v = self.ex(s.init)
            return self.let_bind(p, v, s)
        v = self.ex(s.init)
        return self.bind(p, v, s)

    def still_looks(self, text):
        """Remembers the names of which a part stays in use."""
        self.looked_at |= set(re.findall(r"(?<![\w.])(?:r#)?[a-z_]\w*(?![\w(])", text))

    def looks(self, p, name, text):
        """Remembers a view that a call with several arguments has found, for `Lent`."""
        text = brief(text)
        inside = re.search(r"\((.*)\)", text, re.S)
        found = lambda s: set(re.findall(r"(?<![\w.\"])(?:r#)?[a-z_]\w*(?![\w(])", s))
        names = found(inside.group(1)) if inside else set()
        # With only one name in it the view can come from nothing else.
        if names and len(found(text) - {ROOT}) > 1:
            self.found.append((p, name, names))

    def let_bind(self, p, v, s=None):
        """Lines for `let name = value`."""
        if v.t is not None and v.how == "lent" and short(p.local.ty).k == "fn" and any(
                self.vars.get(x) is v or self.vars.get(x) is not None and self.vars[x].t == v.t for x in self.params):
            # A function that was handed over can only be called, so this is another name for it.
            self.vars[p.local] = v
            return []
        name = self.let_name(p)
        seen = False
        t = p.local.ty
        if v.parts is not None and v.t is None:
            v = V(self.text(v), "temp", v.ty, bare=True)
        mark = f": {self.ty(t)}" if v.bare or OPEN_START(v.t) or s is not None and s.ty is not None and not is_ref(t) and v.how != "lent" else ""
        if v.how == "fail":
            if cat(v.ty) == "opt":
                text, how = self.owned(v), "mine"
            else:
                text, how = self.tried(v), "held"
        elif v.how == "view":
            if is_ref(strip(v.ty).a[0]) and not p.mut and p not in self.kept_apart:
                self.looks(p, name, v.t)
                text, how = v.t, "views"
                self.still_looks(text)
                self.hold(p.local, V(name, "views", t))
                return [f"let {name} = {brief(text)}"]
            text, how = self.owned(v), "mine"
        elif v.how == "held":
            text, how = self.owned(v), "held"
        elif v.how == "mut" and is_ref(t) and short(t).d:
            self.hold(p.local, V(v.t, "mut", t, v.p))
            return []
        elif v.how in ("lent", "mut"):
            if p.mut and v.how == "lent" and self.can_slide(p):
                text, how = self.whole_piece(v), "lent"
            elif p.mut or p in self.kept_apart or not is_ref(t) and not self.blood_copy(t):
                text, how = self.owned(v), "mine"
            else:
                text, how, seen = v.t, "lent", v.seen
                self.looks(p, name, text)
                if PIECE.search(text):
                    self.pieces.add(name)
        elif v.how == "mine":
            text, how = self.owned(v), "mine"
        else:
            text, how = v.t, "mine"
        same = re.fullmatch(r"\[([\w.]+); (\w+)\]", text) if strip(t).k == "slice" else None
        if same:
            text = f"Vec.filled({same.group(2)}, {same.group(1)})"
        if how == "mine" and is_ref(t):
            # Copied, and may be given away more than once.
            how = "lent"
        elif how == "mine" and self.rust_copy(t):
            how = "lent"
        self.hold(p.local, V(name, how, t, seen=seen))
        return [f"let {name}{mark} = {brief(text)}"]

    def can_slide(self, p):
        """Whether a name stands for a piece of a list and may move on, as in `rest = &rest[1..]`."""
        t = p.local.ty
        if p in self.kept_apart or not is_ref(t) or strip(t).k != "slice":
            return False
        self.sliding[p.local] = p
        return True

    def whole_piece(self, v):
        return v.t if PIECE.search(v.t) else self.paren(v, ATOM) + "[..]"

    def let_else(self, s, p):
        if p.k == "pslice":
            v = self.ex(s.init)
            if v.how == "temp":
                n = self.fresh("items", "list")
                self.pre.append(f"let {n} = {brief(v.t)}")
                v = V(n, "mine", v.ty)
            conds, binds = self.slice_parts(p, v)
            return self.unless(conds, self.way_out(s.other)) + binds
        if self.changing(p):
            conds, take, put = self.opened(s.init, p)
            lines = self.unless(conds, self.way_out(s.other))
            if put:
                self.open.append(Out(put))
            return lines + take
        v = self.scrutinee(s.init, p)
        other = self.way_out(s.other)
        conds = []
        text = self.pattern(p, v.how in ("mine", "temp"), conds, v)
        after = self.take_after()
        how = "move " if v.how == "mine" and self.moves(p) else ""
        value = self.owned(v) if v.t is None else v.t
        return [f"let {text} = {how}{full(value)} else {other}"] + self.unless(conds, other) + after

    def way_out(self, n):
        """The branch behind `let … else`. Blood sees that `assert false` never comes back, but not that of a call."""
        lines = self.lines(n, "unit")
        if lines and lines[-1].startswith(f"{KIT}.stop("):
            lines[-1] = "assert false"
        return braces(lines, 76)

    def unless(self, conds, other):
        """Questions as statements that leave where one of them fails. The names they give are there afterwards."""
        out, together = [], []

        def ask():
            if together:
                out.append(f"if {self.negated(' && '.join(together))} {other}")
                together.clear()
        for c in [x for text in conds for x in apart(text)]:
            m = re.fullmatch(r"(?s)(.*?) is (.*)", c)
            if m and gives_names(m.group(2)):
                ask()
                out.append(f"let {m.group(2)} = {m.group(1)} else {other}")
            else:
                together.append(c)
        ask()
        return out

    def tys(self, p):
        """The types of the parts of a tuple pattern."""
        return strip(p.ty).a

    def take_after(self):
        got, self.after = self.after, []
        return got

    def bind(self, p, v, s=None):
        """Lines that give the names of a pattern to the parts of a value. The pattern always fits."""
        p = plain(p)
        k = p.k
        if k in ("pwild", "prest"):
            # Nobody wants the value, but working it out can do something or fail.
            if v.t is not None and v.how in ("temp", "fail", "never") and "(" in v.t:
                return [brief(self.raised(v)) if v.how == "never" else f"let _ = {brief(self.raised(v))}"]
            return []
        if k == "pbind" and p.sub is None:
            t = p.local.ty
            if v.parts is not None and v.t is None:
                return self.let_bind(p, v, s)
            if v.how == "mut" and is_ref(t):
                self.hold(p.local, V(v.t, "mut", t, v.p))
                return []
            if not p.mut and self.stays(v, t) and v.how in ("lent", "mine", "views"):
                how = v.how
                if how == "mine" and (is_ref(t) or self.rust_copy(t)):
                    how = "lent"
                self.hold(p.local, V(v.t, how, t, v.p, seen=v.seen))
                return []
            return self.let_bind(p, v, s)
        if v.how == "lent" and v.t is not None and not PLAIN.fullmatch(brief(v.t)) and sum(x.k == "pbind" for x in nodes(p)) > 1:
            # Worked out once, even if several names stand for its parts.
            n = self.fresh("pair", "both", "whole")
            return [f"let {n} = {brief(v.t)}"] + self.bind(p, V(n, "lent", v.ty, seen=v.seen))
        if k == "ptuple":
            tys = strip(v.ty).a if v.ty is not None and strip(v.ty).k == "tup" else self.tys(p)
            items = self.spread(p.items, len(self.tys(p)))
            if v.parts is not None:
                out = []
                for x, y in zip(items, v.parts):
                    out += self.bind(x, y)
                return out
            if v.how in ("temp", "fail"):
                if v.how == "fail":
                    v = V(self.owned(v), "temp", v.ty)
                if all(x is None or plain(x).k == "pwild" or plain(x).k == "pbind" and plain(x).sub is None for x in items):
                    names = []
                    for x in items:
                        x = plain(x) if x is not None else None
                        if x is None or x.k == "pwild":
                            names.append("_")
                            continue
                        names.append(self.let_name(x))
                        t = x.local.ty
                        self.hold(x.local, V(self.let_name(x), "lent" if is_ref(t) or self.rust_copy(t) else "mine", t))
                    mark = f": {self.ty(v.ty)}" if v.bare or OPEN_START(v.t) else ""
                    return [f"let ({', '.join(names)}){mark} = {brief(v.t)}"]
                n = self.fresh("pair", "both")
                mark = f": {self.ty(v.ty)}" if v.bare or OPEN_START(v.t) else ""
                out = [f"let {n}{mark} = {brief(v.t)}"]
                return out + self.bind(p, V(n, "mine", v.ty))
            out = []
            for i, x in enumerate(items):
                if x is not None:
                    out += self.bind(x, self.part(v, str(i), self.tys(p)[i]))
            return out
        if k == "pslice":
            out = []
            if v.how == "temp":
                n = self.fresh("list", "items")
                mark = f": {self.ty(v.ty)}" if v.bare else ""
                out.append(f"let {n}{mark} = {brief(v.t)}")
                v = V(n, "mine", v.ty)
            _, binds = self.slice_parts(p, v)
            return out + binds
        if k == "pstruct" and getattr(p.target, "k", None) == "struct":
            out = []
            if v.how == "temp":
                n = self.fresh("whole", "all_of")
                out.append(f"let {n} = {brief(v.t)}")
                v = V(n, "mine", v.ty)
            fields = self.w.fields(p.ty)
            for name, x in p.fields:
                out += self.bind(x, self.part(v, word(name), fields[name]))
            return out
        if k == "pts" and getattr(p.target, "k", None) == "struct":
            out = []
            if v.how == "temp":
                n = self.fresh("whole", "all_of")
                out.append(f"let {n} = {brief(v.t)}")
                v = V(n, "mine", v.ty)
            tys = list(self.w.fields(p.ty).items())
            for (name, t), x in zip(tys, p.items):
                out += self.bind(x, self.part(v, self.tuple_field(name), t))
            return out
        raise Stuck(p, f"pattern {k} that always fits")

    def stays(self, v, t):
        """Whether the text of a value means the same as long as the value is needed.

        Nothing can change what is borrowed or moved from. A number that was copied out of a place can differ later.
        """
        text = brief(v.t) if v.t is not None else ""
        if not re.fullmatch(r"(r#)?\w+(\.\w+)*", text):
            return False
        if is_ref(t) or not self.rust_copy(t):
            return True
        p = self.visible.get(text)
        return "." not in text and not getattr(p, "mut", False)

    def tuple_field(self, name):
        """Structs without field names get letters."""
        return "abcdefgh"[int(name)]

    def part(self, v, name, t):
        """A field of a value."""
        how = "mut" if v.how == "mut" else "mine" if v.how == "mine" and not is_ref(t) and not self.rust_copy(t) else "lent"
        return V(f"{self.paren(v, ATOM)}.{name}", how, t)

    def spread(self, items, n):
        """The parts of a tuple pattern, with nothing where `..` stands."""
        rest = next((i for i, x in enumerate(items) if x.k == "prest"), None)
        if rest is None:
            return list(items)
        tail = len(items) - rest - 1
        return list(items[:rest]) + [None] * (n - rest - tail) + (list(items[len(items) - tail:]) if tail else [])

    def slice_parts(self, p, v, places=False):
        """What a slice pattern asks of a list, and the names it gives. With `places` a name stands for its place."""
        base = self.paren(v, ATOM)
        items = p.items
        rest = next((i for i, x in enumerate(items) if x.k == "prest" or x.k == "pbind" and x.sub is not None and x.sub.k == "prest"), None)
        conds, binds = [], []
        n = len(items) - (rest is not None)
        fixed = strip(v.ty).k == "array"
        if not fixed:
            if rest is None:
                conds.append(f"{base}.len() == {n}")
            elif n:
                conds.append(f"{base}.len() >= {n}")
        el = strip(v.ty).a[0]
        for i, x in enumerate(items):
            if rest is not None and i == rest:
                if x.k == "pbind":
                    tail = len(items) - rest - 1
                    lo = str(rest) if rest else ""
                    hi = f"{base}.len() - {tail}" if tail else ""
                    piece = V(f"{base}[{lo}..{hi}]", "mut" if v.how == "mut" else "lent", x.local.ty)
                    if v.how == "mut" or places:
                        self.hold(x.local, piece)
                    else:
                        binds += self.let_bind(x, piece)
                continue
            at = str(i) if rest is None or i < rest else f"{base}.len() - {len(items) - i}"
            piece = V(f"{base}[{at}]", "mut" if v.how == "mut" else "lent", el)
            q = plain(x)
            if q.k in ("pwild",):
                continue
            if places and q.k == "pbind" and q.sub is None:
                self.hold(q.local, V(piece.t, piece.how, q.local.ty))
            elif self.always(q):
                binds += self.bind(q, piece)
            elif q.k == "prange" or q.k == "por" and any(plain(y).k == "prange" for y in q.alts):
                conds.append(self.in_words(q, piece.t))
            else:
                inner = []
                t = self.pattern(q, False, inner)
                if q.k in ("plit",) and not inner:
                    conds.append(f"{piece.t} == {brief(t)}")
                else:
                    conds.append(f"{piece.t} is {brief(t)}")
                    conds += inner
        return conds, binds

    def always(self, p):
        """Whether a pattern fits every value of its type."""
        p = plain(p)
        if p is None or p.k in ("pwild", "prest"):
            return True
        if p.k == "pbind":
            return p.sub is None or p.sub.k == "prest"
        if p.k == "ptuple":
            return all(self.always(x) for x in p.items)
        if p.k == "pstruct":
            return getattr(p.target, "k", None) == "struct" and all(self.always(x) for _, x in p.fields)
        if p.k == "pts":
            return getattr(p.target, "k", None) == "struct" and all(self.always(x) for x in p.items)
        return False

    # -- effects: expressions whose value nobody wants -------------------------------------------

    def effect(self, n):
        k = n.k
        if k in ("if", "match"):
            return self.choice(n, "unit")
        if k == "block":
            return [braces(self.lines(n, "unit"))]
        if k == "for":
            return self.for_loop(n)
        if k == "while":
            return self.while_loop(n)
        if k == "loop":
            return ["loop " + braces(self.repeated(n.body))]
        if k == "assign":
            return self.assign(n)
        if k == "return":
            return self.give_back(n)
        if k == "break":
            put = self.leaving(self.loops[-1] if self.loops else 0)
            if n.e is not None:
                x = brief(self.owned(self.ex(n.e)))
                if put:
                    name = self.fresh("found", "result")
                    return [f"let {name} = {x}"] + put + [f"break {name}"]
                return [f"break {x}"]
            return put + ["break"]
        if k == "continue":
            return self.leaving(self.loops[-1] if self.loops else 0) + ["continue"]
        if k == "tuple" and not n.items:
            return []
        if k == "unsafe":
            return self.effect(n.body)
        if k == "try":
            v = self.x_try(n)
            t = brief(v.t)
            if is_unit(n.ty) or v.how == "never":
                return [t] if t != "()" else []
            return [f"let _ = {t}"]
        if k == "mac":
            got = self.effect_macro(n)
            if got is not None:
                return got
        v = self.ex(n)
        if v.t in ("", "()"):
            return []
        if v.how == "fail":
            return [f"let _ = {self.tried(v)}"]
        t = getattr(n, "ty", None)
        if t is not None and not is_unit(t) and not is_never(t) and v.how != "never":
            return [f"let _ = {brief(v.t)}"]
        return [brief(v.t)]

    def repeated(self, body, first=()):
        """The lines of a loop."""
        self.loops.append(len(self.open))
        try:
            return self.guarded(list(first), body, "unit")
        finally:
            self.loops.pop()

    def give_back(self, n):
        got = self.given_back(n)
        put = self.leaving(0)
        if not put or got[-1].startswith("fail "):
            return got
        x = got[-1][6:].strip()
        if not x or re.fullmatch(r"\.?\w+", x):
            return got[:-1] + put + [got[-1]]
        name = self.fresh("result", "outcome")
        kind = self.ret
        mark = f": {self.ty(kind)}" if kind is not None and not is_unit(kind) else ""
        return got[:-1] + [f"let {name}{mark} = {x}"] + put + [f"return {name}"]

    def given_back(self, n):
        if n.e is None:
            return ["return"]
        if self.fails is not None:
            v = self.trying(n.e)
            if v.how == "never":
                return [brief(v.t)]
            text = self.raised(v)
            return ["return" if text == "()" else f"return {brief(text)}"]
        v = self.ex(n.e)
        text = self.owned(v, move=False)
        return ["return" if text == "()" else f"return {brief(text)}"]

    def assign(self, n):
        if n.op == "=" and n.l.k in ("path",) and n.l.segs[0][0] == "_":
            v = self.ex(n.r)
            return [f"let _ = {brief(self.lent(v))}"]
        if n.op == "=" and n.l.k == "tuple":
            v = self.ex(n.r)
            t = self.fresh("next", "both")
            out = [f"let {t}: {self.ty(n.l.ty)} = {brief(self.owned(v))}"]
            for i, x in enumerate(n.l.items):
                out.append(f"{self.place(x)} = {t}.{i}")
            return out
        left = self.place(n.l)
        v = self.ex(n.r)
        if n.op == "=":
            slides = self.sliding.get(getattr(n.l, "local", None))
            if slides is None:
                return [f"{left} = {brief(self.owned(v))}"]
            if v.how != "lent" or not (v.t in self.pieces or PIECE.search(v.t)):
                raise Lent(slides)
            return [f"{left} = {brief(v.t)}"]
        op = n.op[:-1]
        if is_adt(strip(n.l.ty), "Instant", "Duration"):
            return [f"{left} = {left}.{'plus' if op == '+' else 'minus'}({brief(self.lent(v))})"]
        if cat(n.l.ty) == "bool" and op in ("|", "&"):
            # The right side is worked out in any case, and so it is here.
            cond = self.cond_text(v)
            return [f"if {brief(cond if op == '|' else self.negated(cond))} {{ {left} = {'true' if op == '|' else 'false'} }}"]
        if cat(n.l.ty) == "bool" or op in ("&", "|", "^", "<<", ">>"):
            return [f"{left} = {left} {op} {brief(self.paren(v, PRIORITY[op] + 1))}"]
        return [f"{left} {n.op} {brief(self.paren(v, 1))}"]

    def place(self, n):
        """The text of something that can be assigned to."""
        v = self.ex(n)
        return brief(v.t)

    # -- choices --------------------------------------------------------------------------------------

    def choice(self, n, mode):
        """An `if` or `match` as lines, the last of which is the choice itself."""
        return [self.choose(n, mode)]

    def choose(self, n, mode):
        return self.choose_if(n, mode) if n.k == "if" else self.choose_match(n, mode)

    def choose_if(self, n, mode):
        """An `if`, on one line if it is short."""
        kept = dict(self.vars), set(self.taken), list(self.pre), list(self.extra), dict(self.visible), dict(self.meant)
        text = self.if_text(n, mode, 40, 88)
        if "\n" in text or width(text) <= 100:
            return text
        self.vars, self.taken, self.pre, self.extra, self.visible, self.meant = kept
        return self.if_text(n, mode, 0, 0)

    def if_text(self, n, mode, limit, alone):
        with self.scope():
            cond, first = self.condition(n.cond)
            then = self.guarded(first, n.then, mode)
        text = f"if {cond} " + braces(then, alone if n.other is None else limit)
        other = n.other
        while other is not None:
            if other.k == "block" and not other.stmts and other.tail is not None and other.tail.k == "if" and not getattr(other.tail, "notes", None):
                other = other.tail
            if other.k == "if":
                with self.scope():
                    old = self.fresh_pre()
                    cond, first = self.condition(other.cond)
                    pre, self.pre = self.pre, old
                    then = self.guarded(first, other.then, mode) if not pre else None
                if pre:
                    self.puts = []
                    inner = self.fresh_pre()
                    rest = self.if_text(other, mode, limit, alone)
                    pre, self.pre = self.pre, inner
                    return text + " else " + braces(pre + [rest], 0)
                text += f" else if {cond} " + braces(then, limit)
                other = other.other
                continue
            rest = self.lines(other, mode)
            if rest or mode != "unit":
                text += " else " + braces(rest, limit)
            break
        return text

    def condition(self, n):
        """The text of a condition and lines that belong at the start of what it guards."""
        parts = []
        self.conjuncts(n, parts)
        text, lines = [], []
        late = set()
        for x in parts:
            if late and any(y.k == "pbind" or y.k == "path" and getattr(y, "local", None) in late for y in nodes(x)):
                raise Stuck(x, "a further question about something to change")
            if x.k == "is":
                q = plain(x.pat)
                if self.changing(q):
                    conds, take, put = self.opened(x.e, q)
                    text += conds
                    lines += take
                    if put:
                        self.puts.append(put)
                        late |= {y.local for y in nodes(x.pat) if y.k == "pbind"}
                    continue
                if self.shapes(q) or q.k == "ptuple":
                    old = self.fresh_pre()
                    v = self.scrutinee(x.e, q)
                    v = V(None, v.how, v.ty, v.p, [self.settled(y) for y in v.parts]) if v.parts is not None and v.t is None else self.settled(v)
                    if self.pre and text:
                        raise Stuck(x, "a further question about something worked out")
                    self.pre = old + self.pre
                    conds, binds = self.ask(q, v, False)
                    text += conds
                    lines += binds
                    continue
                conds = []
                v = self.scrutinee(x.e, q)
                pat = brief(self.pattern(q, False, conds, v))
                text.append(f"{self.paren(v, COMPARED + 1)} is {pat}")
                text += conds
                lines += self.take_after()
                continue
            old = self.fresh_pre()
            v = self.ex(x)
            pre, self.pre = self.pre, old
            if pre:
                if not text:
                    self.pre += pre
                else:
                    v = V(braces(pre + [self.owned(v)]), "temp", v.ty, 0)
            text.append(brief(self.paren(v, 2 if len(parts) > 1 else 0)))
        joined = " && ".join(text)
        if "{" in re.sub(r'"(?:\\.|[^"\\])*"', "", joined) and not joined.startswith("("):
            joined = f"({joined})" if not any(x.k == "is" for x in parts) else joined
        return joined, lines

    def conjuncts(self, n, out):
        if n.k == "block" and not n.stmts and n.tail is not None:
            n = n.tail
        if n.k == "binary" and n.op == "&&":
            self.conjuncts(n.l, out)
            self.conjuncts(n.r, out)
        else:
            out.append(n)

    def negated(self, cond):
        return f"!({cond})" if re.search(r"[ =<>]", cond) else "!" + cond

    def moves(self, p):
        """Whether a pattern takes something out of the value for good."""
        p = plain(p)
        if p is None:
            return False
        if p.k == "pbind" and hasattr(p, "local"):
            t = p.local.ty
            return not is_ref(t) and not self.rust_copy(t)
        for x in getattr(p, "items", None) or []:
            if self.moves(x):
                return True
        for f in getattr(p, "fields", None) or []:
            if self.moves(f[1]):
                return True
        for x in getattr(p, "alts", None) or []:
            if self.moves(x):
                return True
        return False

    def choose_match(self, n, mode):
        if any(self.shapes(a.pat) for a in n.arms):
            return self.slice_match(n, mode)
        spot = self.spot_match(n, mode)
        if spot is not None:
            return spot
        if any(self.changing(a.pat) for a in n.arms):
            return self.changing_match(n, mode)
        v = self.scrutinee(n.e, None)
        named = v.how == "mine" or v.how == "held" and re.fullmatch(r"(?:r#)?\w+", brief(v.t)) is not None
        mine = (named or v.how == "temp") and any(self.moves(a.pat) for a in n.arms)
        text = full(self.owned(v) if v.parts is not None and v.t is None else v.t)
        if named and mine:
            text = "move " + text
        if "{" in re.sub(r'"(?:\\.|[^"\\])*"', "", text) and not text.startswith("("):
            text = f"({text})"
        rows = []
        arms = self.split_arms(n.arms)
        for a, pat, extra in arms:
            with self.scope():
                conds = list(extra)
                p = brief(self.pattern(pat, mine or v.how == "temp", conds, v))
                first = self.take_after()
                if a.guard is not None:
                    old = self.fresh_pre()
                    g, lines = self.condition(a.guard)
                    pre, self.pre = self.pre, old
                    if pre or lines:
                        raise Stuck(a, "a guard that needs lines of its own")
                    conds.append(g if not conds else f"({g})" if "||" in g else g)
                guard = " if " + " && ".join(conds) if conds else ""
                rows += self.arm(a, p + guard, first, mode, n.ty)
        return f"match {text} " + "{\n" + indent("\n".join(rows)) + "\n}"

    def arm(self, a, head, first, mode, ty):
        out = []
        notes(a, out)
        body = first + self.lines(a.body, mode)
        if not body:
            return out + [f"{head} => ()"]
        if mode == "own" and body[-1].startswith(f"{KIT}.stop("):
            # The place of the `match` doesn't always say which type it has.
            body[-1] = body[-1].replace("(", f"<{self.ty(ty)}>(", 1)
        simple = len(body) == 1 and not re.match(r"let |[\w.\[\]#]+ [-+*/%]?= |//", body[0])
        if simple and (width(body[0]) + len(head) < 108 or "\n" in body[0]):
            return out + [f"{head} => {body[0]}"]
        return out + [f"{head} => " + braces(body, 88)]

    def split_arms(self, arms):
        """Arms with their patterns. Alternatives that need different conditions become arms of their own."""
        out = []
        for a in arms:
            p = plain(a.pat)
            if p.k == "por" and any(self.needs_condition(x) for x in p.alts):
                if self.range_only(p):
                    out.append((a, p, []))
                    continue
                for x in p.alts:
                    out.append((a, x, []))
                continue
            out.append((a, a.pat, []))
        return out

    def range_only(self, p):
        alts = p.alts if p.k == "por" else [p]
        return all(plain(x).k in ("prange", "plit") or plain(x).k == "ppath" and getattr(plain(x), "const", None) is not None for x in alts)

    def needs_condition(self, p):
        p = plain(p)
        if p is None:
            return False
        if p.k == "prange" or p.k == "pbind" and p.sub is not None:
            return True
        if p.k == "plit" and cat(p.ty) == "float":
            return True
        inner = list(getattr(p, "items", None) or []) + [f[1] for f in getattr(p, "fields", None) or []] + list(getattr(p, "alts", None) or [])
        return any(self.needs_condition(x) for x in inner)

    def ask(self, p, v, places):
        """A pattern as questions: conditions, and lines that give the names."""
        p = plain(p)
        if p is None or p.k in ("pwild", "prest"):
            return [], []
        if p.k == "pslice":
            return self.slice_parts(p, v, places)
        if p.k == "ptuple":
            conds, binds = [], []
            for i, x in enumerate(self.spread(p.items, len(self.tys(p)))):
                if x is None:
                    continue
                part = v.parts[i] if v.parts is not None and v.t is None else self.part(v, str(i), self.tys(p)[i])
                c, b = self.ask(x, part, places)
                conds += c
                binds += b
            return conds, binds
        if p.k == "por":
            each = []
            for x in p.alts:
                c, b = self.ask(x, v, places)
                if b:
                    raise Stuck(p, "names in alternatives of a list pattern")
                each.append(" && ".join(c) if c else "true")
            return ["(" + " || ".join(f"({c})" if "&&" in c else c for c in each) + ")"], []
        if self.always(p):
            if places and p.k == "pbind":
                self.hold(p.local, V(v.t, v.how, p.local.ty, v.p, v.parts, seen=v.seen))
                return [], []
            return [], self.bind(p, v)
        if p.k == "plit" and cat(p.ty) == "vec":
            return [f"{KIT}.same({brief(self.lent(v))}, {brief(self.ex(p.e).t)})"], []
        if p.k == "plit" and cat(p.ty) != "float" or p.k == "prange" or p.k == "ppath" and p.target.k == "const":
            return [self.in_words(p, brief(self.paren(v, 4)))], []
        conds = []
        text = brief(self.pattern(p, False, conds, v))
        return [f"{brief(self.paren(v, COMPARED + 1))} is {text}"] + conds, self.take_after()

    def shapes(self, p):
        """Whether a pattern looks at the shape of a list outside of any variant."""
        p = plain(p)
        if p is None:
            return False
        if p.k == "pslice":
            return True
        return p.k in ("ptuple", "por") and any(self.shapes(x) for x in (p.items if p.k == "ptuple" else p.alts))

    def slice_match(self, n, mode):
        """A match on the shape of lists, as a chain of questions."""
        v = self.scrutinee(n.e, None)
        if v.parts is not None and v.t is None:
            v = V(None, v.how, v.ty, v.p, [self.settled(x) for x in v.parts])
        else:
            v = self.settled(v)
        text = ""
        for i, a in enumerate(n.arms):
            with self.scope():
                conds, binds = self.ask(a.pat, v, a.guard is not None)
                if a.guard is not None:
                    g, more = self.condition(a.guard)
                    conds.append(f"({g})" if "||" in g else g)
                    binds += more
                body = binds + self.lines(a.body, mode)
            comments = []
            notes(a, comments)
            body = comments + body
            last = i == len(n.arms) - 1
            head = " else " if text else ""
            if last and a.guard is None or not conds:
                if not text:
                    return braces(body)
                text += head + braces(body, 40)
                break
            text += head + f"if {' && '.join(conds)} " + braces(body, 40)
        return text

    def settled(self, v):
        """A value with a name or a place, to ask it several things."""
        if v.how in ("lent", "mine", "mut", "views") and re.fullmatch(r"[\w.#\[\]]+", brief(v.t)):
            return v
        name = self.fresh("items", "list", "part")
        mark = f": {self.ty(v.ty)}" if v.bare else ""
        self.pre.append(f"let {name}{mark} = {brief(self.owned(v) if v.how in ('view', 'fail') else v.t)}")
        return V(name, "mine" if v.how in ("temp", "view", "fail") else v.how, v.ty)

    def scrutinee(self, n, p):
        """Something to compare with patterns."""
        t = short(n.ty)
        if is_adt(t, "Result"):
            v = self.trying(n)
            if v.how == "held":
                return v if re.fullmatch(r"[\w.#\[\]]+", brief(v.t)) else V(v.t, "temp", t, v.p, None, v.bare)
            text = self.tried(v)
            return V(f"({text})" if "{" in text else text, "temp", t, 0 if "{" not in text else ATOM)
        q = n
        while q.k == "ref" or q.k == "block" and not q.stmts and q.tail is not None:
            q = q.e if q.k == "ref" else q.tail
        if q.k == "tuple":
            parts = [self.ex(x) for x in q.items]
            return V(None, "temp", n.ty, parts=[self.for_match(x) for x in parts])
        if cat(t) == "opt":
            v = self.option(n)
            if v.how == "fail":
                return V(f"(try {full(v.t)}).ok()", "temp", v.ty)
            return v
        return self.ex(n)

    def for_match(self, v):
        if v.how == "fail":
            return V(self.owned(v), "temp", v.ty)
        return v

    # -- patterns -------------------------------------------------------------------------------------------

    def seen_part(self, p, conds):
        """The pattern for what a borrowed Option holds. Blood takes a view apart only by its fields."""
        q = plain(p)
        if q.k == "pbind" and q.mode != "mut":
            name = self.pattern(q, False, conds)
            if self.vars[q.local].t == name and not q.mut:
                self.vars[q.local].seen = True
            return name
        if q.k == "ptuple":
            name = self.fresh("pair", "both", "it")
            more, binds = self.ask(q, V(name, "lent", q.ty, seen=True), False)
            conds += more
            self.after += binds
            return name
        return self.pattern(q, False, conds)

    def pattern(self, p, mine, conds, v=None):
        """The Blood pattern for a value `v`. Conditions it cannot say itself go to `conds`."""
        if v is None:
            return self.pattern_text(p, mine, conds, v)
        old, self.from_view = self.from_view, bool(v.seen)
        try:
            return self.pattern_text(p, mine, conds, v)
        finally:
            self.from_view = old

    def pattern_text(self, p, mine, conds, v):
        k = p.k
        if k == "pref":
            return self.pattern(p.p, mine, conds, v)
        if k == "pts" and v is not None and v.how in ("view", "views") and p.target.k == "variant" and p.target.name == "Some":
            return variant("Option", "Some") + f"({self.seen_part(p.items[0], conds)})"
        if k in ("pwild", "prest"):
            return "_"
        if k == "pbind":
            t = p.local.ty
            name = self.let_name(p)
            if p.sub is not None:
                conds.append(self.in_words(p.sub, name))
            how = "mine" if mine and not is_ref(t) and not self.rust_copy(t) else "lent"
            if p.mode == "mut" or p.mut and getattr(p, "ref", False):
                raise Stuck(p, "changing through a pattern")
            v = V(name, how, t, seen="part" if self.from_view and how == "lent" else False)
            if p.mut:
                self.after.append(f"let {name} = {self.owned(v)}")
                v = V(name, "mine", t)
            self.hold(p.local, v)
            return name
        if k == "ptuple":
            items = self.spread(p.items, len(self.tys(p)))
            return "(" + ", ".join("_" if x is None else self.pattern(x, mine, conds) for x in items) + ")"
        if k == "plit":
            return self.literal(p, conds)
        if k == "prange":
            name = self.fresh("n", "at", "it")
            conds.append(self.in_words(p, name))
            return name
        if k == "por":
            if self.range_only(p) and any(self.needs_condition(x) for x in p.alts):
                name = self.fresh("n", "at", "it")
                conds.append("(" + " || ".join(self.in_words(plain(x), name) for x in p.alts) + ")")
                return name
            out = []
            for x in p.alts:
                inner = []
                out.append(self.pattern(x, mine, inner))
                if inner:
                    raise Stuck(p, "alternatives with conditions")
            return " | ".join(out)
        if k == "ppath":
            d = p.target
            if d.k == "variant":
                return variant(self.owner_of(d, p.ty), self.variant_name(d))
            if d.k == "const":
                return self.name(d)
            if d.k == "assoc":
                return self.ex_const(p)
            raise Stuck(p, f"pattern of {d.k}")
        if k in ("pts", "pstruct"):
            d = p.target
            if d.k == "variant":
                head = variant(self.owner_of(d, p.ty), self.variant_name(d))
            else:
                head = self.name(d)
            if k == "pts":
                if d.k == "struct":
                    names = [self.tuple_field(f.name) for f in d.node.fields]
                    items = self.spread(p.items, len(names))
                    inner = [f"{n}: {self.pattern(x, mine, conds)}" for n, x in zip(names, items) if x is not None and x.k != "pwild"]
                    return head + " { " + ", ".join(inner + [".."]) + " }"
                items = self.spread(p.items, len(d.node.items))
                if d.name == "Err" and d.owner.mod.pkg.name == "std" and self.is_plain_error(p.items[0].ty):
                    return head + f"({self.error_pattern(plain(p.items[0]), conds)})"
                return head + "(" + ", ".join("_" if x is None else self.pattern(x, mine, conds) for x in items) + ")"
            inner = []
            for name, x in p.fields:
                got = self.pattern(x, mine, conds)
                if got == "_":
                    continue
                inner.append(word(name) if got == word(name) else f"{word(name)}: {got}")
            total = d.node.fields
            if len(inner) < len(total):
                inner.append("..")
            return head + " { " + ", ".join(inner) + " }"
        if k == "pslice":
            name = self.fresh("items", "list", "part")
            more, binds = self.slice_parts(p, V(name, "lent", p.ty))
            conds += more
            self.after += binds
            return name
        raise Stuck(p, f"pattern {k}")

    def is_plain_error(self, t):
        """Whether an error is a text or number, for which Blood has a struct."""
        try:
            return self.error(t)[1] is not None
        except Stuck:
            return False

    def error_pattern(self, p, conds):
        """The pattern for a plain error. Blood keeps it in a struct, so the name stands for its only field."""
        if p.k in ("pwild", "prest"):
            return "_"
        if p.k == "pbind" and p.sub is None:
            name = self.let_name(p)
            self.hold(p.local, self.error_name(p.ty, name))
            return name
        name = self.fresh("e", "why")
        conds.append(self.in_words(p, self.error_name(p.ty, name).t))
        return name

    def ex_const(self, p):
        names = [s for s, _ in p.path.segs]
        return ".".join(names)

    def owner_of(self, d, t=None):
        """What stands before the name of a variant."""
        o = d.owner
        if o.mod.pkg.name == "std":
            return o.name
        return self.name(o)

    def literal(self, p, conds):
        e = p.e
        neg = e.k == "unary"
        x = e.e if neg else e
        c = cat(p.ty)
        if c == "float":
            name = self.fresh("n", "at")
            conds.append(f"{name} == {'-' if neg else ''}{self.number(x, p.ty)}")
            return name
        if x.k == "num":
            return ("-" if neg else "") + self.number(x, None)
        return brief(self.ex(x).t)

    def in_words(self, p, name):
        """A range or literal pattern as a condition."""
        p = plain(p)
        if p.k == "plit":
            return f"{name} == {self.end(p.e)}"
        if p.k == "ppath":
            return f"{name} == {self.name(p.target) if p.target.k != 'variant' else variant(self.owner_of(p.target), self.variant_name(p.target))}"
        if p.k == "prange":
            out = []
            if p.lo is not None:
                out.append(f"{name} >= {self.end(p.lo)}")
            if p.hi is not None:
                out.append(f"{name} {'<=' if p.closed else '<'} {self.end(p.hi)}")
            return " && ".join(out)
        if p.k == "por":
            return "(" + " || ".join(self.in_words(x, name) for x in p.alts) + ")"
        if p.k == "ptuple" or p.k in ("pts", "pstruct"):
            inner = []
            t = self.pattern(p, False, inner)
            return " && ".join([f"{name} is {t}"] + inner)
        raise Stuck(p, f"{p.k} as a condition")

    def end(self, e):
        return brief(self.paren(self.ex(e), 8))

    # -- loops --------------------------------------------------------------------------------------------------

    def while_loop(self, n):
        with self.scope():
            return self.while_lines(n)

    def while_lines(self, n):
        old = self.fresh_pre()
        cond, first = self.condition(n.cond)
        pre, self.pre = self.pre, old
        body = self.repeated(n.body, first)
        if pre:
            return ["loop " + braces(pre + self.unless([cond], "{ break }") + body)]
        return [f"while {cond} " + braces(body)]

    # -- expressions -----------------------------------------------------------------------------------------------

    def ex(self, n):
        f = getattr(self, "x_" + n.k, None)
        if f is None:
            raise Stuck(n, f"expression {n.k}")
        if n.k in ("is", "binary", "closure"):
            with self.scope():
                v = f(n)
        else:
            v = f(n)
        if v.ty is None:
            v.ty = n.ty
        if getattr(n, "as_dyn", None) is not None:
            return self.as_role(v, n)
        return v

    def as_role(self, v, n):
        """An action in the list of all actions."""
        t = strip(n.as_dyn)
        if t.k != "adt" or t.d not in self.acts:
            return v
        return V(variant(ROOT + ".acts.Act", self.acts[t.d]) + f"({brief(self.owned(v))})", "temp", n.ty, bare=True)

    def comments(self, n, out):
        notes(n, out)

    def braced(self, lines, limit):
        return braces(lines, limit)

    def number(self, n, t):
        """A number as Blood writes it."""
        text = n.text
        if t is not None and cat(t) == "float" or n.float:
            if text.endswith("."):
                text += "0"
            elif not re.search(r"[.eE]", text):
                text += ".0"
        return text

    def x_num(self, n):
        if strip(n.ty).d == "u128":
            return V(f"{KIT}.wide({n.text})", "temp", n.ty)
        if n in self.loud:
            return V(self.suffixed(n), "temp", n.ty)
        text = self.number(n, n.ty)
        return V(text, "temp", n.ty, bare=True)

    def suffixed(self, n):
        """A literal with its type, for places that say nothing about it."""
        n = peel(n)
        neg = n.k == "unary" and n.op == "-"
        x = peel(n.e) if neg else n
        if x.k == "num":
            t = strip(x.ty)
            name = NUMS.get(t.d, t.d)
            return ("-" if neg else "") + self.number(x, t) + name
        return None

    def say_types(self, n):
        """The first item of a list says the types of all its values, for a place that says nothing about them."""
        todo = [n]
        while todo:
            x = peel(todo.pop())
            if x.k == "array":
                self.loud.add(x)
            todo += x.items[:1] if x.k == "array" else x.items if x.k == "tuple" else [x.e] if x.k == "repeat" or x.k == "unary" and x.op == "-" else [x.l] if x.k == "binary" else (
                [x.then.tail] if x.k == "if" and x.then.tail is not None else [])
            if x.k == "num":
                self.loud.add(x)

    def said(self, text, t):
        """A choice between literals with a type at the first one."""
        t = strip(t)
        if t.d == "char":
            return re.sub(r"((?:\{|=>) )('(?:\\.|[^'\\])+')(?= \}|\n)", r"\1std.text.Char(\2)", text)
        name = NUMS.get(t.d, t.d)
        return re.sub(r"((?:\{|=>) -?[\d_.]+)(?= \}|\n| \})", lambda m: m.group(1) + name, text, count=1)

    def x_str(self, n):
        return V(quote(n.value), "temp", n.ty)

    def x_bytes(self, n):
        v = n.value
        out = []
        for c in v if isinstance(v, (bytes, bytearray)) else v.encode("latin1"):
            ch = chr(c)
            out.append("\\" + ch if ch in '"\\' else ch if 32 <= c < 127 else "\\x%02x" % c)
        return V('b"' + "".join(out) + '"', "temp", n.ty)

    def x_byte(self, n):
        c = n.value if isinstance(n.value, int) else ord(n.value)
        return V(self.char_text(c) if c < 128 else str(c), "temp", n.ty, bare=True)

    def char_text(self, c):
        special = {39: "\\'", 92: "\\\\", 10: "\\n", 13: "\\r", 9: "\\t", 0: "\\0"}
        if c in special:
            return f"'{special[c]}'"
        if c < 32 or c == 127 or 0xE000 <= c <= 0xF8FF:
            return "'\\u{%x}'" % c
        return f"'{chr(c)}'"

    def x_char(self, n):
        return V(self.char_text(ord(n.value) if isinstance(n.value, str) else n.value), "temp", n.ty, bare=True)

    def x_bool(self, n):
        return V("true" if n.value else "false", "temp", n.ty)

    def x_block(self, n):
        if not n.stmts and n.tail is not None and not getattr(n, "last", None):
            return self.ex(n.tail)
        lines = self.lines(n, "unit" if is_unit(n.ty) else "own")
        return V(braces(lines), "temp" if not is_never(n.ty) else "never", n.ty, 0, bare=True)

    def x_unsafe(self, n):
        return self.ex(n.body)

    def x_if(self, n):
        return V(self.choose(n, "own"), "temp" if not is_never(n.ty) else "never", n.ty, 0, bare=True)

    x_match = x_if

    def x_tuple(self, n):
        if not n.items:
            return V("()", "temp", n.ty)
        return V(None, "temp", n.ty, parts=[self.ex(x) for x in n.items], bare=True)

    def x_range(self, n):
        """A range that is kept: where it begins and where it ends."""
        if n.closed or n.lo is None or n.hi is None:
            raise Stuck(n, "a range as a value")
        return V(None, "temp", n.ty, parts=[self.ex(n.lo), self.ex(n.hi)], bare=True)

    def x_array(self, n):
        el = strip(strip(n.ty).a[0])
        if is_param(el):
            items = [self.param(self.ex(x), x.ty) for x in n.items]
        else:
            values = [self.ex(x) for x in n.items]
            if n in self.loud:
                values = [self.any_length(v, el) for v in values]
            items = [self.owned(v) for v in values]
        if n in self.loud and items:
            items[0] = full(items[0])
        return V(group("[", [brief(x) for x in items], "]"), "temp", n.ty, bare=True)

    def any_length(self, v, t):
        """A list or a text of bytes as a `Vec`, also inside a tuple, because the others in the list have another length."""
        t = strip(t)
        if t.k == "tup" and v.parts is not None and v.t is None:
            return V(None, v.how, v.ty, v.p, [self.any_length(x, y) for x, y in zip(v.parts, t.a)], v.bare)
        if t.k == "slice" and v.t is not None and v.t.startswith(("b\"", "[")):
            return V(f"{KIT}.list<{self.ty(t.a[0])}>({brief(v.t)})", "temp", v.ty)
        return v

    def x_repeat(self, n):
        x = brief(self.owned(self.ex(n.e)))
        if getattr(n, "vec", False):
            kind = f"<{self.ty(n.e.ty)}>" if n in self.loud else ""
            return V(f"Vec.filled{kind}({self.arg(self.ex(n.n))}, {x})", "temp", n.ty, bare=True)
        if not self.blood_copy(n.e.ty):
            count = self.size(n.ty)
            if not isinstance(count, int):
                raise Stuck(n, "array of unknown size")
            return V(group("[", [x] * count, "]"), "temp", n.ty, bare=True)
        count = self.size(n.ty)
        return V(f"[{x}; {count if isinstance(count, int) else brief(self.ex(n.n).t)}]", "temp", n.ty, bare=True)

    def x_ref(self, n):
        v = self.ex(n.e)
        if v.parts is not None and v.t is None:
            return V(None, v.how, n.ty, v.p, v.parts, v.bare)
        how = v.how
        if how in ("mine", "lent", "mut"):
            how = "mut" if n.mut else "lent"
        return V(v.t, how, n.ty, v.p, None, v.bare, v.loose, v.seen)

    def x_path(self, n):
        local = getattr(n, "local", None)
        if local is not None:
            v = self.vars.get(local)
            if v is None:
                raise Stuck(n, f"name {n.segs[0][0]} without a value")
            self.still_shown(self.meant.get(local, {}))
            if v.how == "closure":
                raise Stuck(n, "a closure as a value")
            return V(v.t, v.how, local.ty, v.p, v.parts, False, v.loose, v.seen)
        if getattr(n, "const_generic", None):
            return V(str(self.number_of[n.const_generic]), "temp", n.ty)
        if getattr(n, "assoc_const", None) is not None:
            return V(self.assoc_const(n), "lent", n.ty)
        d = getattr(n, "target", None)
        if d is None:
            if getattr(n, "fn", None) is not None:
                return V(self.fn_name_of(n), "temp", n.ty)
            raise Stuck(n, f"path {'::'.join(str(s) for s, _ in n.segs)}")
        if d.k == "variant":
            if d.name == "None":
                return V(self.none(n.ty), "temp", n.ty, bare=True)
            return V(variant(self.owner_of(d), self.variant_name(d)), "temp", n.ty, bare=True)
        if d.k == "const":
            if d.node.static:
                return self.static(n, d)
            return V(self.name(d), "lent", n.ty)
        if d.k == "fn" or getattr(n, "fn", None) is not None:
            return V(self.fn_name_of(n), "temp", n.ty)
        if d.k == "struct":
            return V(self.name(d) + " {}", "temp", n.ty)
        raise Stuck(n, f"path to {d.k}")

    def static(self, n, d):
        raise Stuck(n, f"the shared value {d.name}")

    def assoc_const(self, n):
        name = n.segs[-1][0]
        o = strip(n.owner)
        if o.k == "prim":
            return f"std.{NUMS.get(o.d, o.d)}.{name}"
        if o.d.name == "Duration" and name == "ZERO":
            return f"{KIT}.Span {{ ns: 0 }}"
        if o.d.mod.pkg.name == "std":
            raise Stuck(n, f"constant {show(o)}::{name}")
        return f"{self.path_of(o)}.{word(name)}"

    def fn_name_of(self, n):
        """The full name of a function that a path means."""
        f = n.fn
        if f in self.lifted:
            self.call(self.lifted[f])
            return self.lifted[f]
        d = getattr(n, "target", None)
        imp = getattr(n, "impl", None)
        if imp is not None:
            name = self.method_name(imp, f)
            self.call(name)
            return name
        if d is not None and d.k == "fn":
            if d.mod.pkg.name == "std":
                raise Stuck(n, f"library function {d.name}")
            name = self.name(d)
            number = next((g[0] for g in f.gen if g[2] is not None), None)
            if number is not None:
                n = size(n.fn_scope.generics[number])
                n = self.number_of.get(n, n)
                if not isinstance(n, int):
                    raise Stuck(None, "a generic number that isn't clear")
                self.sizes.setdefault(f, set()).add(n)
                name = f"{name}_{n}"
            self.call(name)
            if name in self.hiding:
                return f"{self.space(d.mod)}.{name}"
            return name
        raise Stuck(n, "a function that is known only by its trait")

    def me_of(self, imp):
        """The type that an implementation belongs to."""
        if getattr(imp, "me_ty", None) is None:
            imp.me_ty = self.w.ty(imp.ty, Scope(imp.mod, {g[0]: Ty("param", [], g[0]) for g in imp.gen}))
        return imp.me_ty

    def method_name(self, imp, f):
        me = self.me_of(imp)
        trait = imp.trait.segs[-1][0] if imp.trait is not None else None
        if trait == "From":
            return f"{self.path_of(me)}.{self.from_name(f.param_tys[0])}"
        if trait is not None and self.is_connection(me):
            return f"{trait.lower()}_{word(f.name)}"
        return f"{self.path_of(me)}.{self.own_name(imp, f)}"

    def own_name(self, imp, f):
        """The name of a method. One that a trait asks for gives way to one that the type has under the same name."""
        if imp.trait is not None:
            key = self.w.key(self.me_of(imp))
            for other, item, _ in self.w.methods.get(key, {}).get(f.name, ()):
                if other.trait is None and item is not f:
                    return f"{imp.trait.segs[-1][0].lower()}_{f.name}"
        return word(f.name)

    def x_field(self, n):
        if self.is_lens(n.ty) and self.lens_of(n.e.ty) is not None and self.w.fields(strip(n.e.ty)).get(n.name) is not None:
            return V(self.lens_root(n.e), "mut", n.ty)
        b = self.ex(n.e)
        name = n.name
        if b.parts is not None and b.t is None and name.isdigit():
            return b.parts[int(name)]
        of = getattr(n, "of", None)
        if of is not None and of.d.node.tuple:
            name = self.tuple_field(name)
        t = n.ty
        if b.how in ("temp", "view", "fail"):
            text = f"{self.paren(V(self.owned(b), 'temp', b.ty, b.p), ATOM)}.{word(name)}"
            return V(text, "lent", t)
        return self.part(b, word(name), t)

    def x_index(self, n):
        i = peel(n.i)
        if peel(n.e).k in ("array", "bytes"):
            if i.k == "range" and i.lo is None and i.hi is None:
                return V(self.ex(n.e).t, "temp", n.ty, bare=True)
            self.say_types(n.e)
        b = self.ex(n.e)
        base = self.paren(V(self.owned(b), 'temp', b.ty, b.p), ATOM) if b.how in ("temp", "view", "fail") else self.paren(b, ATOM)
        if i.k == "range":
            lo = brief(self.paren(self.ex(i.lo), 8)) if i.lo is not None else ""
            hi = brief(self.paren(self.ex(i.hi), 8)) if i.hi is not None else ""
            if i.closed:
                hi = f"{hi} + 1"
            return V(f"{base}[{lo}..{hi}]", "mut" if b.how == "mut" else "lent", ref(n.ty, b.how == "mut"))
        at = brief(self.lent(self.ex(n.i)))
        if cat(n.e.ty) == "map":
            return V(f"{base}.vals[{base}.spot({at}) ?? {{ assert false }}]", "lent", n.ty)
        return V(f"{base}[{at}]", "mut" if b.how == "mut" else "lent", n.ty)

    def x_unary(self, n):
        if n.op == "*":
            v = self.ex(n.e)
            if v.parts is not None and v.t is None:
                return v
            how = v.how
            if how == "mine" and is_ref(v.ty):
                how = "lent"
            return V(v.t, how, n.ty, v.p, None, v.bare, seen=v.seen)
        v = self.ex(n.e)
        if n.op == "-":
            return V("-" + self.paren(v, SIGN), "temp", n.ty, SIGN, bare=v.bare)
        if cat(n.ty) == "int":
            return V("~" + self.paren(v, SIGN), "temp", n.ty, SIGN)
        return V("!" + self.paren(v, SIGN), "temp", n.ty, SIGN)

    def x_as(self, n):
        t = strip(n.to)
        if is_adt(t, "Box") and strip(t.a[0]).k == "dyn":
            role = Node("given", n.pos, as_dyn=strip(n.e.ty).a[0])
            role.ty = n.ty
            return self.as_role(self.ex(n.e), role)
        return self.cast(self.ex(n.e), n.to)

    def cast(self, v, to):
        a, b = strip(v.ty), strip(to)
        ca, cb = cat(a), cat(b)
        name = NUMS.get(b.d, b.d) if b.k == "prim" else None
        if ca == "own" and a.d.k == "enum":
            kinds = a.d.extra["variants"].values()
            if cb != "int" or any(x.node.items or x.node.fields or x.node.value for x in kinds):
                raise Stuck(None, f"{show(a)} as a number")
            arms = ", ".join(f".{word(x.name)} => {i}" for i, x in enumerate(kinds))
            return V(f"match {brief(v.t)} {{ {arms} }}", "temp", to, 0, bare=True)
        if a.k != "prim" or b.k != "prim":
            raise Stuck(None, f"{show(a)} as {show(b)}")
        have = NUMS.get(a.d, a.d)
        if name == "u128" and ca == "int" and have.startswith("u"):
            return V(f"{KIT}.wide({brief(v.t) if v.bare or have == 'u64' else self.base(v) + '.to_u64()'})", "temp", to)
        if "128" in have or "128" in name:
            raise Stuck(None, "128-bit numbers")
        if have == name:
            return V(v.t, v.how, to, v.p, None, v.bare)
        if ca == "bool":
            return V(f"if {brief(v.t)} {{ 1 }} else {{ 0 }}", "temp", to, 0, bare=True)
        if v.bare and v.p == ATOM and re.fullmatch(r"[\d_]+", v.t):
            return V(v.t + (".0" if cb == "float" else ""), "temp", to, bare=True)
        if ca == "char" and cb == "int":
            return V(f"{KIT}.code({brief(v.t)})" + ("" if name == "u32" else f".to_{name}()"), "temp", to)
        if cb == "char":
            return V(f"{KIT}.char({brief(v.t)})", "temp", to)
        if v.bare:
            return V(f"{KIT}.{have}({brief(v.t)}).to_{name}()", "temp", to)
        return V(f"{self.paren(v, ATOM)}.to_{name}()", "temp", to)

    def x_binary(self, n):
        op = n.op
        p = PRIORITY[op]
        if p != COMPARED and strip(n.l.ty).k == "prim" and strip(n.l.ty).d == "u128":
            raise Stuck(n, "128-bit numbers")
        if op in ("&", "|", "^") and cat(n.l.ty) == "bool":
            raise Stuck(n, "a question that always works out both sides")
        if p == COMPARED and only_numbers(n.l) and only_numbers(n.r):
            x = peel(n.l)
            while x.k in ("binary", "unary"):
                x = peel(x.l if x.k == "binary" else x.e)
            self.loud.add(x)
        a = self.ex(n.l)
        if op in ("+", "-") and is_adt(strip(n.l.ty), "Instant", "Duration"):
            return V(f"{self.paren(a, ATOM)}.{'plus' if op == '+' else 'minus'}({self.arg(self.ex(n.r))})", "temp", n.ty)
        if op in ("&&", "||"):
            if op == "&&" and self.holds_is(n):
                cond, lines = self.condition(n)
                if lines:
                    raise Stuck(n, "a condition with lines")
                return V(cond, "temp", n.ty, 2)
            old = self.fresh_pre()
            b = self.ex(n.r)
            pre, self.pre = self.pre, old
            if pre:
                b = V(braces(pre + [self.owned(b)]), "temp", b.ty, 0)
        else:
            b = self.ex(n.r)
        if op == "+" and cat(n.l.ty) == "str":
            parts = [x.value if x.k == "str" else (x, "") for x in self.joined(n)]
            return V(self.format_text(n, parts), "temp", n.ty)
        if op in ("==", "!=", "<", ">", "<=", ">="):
            return self.comparison(op, a, b, n.l.ty, n.r.ty, n.ty)
        mixed = op in ("&", "|", "^", "<<", ">>")
        x = self.paren(a, ATOM if mixed and a.p not in (p,) else p)
        y = self.paren(b, ATOM if mixed else p + 1)
        if op in ("<<", ">>") and not b.bare:
            # A bare number would take the type of the count. Only unsigned counts of a plain place widen by themselves.
            x = self.suffixed(n.l) or x
            have, want = (NUMS.get(strip(z.ty).d, strip(z.ty).d) for z in (n.r, n.l))
            if have != want and ("i" in have[0] + want[0] or int(have[1:]) > int(want[1:]) or y.endswith(")") and not y.startswith("(")):
                y = f"{y}.to_{want}()"
        return V(f"{brief(x)} {op} {brief(y)}", "temp", n.ty, p, bare=a.bare and b.bare)

    def comparison(self, op, a, b, ta, tb, ty):
        ca, cb = strip(ta), strip(tb)
        if ca.k == "tup" and len(ca.a) > 4 and op in ("==", "!="):
            # Blood compares up to four parts at once.
            rows = [self.comparison("==", x, y, u, v, ty) for x, y, u, v in zip(self.apart(a), self.apart(b), ca.a, cb.a)]
            text = " && ".join(brief(self.paren(x, 3)) for x in rows)
            return V(text if op == "==" else f"!({text})", "temp", ty, 2 if op == "==" else SIGN)
        x, y = brief(self.operand(a, 4)), self.operand(b, 4, True)
        if {ca.k, cb.k} & {"slice", "array"} or cat(ca) == "vec":
            if op in ("==", "!="):
                x, y = (self.whole(v) if v.seen and v.how == "lent" else t for v, t in ((a, x), (b, y)))
                t = f"{KIT}.same({x}, {brief(y)})"
                el, other = strip(ca.a[0]), strip(cb.a[0])
                if el.k == "tup" and len(el.a) > 4:
                    names = self.fresh("a"), self.fresh("b")
                    each = self.comparison("==", V(names[0], "lent", el), V(names[1], "lent", other), el, other, ty)
                    t = f"{KIT}.same_by({x}, {brief(y)}, {{ {', '.join(names)} => {brief(each.t)} }})"
                return V(t if op == "==" else "!" + t, "temp", ty, ATOM if op == "==" else SIGN)
        if (a.how == "views") != (b.how == "views"):
            # A part that is looked at isn't comparable with a value.
            x, y = (brief(self.paren(V(self.owned(v), "temp", v.ty), 4)) if v.how == "views" else t for v, t in ((a, x), (b, y)))
        return V(f"{x} {op} {brief(y)}", "temp", ty, PRIORITY[op])

    def apart(self, v):
        """The parts of a tuple."""
        if v.parts is not None and v.t is None:
            return v.parts
        text, how = v.t, v.how
        if v.how not in ("lent", "mine", "mut"):
            text, how = self.fresh("both", "all"), "mine"
            self.pre.append(f"let {text} = {brief(self.owned(v))}")
        return [V(f"{full(self.paren(V(text, how, v.ty, v.p), ATOM))}.{i}", how, t) for i, t in enumerate(strip(v.ty).a)]

    def holds_is(self, n):
        n = peel(n)
        return n.k == "is" or n.k == "binary" and n.op == "&&" and (self.holds_is(n.l) or self.holds_is(n.r))

    def operand(self, v, p, typed=False):
        if v.parts is not None and v.t is None or v.how in ("view", "fail"):
            v = V(self.owned(v), "temp", v.ty, ATOM)
        t = v.t if typed else full(v.t)
        return f"({t})" if v.p < p or t.startswith("try ") else t

    def joined(self, n):
        """The texts that are joined with `+`, in order."""
        n = peel(n)
        return self.joined(n.l) + self.joined(n.r) if n.k == "binary" and n.op == "+" else [n]

    def x_is(self, n):
        cond, lines = self.condition(n)
        if lines:
            raise Stuck(n, "a question with lines")
        return V(cond, "temp", n.ty, 2)

    def x_assign(self, n):
        return V("{ " + "; ".join(self.assign(n)) + " }", "temp", n.ty, 0)

    def x_return(self, n):
        return V("; ".join(self.give_back(n)), "never", n.ty, 0)

    def x_break(self, n):
        return V("; ".join(self.effect(n)), "never", n.ty, 0)

    x_continue = x_break

    def x_loop(self, n):
        return V("loop " + braces(self.lines(n.body, "unit")), "temp", n.ty, 0, bare=True)

    def x_for(self, n):
        return V(braces(self.effect(n)), "temp", n.ty, 0)

    x_while = x_for

    def x_closure(self, n):
        return V(self.closure_text(n), "temp", n.ty, 0)

    def closure_text(self, n):
        """A closure as an argument."""
        with self.scope(), self.captured():
            return self.closure_lines(n)

    def closure_lines(self, n):
        names, first = [], []
        plains = [plain(p) for p, _ in n.params]
        names += [x.split(":")[0] for x in self.lens_parameter(short(n.ty).a[:-1], [p.local if p.k == "pbind" else None for p in plains])]
        for (p, _), t in zip(n.params, short(n.ty).a):
            q = plain(p)
            how = self.conv(t)
            if q.k == "pwild":
                names.append("move _" if how == "move " else "_")
                continue
            if q.k == "pbind" and q.sub is None:
                name = self.let_name(q)
                names.append(how + name)
                self.hold(q.local, V(name, "mut" if how == "mut " else "mine" if how else "lent", t))
                if q.mut:
                    first.append(f"let {name} = {name}")
                continue
            name = self.fresh("it", "item")
            names.append(how + name)
            first += self.bind(q, V(name, "mut" if how == "mut " else "mine" if how else "lent", t))
        value, error = self.result_of(n.ret_ty)
        old = self.ret, self.fails, self.gives_result
        self.ret, self.fails, self.gives_result = value, error, error is not None
        kept = self.open, self.loops
        self.open, self.loops = [], []
        early = error is not None and leaves(n.body, False)
        with self.captured() if early else nullcontext():
            lines = self.lines(n.body, "try" if error is not None else "unit" if is_unit(value) else "own")
        self.open, self.loops = kept
        head = "{ " + (", ".join(names) + " =>" if names else "=>")
        if error is not None:
            if early:
                lines = [f"{KIT}.now<{self.ty(value)}>({{ =>\n{indent(chr(10).join(lines))}\n}})"]
            lines = first + lines
            if lines and cat(value) == "own":
                # The place may say nothing about the type.
                lines[-1] = full(lines[-1])
            lines = ["try " + braces(lines, 88)] if self.can_fail("\n".join(lines)) else self.fine(lines, value)
        else:
            lines = first + lines
        self.ret, self.fails, self.gives_result = old
        text = "\n".join(lines)
        if "\n" not in text and width(text) < 90:
            return head + (" " + text if text else " ()") + " }"
        return head + "\n" + indent(text) + "\n}"

    def fine(self, lines, value):
        """The lines of something that gives a Result but can't fail."""
        if is_unit(value):
            return lines + [variant("Result", "Ok") + "(())"]
        return lines[:-1] + [variant("Result", "Ok") + f"({lines[-1]})"]

    def x_struct(self, n):
        d = n.target
        if d.k == "variant":
            head = variant(self.owner_of(d), self.variant_name(d))
        else:
            head = self.name(d)
        items = []
        for name, x in n.fields:
            if d.k == "struct" and self.is_lens(self.w.fields(n.ty)[name]):
                continue
            v = self.ex(x)
            t = brief(self.owned(v))
            key = word(name)
            if d.k == "struct" and d.node.tuple:
                key = self.tuple_field(name)
            items.append(key if t == key else f"{key}: {t}")
        if n.base is not None:
            v = self.ex(n.base)
            items.append(".." + brief(self.owned(v, move=False)))
        if not items:
            return V(head + " {}", "temp", n.ty)
        return V(group(head + " { ", items, " }").replace(head + " { \n", head + " {\n").replace("\n }", "\n}"), "temp", n.ty)

    # -- try -----------------------------------------------------------------------------------------------------

    def x_try(self, n):
        if n.kind == "option":
            v = self.option(n.e)
            t = n.ty
            if v.how == "fail":
                return V(f"(try {full(v.t)}).ok()?", "temp", t)
            if v.how == "view":
                return V(self.paren(v, ATOM) + "?", "lent", t, seen=True)
            if v.how == "temp":
                return V(self.paren(v, ATOM) + "?", "temp", t)
            return V(self.paren(V(self.copied(v), "temp", v.ty, v.p if self.blood_copy(v.ty) else ATOM), ATOM) + "?", "temp", t)
        v = self.trying(n.e)
        have = short(n.e.ty).a[1]
        return self.passed_on(v, have, n)

    def passed_on(self, v, have, n):
        """The value of something that failed or not, where the failure goes on to the caller."""
        t = n.ty
        want = self.fails
        if want is not None and self.differs(have, want):
            name = self.convert_error(have, want, n)
            body = self.raised(v)
            return V(f"try {{ {body} }} catch {{ e => fail {name} }}", self.gives(v), t, 0, bare=True, loose=True)
        if v.how in ("temp", "lent", "mine", "mut", "never", "view"):
            return V(v.t, v.how, t, v.p, v.parts, v.bare, v.loose, v.seen)
        return V(self.raised(v), self.gives(v), t, SIGN + 1, loose=True)

    def gives(self, v):
        """How a call that can fail gives its value."""
        return "view" if v.how == "fail" and v.seen else "temp"

    def differs(self, a, b):
        try:
            return self.error(a)[0] != self.error(b)[0]
        except Stuck:
            return False

    def convert_error(self, a, b, n):
        """The error `e` of type a as an error of type b."""
        if strip(b).k == "adt" and self.error(a)[1] is None:
            return self.own_from(V("e", "mine", strip(a)), a, b, n).t
        raise Stuck(n, f"error {show(a)} becomes {show(b)}")

    def raised(self, v):
        """The value, with failures going to the caller."""
        if v.how == "fail":
            t = full(v.t) if v.t.startswith("\ue000") else v.t
            return f"{t}?"
        if v.how == "held":
            return self.paren(v, ATOM) + "?" + STORED
        return self.owned(v, move=False)

    def trying(self, n):
        """An expression of type Result: a failing call, or the value inside with failures raised."""
        k = n.k
        if k == "block" and not n.stmts and n.tail is not None and not getattr(n, "last", None):
            return self.trying(n.tail)
        value, error = self.result_of(n.ty) if is_adt(n.ty, "Result") else (None, None)
        if k in ("if", "match"):
            if is_never(n.ty):
                return V(self.choose(n, "try"), "never", n.ty, 0)
            text = self.choose(n, "try")
            return V(text, "temp", value, 0, bare=True, loose=True)
        if k == "block":
            return V(braces(self.lines(n, "try")), "temp", value, 0, bare=True, loose=True)
        if k == "call" and n.f.k == "path" and getattr(n.f, "target", None) is not None and n.f.target.k == "variant":
            name = n.f.target.name
            if name == "Ok":
                v = self.ex(n.args[0])
                if v.ty is None:
                    v.ty = n.args[0].ty
                if v.how in ("held", "fail"):
                    # A result inside a result stays one.
                    return V(self.owned(v), "temp", v.ty, 0, None, v.bare)
                return v
            if name == "Err":
                e = self.ex(n.args[0])
                return V(self.fail_text(e, error if error is not None and short(error).k != "var" else n.args[0].ty), "never", value, 0, loose=True)
        if k in ("return", "break", "continue"):
            return self.ex(n)
        if k == "call" and value is not None and n.f.k == "path" and self.is_closure(getattr(n.f, "local", None)):
            lines, v = self.apply(n.f, [self.ex(a) for a in n.args], "try")
            return V(braces(lines + [self.raised(v)], 0), "temp", value, 0, bare=True, loose=True) if lines else v
        if k == "method":
            got = self.try_method(n, value)
            if got is not None:
                return got
        if k == "unary" and n.op == "*" or k == "ref":
            return self.trying(n.e)
        v = self.ex(n)
        if value is not None and v.how in ("temp", "lent", "mine", "mut") and v.ty is not None and is_adt(strip(v.ty), "Result"):
            text = v.t if v.how in ("temp", "mine") or self.blood_copy(v.ty) else self.copied(v)
            return V(text, "held", v.ty, v.p if text == v.t else ATOM, None, v.bare)
        return v

    def is_closure(self, local):
        return local is not None and local in self.vars and self.vars[local].how == "closure"

    # -- calls ----------------------------------------------------------------------------------------------------------

    def arg(self, v):
        """A borrowed argument."""
        return brief(self.lent(v))

    def argument(self, a, t):
        """One argument for a parameter of type t."""
        t = short(t)
        if is_adt(t, "Option") and is_ref(t.a[0]) and not short(t.a[0]).d and not self.looking:
            # The callee can't change anything through it, so a copy will do.
            self.looking = True
            try:
                return self.argument(a, t)
            finally:
                self.looking = False
        if t.k == "dyn" and t.a:
            return brief(self.owned(self.changed(self.ex(a), self.before(a), t.a[0], a)))
        if is_param(t) and not is_param(a.ty):
            return brief(self.param(self.ex(a), a.ty))
        if a.k == "closure":
            return self.closure_text(a)
        if t.k == "fn":
            v = self.ex(a) if a.k != "path" or getattr(a, "local", None) is None or self.vars[a.local].how != "closure" else None
            if v is None:
                return self.closure_text(self.vars[a.local].t)
            if a.k == "path" and getattr(a, "local", None) is None and is_adt(short(t.a[-1]), "Result"):
                # A function that can fail, as a closure that gives a Result.
                names = [self.conv(x) + f"x{i + 1}" for i, x in enumerate(t.a[:-1])]
                return f"{{ {', '.join(names) + ' ' if names else ''}=> try {brief(v.t)}({', '.join(names)}) }}"
            return brief(v.t)
        if t.k == "ref" and t.d:
            v = self.ex(a)
            if v.how in ("temp", "fail"):
                n = self.fresh("scratch")
                self.pre.append(f"let {n}: {self.ty(v.ty)} = {brief(self.owned(v))}")
                return "mut " + n
            return "mut " + brief(v.t)
        q = peel(a)
        if strip(t).k == "slice" and q.k == "repeat":
            # `Vec.filled` learns nothing from a place that takes any list.
            self.loud.add(q)
        v = self.ex(a)
        if self.conv(t) == "move " or v.seen in (True, "in") and v.how == "lent" and cat(v.ty) == "str":
            # A function that keeps the text it gets can't have a view of it.
            return brief(self.owned(v))
        return self.any_list(self.whole(v), strip(t).a[0]) if strip(t).k == "slice" else self.arg(v)

    def any_list(self, text, item):
        """The value of an `Option` with its type, because the place says only that it takes a list of any kind."""
        return text.replace(".sure(", f".sure<Vec<{self.ty(item)}>>(", 1) if text.startswith(f"{KIT}.sure(") else text

    def before(self, n):
        """The type of an argument that the call turns into another one. A choice has it in its branches."""
        n = peel(n)
        while strip(n.ty).k == "dyn" and strip(n.ty).a and n.k in ("match", "if", "block"):
            x = n.arms[0].body if n.k == "match" else n.then if n.k == "if" else n.tail
            if x is None:
                break
            n = peel(x)
        return n.ty

    def whole(self, v):
        """A list for a place that takes a slice. A view of a list doesn't turn into one by itself."""
        t = self.arg(v)
        return t + "[..]" if v.seen is True and v.how == "lent" and not t.endswith("]") else t

    def outcome(self, text, t):
        """What a call gives."""
        t = short(t)
        if is_adt(t, "Result"):
            return V(text, "fail", t, ATOM)
        if t.k == "never":
            return V(text, "never", t, ATOM)
        return V(text, "temp", t, ATOM)

    def x_call(self, n):
        f = n.f
        if f.k == "path":
            local = getattr(f, "local", None)
            if local is not None:
                v = self.vars.get(local)
                if v is None:
                    raise Stuck(n, "call of an unknown name")
                if v.how == "closure":
                    lines, out = self.apply(v.t, [self.ex(a) for a in n.args])
                    if not lines:
                        return out
                    return V(braces(lines + [self.owned(out, move=False)]), "temp", n.ty, 0, bare=True)
                ins = short(local.ty)
                while ins.k == "ref":
                    ins = short(ins.a[0])
                own = self.own_inner.get(local)
                args = self.lens_argument(ins.a[:-1], n.args) + self.arguments(n.args, ins.a[:-1], own)
                text = group(f"{v.t}(", args, ")")
                if own is None:
                    return self.given_by(text, n.ty)
                self.call(v.t)
                return self.outcome(text, n.ty)
            if getattr(f, "convert", None):
                return self.conversion(n, f)
            d = getattr(f, "target", None)
            if d is not None and d.k == "variant":
                return self.construct(n, d)
            if d is not None and d.k == "struct":
                names = [self.tuple_field(x.name) for x in d.node.fields]
                items = [f"{k}: {brief(self.owned(self.ex(a)))}" for k, a in zip(names, n.args)]
                return V(f"{self.name(d)} {{ {', '.join(items)} }}", "temp", n.ty)
            if self.from_library(f):
                return self.library_call(n, f)
            if f.segs[-1][0] == "new" and getattr(f, "owner", None) is not None and self.is_connection(f.owner):
                v = self.ex(n.args[0])
                return V(v.t, v.how, n.ty, v.p, seen=v.seen)
            name = self.fn_name_of(f)
            if n.args and n.args[-1].k == "closure" and name == DESK + ".job":
                return self.errand(n)
            name += self.told_types(f)
            me = getattr(f.fn, "me", None) is not None
            args = self.arguments(n.args, n.params, f.fn, 0 if me else 1)
            more = self.lens_argument(n.params, n.args, f.fn)
            args = args[:1] + more + args[1:] if me else more + args
            return self.outcome(group(f"{name}(", args, ")"), n.ty)
        if f.k == "field":
            v = self.ex(f)
            ins = strip(f.ty)
            args = [self.argument(a, t) for a, t in zip(n.args, ins.a[:-1])]
            return self.given_by(group(f"({v.t})(", args, ")"), n.ty)
        raise Stuck(n, f"call of {f.k}")

    def told_types(self, f):
        """The types that a call names because nothing else in it shows them."""
        names = [g[0] for g in f.fn.gen if g[2] is None]
        if not f.segs[-1][1] or {x.segs[0][0] for _, t in f.fn.params for x in nodes(t) if x.k == "path"}.issuperset(names):
            return ""
        return "<" + ", ".join(self.ty(f.fn_scope.generics[x]) for x in names) + ">"

    def given_by(self, text, t):
        """What a closure or a stored function gives. It never fails, it gives a Result."""
        return V(text, "held", short(t), ATOM) if is_adt(short(t), "Result") else self.outcome(text, t)

    def from_library(self, f):
        d = getattr(f, "target", None)
        if d is not None and d.mod is not None and d.mod.pkg.name in ("std", "crypto", "postgres"):
            return True
        if getattr(f, "std_value", None):
            return True
        fn = getattr(f, "fn", None)
        m = getattr(fn, "mod", None)
        return m is not None and m.pkg.name in ("std", "crypto", "postgres")

    def construct(self, n, d):
        args = [self.ex(a) for a in n.args]
        if d.name in ("Ok", "Err") and d.owner.mod.pkg.name == "std":
            if d.name == "Ok":
                return V(variant(self.whole_type(n.ty), "Ok") + f"({brief(self.owned(args[0]))})", "held", n.ty, bare=True)
            kind, field = self.error(short(n.ty).a[1])
            t = brief(self.owned(args[0]))
            return V(variant(self.whole_type(n.ty), "Err") + (f"({kind} {{ {field}: {t} }})" if field else f"({t})"), "held", n.ty, bare=True)
        head = variant(self.whole_type(n.ty) if d.name == "Some" else self.owner_of(d), self.variant_name(d)) + "("
        return V(group(head, [brief(self.owned(x)) for x in args], ")"), "temp", n.ty, bare=True)

    def whole_type(self, t):
        """The type of an Option or Result as it has to stand before a variant where nothing else tells it."""
        try:
            return self.ty(short(strip(t)))
        except (Stuck, AttributeError):
            return "Option" if is_adt(short(strip(t)), "Option") else "Result"

    def none(self, t):
        return variant(self.whole_type(t), "None")

    def x_method(self, n):
        fn = getattr(n, "fn", None)
        own = fn is not None and n.fn_mod.pkg.name not in ("std", "postgres", "crypto")
        if not own:
            return self.library_method(n)
        role = self.role(n) or self.saving(n)
        if role is not None:
            return role
        if n.impl is None:
            raise Stuck(n, f"method {n.name} of a trait")
        recv = self.ex(n.e)
        me = fn.me
        if (fn, 0) in self.changes:
            self.mark(n.e)
        if me.ref or me.ty is not None:
            if me.mut and recv.how in ("temp", "fail"):
                name = self.fresh("scratch", "it")
                self.pre.append(f"let {name} = {brief(self.owned(recv))}")
                recv = V(name, "mut", recv.ty)
            base = self.paren(recv, ATOM) if recv.how not in ("fail", "view") else self.paren(V(self.owned(recv), "temp", recv.ty, ATOM), ATOM)
        else:
            t = strip(recv.ty)
            if self.rust_copy(t) or recv.how in ("temp", "mine"):
                base = self.paren(recv, ATOM)
            else:
                base = self.copied(recv)
        args = self.lens_argument([n.e.ty] + list(n.params), [n.e] + n.args, fn) + self.arguments(n.args, n.params, fn)
        if me.mut or (fn, 0) in self.changes:
            fixed = self.one_item([("mut " + base, False, False)] + self.handed)[1:]
            args = args[:len(args) - len(fixed)] + fixed
        name = self.own_name(n.impl, fn)
        self.call(self.method_name(n.impl, fn))
        v = self.outcome(group(f"{base}.{name}(", args, ")"), n.ty)
        if fn.name == "get" and self.path_of(strip(n.e.ty)) == ROOT + ".json.Json":
            # The only function of its own that gives a part of what it is asked about.
            v.how = "view"
        return v

    def saving(self, n):
        """What every record can do with the database. Blood's traits can't reach it, so these are functions."""
        trait = n.impl.trait.segs[-1][0] if n.impl is not None and n.impl.trait is not None else None
        if trait != "Record" or n.fn.name not in ("insert", "create", "place", "patch", "amend", "delete"):
            return None
        name = f"{ROOT}.rows.common.{n.fn.name}"
        self.call(name)
        me = self.ex(n.e)
        # Otherwise Blood would take a borrowed row for a type of its own, and that has no default values.
        kind = f"<{self.ty(strip(n.e.ty))}>" if me.how in ("view", "lent") and n.fn.name in ("create", "place") else ""
        return self.outcome(group(f"{name}{kind}(", [self.arg(me)] + self.arguments(n.args, n.params, n.fn), ")"), n.ty)

    # -- whole modules -------------------------------------------------------------------------------------------------------

    def module(self, mod, skip=()):
        """The parts of a module as (name, text or Stuck), in order."""
        self.here = self.space(mod)
        out = []
        for item in mod.items:
            if item.k in ("use", "moddef", "macrodef", "macitem", "traitdef", "typedef"):
                continue
            if item.k == "impldef":
                self.impl(mod, item, out, skip)
            else:
                self.piece(item, None, out, skip)
        return out

    def impl(self, mod, imp, out, skip):
        """The functions of an implementation."""
        trait = imp.trait.segs[-1][0] if imp.trait is not None else None
        if trait in ("Debug", "Display", "Error", "Send", "Sync"):
            return
        if trait in ("Record", "Default"):
            try:
                me = self.path_of(imp.me_ty)
                name = f"{me}.{trait}"
                if name in skip:
                    self.left.append((mod, name, imp))
                    return
                rows = []
                for item in imp.items:
                    if item.k == "fn":
                        self.extra = []
                        rows.append(self.item(item, item.name))
                kind = "std.Default" if trait == "Default" else self.name(imp.traits[0])
                out.append((name, imp, f"impl {kind} for {me} " + braces(rows, 0)))
            except Stuck as e:
                out.append((trait, imp, e))
            return
        if trait == "Session":
            return
        if trait in ("Drop", "Store"):
            try:
                name = f"{self.path_of(imp.me_ty)}.{trait}"
            except Stuck:
                name = trait
            if name in skip:
                self.left.append((mod, name, imp))
            else:
                out.append((name, imp, Stuck(imp, f"{trait} of {name}")))
            return
        for item in imp.items:
            if item.k in ("fn", "constdef"):
                self.piece(item, imp, out, skip)

    def told(self, fn, changed):
        """What a hand-written function changes, although Rattle only lends it."""
        given = [("me", fn.me.local.ty)] if fn.me is not None else [(None, None)]
        given += [(p.name if p.k == "pbind" else None, t) for (p, _), t in zip([(plain(p), a) for p, a in fn.params], fn.param_tys)]
        self.changes |= {(fn, i) for i, (name, t) in enumerate(given) if name in changed and self.conv(t) != "mut "}

    def piece(self, item, imp, out, skip):
        name = getattr(item, "name", None) or item.k
        if imp is not None:
            try:
                name = self.method_name(imp, item) if item.k == "fn" else f"{self.path_of(imp.me_ty)}.{name}"
            except Stuck as e:
                out.append((name, item, e))
                return
        attrs = getattr(item, "attrs", None) or []
        if any("cfg(test)" in a for a in attrs) and "test" not in attrs:
            return
        if name in skip:
            self.left.append((self.current, name, item))
            if item.k == "fn":
                self.told(item, self.by_hand.get(name, ()))
            return
        self.extra = []
        try:
            text = self.item(item, name)
        except Stuck as e:
            out.append((name, item, e))
            return
        except (AttributeError, KeyError, TypeError, IndexError, ValueError) as e:
            out.append((name, item, crash(item, e)))
            return
        if text is not None:
            head = []
            notes(item, head)
            out.append((name, item, "\n".join(head + [text])))
        todo = self.extra
        while todo:
            item, name = todo.pop(0)
            self.extra = []
            try:
                text = self.item(item, name)
                out.append((name, item, text))
            except Stuck as e:
                out.append((name, item, e))
            todo += self.extra

    def item(self, item, name):
        k = item.k
        if k == "fn":
            if item.body is None:
                return None
            parts = name.split(".")
            return self.fn(item, ".".join(parts[:-1] + [word(parts[-1])]))
        if k == "made":
            return item.text
        if k == "constdef":
            return self.constant(item, name)
        if k == "structdef":
            return self.struct(item)
        if k == "enumdef":
            return self.enum(item)
        if k == "macitem":
            raise Stuck(item, f"macro {item.name}! as an item")
        raise Stuck(item, f"item {k}")

    def constant(self, item, name):
        if item.static:
            raise Stuck(item, "a value that everybody shares")
        self.vars, self.pre, self.taken, self.hiding, self.fn_name = {}, [], set(), set(), name
        self.other_names, self.visible, self.meant = {}, {}, {}
        v = self.ex(item.value)
        if self.pre:
            raise Stuck(item, "a constant with lines")
        t = self.ty(item.const_ty)
        text = brief(self.owned(v))
        return f"const {word(name) if '.' not in name else name}: {t} = {text}"

    def derived(self, d):
        out = []
        for ours, theirs in (("Copy", "Copy"), ("PartialEq", "Eq"), ("Default", "Default")):
            if self.derives(d, ours):
                if ours == "Copy" and not self.blood_copy(Ty("adt", [], d)):
                    continue
                if ours == "Default" and d.k == "enum":
                    continue
                out.append(theirs)
        return f"@derive({', '.join(out)})\n" if out else ""

    def struct(self, item):
        d = Def("struct", item.name, None, item)
        d.mod = self.current
        sc = Scope(d.mod, {g[0]: Ty("param", [], g[0]) for g in item.gen})
        gen = self.generic_names(item)
        rows = []
        for f in item.fields:
            if self.is_lens(self.w.ty(f.ty, sc)):
                continue
            notes(f, rows)
            n = self.tuple_field(f.name) if item.tuple else word(f.name)
            rows.append(f"{n}: {self.ty(self.w.ty(f.ty, sc))},")
        head = f"{self.derived(d)}struct {word(item.name)}{gen} "
        if not rows:
            return head + "{}"
        one = head.split("\n")[-1] + "{ " + " ".join(rows)[:-1] + " }"
        if len(one) <= 100 and not any(r.startswith("//") for r in rows):
            return head + "{ " + " ".join(rows)[:-1] + " }"
        return head + "{\n" + indent("\n".join(rows)) + "\n}"

    def generic_names(self, item):
        names = [g[0] for g in item.gen if g[2] is None]
        if len(names) != len(item.gen):
            raise Stuck(item, "a number as generic parameter")
        return "<" + ", ".join(names) + ">" if names else ""

    def enum(self, item):
        d = Def("enum", item.name, None, item)
        d.mod = self.current
        sc = Scope(d.mod, {g[0]: Ty("param", [], g[0]) for g in item.gen})
        rows = []
        for v in item.variants:
            notes(v, rows)
            n = self.camel(v.name)
            if v.items:
                n += "(" + ", ".join(self.ty(self.w.ty(x, sc)) for x in v.items) + ")"
            elif v.fields is not None:
                n += " { " + ", ".join(f"{word(f.name)}: {self.ty(self.w.ty(f.ty, sc))}" for f in v.fields) + " }"
            rows.append(n + ",")
        head = f"{self.derived(d)}enum {word(item.name)}{self.generic_names(item)} "
        after = ""
        for v in item.variants:
            if "default" in (getattr(v, "attrs", None) or []):
                after = f"\n\nimpl std.Default for {word(item.name)} {{ fn default() -> {word(item.name)} {{ .{self.camel(v.name)} }} }}"
        one = head.split("\n")[-1] + "{ " + " ".join(rows)[:-1] + " }"
        if len(one) <= 100 and not any(r.startswith("//") for r in rows):
            return head + "{ " + " ".join(rows)[:-1] + " }" + after
        return head + "{\n" + indent("\n".join(rows)) + "\n}" + after


def OPEN_START(t):
    """Whether a text begins with a variant whose owner is left out."""
    return t is not None and t.startswith("\ue000")


__all__ = ["Writer", "FLOATS", "INTS"]
