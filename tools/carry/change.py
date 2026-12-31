"""What changes behind a shared reference or inside a variant, and what Rattle reaches through a trait.

Rust's cells are plain values in Blood. A function that changes one borrows its owner with `mut`, and so do its callers.
A value inside a variant can't be changed in place either: the variant is taken out, changed and put back.
"""

import re

from base import Apart, Early, Stuck, V, braces, brief, cat, group, is_never, is_ref, is_unit, nodes, plain, variant, word
from infer import UNIT, Ty, short, strip
from program import Def
from spell import ATOMS, CONNECTION, ROOT
from syntax import Node

UNIT = Ty("tup", [])
PLACE = re.compile(r"(r#)?\w+((\.(r#)?\w+)|(\[[\w. +\-()]+\]))*")


# What an action asks for once its changes are saved. Rattle keeps a closure for it. Blood can't, so here it is a value of
# `realm.works.Later`. {name} is what the closure takes along, {name_} the same only looked at.
LATER = {
    "parts.awards.weekly.Monday.close": '.Say(std.text.join(["background weekly-piece/$job 500 closed" for job in {failed_}], "\\n"))',
    "parts.awards.weekly.Piece.run": ".ForgetWinners",
    "parts.battle.Battle.discard": ".DeleteIf {{ key: {key}, sample: {value} }}",
    "parts.battle.Battle.train": ".Begin {{ key: {key}, seconds: 60 }}",
    "parts.entry.Request.deliver": ".Letter({letter})",
    "parts.entry.Request.forgive": ".Delete({key})",
    "parts.hall.core.disband_guild": '.Say("Guild disbanded guild=${{realm.works.public_id({guild_})}} leader=${{realm.works.public_id({leader_})}}")',
}


# Where the bot's requests become actions.
DESK = ROOT + ".parts.discord.desk"


def leaves_for_good(line):
    """Whether a line never goes on to the next one."""
    return re.match(r"(return|fail|break|continue|assert false)\b", line) is not None


def leaves_loop(body):
    """Whether the body of a loop leaves that loop or goes on with the next round."""
    todo = [body]
    while todo:
        x = todo.pop()
        if isinstance(x, (list, tuple)):
            todo.extend(x)
        elif isinstance(x, Node) and x.k not in ("closure", "for", "while", "loop"):
            if x.k in ("break", "continue"):
                return True
            todo.extend(v for _, v in x.parts())
    return False


STEP = r"\.(?:r#)?\w+|\[[^\[\]]*\]"


def without_texts(text):
    """Blood code without comments and texts, but with what stands in the holes of the texts."""
    holes = lambda m: '""' + " ".join(re.findall(r"\$\{[^}]*|\$\w+", m.group(0)))
    return re.sub(r"//[^\n]*", "", re.sub(r'(?s)""".*?"""|"(?:\\.|[^"\\])*"', holes, text))


def uses(text, place):
    """Whether some code looks at a place, at something inside it or at the whole that it is a part of."""
    head = re.match(r"(?:r#)?\w+", place).group(0)
    own = re.findall(STEP, place[len(head):])
    for m in re.finditer(rf"(?<![\w.#]){re.escape(head)}(?![\w#]|:)((?:{STEP})*)(\()?", without_texts(text)):
        steps = re.findall(STEP, m.group(1))
        if m.group(2) and steps:
            steps.pop()
        if all(a == b or a[0] == b[0] == "[" for a, b in zip(own, steps)):
            return True
    return False


class Out(list):
    """The lines that put back what was taken out. `at` is the statement that is being written meanwhile."""

    def __init__(self, lines):
        super().__init__(lines)
        self.places = [m.group(1) for x in lines for m in re.finditer(r"(?:^|\{ )((?:r#)?\w[^={}\n]*?) = ", x, re.M)]
        self.back, self.at = False, None


