"""Optional values, lists and chains of iterators, written as plain matches and loops."""

import re

from base import (
    LINE, PLAIN, STORED, Stuck, V, braces, brief, cat, full, indent, is_ref, is_unit, nodes, peel, plain, variant, width, word,
)
from infer import UNIT, Ty, is_adt, ref, short, strip
from spell import KIT
from syntax import Node

# Steps that change nothing about the items.
SAME = {"iter", "into_iter", "by_ref", "copied", "cloned", "peekable", "fuse", "iter_mut", "as_slice"}
INDEXED = {"enumerate", "zip", "rev", "skip", "take", "step_by"}
PUSHED = {"map", "filter", "filter_map", "flat_map", "flatten", "chain", "take_while", "skip_while", "map_while", "inspect"}
ENDS = {"collect", "find", "find_map", "position", "rposition", "rfind", "any", "all", "count", "sum", "product", "min", "max",
        "min_by", "max_by", "min_by_key", "max_by_key", "fold", "last", "nth", "partition", "unzip", "for_each", "try_for_each", "try_fold",
        "next"}
U64 = Ty("prim", [], "u64")


class Seq:
    """A source whose items can be walked directly (`head`) or by number (`count`, `at`)."""

    def __init__(self, item=None, head=None, count=None, at=None, text=None, kind="lent"):
        self.item, self.head, self.count, self.at, self.text, self.kind = item, head, count, at, text, kind
        # Whether the list is only a view, so that its items belong to somebody else too.
        self.seen = False


def leaves(body, result=False):
    """Whether a closure body can end early: `return`, or `?` on an optional value."""
    todo = [body]
    while todo:
        x = todo.pop()
        if isinstance(x, (list, tuple)):
            todo.extend(x)
            continue
        if not isinstance(x, Node) or x.k == "closure":
            continue
        if x.k == "return" or x.k == "try" and (getattr(x, "kind", None) == "option" or result):
            return True
        todo.extend(v for _, v in x.parts())
        if getattr(x, "expanded", None) is not None:
            todo.append(x.expanded)
    return False


def breaks(body):
    """Whether the body of a loop leaves that loop."""
    todo = [body]
    while todo:
        x = todo.pop()
        if isinstance(x, (list, tuple)):
            todo.extend(x)
            continue
        if not isinstance(x, Node) or x.k in ("closure", "for", "while", "loop"):
            continue
        if x.k == "break":
            return True
        todo.extend(v for _, v in x.parts())
    return False


class Chains:
    # -- values as syntax ---------------------------------------------------------

    def given(self, v, ty=None):
        """A piece of finished text in the place of an expression."""
        n = Node("given", 0, v=v)
        n.ty = ty if ty is not None else v.ty
        return n

    def x_given(self, n):
        return n.v

    def option(self, n):
        return self.ex(n)

    def is_library(self, n):
        """Whether a method call goes to the standard library."""
        return n.k == "method" and (getattr(n, "fn", None) is None or n.fn_mod.pkg.name == "std")

    def named(self, text, t, *wishes, how="mine"):
        """Puts a value into a name of its own, before the present statement."""
        name = self.fresh(*wishes)
        self.pre.append(f"let {name}: {self.ty(t)} = {brief(text)}")
        return V(name, how, t)

    def steady(self, v, *wishes):
        """A value that can be mentioned twice."""
        if v.how in ("lent", "mine", "mut", "views") and PLAIN.fullmatch(brief(v.t)):
            return v
        if v.how in ("lent", "mut"):
            name = self.fresh(*wishes)
            self.pre.append(f"let {name} = {brief(v.t)}")
            return V(name, "lent", v.ty, seen=v.seen)
        return self.named(self.owned(v), v.ty, *wishes)

    # -- closures ---------------------------------------------------------------------

    def callee(self, f):
        while True:
            if f.k == "ref" or f.k == "block" and not f.stmts and f.tail is not None:
                f = f.e if f.k == "ref" else f.tail
                continue
            if f.k == "path" and getattr(f, "local", None) is not None and f.local in self.vars and self.vars[f.local].how == "closure":
                f = self.vars[f.local].t
                continue
            return f

    def first_param(self, f, i=0):
        f = self.callee(f)
        return plain(f.params[i][0]) if f.k == "closure" and len(f.params) > i else None

    def apply(self, f, args, mode="own"):
        """The body of a closure or function for these arguments: lines for a scope of its own, and the value."""
        f = self.callee(f)
        if f.k == "closure":
            old = self.fresh_pre()
            lines = []
            for (p, _), a in zip(f.params, args):
                lines += self.bind(p, a)
            value, error = self.result_of(f.ret_ty)
            if leaves(f.body, error is not None and mode != "try"):
                v = self.at_once(f)
                lines += self.pre
                self.pre = old
                return lines, v
            keep = self.ret, self.fails
            if error is not None:
                self.fails = error
            body = f.body
            if body.k == "block" and body.stmts:
                for s in body.stmts:
                    lines += self.stmt(s)
                body = body.tail
            if body is None:
                v = V("()", "temp", UNIT)
            elif is_unit(value) and error is None:
                lines += self.effect(body)
                v = V("()", "temp", UNIT)
            else:
                v = self.trying(body) if mode == "try" and error is not None else self.ex(body)
            self.ret, self.fails = keep
            lines += self.pre
            self.pre = old
            return lines, v
        if f.k == "path":
            t = short(f.ty)
            ret = t.a[-1] if t.k == "fn" else None
            n = Node("call", f.pos, f=f, args=[self.given(a) for a in args])
            for a in n.args:
                a.source = self.lens_from.get(f)
            n.ty = ret
            n.params = list(t.a[:-1])
            if getattr(f, "local", None) is None and getattr(f, "target", None) is None and getattr(f, "fn", None) is None and not getattr(f, "std_value", None) and not getattr(f, "convert", None):
                raise Stuck(f, "an unknown function as a value")
            old = self.fresh_pre()
            v = self.trying(n) if mode == "try" and ret is not None and is_adt(ret, "Result") else self.ex(n)
            lines, self.pre = self.pre, old
            return lines, v
        raise Stuck(f, f"{f.k} as a function")

    def tested(self, f, v, w):
        """What a closure says about a value that is written again after it. `w` is how the closure sees it."""
        meant = self.meaning(v)
        lines, answer = self.apply(f, [w])
        self.still_shown(meant)
        return lines, answer

    def at_once(self, f):
        """A closure body that returns early, as a closure that is called at once."""
        value, error = self.result_of(f.ret_ty)
        keep = self.ret, self.fails, self.gives_result
        self.ret, self.fails, self.gives_result = value, error, False
        opened = self.open, self.loops
        self.open, self.loops = [], []
        with self.captured():
            lines = self.lines(f.body, "try" if error is not None else "own")
        self.open, self.loops = opened
        self.ret, self.fails, self.gives_result = keep
        t = f"{KIT}.now<{self.ty(value)}>({{ =>\n{indent(chr(10).join(lines))}\n}})"
        return V(t, "fail" if error is not None else "temp", f.ret_ty)

    def scoped(self, lines, v):
        """One value from lines and a value."""
        if not lines:
            return v
        return V(braces(lines + [self.owned(v, move=False)], 0), "temp", v.ty, 0, bare=True, loose=v.loose)

    # -- optional values ------------------------------------------------------------------

    def payload(self, t):
        return short(strip_refs(t)).a[0]

    def opt_case(self, n, some, none, wish=None):
        """Lines that go on with the value of an Option, or with `none` where there is none."""
        n = self.bare(n)
        if self.is_library(n) and cat(n.e.ty) == "opt":
            name = n.name
            if name in ("map", "filter", "and_then"):
                f = n.args[0]

                def go(v):
                    w = V(v.t, "lent" if v.how == "mine" else v.how, v.ty, v.p, v.parts, seen=v.seen)
                    lines, w = self.tested(f, v, w) if name == "filter" else self.apply(f, [v])
                    if name == "map":
                        return lines + some(w)
                    if name == "filter":
                        cond = brief(self.cond_text(w))
                        return lines + [f"if {cond} {braces(some(v), 40)} else {braces(none(), 40)}"]
                    old = self.fresh_pre()
                    rest = self.opt_value(w, some, none, wish)
                    pre, self.pre = self.pre, old
                    return lines + pre + rest
                return self.opt_case(n.e, go, none, self.first_param(f) or wish)
            if name in ("as_ref", "as_deref", "copied", "cloned", "iter", "into_iter") and n.e.k == "method":
                return self.opt_case(n.e, lambda v: some(self.retyped(v, self.payload(n.ty) if cat(n.ty) == "opt" else v.ty)), none, wish)
        if n.k in ("if", "match") or n.k == "block" and n.stmts:
            pass
        return self.opt_value(self.option(n), some, none, wish)

    def retyped(self, v, t):
        return V(v.t, v.how, t, v.p, v.parts, v.bare, v.loose, v.seen)

    def cond_text(self, v):
        t = full(self.text(v))
        if "{" in re.sub(r'"(?:\\.|[^"\\])*"', "", t) and not t.startswith("("):
            return f"({t})"
        return t

    def opt_value(self, o, some, none, wish=None):
        t = short(strip_refs(o.ty)).a[0]
        q = plain(wish) if wish is not None else None
        shown = dict(self.visible)
        names, v = self.item_names(q, t, "mine" if o.how in ("temp", "mine") and not is_ref(t) and not self.rust_copy(t) else "lent",
                                   seen=o.how in ("view", "views"))
        text = brief(self.match_text(o, v.how == "mine" or v.parts is not None and any(x.how == "mine" for x in v.parts)))
        yes = some(v)
        self.visible = shown
        no = none()
        if not no:
            return [f"if {text} is .Some({names}) " + braces(yes)]
        rows = [self.row(f".Some({names})", yes), self.row(".None", no)]
        return [f"match {text} " + "{\n" + indent("\n".join(rows)) + "\n}"]

    def row(self, head, lines):
        if not lines:
            return f"{head} => ()"
        if len(lines) == 1 and not re.match(r"let |[\w.\[\]#]+ [-+*/%]?= |//", lines[0]) and (width(lines[0]) + len(head) < 108 or "\n" in lines[0]):
            return f"{head} => {lines[0]}"
        return f"{head} => " + braces(lines, 88)

    def match_text(self, o, take):
        """What to write between `match` and `{`."""
        if o.how == "fail":
            return f"(try {full(o.t)}).ok()"
        t = full(self.text(o))
        if o.how == "mine" and take:
            return "move " + t
        if "{" in re.sub(r'"(?:\\.|[^"\\])*"', "", t) and not t.startswith("("):
            return f"({t})"
        return t

    def item_names(self, q, t, how, fallback=("x", "it", "item"), seen=False):
        """Names for a new value, after the pattern that will take it apart."""
        if q is not None and q.k == "pbind" and q.sub is None:
            name = self.let_name(q)
            return name, V(name, how, t, seen=seen)
        if seen is not True and q is not None and q.k == "ptuple" and strip(t).k == "tup" and all(x.k != "prest" for x in q.items):
            inner = strip(t).a
            names, parts = [], []
            for x, s in zip(q.items, inner):
                x = plain(x)
                h = how if how == "mut" or not is_ref(s) and not self.rust_copy(s) else "lent"
                if x.k == "pwild":
                    names.append(self.unnamed())
                    parts.append(V(names[-1], "lent", s))
                    continue
                name, v = self.item_names(x, s, h, seen=seen)
                names.append(name)
                parts.append(v)
            return "(" + ", ".join(names) + ")", V(None, how, t, parts=parts)
        name = self.fresh(*fallback)
        return name, V(name, how, t, seen=seen)

    def opt_text(self, lines, t, loose=False):
        """The value of a match or question given as lines."""
        if len(lines) == 1:
            return V(lines[0], "temp", t, 0, bare=True, loose=loose)
        return V(braces(lines, 0), "temp", t, 0, bare=True, loose=loose)

    def kept(self, v):
        """The last line of a branch: the value itself."""
        return [self.owned(v, move=False)]

    def some(self, v):
        return [variant(self.option_of(v), "Some") + f"({brief(self.owned(v))})"]

    def option_of(self, v):
        """The type of an Option around a value."""
        def of(v):
            return "(" + ", ".join(of(x) for x in v.parts) + ")" if v.parts is not None and v.ty is None else self.ty(strip_refs(v.ty))
        try:
            return f"Option<{of(v)}>"
        except (Stuck, AttributeError):
            return "Option"

    def m_opt(self, n, name):
        """The methods of Option."""
        t = n.ty
        none = lambda: [self.none(t)]
        # These go through the value themselves. Whoever asks for it here would write it twice.
        if name in ("map", "filter", "and_then"):
            return self.opt_text(self.opt_case(n, self.some, none), t)
        if name in ("unwrap_or", "unwrap_or_default", "map_or", "unwrap_or_else", "map_or_else"):
            return self.opt_default(n, name)
        if name in ("ok_or", "ok_or_else", "transpose"):
            return self.stored(n)
        if name in ("unwrap", "expect") and n.e.k == "method" and n.e.name == "get_mut" and cat(n.e.e.ty) == "vec" and self.is_library(n.e):
            return V(f"{self.paren(self.ex(n.e.e), 20)}[{brief(self.lent(self.ex(n.e.args[0])))}]", "mut", t)
        o = self.option(n.e)
        if name in ("as_ref", "as_deref", "as_deref_mut", "as_mut", "copied", "cloned"):
            if name in ("copied", "cloned") and o.how in ("view", "views"):
                return V(self.owned(o), "temp", t)
            how = "lent" if o.how == "mine" else o.how
            return V(o.t, how, t, o.p, o.parts, o.bare, o.loose, o.seen)
        if name in ("is_some", "is_none"):
            if o.how == "fail":
                return V(f"(try {full(o.t)}).{'is_ok' if name == 'is_some' else 'is_err'}()", "temp", t)
            return V(f"{self.paren(o, 20)}.{name}()", "temp", t)
        if name in ("is_some_and", "is_none_or"):
            return self.opt_question(n, name, o)
        if name == "take":
            return V(f"{self.paren(o, 20)}.take()", "temp", t)
        if name == "replace":
            return V(f"std.mem.replace(mut {brief(o.t)}, .Some({brief(self.owned(self.ex(n.args[0])))}))", "temp", t)
        if name in ("or", "or_else"):
            if name == "or":
                other = lambda: self.kept(self.ex(n.args[0]))
            else:
                def other():
                    lines, v = self.apply(n.args[0], [])
                    return lines + self.kept(v)
            return self.opt_text(self.opt_value(o, self.some, other), t)
        if name == "flatten":
            if o.how == "temp" and o.seen:
                # What was read from a row: the text in it, or nothing, or no such place.
                return V(f"{self.paren(o, 2)} ?? .None", "view", t, 0)
            return self.opt_text(self.opt_value(o, self.kept, none), t)
        if name == "zip":
            b = n.args[0]
            return self.opt_text(self.opt_value(o, lambda v: self.opt_value(self.option(b), lambda w: self.some(V(None, "temp", None, parts=[v, w])), none), none), t)
        if name in ("unwrap", "expect"):
            return V(f"{KIT}.sure({brief(self.owned(o))})", "temp", t)
        if name in ("iter", "into_iter"):
            return V(o.t, o.how, t, o.p, seen=o.seen)
        raise Stuck(n, f"Option.{name}")

    def opt_default(self, n, name):
        t = n.ty
        inner = n.e
        while self.is_library(inner) and inner.name in ("as_ref", "as_deref", "copied", "cloned") and cat(inner.e.ty) == "opt":
            inner = inner.e
        chained = self.is_library(inner) and cat(inner.e.ty) == "opt" and inner.name in ("map", "filter", "and_then")
        o = None if chained or name in ("map_or", "map_or_else") else self.option(n.e)
        if name == "unwrap_or":
            d = self.ex(n.args[0])
            other = lambda: self.kept(d)
        elif name == "unwrap_or_default":
            d = V(self.default(t), "temp", t, bare=True)
            other = lambda: self.kept(d)
        elif name == "map_or":
            d = self.ex(n.args[0])
            other = lambda: self.kept(d)
        else:
            d = None

            def other():
                lines, v = self.apply(n.args[0], [])
                return lines + self.kept(v)
        if name in ("map_or", "map_or_else"):
            f = n.args[1]

            def yes(v):
                lines, w = self.apply(f, [v])
                return lines + self.kept(w)
            return self.opt_text(self.opt_case(n.e, yes, other, self.first_param(f)), t)
        if chained:
            return self.opt_text(self.opt_case(n.e, self.kept, other), t)
        copy = self.blood_copy(t)
        if d is None:
            old = self.fresh_pre()
            lines, d = self.apply(n.args[0], [])
            self.pre = old
            d = self.scoped(lines, d)
        text = brief(self.paren(V(self.owned(d, move=False), "temp", t, d.p if d.how == "temp" else 20), 1))
        if o.how == "fail":
            return V(f"{full(o.t)} ?? {text}", "temp", t, 0)
        if o.how == "temp" or copy and o.how in ("lent", "mine", "mut", "views", "view"):
            return V(f"{full(self.paren(o, 1))} ?? {text}", "temp", t, 0)
        if o.how == "mine" and not is_ref(t):
            return V(f"move {full(o.t)} ?? {text}", "temp", t, 0)
        if o.how in ("view", "views"):
            return V(f"{full(self.paren(o, 20))}.cloned() ?? {text}", "temp", t, 0)
        return V(f"{full(self.paren(o, 20))}.clone() ?? {text}", "temp", t, 0)

    def opt_question(self, n, name, o):
        f = n.args[0]
        q = self.first_param(f)
        t = short(strip_refs(o.ty)).a[0]
        names, v = self.item_names(q, t, "lent", seen=o.how in ("view", "views"))
        lines, c = self.apply(f, [v])
        text = brief(self.match_text(o, False))
        if name == "is_some_and":
            if not lines and "(" not in names:
                return V(f"{self.paren(V(text, 'temp', o.ty, 20), 4)} is .Some({names}) && {brief(full(self.paren(c, 2)))}", "temp", n.ty, 2)
            rows = [self.row(f".Some({names})", lines + self.kept(c)), ".None => false"]
        else:
            rows = [self.row(f".Some({names})", lines + self.kept(c)), ".None => true"]
        return V(f"match {text} " + "{\n" + indent("\n".join(rows)) + "\n}", "temp", n.ty, 0)

    # -- results ----------------------------------------------------------------------------------

    def inside(self, n):
        """A Result expression with everything it needs before it, for a place that catches its failures."""
        old = self.fresh_pre()
        v = self.trying(n)
        pre, self.pre = self.pre, old
        if pre:
            return V(braces(pre + [self.raised(v)], 0), "temp", self.result_of(n.ty)[0], 0, bare=True, loose=True)
        return v

    def caught(self, v, rows):
        """`try { v } catch { … }`."""
        if v.how == "held":
            # The failures on the way to a finished result are not the ones to catch, and where a function gives a Result
            # no `try` can keep the ones inside it from leaving. So both cases are looked at.
            m = re.fullmatch(r"(?s)\{ (\w+) => (.*) \}", rows)
            value = self.result_of(v.ty)[0]
            return self.both_cases(v, m.group(1), m.group(2), value)
        body = self.raised(v)
        if self.gives_result and STORED in body:
            raise Stuck(None, "a stored Result inside something that is caught")
        body = body if body.startswith("{") and v.p == 0 and v.t == body else "{ " + body + " }" if "\n" not in body else "{\n" + indent(body) + "\n}"
        return f"try {body} catch {rows}"

    def both_cases(self, v, error, bad, value, good=None):
        """A match on a stored Result."""
        x = self.fresh("x", "it", "value")
        mine = not self.blood_copy(value)
        if good is None:
            good = lambda v: self.kept(v)
        ok = self.row(".Ok(_)", ["()"]) if is_unit(value) else self.row(f".Ok({x})", good(V(x, "mine" if mine else "lent", value)))
        head = full(v.t)
        head = "move " + head if re.fullmatch(r"(r#)?\w+", head) else self.paren(v, 1)
        return f"match {head} " + "{\n" + indent(f"{ok}\n.Err({error}) => {bad}") + "\n}"

    def catching(self, f, error, mode="own", fail=False):
        """The arm of a `catch` that hands the error to a function."""
        q = self.first_param(f)
        if self.callee(f).k == "closure" and (q is None or q.k == "pwild"):
            name, v = "_", V("_", "lent", error)
        else:
            name = self.let_name(q) if q is not None and q.k == "pbind" else self.fresh("e", "why")
            v = self.error_name(error, name)
        old = self.fresh_pre()
        lines, w = self.apply(f, [v], mode)
        lines = self.pre + lines
        self.pre = old
        if fail:
            lines = lines + [self.fail_text(w)]
        elif mode == "try":
            lines = lines + [self.raised(w)]
        else:
            lines = lines + self.kept(w)
        return "{ " + self.row(name, lines) + " }"

    def try_method(self, n, value):
        """Methods that give a Result, with failures raised. None: nothing special."""
        name = n.name
        if not self.is_library(n):
            return None
        c = cat(n.e.ty)
        if c == "opt" and name in ("ok_or", "ok_or_else"):
            return self.or_fail(n)
        if c == "opt" and name == "transpose":
            return self.turned(n)
        if c == "iter" and name == "collect":
            return self.gathered(n)
        if c in ("iter", "vec", "range") and name in ("try_for_each", "try_fold"):
            lines, v = self.consume(n)
            self.pre += lines
            return v
        if c != "res":
            return None
        if name == "map_err":
            v = self.inside(n.e)
            f = n.args[0]
            if v.how == "never":
                return v
            have = short(strip_refs(n.e.ty)).a[1]
            q = self.first_param(f)
            if self.callee(f).k == "closure" and (q is None or q.k == "pwild") and v.how in ("fail", "held"):
                old = self.fresh_pre()
                lines, w = self.apply(f, [V("_", "lent", have)])
                lines = self.pre + lines
                self.pre = old
                text = self.fail_text(w)
                text = brief(text) if not lines else braces(lines + [text], 0)
                return V(f"{self.if_ok(v)} ?? {text}", self.gives(v), value, 0, loose=True)
            if v.how != "fail" and v.how != "held" and not v.loose:
                return v
            return V(self.caught(v, self.catching(f, have, fail=True)), self.gives(v), value, 0, bare=True, loose=True)
        if name == "map":
            v = self.trying(n.e)
            got = V(self.raised(v), self.gives(v), self.result_of(n.e.ty)[0], 0 if v.how != "fail" else 16, loose=True)
            lines, w = self.apply(n.args[0], [got])
            w = self.scoped(lines, w)
            w.loose = True
            return w
        if name == "and_then":
            v = self.trying(n.e)
            got = V(self.raised(v), self.gives(v), self.result_of(n.e.ty)[0], 0 if v.how != "fail" else 16, loose=True)
            lines, w = self.apply(n.args[0], [got], "try")
            if not lines:
                return w
            return V(braces(lines + [self.raised(w)], 0), "temp", value, 0, bare=True, loose=True)
        if name == "or_else":
            v = self.inside(n.e)
            have = short(strip_refs(n.e.ty)).a[1]
            return V(self.caught(v, self.catching(n.args[0], have, "try")), "temp", value, 0, bare=True, loose=True)
        if name in ("cloned", "copied", "as_ref", "as_deref"):
            v = self.trying(n.e)
            return v
        return None

    def if_ok(self, v):
        """What stands before `??`."""
        if v.how == "fail":
            return full(v.t)
        return f"({brief(self.owned(v))}).ok()"

    def stored(self, n):
        """A Result worked out by a chain, as a value to keep."""
        return V(self.tried(self.inside(n)), "held", n.ty, 0)

    def or_fail(self, n):
        """`ok_or`: the value, or a failure."""
        value, error = self.result_of(n.ty)

        def why():
            if n.name == "ok_or":
                e = self.ex(n.args[0])
                return [self.fail_text(e, error)]
            lines, e = self.apply(n.args[0], [])
            return lines + [self.fail_text(e, error)]
        inner = self.bare(n.e)
        while self.is_library(inner) and inner.name in ("as_ref", "as_deref", "copied", "cloned") and cat(inner.e.ty) == "opt":
            inner = self.bare(inner.e)
        if self.is_library(inner) and cat(inner.e.ty) == "opt" and inner.name in ("map", "filter", "and_then"):
            return V(self.opt_case(n.e, self.kept, why)[0], "temp", value, 0, bare=True, loose=True)
        spot = self.spot_of(n.e)
        if spot is not None:
            cond, place = spot
            self.pre += self.unless([cond], braces(why()))
            return place
        o = self.option(n.e)
        lines = why()
        text = brief(lines[0]) if len(lines) == 1 else braces(lines, 0)
        return self.or_text(o, text, value)

    def or_text(self, o, text, value):
        """`o ?? text` for every way an Option can be held."""
        if o.how == "fail":
            return V(f"{full(o.t)} ?? {text}", "temp", value, 0, loose=True)
        left = full(self.paren(o, 1))
        if o.how == "temp":
            return V(f"{left} ?? {text}", "temp", value, 0, loose=True)
        if o.how in ("view", "views"):
            if strip(value).k == "param":
                return V(f"{self.owned(o)} ?? {text}", "temp", value, 0, loose=True)
            return V(f"{left} ?? {text}", "lent", value, 0, loose=True, seen=True)
        if self.blood_copy(value):
            return V(f"{left} ?? {text}", "temp", value, 0, loose=True)
        if o.how == "mine":
            return V(f"move {left} ?? {text}", "temp", value, 0, loose=True)
        return V(f"{full(self.paren(o, 20))}.clone() ?? {text}", "temp", value, 0, loose=True)

    def turned(self, n):
        """`Option<Result>` to `Result<Option>`: failures raised inside the match."""
        value = self.result_of(n.ty)[0]
        none = lambda: [self.none(value)]
        inner = self.bare(n.e)
        if self.is_library(inner) and cat(inner.e.ty) == "opt" and inner.name == "map":
            f = inner.args[0]

            def yes(v):
                lines, w = self.apply(f, [v], "try")
                t = self.raised(w)
                if w.how == "never":
                    return lines + [t]
                if self.gives(w) == "view":
                    t = self.owned(V(t, "view", self.result_of(w.ty)[0] if w.ty is not None and is_adt(w.ty, "Result") else w.ty))
                return lines + [variant(self.whole_type(value), "Some") + f"({brief(t) if w.p or w.how == 'fail' else t})"]
            return V(self.opt_case(inner.e, yes, none, self.first_param(f))[0], "temp", value, 0, bare=True, loose=True)
        o = self.option(n.e)
        return V(self.opt_value(o, lambda v: [variant(self.whole_type(value), "Some") + f"({v.t}?{STORED})"], none)[0], "temp", value, 0, bare=True, loose=True)

    def m_res(self, n, name):
        """The methods of Result that give something else."""
        t = n.ty
        have = short(strip_refs(n.e.ty)).a[1]
        if name in ("ok", "err", "is_ok", "is_err"):
            v = self.inside(n.e)
            text = f"({brief(self.tried(v))})" if v.how != "held" else ("move " if name in ("ok", "err") else "") + v.t
            if v.how == "held" and name in ("ok", "err"):
                return V(f"({text}).{name}()", "temp", t)
            field = self.error(have)[1] if name == "err" else None
            if field is not None:
                return V(f"{text}.err().map({{ move e => e.{field} }})", "temp", t)
            return V(f"{text}.{name}()", "temp", t, seen=v.how == "fail" and v.seen)
        if name in ("unwrap_or", "unwrap_or_default"):
            v = self.inside(n.e)
            d = self.ex(n.args[0]) if name == "unwrap_or" else V(self.default(t), "temp", t, bare=True)
            text = brief(self.owned(d, move=False))
            if v.how in ("fail", "held"):
                return V(f"{self.if_ok(v)} ?? {text}", "temp", t, 0)
            return V(self.caught(v, "{ _ => " + text + " }"), "temp", t, 0, bare=True)
        if name == "unwrap_or_else":
            v = self.inside(n.e)
            return V(self.caught(v, self.catching(n.args[0], have)), "temp", t, 0, bare=True)
        if name in ("is_ok_and", "is_err_and", "map_or", "map_or_else"):
            v = self.inside(n.e)
            f = n.args[-1]
            if name == "is_err_and":
                body = self.catching(f, have)
                return V(f"try {{ let _ = {brief(self.raised(v))}\n    false }} catch {body}", "temp", t, 0)
            value = self.result_of(n.e.ty)[0]
            names, w = self.item_names(self.first_param(f), value, "mine" if not self.rust_copy(value) and not is_ref(value) else "lent")
            lines, r = self.apply(f, [w])
            if name == "map_or_else":
                bad = self.catching(n.args[0], have)[2:-2]
            else:
                bad = "_ => " + (brief(self.owned(self.ex(n.args[0]), move=False)) if name == "map_or" else "false")
            head = brief(self.tried(v))
            rows = [self.row(f".Ok({names})", lines + self.kept(r)), ".Err(" + bad.replace(" => ", ") => ", 1)]
            return V(f"match ({head}) " + "{\n" + indent("\n".join(rows)) + "\n}", "temp", t, 0)
        if name in ("unwrap", "expect"):
            v = self.inside(n.e)
            return V(f"{KIT}.sure(({brief(self.tried(v))}).ok())", "temp", t)
        if name in ("unwrap_err", "expect_err"):
            v = self.inside(n.e)
            field = self.error(have)[1]
            return V(f"{KIT}.sure(({brief(self.tried(v))}).err())" + (f".{field}" if field else ""), "temp", t)
        if name == "transpose":
            v = self.inside(n.e)
            raise Stuck(n, "Result.transpose")
        if name == "map" and self.bare(n.e).k in ("try", "path"):
            v = self.inside(n.e)
            if v.how == "held":
                def good(x):
                    lines, w = self.apply(n.args[0], [x])
                    return lines + [variant("Result", "Ok") + f"({brief(self.owned(w))})"]
                bad = variant("Result", "Err") + "(move e)"
                return V(self.both_cases(v, "e", bad, self.result_of(n.e.ty)[0], good), "held", t, 0, bare=True)
        if name in ("map", "map_err", "and_then", "or_else", "cloned", "copied", "as_ref", "as_deref"):
            return self.stored(n)
        raise Stuck(n, f"Result.{name} as a stored value")

    # -- places in lists and maps that can be changed ---------------------------------------------------

    def bare(self, n):
        while n.k == "block" and not n.stmts and n.tail is not None and not getattr(n, "last", None):
            n = n.tail
        return n

    def spot_of(self, n):
        """A condition and a place, for calls that lend a changeable part of something if it is there."""
        return self.attempt(self.find_spot, n)

    def find_spot(self, n):
        n = self.bare(n)
        if not self.is_library(n):
            return None
        c = cat(n.e.ty)
        name = n.name
        t = short(n.ty)
        if not is_adt(t, "Option") or short(t.a[0]).k != "ref" or not short(t.a[0]).d:
            return None
        inner = t.a[0]
        if name in ("as_mut", "as_deref_mut") and c == "opt":
            return self.spot_of(n.e) if n.e.k == "method" else None
        if c == "vec":
            xs = self.ex(n.e)
            base = brief(self.paren(xs, 20))
            if name == "get_mut":
                i = self.steady(self.ex(n.args[0]), "at", "place")
                if strip(n.args[0].ty).k == "range":
                    return None
                return f"{brief(self.paren(i, 4))} < {base}.len()", V(f"{base}[{brief(i.t)}]", "mut", inner)
            if name == "first_mut":
                return f"{base}.len() > 0", V(f"{base}[0]", "mut", inner)
            if name == "last_mut":
                return f"{base}.len() > 0", V(f"{base}[{base}.len() - 1]", "mut", inner)
            return None
        if c == "map" and name == "get_mut":
            m = self.ex(n.e)
            base = brief(self.paren(m, 20))
            at = self.fresh("at", "place", "slot")
            return f"{base}.spot({self.arg(self.ex(n.args[0]))}) is .Some({at})", V(f"{base}.vals[{at}]", "mut", inner)
        if c == "iter" and name in ("find", "rfind"):
            q = self.bare(n.e)
            last, start = name == "rfind", None
            while self.is_library(q) and cat(q.e.ty) == "iter" and start is None and (q.name == "rev" or q.name == "skip" and not last):
                if q.name == "rev":
                    last = not last
                else:
                    start = brief(self.paren(self.ex(q.args[0]), 8))
                q = self.bare(q.e)
            if self.is_library(q) and q.name == "iter_mut" and cat(q.e.ty) == "vec":
                xs = self.ex(q.e)
                base = brief(self.paren(xs, 20))
                where = self.where(base, xs, n.args[0], short(q.ty).a[0], last, start)
                at = self.fresh("at", "place", "slot")
                return f"{brief(self.paren(where, 4))} is .Some({at})", V(f"{base}[{at}]", "mut", inner)
        return None

    def spot(self, n, p):
        """The same for a pattern `Some(x)`: the condition, the inner pattern and the place."""
        p = plain(p)
        if p is None or p.k != "pts" or getattr(p.target, "name", None) != "Some":
            return None
        got = self.spot_of(n)
        if got is None:
            return None
        return got[0], p.items[0], got[1]

    def where(self, base, xs, f, item, last=False, start=None):
        """The number of the first item that fits, as an Option."""
        q = self.first_param(f)
        names, v = self.item_names(q if q is not None and q.k == "pbind" else None, item, "lent", ("it", "item", "row"))
        lines, c = self.apply(f, [v])
        if not lines and "\n" not in c.t and not last and start is None and not c.loose:
            call = f"{base}.find_index(" if self.is_vec(xs) else f"std.slice.find_index({base}, "
            return V(f"{call}{{ {names} => {brief(full(self.text(c)))} }})", "temp", None, 20)
        i = self.fresh("i", "at", "k")
        n = f"{base}.len()"
        at = f"{n} - 1 - {i}" if last else i
        body = [f"let {names} = {base}[{at}]"] + lines + [f"if {brief(self.cond_text(c))} {{ break .Some({at}) }}"]
        name = self.fresh("found", "hit")
        self.pre.append(f"let {name}: Option<u64> = for {i} in {start or 0}..{n} {braces(body)} else {{ .None }}")
        return V(name, "lent", None)

    def is_vec(self, v):
        """Whether the text stands for a Vec, not for a slice."""
        t = strip(v.ty)
        return t.k == "adt" and "[" not in brief(v.t).split(".")[-1]

    def spot_let(self, s, p):
        """`let x = …` for a place inside a map or list."""
        n = self.bare(s.init)
        if n.k == "try":
            q = self.bare(n.e)
            if self.is_library(q) and cat(q.e.ty) == "opt" and q.name in ("ok_or", "ok_or_else"):
                with self.aside():
                    v = self.spot_of(q.e)
                if v is not None:
                    return self.bind(p, self.ex(n))
            return None
        if self.is_library(n) and cat(n.e.ty) == "std Entry":
            v = self.ex(n)
            return self.bind(p, v)
        return None

    def spot_match(self, n, mode):
        """A match on a changeable place that may be missing."""
        got = self.spot_of(n.e)
        if got is None:
            return None
        cond, place = got
        yes = no = None
        for a in n.arms:
            p = plain(a.pat)
            if p.k == "pts" and p.target.name == "Some" and self.always(p.items[0]) and (a.guard is None or len(n.arms) == 2 and plain(n.arms[1].pat).k == "pwild"):
                yes = self.bind(p.items[0], place)
                if a.guard is not None:
                    g, more = self.condition(a.guard)
                    if yes or more:
                        raise Stuck(a, "a guard on something to change")
                    cond += " && " + (f"({g})" if "||" in g else g)
                yes += self.lines(a.body, mode)
            elif (p.k == "ppath" or p.k == "pwild") and a.guard is None:
                no = self.lines(a.body, mode)
            else:
                raise Stuck(n, "a match inside something to change")
        text = f"if {cond} " + braces(yes or [], 60)
        if no:
            text += " else " + braces(no, 60)
        return text

    def open_let(self, s, p):
        """`let x = place.ok_or(e)?` with a value that stays where it is."""
        n = self.bare(s.init)
        if n.k != "try" or p.k not in ("pbind", "ptuple"):
            return None
        q = self.bare(n.e)
        if not (self.is_library(q) and cat(q.e.ty) == "opt" and q.name in ("ok_or", "ok_or_else")):
            return None
        inner = self.bare(q.e)
        while self.is_library(inner) and inner.name in ("as_ref", "as_deref") and cat(inner.e.ty) == "opt":
            inner = self.bare(inner.e)
        if inner.k == "method" and self.is_library(inner) and inner.name in ("map", "filter", "and_then") and cat(inner.e.ty) == "opt":
            return None
        value, error = self.result_of(q.ty)
        if self.fails is None or self.differs(error, self.fails):
            return None
        o = self.option(q.e)
        if o.how not in ("lent", "mine", "views", "mut") or self.blood_copy(value) or p.k == "pbind" and p.mut:
            return None
        if o.how != "views" and not is_ref(value) and o.how != "mine":
            return None
        if q.name == "ok_or":
            why = [self.fail_text(self.ex(q.args[0]), error)]
        else:
            lines, e = self.apply(q.args[0], [])
            why = lines + [self.fail_text(e, error)]
        how = "mine" if o.how == "mine" and not is_ref(value) else "lent"
        names, v = self.item_names(p, value, how, seen=o.how == "views")
        text = ("move " if how == "mine" else "") + brief(o.t)
        return [f"let .Some({names}) = {text} else " + braces(why, 60)] + self.bind(p, v)

    # -- sequences -------------------------------------------------------------------------------------------

    def list_seq(self, v, item, kind):
        """A list as a sequence. kind: lent, mine or mut."""
        text = brief(self.paren(v, 20))
        mark = {"lent": "", "mine": "move ", "mut": "mut "}[kind]
        if v.how in ("temp", "fail"):
            text = brief(self.owned(v))
            mark = ""
            if kind == "mine":
                mark = "move "
                if v.bare or not text.endswith((")", ")?")) or "??" in text:
                    # Only a list with a name or the result of a call can give its items away.
                    name = self.fresh("items", "list")
                    self.pre.append(f"let {name}: Vec<{self.ty(item)}> = {text}")
                    return self.list_seq(V(name, "mine", v.ty), item, kind)
            s = Seq(item, mark + text, None, None, text, kind)
            s.fresh = v
            return s
        how = kind if kind == "mut" else "lent"
        part = re.fullmatch(r"(?s)([\w.#]+)\[([^\[\]]*?)\.\.([^\[\]]*)\]", text) if kind == "mut" else None
        if part:
            # Blood changes the items of a part of a list only by their place.
            base, lo, hi = part.group(1), part.group(2) or "0", part.group(3) or f"{part.group(1)}.len()"
            s = Seq(item, None, hi if lo == "0" else f"({hi} - {lo})", lambda i: V(f"{base}[{i if lo == '0' else f'{lo} + {i}'}]", how, item), None, kind)
        elif kind == "lent" and text in self.looked_at:
            # A loop over the name alone would take the list, but something still looks at a part of it.
            s = Seq(item, f"{text}[..]", f"{text}.len()", lambda i: V(f"{text}[{i}]", how, item), text, kind)
        else:
            s = Seq(item, mark + text, f"{text}.len()", lambda i: V(f"{text}[{i}]", how, item), text, kind)
        s.seen = bool(v.seen) and v.how == "lent"
        return s

    def source(self, n):
        """Where the items come from, if nothing happens to them."""
        n = self.bare(n)
        t = short(n.ty)
        c = cat(t)
        q = n
        while q.k == "ref":
            q = self.bare(q.e)
        if q.k == "array":
            self.say_types(q)
        if n.k == "range":
            item = short(t).a[0] if t.k == "range" else n.lo.ty
            lo = brief(self.paren(self.ex(n.lo), 8)) if n.lo is not None else "0"
            if n.hi is None:
                return Seq(item, None, None, lambda i, lo=lo, item=item: self.counted(i, lo, item), None, "temp")
            hi = brief(self.paren(self.ex(n.hi), 8))
            count = hi if lo == "0" else f"{hi} - {lo}"
            if n.closed:
                count = f"{hi} + 1" if lo == "0" else f"{hi} + 1 - {lo}"
            if re.fullmatch(r"\d+", lo) and re.fullmatch(r"\d+", hi):
                count = f"{int(hi) + bool(n.closed) - int(lo)}u64"
            elif n.closed and strip(item).k == "prim" and strip(item).d in ("u8", "u16", "u32"):
                # The end can be the largest number of its type.
                begin = "" if lo == "0" else f" - {lo}" if re.fullmatch(r"[\d_]+", lo) else f" - {self.wrapped(lo)}.to_u64()"
                count = f"{self.wrapped(hi)}.to_u64()" if lo == "1" else f"{self.wrapped(hi)}.to_u64() + 1{begin}"
            elif strip(item).k == "prim" and strip(item).d not in ("u64", "usize"):
                count = f"({count}).to_u64()" if " " in count else f"{count}.to_u64()"
            head = f"{lo}{'..=' if n.closed else '..'}{hi}"
            if re.fullmatch(r"[\d_]+", lo) and re.fullmatch(r"[\d_]+", hi):
                name = self.ty(item)
                head = f"{lo}{name}{'..=' if n.closed else '..'}{hi}"
            return Seq(item, head, count, lambda i, lo=lo, item=item: self.counted(i, lo, item), None, "temp")
        if t.k == "range" and n.k == "path":
            v = self.ex(n)
            lo, hi = (brief(x.t) for x in v.parts) if v.parts else (f"{brief(v.t)}.0", f"{brief(v.t)}.1")
            return Seq(t.a[0], f"{lo}..{hi}", None, None, None, "temp")
        if n.k == "ref":
            if n.mut and cat(n.e.ty) == "map":
                return self.pairs_seq(self.ex(n.e), *strip(n.e.ty).a[:2], True)
            inner = self.source(n.e) if cat(n.e.ty) != "iter" else None
            if inner is not None and inner.text is not None and inner.kind != "temp":
                item = inner.item
                if not is_ref(item):
                    item = ref(item, bool(n.mut))
                return self.list_seq(self.ex(n.e), item, "mut" if n.mut else "lent") if c in ("vec",) else inner
            return inner
        if n.k == "method" and n.name == "iter" and is_adt(strip(n.e.ty), "Rows"):
            return self.source(n.e)
        if n.k == "method" and self.is_library(n):
            name = n.name
            r = cat(n.e.ty)
            if name in SAME and r in ("vec", "iter", "range", "opt", "map", "set", "deque"):
                if r in ("map",):
                    return self.map_seq(n)
                if r == "set":
                    v = self.ex(n.e)
                    return self.list_seq(V(f"{self.paren(v, 20)}.items", v.how, v.ty), short(n.ty).a[0], "lent")
                if r == "opt" or r == "deque":
                    return None
                if r == "vec":
                    if peel(n.e).k == "array":
                        self.say_types(n.e)
                    v = self.ex(n.e)
                    item = short(n.ty).a[0]
                    if name == "iter_mut":
                        return self.list_seq(v, item, "mut")
                    if name == "into_iter" and not is_ref(item):
                        if v.how == "mine" and strip(n.e.ty).k != "array":
                            return self.list_seq(v, item, "mine" if not self.rust_copy(item) else "lent")
                        return self.list_seq(v, item, "mine" if v.how == "temp" and not self.rust_copy(item) else "lent")
                    return self.list_seq(v, item, "lent")
                got = self.source(n.e)
                if got is not None and name in ("copied", "cloned"):
                    item = short(n.ty).a[0]
                    at = got.at
                    s = Seq(item, got.head, got.count, (lambda i: self.retyped(at(i), item)) if at else None, got.text, got.kind)
                    if hasattr(got, "fresh"):
                        s.fresh = got.fresh
                    return s
                return got
            if r == "map" and name in ("keys", "values", "values_mut", "into_keys", "into_values"):
                return self.map_seq(n)
            if r == "str" and c == "iter":
                return self.text_seq(n)
            if r == "vec" and name in ("windows", "chunks", "chunks_exact"):
                v = self.steady(self.ex(n.e), "all_of", "list")
                k = brief(self.paren(self.steady(self.ex(n.args[0]), "size"), 20))
                base = brief(self.paren(v, 20))
                item = short(n.ty).a[0]
                if name == "windows":
                    return Seq(item, None, f"({base}.len() + 1).saturating_sub({k})", lambda i: V(f"{base}[{i}..{i} + {k}]", "lent", item), None, "lent")
                if name == "chunks_exact":
                    return Seq(item, None, f"{base}.len() / {k}", lambda i: V(f"{base}[{i} * {k}..{i} * {k} + {k}]", "lent", item), None, "lent")
                return Seq(item, None, f"({base}.len() + {k} - 1) / {k}", lambda i: V(f"{base}[{i} * {k}..std.num.min({i} * {k} + {k}, {base}.len())]", "lent", item), None, "lent")
            if name in ENDS or name in INDEXED or name in PUSHED:
                return None
        if c == "vec":
            v = self.ex(n)
            item = strip(t).a[0]
            if t.k == "ref":
                return self.list_seq(v, item if is_ref(item) else ref(item, t.d), "mut" if t.d else "lent")
            return self.list_seq(v, item, "mine" if not self.rust_copy(item) and v.how in ("mine", "temp") else "lent")
        if c in ("map", "set"):
            v = self.ex(n)
            if c == "set":
                item = strip(t).a[0]
                return self.list_seq(V(f"{self.paren(v, 20)}.items", v.how, v.ty), item, "lent")
            return self.pairs_seq(v, strip(t).a[0], strip(t).a[1], t.k == "ref" and t.d)
        if c == "own" and strip(t).d.name == "Rows":
            v = self.ex(n)
            item = Ty("ref", [Ty("adt", [], self.row_def(strip(t).d))], False)
            return self.list_seq(V(f"{self.paren(v, 20)}.list", v.how if v.how != "temp" else "temp", v.ty), item, "lent")
        return None

    def row_def(self, rows):
        return rows.mod.defs["Row"][0]

    def counted(self, i, lo, item):
        """The value of a range at place i."""
        name = self.ty(item)
        at = i if name == "u64" else f"{self.wrapped(i)}.to_{name}()"
        if lo == "0":
            return V(at, "temp", item, 8 if name == "u64" and " " in i else 20)
        return V(f"{lo} + {at}", "temp", item, 8)

    def pairs_seq(self, v, key, val, change):
        v = self.steady(v, "map", "all_of")
        base = brief(self.paren(v, 20))
        t = Ty("tup", [ref(key) if not is_ref(key) else key, ref(val, change)])
        s = Seq(t, None, f"{base}.keys.len()", lambda i: V(None, "temp", t, parts=[V(f"{base}.keys[{i}]", "lent", key), V(f"{base}.vals[{i}]", "mut" if change else "lent", val)]), None, "lent")
        return s

    def map_seq(self, n):
        v = self.ex(n.e)
        key, val = strip(n.e.ty).a[:2]
        name = n.name
        if name in ("keys", "into_keys"):
            return self.list_seq(V(f"{self.paren(v, 20)}.keys", v.how if v.how != "fail" else "temp", v.ty), short(n.ty).a[0], "lent")
        if name in ("values", "into_values"):
            return self.list_seq(V(f"{self.paren(v, 20)}.vals", v.how, v.ty), short(n.ty).a[0], "lent")
        if name == "values_mut":
            return self.list_seq(V(f"{self.paren(v, 20)}.vals", v.how, v.ty), short(n.ty).a[0], "mut")
        return self.pairs_seq(v, key, val, name == "iter_mut")

    def text_seq(self, n):
        name = n.name
        item = short(n.ty).a[0]
        v = self.ex(n.e)
        s = brief(self.paren(v, 20))
        if name == "chars":
            return Seq(item, f"{s}.chars()", None, None, None, "temp")
        if name == "char_indices":
            return Seq(item, f"{s}.char_indices()", None, None, None, "temp")
        if name == "bytes":
            return self.list_seq(V(f"{KIT}.bytes({brief(v.t)})", "lent", None), item, "lent")
        if name == "lines":
            return self.list_seq(V(f"std.text.lines({brief(v.t)})", "temp", None), item, "lent")
        if name in ("split_whitespace", "split_ascii_whitespace"):
            return self.list_seq(V(f"{KIT}.words({brief(v.t)})", "temp", None), item, "lent")
        if name in ("split", "splitn", "rsplit", "split_terminator", "matches", "rsplitn"):
            p = self.needle(n.args[-1])
            if name == "matches" and p is not None:
                return self.list_seq(V(f"{KIT}.matches({brief(v.t)}, {p})", "temp", None), item, "lent")
            if p is None:
                if name != "split":
                    raise Stuck(n, f"{name} with a test")
                return self.list_seq(V(f"{KIT}.split_where({brief(v.t)}, {self.char_test(n.args[0])})", "temp", None), item, "lent")
            if name == "split":
                return self.list_seq(V(f"std.text.split({brief(v.t)}, {p})", "temp", None), item, "lent")
            if name == "splitn":
                return self.list_seq(V(f"{KIT}.splitn({brief(v.t)}, {self.arg(self.ex(n.args[0]))}, {p})", "temp", None), item, "lent")
            if name == "rsplit":
                return self.list_seq(V(f"{KIT}.rsplit({brief(v.t)}, {p})", "temp", None), item, "lent")
        if name == "encode_utf16":
            return self.list_seq(V(f"{KIT}.utf16({brief(v.t)})", "temp", None), item, "lent")
        raise Stuck(n, f"str.{name}")

    def seq(self, n):
        """A sequence with numbered access, or None."""
        n = self.bare(n)
        s = self.source(n)
        if s is not None:
            return s
        if not (n.k == "method" and self.is_library(n) and cat(n.e.ty) in ("iter", "range", "vec")):
            return None
        name = n.name
        if name not in INDEXED:
            return None
        a = self.numbered(n.e)
        item = short(n.ty).a[0]
        at = a.at
        if name == "enumerate":
            s = Seq(item, None, a.count, lambda i: V(None, "temp", item, parts=[V(i, "lent", U64), at(i)]), None, a.kind)
            s.number = True
            return s
        if name == "zip":
            b = self.numbered(n.args[0])
            if a.count is None and b.count is None:
                raise Stuck(n, "two endless sequences")
            count = a.count or b.count
            if a.count and b.count and a.count != b.count:
                count = f"std.num.min({a.count}, {b.count})"
            return Seq(item, None, count, lambda i: V(None, "temp", item, parts=[at(i), b.at(i)]), None, a.kind)
        if name == "rev":
            if a.count is None:
                raise Stuck(n, "an endless sequence backwards")
            return Seq(item, None, a.count, lambda i: at(f"{a.count} - 1 - {i}" if " " not in a.count else f"({a.count}) - 1 - {i}"), None, a.kind)
        k = brief(self.paren(self.steady(self.ex(n.args[0]), "some", "n"), 20))
        if name == "skip":
            if a.text is not None and a.kind == "lent" and a.head is not None:
                return self.list_seq(V(f"{KIT}.rest({a.text}, {k})", "lent", None), item, "lent")
            return Seq(item, None, None if a.count is None else f"{self.wrapped(a.count)}.saturating_sub({k})", lambda i: at(f"{i} + {k}"), None, a.kind)
        if name == "take":
            if a.text is not None and a.kind == "lent" and a.head is not None:
                return self.list_seq(V(f"{KIT}.part({a.text}, {k})", "lent", None), item, "lent")
            return Seq(item, None, k if a.count is None else f"std.num.min({a.count}, {k})", at, None, a.kind)
        if name == "step_by":
            if a.count is None:
                return Seq(item, None, None, lambda i: at(f"{i} * {k}"), None, a.kind)
            return Seq(item, None, f"({a.count} + {k} - 1) / {k}", lambda i: at(f"{i} * {k}"), None, a.kind)
        return None

    def wrapped(self, t):
        return f"({t})" if " " in t else t

    def numbered(self, n):
        """A sequence with numbered access, through a list if need be."""
        q = self.bare(n)
        s = self.seq(q)
        if s is not None and s.at is not None:
            return s
        if s is not None and hasattr(s, "fresh"):
            name = self.fresh("items", "list")
            mark = f": {self.ty(s.fresh.ty)}" if s.fresh.bare else ""
            self.pre.append(f"let {name}{mark} = {s.text}")
            item = s.item
            how = "lent"
            return Seq(item, name, f"{name}.len()", lambda i: V(f"{name}[{i}]", how, item), name, "lent")
        if self.is_library(q) and q.name in ("map", "copied", "cloned") and cat(q.e.ty) in ("iter", "range"):
            a = self.numbered(q.e)
            item = short(q.ty).a[0]
            if q.name != "map":
                return Seq(item, None, a.count, lambda i: self.retyped(a.at(i), item), None, a.kind)
            f = q.args[0]

            def at(i):
                lines, v = self.apply(f, [a.at(i)])
                return self.scoped(lines, v)
            return Seq(item, None, a.count, at, None, "temp")
        return self.through_list(q)

    def through_list(self, q):
        item = self.item_type(q)
        name = self.gather(q, item, "items", "list")
        return Seq(item, name, f"{name}.len()", lambda i: V(f"{name}[{i}]", "lent", item), name, "mine" if not self.rust_copy(item) and not is_ref(item) else "lent")

    def item_type(self, n):
        t = short(n.ty)
        if t.k == "range" or cat(t) in ("iter", "opt", "vec", "set", "deque"):
            return strip(t).a[0] if t.k != "range" else t.a[0]
        raise Stuck(n, f"items of {cat(t)}")

    def gather(self, n, item, *wishes):
        """All items in a new list, before the present statement."""
        name = self.fresh(*wishes)
        lines = self.each(n, lambda v: [f"{name}.push({brief(self.owned(v))})"])
        self.pre += self.pressed(name, f"Vec<{self.ty(item)}>", lines)
        return name

    def pressed(self, name, t, lines):
        """A list and the loop that fills it, as one line if that is possible."""
        text = "\n".join(lines)
        m = re.fullmatch(r"for ([^\n]+?) in ([^\n]+?) \{\s+(?:if ([^\n]+?) \{ )?" + re.escape(name) + r"\.push\(([^\n]+)\)(?(3) \}|)\s+\}", text)
        if m and t.startswith("Vec<"):
            head, xs, cond, value = m.groups()
            one = f"[{value} for {head} in {xs}" + (f" if {cond}" if cond else "") + "]"
            if len(one) < 90 and "{" not in one and "}" not in one and "?" not in one and "move " not in one and "mut " not in one:
                return [f"let {name}: {t} = {one}"]
        start = "[]" if t.startswith("Vec<") else '""' if t == "str" else f"{t.split('<')[0]}.new()"
        return [f"let {name}: {t} = {start}"] + lines

    # -- one loop for a whole chain -------------------------------------------------------------------------------

    def each(self, n, body, wish=None):
        """The lines of a loop that does `body` for every item."""
        n = self.bare(n)
        lib = n.k == "method" and self.is_library(n)
        c = cat(n.e.ty) if lib else None
        if lib and n.name in PUSHED and c in ("iter", "range", "vec") and not (c == "vec" and n.name in ("map", "chain", "take_while")):
            return self.step(n, body, wish)
        if lib and n.name == "take" and c == "iter" and self.sifted(n.e):
            return self.step(n, body, wish)
        if lib and n.name in SAME and c == "iter":
            inner = self.bare(n.e)
            if self.is_library(inner) and inner.name in PUSHED:
                item = short(n.ty).a[0]
                return self.each(inner, lambda v: body(self.retyped(v, item)), wish)
        if cat(n.ty) == "opt" or lib and n.name in SAME and c == "opt":
            q = n.e if lib and n.name in ("iter", "into_iter") and c == "opt" else n
            return self.opt_case(q, body, lambda: [], wish)
        s = self.seq(n)
        if s is None:
            if lib and c == "iter" and n.name in SAME:
                return self.each(n.e, body, wish)
            if cat(n.ty) == "iter" and n.k == "path":
                v = self.ex(n)
                item = self.item_type(n)
                names, w = self.item_names(plain(wish) if wish is not None else None, item, "lent" if self.rust_copy(item) else "mine")
                return [f"while {v.t}.next() is .Some({names}) " + braces(body(w))]
            raise Stuck(n, f"a loop over {n.k} {getattr(n, 'name', '')}".strip())
        return self.walk(s, body, wish)

    def sifted(self, n):
        """Whether a chain only leaves out some items of a list."""
        n = self.bare(n)
        if not self.is_library(n) or n.name != "filter":
            return False
        q = self.bare(n.e)
        return self.is_library(q) and q.name in ("iter", "iter_mut") or self.sifted(q)

    def walk(self, s, body, wish):
        with self.scope():
            return self.walked(s, body, wish)

    def walked(self, s, body, wish):
        q = plain(wish) if wish is not None else None
        if s.head is not None and not (q in self.counting and s.at is not None and s.count is not None):
            if s.kind == "mut" and q is not None:
                self.items.add(q)
            how = s.kind if s.kind in ("mut", "mine") else "lent"
            if s.kind == "temp" and not self.rust_copy(s.item):
                how = "mine"
            names, v = self.item_names(q, s.item, how, seen="in" if s.seen else False)
            return [f"for {names} in {s.head} " + braces(body(v))]
        if s.count is None:
            raise Stuck(None, "an endless loop")
        name = None
        if getattr(s, "number", False) and q is not None and q.k == "ptuple" and plain(q.items[0]).k == "pbind":
            name = self.let_name(plain(q.items[0]))
        name = name or self.fresh("i", "k", "at", "j")
        return [f"for {name} in 0..{s.count} " + braces(body(s.at(name)))]

    def step(self, n, body, wish):
        name = n.name
        f = n.args[0] if n.args else None
        if name == "take":
            left = self.fresh("left", "more")
            self.pre.append(f"let {left} = {brief(self.lent(self.ex(f)))}")
            return self.each(n.e, lambda v: [f"if {left} == 0 {{ break }}", f"{left} -= 1"] + body(v), wish)
        if name == "map":
            def go(v):
                lines, w = self.apply(f, [v], "try" if getattr(self, "raising", False) and is_adt(short(n.ty).a[0], "Result") else "own")
                return lines + body(w)
            return self.each(n.e, go, self.first_param(f) or wish)
        if name == "filter":
            def go(v):
                w = V(v.t, "lent" if v.how in ("mine", "temp") else v.how, v.ty, v.p, v.parts, seen=v.seen)
                lines, cond = self.tested(f, v, w)
                return lines + [f"if {brief(self.cond_text(cond))} " + braces(body(v))]
            return self.each(n.e, go, self.wider(self.first_param(f), wish))
        if name == "filter_map":
            q = self.callee(f)

            def go(v):
                if q.k == "closure" and q.body.k != "block" and not leaves(q.body, True):
                    lines = []
                    for (p, _), a in zip(q.params, [v]):
                        lines += self.bind(p, a)
                    old = self.fresh_pre()
                    rest = self.opt_case(q.body, body, lambda: [], wish)
                    pre, self.pre = self.pre, old
                    return lines + pre + rest
                lines, w = self.apply(f, [v])
                old = self.fresh_pre()
                rest = self.opt_value(w, body, lambda: [], wish)
                pre, self.pre = self.pre, old
                return lines + pre + rest
            return self.each(n.e, go, self.first_param(f))
        if name in ("flat_map", "flatten"):
            def go(v):
                if name == "flat_map":
                    lines, w = self.apply(f, [v]) if self.callee(f).k != "closure" or self.callee(f).body.k == "block" and self.callee(f).body.stmts else (None, None)
                    if lines is None:
                        q = self.callee(f)
                        lines = self.bind(q.params[0][0], v)
                        old = self.fresh_pre()
                        rest = self.each(q.body, body, wish)
                        pre, self.pre = self.pre, old
                        return lines + pre + rest
                    return lines + self.each(self.given(w), body, wish)
                return self.each(self.given(v, short(n.e.ty).a[0]), body, wish)
            return self.each(n.e, go, self.first_param(f) if f is not None else None)
        if name == "chain":
            item = short(n.ty).a[0]
            list_name = self.fresh("items", "list")
            lines = [f"let {list_name}: Vec<{self.ty(item)}> = []"]
            for part in (n.e, n.args[0]):
                lines += self.each(part, lambda v: [f"{list_name}.push({brief(self.owned(v))})"])
            self.pre += lines
            s = Seq(item, list_name, f"{list_name}.len()", lambda i: V(f"{list_name}[{i}]", "lent", item), list_name, "lent")
            if not is_ref(item) and not self.rust_copy(item):
                s = Seq(item, "move " + list_name, None, None, list_name, "mine")
            return self.walk(s, body, wish)
        if name == "take_while":
            def go(v):
                w = V(v.t, "lent" if v.how in ("mine", "temp") else v.how, v.ty, v.p, v.parts, seen=v.seen)
                lines, cond = self.tested(f, v, w)
                return lines + [f"if {self.negated(brief(self.cond_text(cond)))} {{ break }}"] + body(v)
            return self.each(n.e, go, self.wider(self.first_param(f), wish))
        if name == "skip_while":
            flag = self.fresh("skipping", "early")
            self.pre.append(f"let {flag} = true")

            def go(v):
                w = V(v.t, "lent" if v.how in ("mine", "temp") else v.how, v.ty, v.p, v.parts, seen=v.seen)
                lines, cond = self.tested(f, v, w)
                return lines + [f"if {flag} && {brief(self.paren(cond, 2))} {{ continue }}", f"{flag} = false"] + body(v)
            return self.each(n.e, go, self.wider(self.first_param(f), wish))
        if name == "map_while":
            def go(v):
                lines, w = self.apply(f, [v])
                names, x = self.item_names(plain(wish) if wish is not None else None, self.payload(w.ty), "mine")
                return lines + [f"let .Some({names}) = {brief(self.match_text(w, True))} else {{ break }}"] + body(x)
            return self.each(n.e, go, self.first_param(f))
        raise Stuck(n, f"iterator step {name}")

    def wider(self, a, b):
        """Which of two patterns names more of an item."""
        a, b = plain(a) if a is not None else None, plain(b) if b is not None else None
        if a is None or a.k == "pwild":
            return b
        if a.k == "ptuple" and b is not None and b.k == "pbind":
            return b
        if a.k == "ptuple" and b is not None and b.k == "ptuple":
            items = [y if plain(x).k == "pwild" else x for x, y in zip(a.items, b.items)] if len(a.items) == len(b.items) else a.items
            return Node("ptuple", a.pos, items=items)
        if a.k == "ptuple" and b is None and any(plain(x).k == "pwild" for x in a.items):
            return None
        return a

    # -- the `for` statement --------------------------------------------------------------------------------------------

    def for_loop(self, n):
        it = self.bare(n.it)
        if it.k == "array" and any(self.lends(x) for x in it.items):
            return self.for_places(n, it)
        nested = any(self.is_library(x) and x.name in ("flat_map", "flatten") for x in nodes(it) if x.k == "method")
        if cat(it.ty) == "opt" or nested and breaks(n.body):
            item = self.item_type(it)
            name = self.gather(it, item, "items", "list")
            mine = not is_ref(item) and not self.rust_copy(item)
            s = Seq(item, ("move " if mine else "") + name, f"{name}.len()", None, name, "mine" if mine else "lent")
            return self.walk(s, lambda v: self.bind(n.pat, v) + self.repeated(n.body), n.pat)
        return self.each(it, lambda v: self.bind(n.pat, v) + self.repeated(n.body), n.pat)

    # -- the ends of chains ------------------------------------------------------------------------------------------------

    def is_end(self, n):
        n = self.bare(n)
        if n.k != "method" or not self.is_library(n) or n.name not in ENDS:
            return False
        c = cat(n.e.ty)
        if c == "iter":
            q = self.bare(n.e)
            return not (n.name in ("next", "nth") and q.k == "path")
        return c == "range"

    def built_let(self, s, p):
        """`let x = chain`: the loop fills x itself."""
        n = self.bare(s.init)
        inner = n
        if n.k == "try" and getattr(n, "kind", None) == "result":
            inner = self.bare(n.e)
            if not (inner.k == "method" and inner.name == "collect" and self.is_end(inner)):
                return None
            if self.fails is None or self.differs(short(inner.ty).a[1], self.fails):
                return None
            name = self.let_name(p)
            lines, v = self.collect(inner, name, raising=True)
        else:
            if not self.is_end(n) or n.name in ("next",):
                return None
            name = self.let_name(p)
            lines, v = self.consume(n, name)
        if v.t == name:
            t = p.local.ty
            how = v.how if v.how == "views" else "lent" if is_ref(t) or self.rust_copy(t) else "mine"
            self.hold(p.local, V(name, how, t))
            return lines
        self.pre += lines
        return self.let_bind(p, v, s)

    def built(self, n, mode):
        """A chain as the value of a body."""
        n = self.bare(n)
        if mode == "try" and n.k == "method" and n.name == "collect" and self.is_end(n) and is_adt(n.ty, "Result"):
            lines, v = self.collect(n, None, raising=True)
            return lines + [self.owned(v, move=False)]
        if mode != "own" or not self.is_end(n):
            return None
        lines, v = self.consume(n)
        return lines + [self.owned(v, move=False)]

    def gathered(self, n):
        lines, v = self.collect(n, None, raising=True)
        self.pre += lines
        return v

    def whole_list(self, n):
        """The text of a list if a chain is nothing but its items."""
        s = self.seq(n)
        if s is None or s.text is None or s.head is None or s.kind == "mut":
            return None
        return s

    def consume(self, n, name=None):
        """The end of a chain: lines and the value."""
        n = self.bare(n)
        end = n.name
        t = n.ty
        f = n.args[0] if n.args else None
        if end == "collect":
            return self.collect(n, name)
        if end in ("any", "all"):
            s = self.simple(n.e, f)
            if s is not None:
                seq, names, cond = s
                if self.is_vec_text(seq):
                    return [], V(f"{seq.text}.{end}({{ {names} => {cond} }})", "temp", t)
                return [], V(f"std.slice.{end}({seq.text}, {{ {names} => {cond} }})", "temp", t)
            yes = "true" if end == "any" else "false"
            no = "false" if end == "any" else "true"

            def test(v):
                lines, c = self.apply(f, [v])
                text = brief(self.cond_text(c))
                if end == "all":
                    text = self.negated(text)
                return lines + [f"if {text} {{ break {yes} }}"]
            return self.first(n, test, no, t, name, "bool", "found", "fits")
        if end == "position":
            s = self.simple(n.e, f)
            if s is not None:
                seq, names, cond = s
                if self.is_vec_text(seq):
                    return [], V(f"{seq.text}.find_index({{ {names} => {cond} }})", "temp", t)
                return [], V(f"std.slice.find_index({seq.text}, {{ {names} => {cond} }})", "temp", t)
            a = self.numbered(n.e)
            i = self.fresh("i", "at", "k")
            lines, c = self.apply(f, [a.at(i)])
            got = name or self.fresh("found", "place")
            body = lines + [f"if {brief(self.cond_text(c))} {{ break .Some({i}) }}"]
            return [f"let {got}: Option<u64> = for {i} in 0..{a.count} {braces(body)} else {{ .None }}"], V(got, "lent", t)
        if end in ("find", "rfind"):
            source = n.e
            if end == "rfind":
                source = Node("method", n.pos, e=n.e, name="rev", gen=None, args=[])
                source.ty = n.e.ty
            views = self.can_lend(source, short(t).a[0])
            item = short(t).a[0]

            def test(v):
                w = V(v.t, "lent" if v.how in ("mine", "temp") and v.t is not None and re.fullmatch(r"\w+", v.t) else v.how, v.ty, v.p, v.parts)
                lines, c = self.tested(f, v, w)
                keep = brief(v.t) if views else brief(self.owned(v))
                return lines + [f"if {brief(self.cond_text(c))} {{ break .Some({keep}) }}"]
            kind = f"Option<view {self.ty(item)}>" if views else None
            return self.first(n, test, ".None", t, name, kind, "found", "hit", source=source, wish=self.first_param(f), how="views" if views else "mine")
        if end == "find_map":
            def test(v):
                lines, w = self.apply(f, [v])
                x = self.fresh("hit", "got")
                return lines + [f"if {brief(self.match_text(w, True))} is .Some({x}) {{ break .Some({'move ' if not self.blood_copy(self.payload(t)) else ''}{x}) }}"]
            return self.first(n, test, ".None", t, name, None, "found", "hit", wish=self.first_param(f))
        if end == "count":
            q = self.bare(n.e)
            got = name or self.fresh("count", "total", "n")
            s = self.seq(q)
            if s is not None and s.count is not None:
                return [], V(s.count, "temp", t, 0 if " " in s.count else 20)
            return [f"let {got}: u64 = 0"] + self.each(q, lambda v: [f"{got} += 1"]), V(got, "lent", t)
        if end in ("sum", "product"):
            got = name or self.fresh("sum", "total")
            start = ("0" if end == "sum" else "1") + (".0" if cat(t) == "float" else "")
            op = "+=" if end == "sum" else "*="
            return [f"let {got}: {self.ty(t)} = {start}"] + self.each(n.e, lambda v: [f"{got} {op} {brief(self.paren(self.deref(v), 1))}"]), V(got, "lent", t)
        if end == "fold":
            got = name or self.fresh("acc", "total")
            start = self.ex(n.args[0])
            f = n.args[1]
            at = V(got, "lent" if self.rust_copy(t) else "mine", t)

            def add(v):
                lines, w = self.apply(f, [at, v])
                return lines + [f"{got} = {brief(self.owned(w))}"]
            return [f"let {got}: {self.ty(t)} = {brief(self.owned(start))}"] + self.each(n.e, add, self.first_param(f, 1)), V(got, at.how, t)
        if end in ("min", "max"):
            return self.extreme(n, end, name)
        if end in ("min_by", "max_by", "min_by_key", "max_by_key"):
            s = self.numbered_list(n.e)
            item = short(t).a[0]
            key = self.closure_text(self.callee(f)) if self.callee(f).k == "closure" else brief(self.ex(f).t)
            return [], V(f"{KIT}.{end}({s.text}, {key})", "view", t)
        if end in ("last", "nth", "next"):
            s = self.numbered_list(n.e)
            if end == "nth":
                return [], V(f"{KIT}.at({s.text}, {self.arg(self.ex(f))})", "view", t)
            return [], V(f"{KIT}.{'last' if end == 'last' else 'first'}({s.text})", "view", t)
        if end == "partition":
            a, b = self.fresh("yes", "these"), self.fresh("no", "others")
            item = self.item_type(n.e)
            kind = f"Vec<{self.ty(item)}>"

            def sort(v):
                w = V(v.t, "lent" if v.how in ("mine", "temp") else v.how, v.ty, v.p, v.parts, seen=v.seen)
                lines, c = self.tested(f, v, w)
                keep = brief(self.owned(v))
                return lines + [f"if {brief(self.cond_text(c))} {{ {a}.push({keep}) }} else {{ {b}.push({keep}) }}"]
            two = short(t).a
            return [f"let {a}: {kind} = []", f"let {b}: {kind} = []"] + self.each(n.e, sort, self.first_param(f)), V(None, "temp", t, parts=[V(a, "mine", two[0]), V(b, "mine", two[1])])
        if end == "unzip":
            two = short(t).a
            a, b = self.fresh("left", "these"), self.fresh("right", "those")

            def split(v):
                if v.parts is None:
                    v = self.steady(v, "pair")
                    ts = strip(v.ty).a
                    v = V(None, "temp", v.ty, parts=[self.part(v, "0", ts[0]), self.part(v, "1", ts[1])])
                return [f"{a}.push({brief(self.owned(v.parts[0]))})", f"{b}.push({brief(self.owned(v.parts[1]))})"]
            return [f"let {a}: {self.ty(two[0])} = []", f"let {b}: {self.ty(two[1])} = []"] + self.each(n.e, split), V(None, "temp", t, parts=[V(a, "mine", two[0]), V(b, "mine", two[1])])
        if end == "for_each":
            def act(v):
                lines, w = self.apply(f, [v])
                return lines + ([] if w.t == "()" else [brief(w.t)])
            return self.each(n.e, act, self.first_param(f)), V("()", "temp", UNIT)
        if end == "try_for_each":
            def act(v):
                lines, w = self.apply(f, [v], "try")
                text = brief(self.raised(w))
                return lines + ([] if text == "()" else [text])
            return self.each(n.e, act, self.first_param(f)), V("()", "temp", UNIT)
        raise Stuck(n, f"iterator end {end}")

    def deref(self, v):
        return v

    def is_vec_text(self, s):
        return re.fullmatch(r"[\w.#]+", s.text) is not None and getattr(s, "vec", False)

    def simple(self, n, f):
        """A plain list and a question about its items that fits into one short closure."""
        s = self.seq(n)
        if s is None or s.text is None or s.head is None:
            return None
        q = self.first_param(f)
        if q is not None and q.k not in ("pbind",) and not (q.k == "ptuple"):
            return None
        mark = dict(self.vars), set(self.taken)
        names, v = self.item_names(q if q is not None and q.k == "pbind" else None, s.item, "lent", ("it", "item", "row"))
        lines, c = self.apply(f, [v])
        if lines or c.loose or "\n" in (c.t or "\n") or "?" in re.sub(r'"[^"]*"', "", c.t.replace("??", "")) or width(c.t) > 90:
            self.vars, self.taken = mark
            return None
        return s, names, brief(full(self.text(c)))

    def first(self, n, test, other, t, name, kind, *wishes, source=None, wish=None, how="lent"):
        """`for … { if … { break x } } else { y }` with a name."""
        got = name or self.fresh(*wishes)
        source = source if source is not None else n.e
        wish = wish if wish is not None else (self.first_param(n.args[0]) if n.args else None)
        nested = any(self.is_library(x) and x.name in ("flat_map", "flatten") for x in nodes(source) if x.k == "method")
        if nested or cat(source.ty) == "opt":
            s = self.through_list(self.bare(source))
            loop = self.walk(s, test, wish)
        else:
            old = self.fresh_pre()
            loop = self.each(source, test, wish)
            pre, self.pre = self.pre, old
            self.pre += pre
        if len(loop) != 1 or not loop[0].startswith("for "):
            raise Stuck(n, f"{n.name} over something that is no single loop")
        kind = kind or self.ty(t)
        return [f"let {got}: {kind} = {loop[0]} else {{ {other} }}"], V(got, how, t)

    def can_lend(self, n, item):
        """Whether the items of a chain are places in a list that stays."""
        if not is_ref(item) or self.blood_copy(item) or strip(item).k in ("slice", "tup"):
            return False
        n = self.bare(n)
        while n.k == "method" and self.is_library(n) and n.name in ("filter", "iter", "rev", "skip", "take", "by_ref"):
            n = self.bare(n.e)
        while n.k in ("field", "index", "ref") or n.k == "unary" and n.op == "*":
            n = n.e
        return n.k == "path"

    def extreme(self, n, end, name):
        """min and max of plain values."""
        t = n.ty
        item = short(t).a[0]
        got = name or self.fresh("best", "top")
        sign = ">" if end == "max" else "<"

        def better(v):
            v = V(brief(self.lent(v)), v.how, v.ty, v.p)
            if not re.fullmatch(r"[\w.]+", v.t):
                x = self.fresh("x", "value")
                return [f"let {x} = {v.t}", f"if {got} is .Some(b) && !({x} {sign}{'=' if end == 'max' else ''} b) {{ continue }}", f"{got} = .Some({brief(self.owned(V(x, 'lent', item)))})"]
            return [f"if {got} is .Some(b) && !({v.t} {sign}{'=' if end == 'max' else ''} b) {{ continue }}", f"{got} = .Some({brief(self.owned(V(v.t, 'lent', item)))})"]
        return [f"let {got}: {self.ty(t)} = .None"] + self.each(n.e, better), V(got, "lent" if self.rust_copy(t) else "mine", t)

    def numbered_list(self, n):
        """The chain as a list with a name or place."""
        s = self.seq(n)
        if s is not None and s.text is not None and s.head is not None:
            return s
        return self.through_list(self.bare(n))

    def collect(self, n, name=None, raising=False):
        """Everything a chain gives, in one collection."""
        t = short(n.ty)
        whole = None
        if is_adt(t, "Result"):
            if not raising:
                raise Stuck(n, "a collected Result as a stored value")
            whole, t = "res", short(t.a[0])
        elif is_adt(t, "Option"):
            whole, t = "opt", short(t.a[0])
        c = cat(t)
        kind = self.ty(t)
        got = name or self.fresh("out", "list", "all_of")
        how = "mine"
        if c == "vec":
            put = lambda v: f"{got}.push({brief(self.owned(v))})"
            if t.k == "adt" and t.d.name == "Box":
                kind = self.ty(t.a[0])
            s = self.seq(n.e) if whole is None else None
            if s is not None and s.text is not None and s.head is not None and s.kind != "mut":
                if getattr(s, "fresh", None) is not None:
                    return [f"let {got} = {s.text}"], V(got, how, n.ty)
                if s.kind == "mine":
                    return [f"let {got} = move {s.text}"], V(got, how, n.ty)
                return [f"let {got} = {KIT}.list({s.text})"], V(got, how, n.ty)
        elif c == "str":
            item = self.item_type(n.e)
            if cat(item) == "char":
                put = lambda v: f"{got}.push_char({self.said(brief(self.lent(v)), item)})"
            else:
                put = lambda v: f"{got}.push({brief(self.lent(v))})"
        elif c == "map":
            def put(v):
                if v.parts is not None and v.t is None:
                    return f"{got}.put({brief(self.owned(v.parts[0]))}, {brief(self.owned(v.parts[1]))})"
                return f"{got}.put_pair({brief(self.owned(v))})"
        elif c == "set":
            put = lambda v: f"let _ = {got}.insert({brief(self.owned(v))})"
        else:
            raise Stuck(n, f"collect into {kind}")
        if whole is None:
            return self.pressed(got, kind, self.each(n.e, lambda v: [put(v)])), V(got, how, n.ty)
        if whole == "res":
            keep = getattr(self, "raising", False)
            self.raising = True
            value = short(self.item_type(n.e)).a[0]

            def take(v):
                text = self.raised(v) if v.how in ("fail", "held") or v.loose else None
                if v.how == "never":
                    return [brief(v.t)]
                w = V(text, "temp", value, 16, bare=v.bare, loose=True) if text is not None else self.retyped(v, value) if v.ty is None or not is_adt(v.ty, "Result") else V(f"{v.t}?", "temp", value)
                return [put(w)]
            try:
                lines = self.each(n.e, take)
            finally:
                self.raising = keep
            return self.pressed(got, kind, lines), V(got, how, t)
        flag = self.fresh("complete", "whole")
        value = short(self.item_type(n.e)).a[0]

        def take(v):
            names, x = self.item_names(None, value, "mine" if not self.rust_copy(value) and not is_ref(value) else "lent")
            return [f"let .Some({names}) = {brief(self.match_text(v, True))} else {{ break false }}", put(x)]
        loop = self.each(n.e, take)
        if len(loop) != 1:
            raise Stuck(n, "collect of options over several loops")
        lines = self.pressed(got, kind, []) + [f"let {flag} = {loop[0]} else {{ true }}"]
        return lines, V(f"if {flag} {{ {variant(self.whole_type(n.ty), 'Some')}(move {got}) }} else {{ {self.none(n.ty)} }}", "temp", n.ty, 0, bare=True)


def strip_refs(t):
    t = short(t)
    while t.k == "ref":
        t = short(t.a[0])
    return t


__all__ = ["Chains", "LINE", "word"]