class Changes:

    # -- cells ------------------------------------------------------------------------------

    def root(self, n):
        """The local that a place belongs to."""
        while True:
            if n.k in ("field", "index", "ref", "unary", "try", "as"):
                n = n.e
            elif n.k == "block" and not n.stmts and n.tail is not None:
                n = n.tail
            elif n.k == "method" and self.is_library(n):
                n = n.e
            elif n.k == "path":
                x = getattr(n, "local", None)
                return self.roots.get(x, x)
            else:
                return None

    def mark(self, n):
        """Something below this place changes although Rattle only borrows it."""
        at = self.params.get(self.root(n))
        if at is not None:
            self.changes.add((self.node, at))

    def m_slot(self, n, name, v, once):
        t = n.ty
        kind = strip(n.e.ty)
        s = brief(self.paren(v, 20))
        atom = kind.d.name in ATOMS
        if name in ("get", "load", "borrow", "into_inner") or name == "clone" and not n.args:
            return V(s, "lent" if name != "into_inner" else "mine", t)
        if name in ("borrow_mut", "get_mut", "lock"):
            self.mark(n.e)
            return V(s, "mut", t)
        self.mark(n.e)
        if name == "set" and once:
            return V(f"if {s} is .None {{ {s} = .Some({self.k(n)}) }}", "temp", UNIT, 0)
        if name in ("set", "store"):
            return V(f"{s} = {self.k(n)}", "temp", t, 0)
        if name in ("replace", "swap"):
            return V(f"std.mem.replace(mut {s}, {self.k(n)})", "temp", t)
        if name == "take":
            if once or cat(kind.a[0]) == "opt":
                return V(f"{s}.take()", "temp", t)
            return V(f"std.mem.replace(mut {s}, {brief(self.default(kind.a[0]))})", "temp", t)
        if atom and name == "fetch_add":
            old = self.fresh("before")
            self.pre += [f"let {old} = {s}", f"{s} = {s}.wrapping_add({self.k(n)})"]
            return V(old, "lent", t)
        raise Stuck(n, f"method std {kind.d.name}.{name}")

    # -- services ----------------------------------------------------------------------------

    def call(self, name):
        """Notes a call, for the services that the caller needs."""
        if not name.startswith((ROOT + ".", "std.")):
            name = f"{self.here}.{name}"
        self.calls.setdefault(self.node, set()).add(name)

    # -- changing the inside of a variant ----------------------------------------------------------

    def inner_patterns(self, p):
        out = list(getattr(p, "items", None) or []) + [f[1] for f in getattr(p, "fields", None) or []] + list(getattr(p, "alts", None) or [])
        return [plain(x) for x in out if x is not None]

    def changing(self, p):
        """Whether a pattern gives names that change the value."""
        p = plain(p)
        if p is None:
            return False
        if p.k == "pbind" and hasattr(p, "local"):
            t = short(p.local.ty)
            return getattr(p, "mode", None) == "mut" or t.k == "ref" and bool(t.d)
        return any(self.changing(x) for x in self.inner_patterns(p))

    def place_of(self, n):
        """The place that `&mut x`, `x.as_mut()` and the like lend."""
        n = self.bare(n)
        while True:
            if n.k == "ref" or n.k == "unary" and n.op == "*":
                n = self.bare(n.e)
            elif n.k == "method" and self.is_library(n) and n.name in ("as_mut", "as_deref_mut") and cat(n.e.ty) == "opt":
                n = self.bare(n.e)
            else:
                break
        v = self.ex(n)
        if v.t is None or v.how not in ("mut", "mine") or not PLACE.fullmatch(brief(v.t)):
            return None
        return V(v.t, "mut", v.ty)

    def blank(self, p):
        """The pattern without its names, as a question."""
        p = plain(p)
        if p is None or p.k in ("pwild", "prest") or p.k == "pbind" and p.sub is None:
            return "_"
        if p.k == "ptuple":
            return "(" + ", ".join(self.blank(x) for x in self.spread(p.items, len(self.tys(p)))) + ")"
        if p.k == "por":
            return " | ".join(self.blank(x) for x in p.alts)
        if p.k in ("pts", "pstruct") and p.target.k == "variant":
            head = variant(self.owner_of(p.target, p.ty), self.variant_name(p.target))
            if p.k == "pts":
                return head + "(" + ", ".join(self.blank(x) for x in self.spread(p.items, len(p.target.node.items))) + ")"
            asked = [(word(name), self.blank(x)) for name, x in p.fields]
            return head + " { " + ", ".join([f"{a}: {b}" for a, b in asked if b != "_"] + [".."]) + " }"
        conds = []
        text = self.pattern(p, False, conds)
        if conds:
            raise Stuck(p, "a condition inside something to change")
        return text

    def open_up(self, v, p):
        """Gives the names of a pattern to the parts of a place: lines that take it apart, and lines that put it together."""
        p = plain(p)
        if p is None or p.k in ("pwild", "prest"):
            return [], []
        if p.k == "pbind" and p.sub is None:
            if self.changing(p):
                self.hold(p.local, V(v.t, "mut", p.local.ty, v.p))
                return [], []
            return self.bind(p, v), []
        if p.k == "ptuple":
            take, put = [], []
            for i, x in enumerate(self.spread(p.items, len(self.tys(p)))):
                if x is not None:
                    a, b = self.open_up(self.part(v, str(i), self.tys(p)[i]), x)
                    take, put = take + a, b + put
            return take, put
        if p.k not in ("pts", "pstruct") or p.target.k != "variant":
            if p.k in ("ppath", "plit"):
                return [], []
            raise Stuck(p, "changing through a pattern")
        d = p.target
        place = brief(v.t)
        tys = self.w.variant(strip(p.ty), d)
        if p.k == "pts":
            items = [(None, x, t) for x, (_, t) in zip(self.spread(p.items, len(d.node.items)), tys)]
        else:
            asked = dict(p.fields)
            items = [(name, asked.get(name), t) for name, t in tys]
        names, take, put, back = [], [], [], []
        for field, x, t in items:
            x = plain(x) if x is not None else None
            if x is not None and x.k == "pbind" and x.sub is None:
                name = self.let_name(x)
                self.hold(x.local, V(name, "mut", x.local.ty))
            else:
                name = self.fresh("kept", "inside", "part")
                if x is not None:
                    a, b = self.open_up(V(name, "mut", t), x)
                    take, put = take + a, b + put
            moved = name if self.blood_copy(t) else "move " + name
            key = word(field) if field is not None else None
            names.append(name if key is None or key == name else f"{key}: {name}")
            back.append(moved if key is None else f"{key}: {moved}")
        head = f".{self.variant_name(d)}"
        marks = ("(", ")") if p.k == "pts" else (" { ", " }")
        out = f"{place}.take()" if cat(p.ty) == "opt" else f"std.mem.replace(mut {place}, {brief(self.empty(p.ty, d))})"
        take.insert(0, f"let {head}{marks[0]}{', '.join(names)}{marks[1]} = {out} else {{ assert false }}")
        put.append(f"{place} = {head}{marks[0]}{', '.join(back)}{marks[1]}")
        return take, put

    def empty(self, t, taken):
        """What stands in the place of a variant that was taken out."""
        o = taken.owner
        head = lambda v: variant(self.owner_of(taken, t), self.camel(v.name))
        for v in o.node.variants:
            if not v.items and v.fields is None:
                return head(v)
        best = None
        for v in o.node.variants:
            if v.fields is not None:
                continue
            try:
                tys = self.w.variant(strip(t), Def("variant", v.name, o.mod, v, o))
                text = head(v) + "(" + ", ".join(self.default(x) for _, x in tys) + ")"
            except Stuck:
                continue
            if best is None or len(text) < len(best):
                best = text
        if best is None:
            raise Stuck(None, "a variant with nothing to put in its place")
        return best

    # -- one of several places to change -----------------------------------------------------------------

    def choices(self, n, out):
        """Marks what the branches of a choice give."""
        if n.k == "block":
            n.tail = self.choices(n.tail, out) if n.tail is not None else None
        elif n.k == "if":
            n.then, n.other = self.choices(n.then, out), self.choices(n.other, out)
        elif n.k == "match":
            for a in n.arms:
                a.body = self.choices(a.body, out)
        elif not is_never(n.ty):
            made = Node("chosen", n.pos, e=n, at=len(out))
            made.ty = n.ty
            out.append(made)
            return made
        return n

    def x_chosen(self, n):
        """One of several places: its number, and what it holds."""
        v = self.ex(n.e)
        n.place = brief(v.t)
        if v.how not in ("mut", "mine") or not PLACE.fullmatch(n.place):
            raise Stuck(n, "a choice of something to change that is no place")
        return V(f"({n.at}, {self.taken_out(n.place, short(n.ty).a[0])})", "temp", n.ty)

    def taken_out(self, place, t):
        """What a place holds, to change it somewhere else. It is put back later."""
        if self.blood_copy(t):
            return place
        return f"std.mem.take(mut {place})" if cat(t) in ("vec", "str") else f"{place}.clone()"

    def chosen_let(self, s, p):
        """`let x = if … { &mut a } else { &mut b }`. The chosen one is taken out, changed and put back."""
        n = self.bare(s.init)
        if p.k != "pbind" or n.k not in ("if", "match") or not self.to_change(p.local.ty):
            return None
        if getattr(s, "chosen", None) is None:
            s.chosen = []
            self.choices(n, s.chosen)
        t = short(p.local.ty).a[0]
        which = self.fresh("which", "side")
        text = brief(self.owned(self.ex(n)))
        name = self.let_name(p)
        self.hold(p.local, V(name, "mut", p.local.ty))
        value = name if self.blood_copy(t) else "move " + name
        rows = [f"{'_' if i == len(s.chosen) - 1 else i} => {{ {x.place} = {value} }}" for i, x in enumerate(s.chosen)]
        self.open.append(Out([f"match {which} " + braces(rows, 0)]))
        return [f"let ({which}, {name}): (u64, {self.ty(t)}) = {text}"]

    def lends(self, n):
        """Whether an expression names a place to change, or a tuple with one."""
        return n.k == "ref" and n.mut or n.k == "tuple" and any(self.lends(x) for x in n.items)

    def for_places(self, n, it):
        """A loop over a few places to change, written out."""
        if leaves_loop(n.body):
            raise Stuck(n, "a loop over places to change that ends early")
        out = []
        for x in it.items:
            v = self.ex(x)
            out.append(braces(self.bind(n.pat, v) + self.repeated(n.body), 0))
        return out

    def opened(self, n, p):
        """A pattern that changes what it looks at: conditions, lines that take it apart, lines that put it back."""
        q, p = self.bare(n), plain(p)
        if q.k == "tuple" and p.k == "ptuple":
            conds, take, put = [], [], []
            for x, y in zip(q.items, self.spread(p.items, len(q.items))):
                y = plain(y) if y is not None else None
                if y is None or y.k == "pwild":
                    continue
                if self.changing(y):
                    a, b, c = self.opened(x, y)
                else:
                    v = self.scrutinee(x, y)
                    a, b = self.ask(y, v if v.t is None else self.settled(v), False)
                    c = []
                conds, take, put = conds + a, take + b, c + put
            return conds, take, put
        spot = self.spot(n, p)
        conds = []
        if spot is not None:
            cond, p, v = spot
            conds.append(cond)
        else:
            v = self.place_of(n)
        if v is None:
            raise Stuck(p, "changing through a pattern")
        parts = [(v.t, p)]
        if p.k == "ptuple":
            # Blood asks for one part after another.
            parts = [(f"{brief(v.t)}.{i}", plain(x)) for i, x in enumerate(self.spread(p.items, len(strip(p.ty).a))) if x is not None]
        for text, x in parts:
            asked = self.blank(x)
            if asked != "_" and not self.always(x):
                conds.append(f"{brief(text)} is {brief(asked)}")
        take, put = self.open_up(v, p)
        return conds, take, put

    def leaving(self, depth):
        """The lines that put back everything that was taken out since then."""
        return [x for group in reversed(self.open[depth:]) if not group.back for x in group]

    def ready(self, s, level):
        """Before a statement: the lines that put back what it needs as a whole."""
        out = []
        for group in reversed(self.open[level:]):
            group.at = s
            if not group.back and any((s, x) in self.early for x in group.places):
                out += group
                group.back = True
        return out

    def in_place(self, lines, count):
        """The lines of a statement, if everything that it uses is in its place. Otherwise the function starts again."""
        for group in self.open[:count]:
            if group.back:
                continue
            # Before a statement that leaves, the part is put back already.
            own = {x.strip() for text in group for x in text.split("\n")}
            text = "\n".join(x for text in lines for x in text.split("\n") if x.strip() not in own)
            for x in group.places:
                if uses(text, x):
                    raise Early(group.at, x)
        return lines

    def closed(self, out, depth, mode, unit=False):
        """The end of a block that has taken something out. The value of the block is worked out before it goes back."""
        put = self.leaving(depth)
        del self.open[depth:]
        if not put:
            return out
        tail = []
        while out and out[-1].startswith("//"):
            tail.insert(0, out.pop())
        if out and leaves_for_good(out[-1]):
            return out + tail
        if mode == "unit" or unit or not out:
            return out + put + tail
        name = self.fresh("result", "outcome", "value")
        kind = f": {self.ty(self.block_ty)}" if getattr(self, "block_ty", None) is not None else ""
        return out[:-1] + [f"let {name}{kind} = {out[-1]}"] + put + tail + [name if kind and self.blood_copy(self.block_ty) else name]

    def guarded(self, first, n, mode):
        """The lines behind a condition, with what the condition took apart put together at the end."""
        depth = len(self.open)
        self.open += [Out(x) for x in self.puts]
        self.puts = []
        self.level = depth
        return first + self.finish(self.lines(n, mode), depth, n, mode)

    def finish(self, out, depth, n, mode):
        if len(self.open) == depth:
            return out
        t = getattr(n, "ty", None)
        value = self.result_of(t)[0] if t is not None and mode == "try" else t
        unit = value is not None and is_unit(value)
        self.block_ty = value if value is not None and not unit and short(value).k not in ("never", "var") else None
        try:
            return self.closed(out, depth, mode, unit)
        finally:
            self.block_ty = None

    def changing_match(self, n, mode):
        """A match that changes what it looks at, as a chain of questions."""
        text = ""
        for i, a in enumerate(n.arms):
            comments = []
            self.comments(a, comments)
            last = i == len(n.arms) - 1
            p = plain(a.pat)
            conds, take, put = self.opened(n.e, p)
            if a.guard is not None:
                if put:
                    raise Stuck(a, "a guard on something to change")
                g, more = self.condition(a.guard)
                conds.append(f"({g})" if "||" in g else g)
                take = take + more
            if put:
                self.puts.append(put)
            body = comments + self.guarded(take, a.body, mode)
            head = " else " if text else ""
            if last and a.guard is None or not conds:
                return text + head + self.braced(body, 40) if text else self.braced(body, 0)
            text += head + f"if {' && '.join(conds)} " + self.braced(body, 40)
        return text

    # -- roles: what Rattle knows only by a trait --------------------------------------------------------

    def is_connection(self, t):
        """Whether a value is the database connection, in whatever role."""
        t = strip(t)
        if t.k == "adt" and t.d.name == "Option" and t.a:
            t = strip(t.a[0])
        if t.k == "dyn":
            return any(d.name in ("Session", "Rounds") for d in t.d)
        return t.k == "adt" and (self.space(t.d.mod)[len(ROOT) + 1:], t.d.name) in CONNECTION

    def is_side(self, t):
        """What Rattle hands on next to a connection that may not be open yet."""
        s = strip(t)
        if s.k == "adt" and (s.d.name == "Source" and self.space(s.d.mod) == ROOT + ".sql" or s.d.name == "Instant"):
            return True
        return s.k == "fn" and is_ref(t) or s.k == "dyn" and not s.d

    def beside(self, tys):
        """Whether these parameters are a connection that may not be open yet with what it takes to open it."""
        return any(self.is_connection(t) and strip(t).k == "adt" and strip(t).d.name == "Option" for t in tys)

    def arguments(self, args, params, fn=None, first=1):
        """The arguments of a call. What the callee changes behind a shared reference goes along with `mut`."""
        alone = self.beside(params)
        out, handed = [], []
        for i, (a, t) in enumerate(zip(args, params)):
            if alone and self.is_side(t):
                continue
            if fn is not None and (fn, first + i) in self.changes:
                v = self.ex(a)
                self.mark(a)
                out.append("mut " + brief(v.t))
            else:
                out.append(self.argument(a, t))
            handed.append((out[-1], self.blood_copy(t), cat(t) == "str"))
        self.handed = handed
        return self.one_item(handed)

    def one_item(self, handed):
        """A call can change one part of a loop's item, but not together with another part that isn't just a number.

        Texts are copied then. For anything else the loop has to count.
        """
        out = [x[0] for x in handed]
        for i, (text, _, _) in enumerate(handed):
            m = re.match(r"mut ((?:r#)?\w+)\.", text)
            p = self.visible.get(m.group(1)) if m else None
            if p not in self.items:
                m = re.match(r"mut ([\w.#]+\[[^\[\]]+\])\.", text)
                for j, (x, _, is_text) in enumerate(handed if m else []):
                    if i != j and is_text and x.startswith(m.group(1) + "."):
                        out[j] = x + ".clone()" if not x.endswith(".clone()") else x
                continue
            for j, (x, copy, is_text) in enumerate(handed):
                if i == j or not re.match(rf"(?:mut )?{re.escape(m.group(1))}\b", x) or copy and not x.startswith("mut "):
                    continue
                if not is_text or x.startswith("mut "):
                    raise Apart(p)
                out[j] = x + ".clone()" if not x.endswith(".clone()") else x
        return out

    def role(self, n):
        """A method that is known by its trait, or one of the connection in its role as a desk."""
        imp = getattr(n, "impl", None)
        fn = n.fn
        name = fn.name
        if name == "after_commit" and self.is_connection(n.e.ty):
            return self.later(n)
        me = strip(n.e.ty)
        kinds = [d.name for d in me.d] if me.k == "dyn" else []
        if imp is not None:
            of = self.me_of(imp)
            if not self.is_connection(of):
                return None
            trait = imp.trait.segs[-1][0] if imp.trait is not None else None
            space = self.space(strip(of).d.mod)
        else:
            trait = kinds[0] if len(kinds) >= 1 else self.trait_of(n)
            space = None
        if trait == "Session":
            base = brief(self.paren(self.ex(n.e), 20))
            if name == "now":
                return V(f"{base}.now", "lent", n.ty)
            self.call(f"{ROOT}.works.Tx.{name}")
            return self.outcome(group(f"{base}.{name}(", self.arguments(n.args, n.params, fn), ")"), n.ty)
        if trait == "Rounds":
            base = brief(self.ex(n.e).t)
            to = f"rounds_{name}"
            self.call(f"{ROOT}.parts.office.wheel.{to}")
            where = "" if self.here == ROOT + ".parts.office.wheel" else ROOT + ".parts.office.wheel."
            return self.outcome(group(f"{where}{to}(", [("mut " if fn.me.mut else "") + base] + self.arguments(n.args, n.params, fn), ")"), n.ty)
        if trait == "Store":
            base = brief(self.paren(self.ex(n.e), 20))
            self.call(f"{ROOT}.link.Store.{name}")
            return self.outcome(group(f"{base}.{name}(", self.arguments(n.args, n.params, fn), ")"), n.ty)
        if trait == "Act":
            base = brief(self.paren(self.ex(n.e), 20))
            self.call(f"{ROOT}.acts.Act.{name}")
            return self.outcome(group(f"{base}.{name}(", self.arguments(n.args, n.params, fn), ")"), n.ty)
        if imp is not None and space == ROOT + ".waits":
            base = brief(self.ex(n.e).t)
            self.call(f"{space}.{name}")
            return self.outcome(group(f"{space}.{name}(", [("mut " if fn.me.mut else "") + base] + self.arguments(n.args, n.params, fn), ")"), n.ty)
        return None

    def later(self, n):
        """Something to do once the changes are saved, as a value."""
        at = self.fn_name if self.fn_name.startswith(ROOT + ".") else f"{self.here}.{self.fn_name}"
        text = LATER.get(at[len(ROOT) + 1:])
        if text is None:
            raise Stuck(n, f"something to do after the commit of {at}")
        taken = {}
        for x in nodes(n.args[0]):
            local = getattr(x, "local", None) if x.k == "path" else None
            if local in self.vars:
                v = self.vars[local]
                taken[x.segs[0][0]] = brief(self.owned(v))
                taken[x.segs[0][0] + "_"] = brief(self.lent(v))
        return V(f"{brief(self.ex(n.e).t)}.after_commit({text.format(**taken)})", "temp", UNIT)

    def errand(self, n):
        """What a bot asks for. Rattle keeps it as a closure. Here the closure becomes a function of its own, and what it
        takes along the fields of a variant of `Errand`."""
        c = n.args[3]
        ours = {p.local for p, _ in c.params if p.k == "pbind"}
        took = []
        for x in nodes(c.body):
            local = getattr(x, "local", None) if x.k == "path" else None
            if local in self.vars and local not in ours and local not in took:
                took.append(local)
        old = {k: getattr(self, k) for k in ("vars", "ret", "fails", "open", "loops", "pre", "node")}
        fields = [(word(x.name), self.ty(x.ty)) for x in took]
        given = [brief(self.owned(self.vars[x])) for x in took]
        body = c.body
        what = body.f.segs[-1][0] if body.k == "call" else body.name if body.k == "method" else self.fn_name.split(".")[-1]
        name = f"errand_{what}"
        while f"{self.here}.{name}" in self.names:
            name += "_again"
        self.vars = {x: V(word(x.name), "lent", x.ty) for x in took}
        self.node, self.open, self.loops, self.pre = c, [], [], []
        self.calls[c] = set()
        self.names[f"{self.here}.{name}"] = c
        for (p, _), wish in zip(c.params, ("tx", "req")):
            if p.k == "pbind":
                self.vars[p.local] = V(wish, "mut" if wish == "tx" else "lent", p.local.ty)
        self.ret, self.fails = self.result_of(c.ret_ty)
        params = [f"mut tx: {ROOT}.works.Tx", "req: str"] + [f"{a}: {b}" for a, b in fields]
        head = group(f"fn {name}(", params, f") -> {self.ty(self.ret)}\ue300{len(self.heads)}\ue300 fails {{ {self.error(self.fails)[0]} }}")
        self.heads.append(c)
        text = self.finish_text(head + " " + braces(self.lines(body, "try"), 88))
        for k, v in old.items():
            setattr(self, k, v)
        kind = "".join(x.capitalize() for x in (self.here.split(".")[-1] + "_" + name.replace("errand_", "", 1)).split("_"))
        home, self.here = self.here, DESK
        self.errands.append((kind, [(word(x.name), self.ty(x.ty)) for x in took], f"{home}.{name}"))
        self.here = home
        self.extra.append((Node("made", c.pos, text=text), name))
        made = f".{kind}" + (" { " + ", ".join(a if a == b else f"{a}: {b}" for (a, _), b in zip(fields, given)) + " }" if fields else "")
        args = self.arguments(n.args[:3], n.params[:3], n.f.fn)
        self.call(DESK + ".job")
        return self.outcome(group(f"{DESK}.job(", args + [made], ")"), n.ty)

    def trait_of(self, n):
        t = getattr(n, "trait", None)
        return getattr(t, "name", None)


__all__ = ["Changes", "DESK", "Out"]
