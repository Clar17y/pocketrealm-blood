"""Calls to Rust's library and its macros, said with Blood's library or the small `realm.carry` module."""

import os, re

from base import NUMS, Stuck, V, braces, brief, cat, full, group, is_param, is_ref, is_unit, notes, peel, plain, quote, variant
from infer import INTS, UNIT, Ty, is_adt, ref, short, show, strip
from spell import ATOMS, KIT, ONCE, ROOT, SLOTS
from syntax import Node

SHOWN = {"str", "int", "bool"}
BYTE_TESTS = {
    "is_ascii_digit": "is_ascii_digit", "is_ascii_hexdigit": "is_ascii_hexdigit", "is_ascii_alphabetic": "is_ascii_alpha",
    "is_ascii_alphanumeric": "is_ascii_alnum", "is_ascii_uppercase": "is_ascii_upper", "is_ascii_lowercase": "is_ascii_lower",
}
SAME_INT = {"saturating_add", "saturating_sub", "saturating_mul", "wrapping_add", "wrapping_sub", "wrapping_mul", "wrapping_neg", "abs",
            "unsigned_abs", "leading_zeros", "trailing_zeros", "rotate_left", "rotate_right"}
CHECKED = {"checked_add", "checked_sub", "checked_mul", "checked_div", "checked_rem", "checked_neg"}
SAME_FLOAT = {"floor", "ceil", "round", "trunc", "fract", "abs", "sqrt", "exp", "ln", "log10", "log2", "sin", "cos", "is_nan", "is_finite",
              "is_infinite", "to_bits", "rem_euclid", "copysign", "signum"}


# An SQL parameter: its text, or nothing for NULL.
ARG = Ty("prim", [], "arg")


class Library:
    # -- arguments -----------------------------------------------------------------

    def a(self, n, i=0):
        """Argument i, to look at."""
        return self.arg(self.ex(n.args[i]))

    def k(self, n, i=0):
        """Argument i, to keep."""
        return brief(self.owned(self.ex(n.args[i])))

    def base(self, v):
        """A receiver in front of a dot."""
        if v.how in ("fail", "view", "views") or v.parts is not None and v.t is None:
            v = V(self.owned(v), "temp", v.ty, 20 if v.how in ("view", "views") else 0)
        return brief(self.paren(v, 20))

    def int_base(self, n, v):
        """A number in front of a dot: a bare literal says its type."""
        s = self.suffixed(n)
        if s is not None:
            return s if not s.startswith("-") else f"({s})"
        if v.bare:
            return f"{KIT}.{self.ty(v.ty)}({brief(v.t)})"
        return self.base(v)

    # -- methods -----------------------------------------------------------------------

    def library_method(self, n):
        name = n.name
        kind = getattr(n, "std", None)
        if n.k == "method" and self.is_end(n):
            lines, v = self.consume(n)
            self.pre += lines
            return v
        c = cat(n.e.ty)
        if kind in ("clone",) or name == "clone" and not n.args:
            return self.clone(n)
        if name in ("to_string", "to_owned", "into", "into_owned", "into_string") and not n.args:
            return self.changed(self.ex(n.e), n.e.ty, n.ty, n)
        if name in ("borrow",) and c != "std RefCell":
            return self.ex(n.e)
        if name in ("try_into", "try_from"):
            return self.fitted(self.ex(n.e), n.e.ty, n.ty, n)
        if name in ("cmp", "partial_cmp"):
            return self.compared(n)
        if name == "to_param":
            return V(self.param(self.ex(n.e), n.e.ty), "temp", n.ty, bare=True)
        if c in SLOTS:
            return self.m_slot(n, name, self.ex(n.e), c in ONCE)
        if name in ("max", "min") and len(n.args) == 1 or name == "clamp":
            return self.bounded(n)
        if name in ("eq", "ne", "lt", "le", "gt", "ge") and len(n.args) == 1:
            op = {"eq": "==", "ne": "!=", "lt": "<", "le": "<=", "gt": ">", "ge": ">="}[name]
            if c == "iter":
                # Two walks are equal if their lists are.
                a, b = [self.gather(x, self.item_type(x), "items", "list") for x in (n.e, n.args[0])]
                return V(f"{a} {op} {b}", "temp", n.ty, 3)
            return self.x_binary_of(op, n)
        if c == "opt":
            return self.m_opt(n, name)
        if c == "res":
            return self.m_res(n, name)
        if c in ("iter", "range"):
            return self.m_iter(n, name)
        f = getattr(self, "m_" + c.replace(" ", "_"), None)
        if f is None:
            if c == "own" and strip(n.e.ty).d.mod.pkg.name in ("postgres", "crypto"):
                v = self.ex(n.e)
                args = [self.argument(a, t) for a, t in zip(n.args, n.params)]
                v = self.outcome(f"{self.base(v)}.{name}({', '.join(args)})", n.ty)
                t = short(n.ty) if v.how != "fail" else short(self.result_of(n.ty)[0])
                if is_adt(t, "Option") and is_ref(t.a[0]):
                    # A part of what is asked, not a copy of it.
                    if v.how == "fail":
                        v.seen = True
                    else:
                        v.how = "view"
                return v
            raise Stuck(n, f"method {c}.{name}")
        return f(n, name, self.ex(n.e))

    def x_binary_of(self, op, n):
        b = Node("binary", n.pos, op=op, l=n.e, r=n.args[0])
        b.ty = n.ty
        return self.x_binary(b)

    def clone(self, n):
        v = self.ex(n.e)
        t = n.ty
        if v.how in ("temp",) or v.parts is not None and v.t is None:
            return V(self.text(v), "temp", t, v.p, bare=v.bare)
        if v.how in ("view", "views", "fail"):
            return V(self.owned(v), "temp", t, 20)
        return V(self.copied(v), "temp", t, 20 if not self.blood_copy(t) else v.p)

    def changed(self, v, a, b, n):
        """`to_string`, `into` and their like."""
        x, y = cat(a), cat(b)
        sa, sb = strip(a), strip(b)
        if sa.k == "dyn" and sa.a:
            # Whoever called has turned it into the wanted type.
            return V(v.t, v.how, b, v.p, v.parts, v.bare, v.loose, v.seen)
        if x == "vec" and y == "deque":
            return V(f"{KIT}.queue({brief(self.owned(v))})", "temp", b)
        if y == "str":
            if x == "str":
                return V(v.t, v.how, b, v.p, None, v.bare, v.loose, v.seen)
            return V(self.shown(v, a, n), "temp", b)
        if x == "int" and y in ("int", "float"):
            return self.cast(v, b)
        if x == "bool" and y == "int":
            return self.cast(v, b)
        if y == "opt" and (x != "opt"):
            return V(variant(self.whole_type(b), "Some") + f"({brief(self.owned(v))})", "temp", b, bare=True)
        if y == x and (sa.k != "adt" or sa.d is sb.d):
            return V(v.t, v.how, b, v.p, v.parts, v.bare, v.loose, v.seen)
        if y == "own" and sb.d.name == "Json":
            return self.to_json(v, a, b)
        if y == "own":
            return self.own_from(v, a, b, n)
        raise Stuck(n, f"{show(a)} into {show(b)}")

    def own_from(self, v, a, b, n):
        """A `From` of Rattle's own."""
        d = strip(b).d
        if strip(a).k == "adt" and strip(a).d.name == "Trouble" and v.t is not None and v.t.startswith(f"\ue000{self.name(strip(a).d)}\ue001"):
            # A new one, not one that came from a failed call.
            return V(variant(self.path_of(b), "Db") + f"({brief(v.t)})", "temp", b, bare=True)
        if strip(a).k == "adt" and self.error(a) == self.error(b):
            # Two names for one type in Blood.
            return V(v.t, v.how, b, v.p, v.parts, v.bare, v.loose, v.seen)
        for m in {d.mod, getattr(strip(a).d, "mod", None)} - {None}:
            for imp in m.impls:
                if imp.trait is None or imp.trait.segs[-1][0] != "From" or getattr(imp, "me_ty", None) is None:
                    continue
                if strip(imp.me_ty).d is not d:
                    continue
                f = next(i for i in imp.items if i.k == "fn")
                t = f.param_tys[0]
                if cat(t) == cat(a) and (strip(t).k != "adt" or strip(t).d is strip(a).d):
                    name = f"{self.path_of(b)}.{self.from_name(a)}"
                    self.call(name)
                    return V(f"{name}({brief(self.owned(v))})", "temp", b)
        raise Stuck(n, f"{show(a)} into {show(b)}")

    def from_name(self, t):
        """The name of a conversion from this type."""
        return f"from_{cat(t) if cat(t) != 'own' else strip(t).d.name.lower()}"

    def to_json(self, v, a, b):
        j = self.path_of(b)
        x = cat(a)
        head = lambda name, inner: V(variant(j, name) + f"({brief(inner)})", "temp", b, bare=True)
        if x == "str":
            return head("Text", self.owned(v))
        if x == "bool":
            return head("Flag", self.owned(v))
        if x == "float":
            return head("Number", self.owned(v))
        if x == "int":
            return head("Number", self.owned(self.cast(v, Ty("prim", [], "f64"))))
        if x == "own" and strip(a).d is strip(b).d:
            return V(v.t, v.how, b, v.p, None, v.bare, v.loose, v.seen)
        if x == "vec":
            el = strip(a).a[0]
            if cat(el) == "own" and strip(el).d is strip(b).d:
                return head("List", self.owned(v))
            text = self.whole(v)
            if text.startswith("Vec.filled("):
                text = f"Vec.filled<{self.ty(el)}>" + text.removeprefix("Vec.filled")
            return head("List", f"{j}.list_of_{self.short_name(el)}({text})")
        if x == "opt":
            el = short(strip(a)).a[0]
            if v.how == "temp" and brief(v.t) == ".None":
                return V(variant(j, "Null"), "temp", b, bare=True)
            if cat(el) == "own" and strip(el).d is strip(b).d and v.parts is None and v.how != "fail":
                return V(f"{full(self.paren(V(self.owned(v), 'temp', a, v.p if v.how == 'temp' else 20), 1))} ?? {variant(j, 'Null')}", "temp", b, 0)
            lines = self.opt_value(v, lambda w: self.kept(self.to_json(w, el, b)), lambda: [variant(j, "Null")])
            return self.opt_text(lines, b)
        raise Stuck(None, f"{show(a)} as Json")

    def json_of(self, x, j):
        """An expression as Json. An Option that is only turned into another one first takes one question, not two."""
        q = self.bare(x)
        if cat(x.ty) == "opt" and self.is_library(q) and cat(q.e.ty) == "opt" and q.name in ("map", "filter", "and_then"):
            lines = self.opt_case(q, lambda w: self.kept(self.to_json(w, self.payload(x.ty), j)), lambda: [variant(self.path_of(j), "Null")])
            return self.opt_text(lines, j)
        return self.to_json(self.ex(x), x.ty, j)

    def short_name(self, t):
        c = cat(t)
        if c == "int" and strip(t).d in ("u64", "i64", "usize", "isize"):
            return "large"
        return {"str": "text", "int": "whole", "float": "number", "bool": "flag"}.get(c, c)

    def shown(self, v, t, n=None, how=""):
        """A value as text, as Rust writes it."""
        c = cat(t)
        if strip(t).k == "prim" and strip(t).d == "u128" and how == "":
            return f"{self.base(v)}.text()"
        if how == "" or how == "?" and c in ("int", "bool"):
            if c == "str":
                return self.lent(v)
            if c in ("int", "bool"):
                if v.bare and re.fullmatch(r"\d+", v.t):
                    return quote(v.t)
                return f'"{self.hole(v)}"'
            if c == "float":
                return f"{KIT}.number({brief(self.lent(v))})"
            if c == "char":
                return f"{KIT}.letter({brief(self.lent(v))})"
        m = re.fullmatch(r"0(\d+)", how)
        if m and c == "int":
            return f"{KIT}.padded({brief(self.owned(self.cast(v, Ty('prim', [], 'u64'))))}, {int(m.group(1))})"
        m = re.fullmatch(r"0(\d+)([xX])", how)
        if m and c == "int":
            f = "fmt_hex_u64" + ("_upper" if m.group(2) == "X" else "")
            return f"std.text.{f}({brief(self.owned(self.cast(v, Ty('prim', [], 'u64'))))}, {int(m.group(1))})"
        if how in ("x", "X") and c == "int":
            f = "fmt_hex_u64" + ("_upper" if how == "X" else "")
            return f"std.text.{f}({brief(self.owned(self.cast(v, Ty('prim', [], 'u64'))))}, 1)"
        m = re.fullmatch(r"\.(\d+)", how)
        if m and c == "float":
            return f"{KIT}.fixed({brief(self.lent(v))}, {m.group(1)})"
        raise Stuck(n, f"{show(t)} as text with {how!r}")

    def hole(self, v):
        if v.bare and v.p == 0 and v.how == "temp" and cat(v.ty) == "int":
            return "${" + self.said(full(v.t), v.ty) + "}"
        t = brief(self.lent(v))
        return f"${t}" if re.fullmatch(r"[a-z_][A-Za-z0-9_]*", t) else "${" + full(self.lent(v)) + "}"

    def fitted(self, v, a, b, n):
        """`try_into`: a number of another type, if it fits."""
        s = short(b)
        x, y = strip(a), strip(s.a[0]) if is_adt(s, "Result") else None
        if y is not None and x.k == "prim" and y.k == "prim" and x.d in INTS and y.d in INTS:
            p, q = NUMS.get(x.d, x.d), NUMS.get(y.d, y.d)
            return V(f"{KIT}.{p}_to_{q}({brief(self.lent(v))})", "fail", b, 20)
        if y is not None and y.k == "array" and cat(a) == "vec":
            if strip(x.a[0]).d != "u8":
                return V(f"{KIT}.exactly({brief(self.owned(v))}, {y.d})", "fail", b, 20)
            return V(f"{KIT}.bytes_{y.d}({self.any_list(brief(self.lent(v)), y.a[0])})", "fail", b, 20)
        raise Stuck(n, f"{show(a)} try_into {show(b)}")

    def compared(self, n):
        c = cat(n.e.ty)
        if c == "iter":
            a, b = (self.gather(x, self.item_type(x), "items", "list") for x in (n.e, n.args[0]))
            return V(f"std.slice.cmp({a}, {b})", "temp", n.ty)
        a, b = self.ex(n.e), self.ex(n.args[0])
        if c == "vec":
            t = f"std.slice.cmp({self.whole(a)}, {self.whole(b)})"
        elif c in ("tuple", "opt", "own"):
            raise Stuck(n, f"order of {c}")
        else:
            if a.bare and c == "int" and peel(n.e).k in ("if", "match"):
                a = V(self.said(a.t, a.ty), "temp", a.ty, a.p)
            t = f"{self.int_base(n.e, a) if c == 'int' else self.base(a)}.cmp({brief(self.lent(b))})"
        if n.name == "partial_cmp":
            t = variant("Option<Ordering>", "Some") + f"({t})"
        return V(t, "temp", n.ty, bare=n.name == "partial_cmp")

    def bounded(self, n):
        """max, min and clamp."""
        c = cat(n.e.ty)
        a = self.ex(n.e)
        rest = [self.ex(x) for x in n.args]
        if c == "float":
            if n.name == "clamp":
                return V(f"{self.float_base(n.e, a)}.clamp({brief(self.lent(rest[0]))}, {brief(self.lent(rest[1]))})", "temp", n.ty)
            return V(f"{self.float_base(n.e, a)}.{n.name}({brief(self.lent(rest[0]))})", "temp", n.ty)
        if c in ("int", "str"):
            args = [brief(self.owned(x)) for x in [a] + rest]
            if all(x.bare for x in [a] + rest) or a.bare:
                args[0] = self.int_base(n.e, a)
            return V(f"std.num.{n.name}({', '.join(args)})", "temp", n.ty)
        raise Stuck(n, f"{c}.{n.name}")

    def float_base(self, n, v):
        s = self.suffixed(n)
        if s is not None:
            return f"({s})" if s.startswith("-") else s
        if v.bare:
            return f"{KIT}.f64({brief(v.t)})"
        return self.base(v)

    # -- numbers ---------------------------------------------------------------------------

    def m_int(self, n, name, v):
        t = n.ty
        b = self.int_base(n.e, v)
        kind = strip(n.e.ty).d
        kind = NUMS.get(kind, kind)
        if name in CHECKED:
            return V(f"{b}.{name}({', '.join(self.a(n, i) for i in range(len(n.args)))})", "fail", t, 20)
        if name in SAME_INT and not (kind in ("u8", "i8", "u16", "i16") and name.startswith("saturating")):
            return V(f"{b}.{name}({', '.join(self.a(n, i) for i in range(len(n.args)))})", "temp", t)
        if kind == "u8" and name in BYTE_TESTS:
            return V(f"std.text.{BYTE_TESTS[name]}({brief(self.lent(v))})", "temp", t)
        if kind == "u8" and name in ("to_ascii_lowercase", "to_ascii_uppercase"):
            return V(f"std.text.ascii_{name[9:14]}({brief(self.lent(v))})", "temp", t)
        args = ", ".join([b if v.bare else brief(self.lent(v))] + [self.a(n, i) for i in range(len(n.args))])
        if name in ("saturating_add", "saturating_sub", "saturating_mul", "saturating_neg", "div_euclid", "rem_euclid", "div_ceil", "abs_diff", "pow",
                    "signum", "to_be_bytes", "to_le_bytes", "is_multiple_of", "count_ones", "wrapping_shl", "wrapping_shr"):
            return V(f"{KIT}.{name}_{kind}({args})", "temp", t)
        if name == "is_ascii_whitespace":
            return V(f"{KIT}.is_ascii_space({args})", "temp", t)
        if name in ("is_ascii", "is_ascii_punctuation", "is_ascii_graphic", "is_ascii_control"):
            return V(f"{KIT}.{name}({args})", "temp", t)
        raise Stuck(n, f"{kind}.{name}")

    def m_float(self, n, name, v):
        t = n.ty
        b = self.float_base(n.e, v)
        if name in SAME_FLOAT:
            return V(f"{b}.{name}({', '.join(self.a(n, i) for i in range(len(n.args)))})", "temp", t)
        if name == "mul_add":
            return V(f"std.f64.fma({brief(self.lent(v))}, {self.a(n)}, {self.a(n, 1)})", "temp", t)
        if name == "powf":
            return V(f"{b}.pow({self.a(n)})", "temp", t)
        if name == "powi":
            return V(f"{KIT}.powi({brief(self.lent(v))}, {self.a(n)})", "temp", t)
        if name == "total_cmp":
            return V(f"{KIT}.total_cmp({brief(self.lent(v))}, {self.a(n)})", "temp", t)
        if name == "get":
            return V(f"{KIT}.whole_number({brief(self.lent(v))})", "temp", t)
        if name in ("is_sign_negative", "is_sign_positive"):
            return V(f"{KIT}.{name}({brief(self.lent(v))})", "temp", t)
        raise Stuck(n, f"f64.{name}")

    def m_bool(self, n, name, v):
        t = n.ty
        if name in ("then", "then_some"):
            if name == "then":
                lines, w = self.apply(n.args[0], [])
            else:
                lines, w = [], self.ex(n.args[0])
            cond = brief(self.cond_text(v))
            yes = lines + self.some(w)
            return V(f"if {cond} {braces(yes, 60)} else {{ {self.none(t)} }}", "temp", t, 0, bare=True)
        if name == "not":
            return V("!" + self.paren(v, 15), "temp", t, 15)
        raise Stuck(n, f"bool.{name}")

    def m_char(self, n, name, v):
        x = brief(self.lent(v))
        if v.bare:
            x = f"{KIT}.char({x})"
        t = n.ty
        if name in ("is_whitespace", "is_alphanumeric", "is_alphabetic"):
            return V(f"std.text.{name}({x})", "temp", t)
        if name.startswith("is_ascii") or name in ("is_control", "is_numeric", "to_ascii_lowercase", "to_ascii_uppercase", "len_utf8", "len_utf16", "is_uppercase", "is_lowercase"):
            return V(f"{KIT}.char_{name}({x})", "temp", t)
        if name == "to_digit":
            return V(f"{KIT}.digit({x}, {self.a(n)})", "temp", t)
        raise Stuck(n, f"char.{name}")

    # -- text ---------------------------------------------------------------------------------

    def needle(self, a):
        """What a text is searched for, as text. None for a test of characters."""
        a = peel(a)
        if a.k == "char":
            return quote(a.value if isinstance(a.value, str) else chr(a.value))
        c = cat(a.ty)
        if c == "str":
            return self.arg(self.ex(a))
        if c == "char":
            return f"{KIT}.letter({self.arg(self.ex(a))})"
        return None

    def char_test(self, a):
        """A test of characters as a closure."""
        q = self.callee(a)
        if q.k == "closure":
            return self.closure_text(q)
        if cat(q.ty) == "vec":
            q = peel(q)
            if q.k == "array":
                return "{ c => " + " || ".join(f"c == {brief(self.ex(x).t)}" for x in q.items) + " }"
        if q.k == "path":
            char = Ty("prim", [], "char")
            lines, v = self.apply(q, [V("c", "lent", char)])
            if not lines:
                return "{ c => " + brief(self.text(v)) + " }"
        raise Stuck(a, "a test of characters")

    def m_str(self, n, name, v):
        t = n.ty
        s = brief(self.lent(v))
        b = self.base(v)
        if name in ("as_str", "as_ref", "borrow", "into_boxed_str"):
            return V(v.t, "lent" if v.how == "mine" else v.how, t, v.p, None, v.bare, v.loose, v.seen)
        if name == "len":
            return V(f"{b}.len()", "temp", t)
        if name == "is_empty":
            return V(f"{b}.is_empty()", "temp", t)
        if name == "as_bytes":
            return V(f"{KIT}.bytes({s})", "lent", t)
        if name == "into_bytes":
            return V(f"std.bytes.of_str({s})", "temp", t)
        if name in ("starts_with", "ends_with", "contains"):
            p = self.needle(n.args[0])
            if p is not None:
                return V(f"{b}.{name}({p})", "temp", t)
            where = {"contains": "any_char", "starts_with": "first_char", "ends_with": "last_char"}[name]
            return V(f"{KIT}.{where}({s}, {self.char_test(n.args[0])})", "temp", t)
        if name in ("strip_prefix", "strip_suffix"):
            return V(f"{b}.{name}({self.must(n, self.needle(n.args[0]))})", "fail", t, 20)
        if name in ("find", "rfind"):
            p = self.needle(n.args[0])
            if p is not None:
                return V(f"{b}.{name}({p})", "fail", t, 20)
            return V(f"{KIT}.{name}_char({s}, {self.char_test(n.args[0])})", "temp", t)
        if name in ("split_once", "rsplit_once"):
            return V(f"{KIT}.{name}({s}, {self.must(n, self.needle(n.args[0]))})", "temp", t)
        if name == "split_at":
            i = self.steady(self.ex(n.args[0]), "at", "cut")
            two = strip(t).a
            w = self.steady(v, "text", "whole")
            return V(None, "temp", t, parts=[V(f"{brief(w.t)}[..{brief(i.t)}]", "lent", two[0]), V(f"{brief(w.t)}[{brief(i.t)}..]", "lent", two[1])])
        if name == "parse":
            kind = strip(short(t).a[0])
            if kind.k != "prim":
                raise Stuck(n, f"parse into {show(kind)}")
            return V(f"{KIT}.parse_{NUMS.get(kind.d, kind.d)}({s})", "fail", t, 20)
        if name in ("trim", "trim_start", "trim_end"):
            return V(f"{KIT}.{name}({s})", "temp", t)
        if name in ("trim_matches", "trim_start_matches", "trim_end_matches"):
            p = self.needle(n.args[0])
            if p is None:
                return V(f"{KIT}.{name}({s}, {self.char_test(n.args[0])})", "temp", t)
            return V(f"{KIT}.{name.replace('matches', 'text')}({s}, {p})", "temp", t)
        if name == "replace":
            p = self.needle(n.args[0])
            if p is None:
                return V(f"{KIT}.replace_chars({s}, {self.char_test(n.args[0])}, {self.a(n, 1)})", "temp", t)
            # The new text of a view counts as a part of it.
            own = brief(self.owned(v)) if v.seen is True and v.how == "lent" else b
            return V(f"{own}.replace({p}, {self.a(n, 1)})", "temp", t)
        if name == "replacen":
            return V(f"{KIT}.replacen({s}, {self.must(n, self.needle(n.args[0]))}, {self.a(n, 1)}, {self.a(n, 2)})", "temp", t)
        if name == "repeat":
            return V(f"std.text.repeat({s}, {self.a(n)})", "temp", t)
        if name in ("to_lowercase", "to_uppercase"):
            return V(f"{KIT}.{name[3:8]}({s})", "temp", t)
        if name in ("to_ascii_lowercase", "to_ascii_uppercase"):
            return V(f"std.text.ascii_{name[9:14]}_str({s})", "temp", t)
        if name == "eq_ignore_ascii_case":
            return V(f"{b}.eq_ignore_ascii_case({self.a(n)})", "temp", t)
        if name in ("is_ascii", "is_char_boundary"):
            return V(f"{b}.{name}({', '.join(self.a(n, i) for i in range(len(n.args)))})", "temp", t)
        if name == "get":
            i = self.bare(peel(n.args[0]))
            if i.k != "range":
                raise Stuck(n, "str.get of no range")
            lo = self.arg(self.ex(i.lo)) if i.lo is not None else "0"
            hi = self.arg(self.ex(i.hi)) + (" + 1" if i.closed else "") if i.hi is not None else f"{b}.len()"
            return V(f"{b}.get_view({lo}, {hi})", "view", t)
        if name == "push_str":
            return V(f"{b}.push({self.a(n)})", "temp", UNIT)
        if name == "push":
            c = peel(n.args[0])
            if c.k == "char":
                return V(f"{b}.push({quote(c.value if isinstance(c.value, str) else chr(c.value))})", "temp", UNIT)
            return V(f"{b}.push_char({self.said(self.a(n), c.ty) if c.k in ('if', 'match') else self.a(n)})", "temp", UNIT)
        if name == "write_str":
            return V(f"{b}.push({self.a(n)})", "temp", UNIT)
        if name == "clear":
            return V(f"{b}.clear()", "temp", UNIT)
        if name in ("truncate", "pop", "insert", "insert_str", "remove"):
            return V(f"{KIT}.text_{name}(mut {b}{''.join(', ' + self.a(n, i) for i in range(len(n.args)))})", "temp", t)
        if name in ("reserve", "shrink_to_fit"):
            return V("()", "temp", UNIT)
        if name == "extend":
            self.pre += self.each(n.args[0], lambda x: [f"{b}.push_char({self.said(brief(self.lent(x)), x.ty)})" if cat(x.ty) == "char" else f"{b}.push({brief(self.lent(x))})"])
            return V("()", "temp", UNIT)
        if name in ("chars", "bytes", "split", "lines", "matches", "char_indices", "split_whitespace", "rsplit", "splitn", "encode_utf16", "split_ascii_whitespace"):
            return self.iterator(n)
        raise Stuck(n, f"str.{name}")

    def must(self, n, x):
        if x is None:
            raise Stuck(n, f"{n.name} with a test")
        return x

    # -- lists ------------------------------------------------------------------------------------

    def m_vec(self, n, name, v):
        t = n.ty
        s = self.whole(v)
        b = self.base(v)
        vec = self.is_vec(v) if v.ty is not None else False
        if name in ("as_slice", "as_mut_slice", "as_ref", "into_boxed_slice", "into_vec", "as_mut"):
            return V(v.t, v.how, t, v.p, None, v.bare, v.loose, v.seen)
        if name == "len":
            if v.how == "temp" and v.bare:
                raise Stuck(n, "length of a fresh list")
            return V(f"{b}.len()", "temp", t)
        if name == "is_empty":
            return V(f"{b}.is_empty()", "temp", t)
        if name == "push":
            if is_param(strip(n.e.ty).a[0]):
                return V(f"{b}.push({brief(self.param(self.ex(n.args[0]), n.args[0].ty))})", "temp", UNIT)
            return V(f"{b}.push({self.k(n)})", "temp", UNIT)
        if name in ("first", "last"):
            return V(f"{KIT}.{name}({s})", "view", t)
        if name == "get":
            i = self.bare(peel(n.args[0]))
            if i.k == "range":
                lo = self.arg(self.ex(i.lo)) if i.lo is not None else "0"
                hi = self.arg(self.ex(i.hi)) + (" + 1" if i.closed else "") if i.hi is not None else f"{b}.len()"
                return V(f"{KIT}.between({s}, {lo}, {hi})", "temp", t)
            return V(f"{b}.get_view({self.a(n)})" if vec else f"{KIT}.at({s}, {self.a(n)})", "view", t)
        if name == "contains":
            return V(f"{b}.contains({self.a(n)})" if vec else f"{KIT}.contains({s}, {self.a(n)})", "temp", t)
        if name == "to_vec":
            if v.how == "temp" and (v.bare or v.t.startswith(f"{KIT}.sure(")):
                return V(v.t, "temp", t, v.p, bare=v.bare)
            return V(f"{KIT}.list({s})" if not vec else f"{b}.clone()", "temp", t)
        if name in ("extend_from_slice", "extend"):
            q = self.bare(n.args[0])
            whole = self.whole_list(q)
            if whole is not None:
                if whole.kind == "mine" or whole.head.startswith("move"):
                    return V(f"{b}.append_move(move {whole.text})" if not hasattr(whole, "fresh") else f"{b}.append_move({whole.text})", "temp", UNIT)
                return V(f"{KIT}.extend(mut {b}, {whole.text})", "temp", UNIT)
            self.pre += self.each(q, lambda x: [f"{b}.push({brief(self.owned(x))})"])
            return V("()", "temp", UNIT)
        if name == "append":
            other = brief(self.ex(n.args[0]).t)
            return V(f"{KIT}.append(mut {b}, mut {other})", "temp", UNIT)
        if name == "join":
            if vec:
                return V(f"std.text.join({brief(self.lent(v))}, {self.a(n)})", "temp", t)
            return V(f"std.text.join({KIT}.list({s}), {self.a(n)})", "temp", t)
        if name == "concat":
            return V(f"{KIT}.concat({s})", "temp", t)
        if name == "repeat":
            return V(f"{KIT}.repeat({s}, {self.a(n, 0)})", "temp", t)
        if name in ("clear", "truncate", "reverse", "swap", "sort_unstable", "sort", "dedup"):
            args = ", ".join(self.a(n, i) for i in range(len(n.args)))
            if vec:
                return V(f"{b}.{name}({args})", "temp", UNIT)
            if name in ("swap", "sort", "sort_unstable"):
                return V(f"std.slice.{name}(mut {b}{', ' + args if args else ''})", "temp", UNIT)
            raise Stuck(n, f"{name} of a slice")
        if name in ("sort_by", "sort_unstable_by", "sort_by_key", "sort_unstable_by_key"):
            f = self.callee(n.args[0])
            key = "sort_by_key" if name.endswith("key") else "sort_by"
            if key == "sort_by_key":
                if f.k != "closure":
                    raise Stuck(n, "an order by name")
                return self.sorted_by_key(n, f, b, vec)
            if f.k == "closure":
                text = self.closure_text(f)
            else:
                item = ref(strip(n.e.ty).a[0])
                x, y = self.fresh("a", "left"), self.fresh("b", "right")
                lines, w = self.apply(f, [V(x, "lent", item), V(y, "lent", item)])
                text = f"{{ {x}, {y} => {brief(self.text(self.scoped(lines, w)))} }}"
            if vec:
                return V(f"{b}.{key}({text})", "temp", UNIT)
            return V(f"std.slice.{key}(mut {b}, {text})", "temp", UNIT)
        if name == "retain":
            f = self.callee(n.args[0])
            return V(f"{b}.retain({self.closure_text(f)})", "temp", UNIT)
        if name in ("insert", "remove", "swap_remove"):
            if name == "insert":
                return V(f"{KIT}.insert(mut {b}, {self.a(n)}, {self.k(n, 1)})", "temp", UNIT)
            return V(f"{KIT}.{name}(mut {b}, {self.a(n)})", "temp", t)
        if name == "pop":
            return V(f"{b}.try_pop()", "temp", t)
        if name in ("resize", "resize_with_copies"):
            return V(f"{KIT}.resize(mut {b}, {self.a(n)}, {self.k(n, 1)})", "temp", UNIT)
        if name in ("binary_search", "binary_search_by", "binary_search_by_key"):
            args = [self.a(n)] if name == "binary_search" else [self.closure_text(self.callee(n.args[0]))] if name == "binary_search_by" else [self.a(n), self.closure_text(self.callee(n.args[1]))]
            return V(f"{KIT}.{name}({s}, {', '.join(args)})", "fail", t, 20)
        if name == "partition_point":
            return V(f"std.slice.partition_point({s}, {self.closure_text(self.callee(n.args[0]))})", "temp", t)
        if name == "split_at":
            i = self.steady(self.ex(n.args[0]), "at", "cut")
            w = self.steady(v, "list", "whole")
            two = strip(t).a
            x = brief(w.t)
            return V(None, "temp", t, parts=[V(f"{x}[..{brief(i.t)}]", "lent", two[0]), V(f"{x}[{brief(i.t)}..]", "lent", two[1])])
        if name == "split_at_mut":
            i = self.steady(self.ex(n.args[0]), "at", "cut")
            two = strip(t).a
            return V(None, "temp", t, parts=[V(f"{b}[..{brief(i.t)}]", "mut", two[0]), V(f"{b}[{brief(i.t)}..]", "mut", two[1])])
        if name in ("split_first", "split_last"):
            return V(f"{KIT}.{name}({s})", name, t)
        if name in ("starts_with", "ends_with"):
            return V(f"{KIT}.list_{name}({s}, {self.a(n)})", "temp", t)
        if name in ("strip_prefix", "strip_suffix"):
            return V(f"{KIT}.list_{name}({s}, {self.a(n)})", "temp", t)
        if name in ("fill", "copy_from_slice", "clone_from_slice"):
            if name == "fill":
                return V(f"std.slice.fill(mut {b}, {self.a(n)})", "temp", UNIT)
            return V(f"{KIT}.copy_in(mut {b}, {self.a(n)})", "temp", UNIT)
        if name in ("reserve", "shrink_to_fit"):
            return V("()", "temp", UNIT)
        if name in ("iter", "into_iter", "iter_mut", "windows", "chunks", "chunks_exact"):
            return self.iterator(n)
        if name == "drain":
            i = self.bare(peel(n.args[0]))
            if i.k == "range" and i.lo is None and i.hi is None:
                return V(f"std.mem.take(mut {b})", "temp", t)
            if i.k == "range" and i.lo is None:
                return V(f"{KIT}.drain_front(mut {b}, {self.arg(self.ex(i.hi))})", "temp", t)
        if name == "split_off":
            return V(f"{KIT}.split_off(mut {b}, {self.a(n)})", "temp", t)
        if name == "map" and strip(n.e.ty).k == "array":
            return self.array_map(n, v)
        if name in ("write_all",):
            return V(f"{KIT}.extend(mut {b}, {self.a(n)})", "temp", UNIT)
        if name == "eq_ignore_ascii_case":
            return V(f"{KIT}.same_letters({s}, {self.a(n)})", "temp", t)
        raise Stuck(n, f"list.{name}")

    def array_map(self, n, v):
        count = self.size(n.e.ty)
        if not isinstance(count, int) or count > 12:
            raise Stuck(n, "map over a long array")
        w = self.steady(v, "each", "all_of")
        out = []
        for i in range(count):
            lines, x = self.apply(n.args[0], [V(f"{brief(w.t)}[{i}]", "lent", strip(n.e.ty).a[0])])
            out.append(brief(self.owned(self.scoped(lines, x))))
        return V("[" + ", ".join(out) + "]", "temp", n.ty, bare=True)

    def sorted_by_key(self, n, f, b, vec):
        """Sorting by a key. Keys turned around and pairs of keys become an order of their own."""
        item = short(f.ty).a[0]
        sides = []
        for name in ("a", "b"):
            x = self.fresh(name, name + "_", name + "x")
            lines, k = self.apply(f, [V(x, "lent", item)])
            if lines:
                raise Stuck(n, "a key with lines")
            sides.append((x, k))
        (x, k), (y, m) = sides
        text = self.key_order(k, m, short(f.ty).a[-1])
        body = f"{{ {x}, {y} => {text} }}"
        if vec:
            return V(f"{b}.sort_by({body})", "temp", UNIT)
        return V(f"std.slice.sort_by(mut {b}, {body})", "temp", UNIT)

    def key_order(self, k, m, t):
        t = strip(t)
        if k.parts is not None and k.t is None:
            each = [self.key_order(a, b, s) for a, b, s in zip(k.parts, m.parts, t.a)]
            return each[0] + "".join(f".then({x})" for x in each[1:])
        if t.k == "adt" and t.d.name == "Reverse":
            return f"{self.base(m)}.cmp({brief(self.lent(k))})".replace("\ue100", "")
        if k.bare and cat(t) == "int" and re.match(r"(match|if) ", k.t):
            k = V(self.said(k.t, t), "temp", t, k.p)
        return f"{self.base(k)}.cmp({brief(self.lent(m))})"

    def iterator(self, n):
        """An iterator that is kept: a list with a place in it."""
        item = self.item_type(n)
        name = self.gather(n, item, "items", "list")
        return V(f"{KIT}.walk(move {name})", "temp", n.ty)

    def m_iter(self, n, name):
        q = self.bare(n.e)
        while q.k == "ref" or q.k == "unary" and q.op == "*":
            q = q.e
        if q.k == "path" and getattr(q, "local", None) is not None:
            v = self.ex(q)
            if name in ("next", "peek", "next_back"):
                return V(f"{self.base(v)}.{name}()", "view" if name == "peek" else "temp", n.ty)
            if name == "next_if":
                return V(f"{self.base(v)}.next_if({self.closure_text(self.callee(n.args[0]))})", "temp", n.ty)
            if name in ("by_ref",):
                return v
            if name in ("as_str",):
                return V(f"{self.base(v)}.left_text()", "temp", n.ty)
        if name == "contains" and q.k == "range":
            x = self.steady(self.ex(n.args[0]), "x", "value")
            out = []
            if q.lo is not None:
                out.append(f"{brief(self.paren(x, 4))} >= {brief(self.paren(self.ex(q.lo), 4))}")
            if q.hi is not None:
                out.append(f"{brief(self.paren(x, 4))} {'<=' if q.closed else '<'} {brief(self.paren(self.ex(q.hi), 4))}")
            return V(" && ".join(out), "temp", n.ty, 2 if len(out) > 1 else 3)
        if name == "len" or name == "count":
            s = self.numbered(n.e)
            return V(s.count, "temp", n.ty, 0 if " " in s.count else 20)
        return self.iterator(n)

    # -- maps and sets ---------------------------------------------------------------------------------------

    def m_map(self, n, name, v):
        t = n.ty
        if v.how in ("temp", "fail") and name in ("insert", "remove", "pop_first", "pop_last", "clear", "retain", "extend"):
            v = self.named(self.owned(v), v.ty if v.how == "temp" else self.result_of(v.ty)[0], "found", "all_of")
        b = self.base(v)
        if name == "get":
            return V(f"{b}.get({self.a(n)})", "view", t)
        if name == "contains_key":
            return V(f"{b}.has({self.a(n)})", "temp", t)
        if name == "insert":
            return V(f"{b}.insert({self.k(n)}, {self.k(n, 1)})", "temp", t)
        if name in ("remove", "pop_first", "pop_last"):
            return V(f"{b}.{name}({', '.join(self.a(n, i) for i in range(len(n.args)))})", "temp", t)
        if name in ("len", "is_empty"):
            return V(f"{b}.keys.{name}()", "temp", t)
        if name == "clear":
            return V(f"{b}.clear()", "temp", UNIT)
        if name == "entry":
            return V(f"{b}\ue200{self.k(n)}", "entry", t)
        if name == "retain":
            # The test only looks at the values.
            test = re.sub(r"^\{ (\w+), mut ", r"{ \1, ", self.closure_text(self.callee(n.args[0])))
            return V(f"{b}.retain({test})", "temp", UNIT)
        if name in ("first_key_value", "last_key_value"):
            i = "0" if name[0] == "f" else f"{b}.keys.len() - 1"
            raise Stuck(n, f"map.{name} {i}")
        if name == "extend":
            self.pre += self.each(n.args[0], lambda x: [f"{b}.put({brief(self.owned(x.parts[0]))}, {brief(self.owned(x.parts[1]))})" if x.parts else f"{b}.put_pair({brief(self.owned(x))})"])
            return V("()", "temp", UNIT)
        if name in ("keys", "values", "iter", "into_iter", "into_keys", "into_values", "iter_mut", "values_mut"):
            return self.iterator(n)
        raise Stuck(n, f"map.{name}")

    def m_std_Entry(self, n, name, v):
        """`map.entry(key).or_…`: the place, after making sure that it is there."""
        val = short(n.ty)
        val = val.a[0] if val.k == "ref" else val
        if name == "and_modify":
            raise Stuck(n, "and_modify")
        m, key = v.t.split("\ue200")
        if name == "or_default":
            start = self.default(val)
        elif name == "or_insert":
            start = brief(self.owned(self.ex(n.args[0])))
        else:
            lines, w = self.apply(n.args[0], [])
            start = brief(self.owned(w))
            if lines:
                k, at = self.fresh("key", "name"), self.fresh("at", "place", "slot")
                self.pre += [f"let {k} = {key}", f"if !{m}.has({k}) " + braces(lines + [f"{m}.put({k}.clone(), {start})"]),
                             f"let .Some({at}) = {m}.spot({k}) else {{ assert false }}"]
                return V(f"{m}.vals[{at}]", "mut", n.ty)
        at = self.fresh("at", "place", "slot")
        self.pre.append(f"let {at} = {m}.slot({key}, {start})")
        return V(f"{m}.vals[{at}]", "mut", n.ty)

    def m_set(self, n, name, v):
        t = n.ty
        b = self.base(v)
        if name == "contains":
            return V(f"{b}.has({self.a(n)})", "temp", t)
        if name == "insert":
            return V(f"{b}.insert({self.k(n)})", "temp", t)
        if name == "remove":
            return V(f"{b}.remove({self.a(n)})", "temp", t)
        if name in ("len", "is_empty"):
            return V(f"{b}.items.{name}()", "temp", t)
        if name == "clear":
            return V(f"{b}.items.clear()", "temp", UNIT)
        if name in ("first", "last"):
            return V(f"{KIT}.{name}({b}.items)", "view", t)
        if name == "extend":
            self.pre += self.each(n.args[0], lambda x: [f"let _ = {b}.insert({brief(self.owned(x))})"])
            return V("()", "temp", UNIT)
        if name in ("iter", "into_iter"):
            return self.iterator(n)
        raise Stuck(n, f"set.{name}")

    def m_deque(self, n, name, v):
        b = self.base(v)
        t = n.ty
        if name in ("push_back", "push_front"):
            return V(f"{b}.{name}({self.k(n)})", "temp", UNIT)
        if name in ("pop_back", "pop_front"):
            return V(f"{b}.{name}()", "temp", t)
        if name in ("front", "back"):
            return V(f"{b}.{name}()", "view", t)
        if name == "get":
            return V(f"{b}.get({self.a(n)})", "view", t)
        if name in ("len", "is_empty", "clear"):
            return V(f"{b}.{name}()", "temp", t)
        if name == "extend":
            self.pre += self.each(n.args[0], lambda x: [f"{b}.push_back({brief(self.owned(x))})"])
            return V("()", "temp", UNIT)
        raise Stuck(n, f"deque.{name}")

    def m_ordering(self, n, name, v):
        b = self.base(v)
        t = n.ty
        if name == "then":
            return V(f"{b}.then({self.a(n)})", "temp", t)
        if name == "then_with":
            lines, w = self.apply(n.args[0], [])
            return V(f"{b}.then({brief(self.lent(self.scoped(lines, w)))})", "temp", t)
        if name == "reverse":
            return V(f"{b}.reverse()", "temp", t)
        op = {"is_lt": "== .Less", "is_gt": "== .Greater", "is_eq": "== .Equal", "is_ne": "!= .Equal", "is_le": "!= .Greater", "is_ge": "!= .Less"}.get(name)
        if op:
            return V(f"{b} {op}", "temp", t, 3)
        raise Stuck(n, f"Ordering.{name}")

    def m_std_Duration(self, n, name, v):
        return V(f"{self.base(v)}.{name}({', '.join(self.a(n, i) for i in range(len(n.args)))})", "temp", n.ty)

    m_std_Instant = m_std_Duration

    # -- functions -----------------------------------------------------------------------------------------------

    def conversion(self, n, f):
        """`T::from(x)`, `T::try_from(x)` and `T::default()`."""
        if f.convert == "default":
            return V(self.default(n.ty), "temp", n.ty, bare=True)
        v = self.ex(n.args[0])
        if f.convert == "try_from":
            return self.fitted(v, n.args[0].ty, n.ty, n)
        return self.changed(v, n.args[0].ty, n.ty, n)

    def default(self, t):
        """The default value of a type."""
        s = strip(t)
        c = cat(s)
        if c == "str":
            return '""'
        if c == "int":
            return "0"
        if c == "float":
            return "0.0"
        if c == "bool":
            return "false"
        if c == "opt":
            return variant("Option", "None")
        if c == "vec":
            if s.k == "array":
                x = self.default(s.a[0])
                if not self.blood_copy(s.a[0]):
                    return "[" + ", ".join([x] * s.d) + "]"
                return f"[{x}; {s.d}]"
            return "[]"
        if c in ("map", "set"):
            return f"{KIT}.{'TreeMap' if c == 'map' else 'TreeSet'}.new()"
        if c == "deque":
            return "std.VecDeque.new()"
        if c == "tuple":
            return "(" + ", ".join(self.default(x) for x in s.a) + ")"
        if c in ONCE:
            return variant("Option", "None")
        if c in SLOTS or s.k == "adt" and s.d.mod.pkg.name == "std" and s.d.name in ("Arc", "Box"):
            return {"bool": "false"}.get(ATOMS[s.d.name], "0") if s.d.name in ATOMS else self.default(s.a[0])
        if s.k == "adt" and s.d.mod.pkg.name != "std":
            return f"{self.path_of(s)}.default()"
        raise Stuck(None, f"default of {show(t)}")

    def param(self, v, t):
        """A value as a parameter of an SQL statement: its text, or nothing for NULL."""
        s = strip(t)
        while s.k == "adt" and s.d.name == "Box":
            s = strip(s.a[0])
        c = cat(s)
        want = ARG
        some = lambda x: V(variant("Option", "Some") + f"({x})", "temp", want, bare=True)
        if s.k == "dyn":
            return self.owned(v)
        if c == "str":
            return some(brief(self.owned(v))).t
        if c == "int":
            if v.bare and re.fullmatch(r"\d+", v.t):
                return some(quote(v.t)).t
            return some(f'"{self.hole(v)}"').t
        if c == "bool":
            return some(f'if {brief(self.lent(v))} {{ "t" }} else {{ "f" }}').t
        if c == "float":
            return some(f"{ROOT}.sql.real({brief(self.lent(v))})").t
        if c == "opt":
            el = short(s).a[0]
            if v.how == "temp" and brief(v.t) == ".None":
                return variant("Option", "None")
            if cat(el) == "str":
                return self.owned(v)
            lines = self.opt_value(v, lambda w: [self.param(w, el)], lambda: [variant("Option", "None")])
            return self.opt_text(lines, want).t
        if c == "vec":
            el = strip(s).a[0]
            kind = {"str": "text", "int": "whole", "float": "real", "bool": "flag", "opt": "maybe"}.get(cat(el))
            if kind is None or kind == "maybe" and cat(strip(el).a[0]) != "str":
                raise Stuck(None, f"{show(t)} as an SQL parameter")
            if kind == "whole":
                kind = NUMS.get(strip(el).d, strip(el).d)
            return some(f"{ROOT}.sql.array_of_{kind}({self.whole(v)})").t
        if s.k == "adt" and s.d.mod.pkg.name != "std":
            return f"{self.path_of(s)}.to_param({brief(self.lent(v))})"
        raise Stuck(None, f"{show(t)} as an SQL parameter")

    def library_call(self, n, f):
        names = [s for s, _ in f.segs]
        name = names[-1]
        fn = getattr(f, "fn", None)
        d = getattr(f, "target", None)
        owner = getattr(f, "owner", None)
        t = n.ty
        if getattr(f, "std_value", None):
            m = Node("method", n.pos, e=n.args[0], name=name, gen=None, args=[], std=name)
            m.ty = t
            return self.library_method(m)
        if fn is not None and getattr(fn, "me", None) is not None and n.args:
            m = Node("method", n.pos, e=n.args[0], name=name, gen=None, args=list(n.args[1:]))
            m.ty, m.fn, m.fn_mod = t, fn, fn.mod if hasattr(fn, "mod") else f.fn_mod if hasattr(f, "fn_mod") else None
            if m.fn_mod is None:
                m.fn = None
            m.params = list(n.params[1:]) if getattr(n, "params", None) else []
            return self.library_method(m)
        o = cat(owner) if owner is not None else None
        if owner is not None:
            kind = strip(owner)
            if name == "new" and not n.args or name == "with_capacity":
                return V(self.default(t), "temp", t, bare=True)
            if o == "std Box" or kind.k == "adt" and kind.d.name in ("Box", "Rc", "Arc", "Reverse"):
                v = self.ex(n.args[0])
                return V(v.t, v.how, t, v.p, v.parts, v.bare, v.loose, v.seen)
            if o == "str" and name in ("from_utf8", "from_utf8_lossy"):
                if name == "from_utf8":
                    return V(f"std.text.from_utf8_slice({self.a(n)})", "fail", t, 20)
                return V(f"std.text.from_utf8_lossy({self.a(n)})", "temp", t)
            if o == "float" and name == "from_bits":
                return V(f"std.f64.from_bits({self.a(n)})", "temp", t)
            if o == "float" and name == "new":
                return self.ex(n.args[0])
            if o == "int" and name in ("from_be_bytes", "from_le_bytes"):
                k = NUMS.get(kind.d, kind.d)
                return V(f"{KIT}.{name}_{k}({self.a(n)})", "temp", t)
            if o == "int" and name == "from_str_radix":
                k = NUMS.get(kind.d, kind.d)
                return V(f"{KIT}.parse_{k}_radix({self.a(n)}, {self.a(n, 1)})", "fail", t, 20)
            if o == "char" and name in ("from_u32", "from_digit"):
                return V(f"{KIT}.char_{name}({', '.join(self.a(n, i) for i in range(len(n.args)))})", "temp", t)
            if o in ("std Duration", "std Instant"):
                return V(f"{self.ty(kind)}.{name}({', '.join(self.a(n, i) for i in range(len(n.args)))})", "temp", t)
        if d is not None and d.k == "fn":
            where = d.mod.path[-1] if d.mod.path else ""
            if name in ("take", "replace", "swap") and where == "mem":
                x = brief(self.ex(n.args[0]).t)
                if name == "take":
                    if cat(t) in ("opt",):
                        return V(f"{x}.take()", "temp", t)
                    return V(f"std.mem.take(mut {x})", "temp", t)
                if name == "replace":
                    return V(f"std.mem.replace(mut {x}, {self.k(n, 1)})", "temp", t)
                return V(f"std.mem.swap(mut {x}, mut {brief(self.ex(n.args[1]).t)})", "temp", UNIT)
            if name in ("max", "min") and where == "cmp":
                m = Node("method", n.pos, e=n.args[0], name=name, gen=None, args=[n.args[1]])
                m.ty = t
                return self.bounded(m)
            if name == "drop":
                return V("()", "temp", UNIT)
            if name == "sleep" and where == "thread":
                self.call(KIT + ".sleep")
                return V(f"{KIT}.sleep({self.a(n)})", "temp", UNIT)
            if name == "from_utf8":
                return V(f"std.text.from_utf8_slice({self.a(n)})", "fail", t, 20)
            if name == "from_u32" or name == "from_digit":
                return V(f"{KIT}.char_{name}({', '.join(self.a(n, i) for i in range(len(n.args)))})", "temp", t)
            if d.mod.pkg.name == "crypto":
                args = [self.argument(a, p) for a, p in zip(n.args, n.params)]
                if where == "ct" and name == "eq":
                    return V(f"std.crypto.ct_eq({', '.join(args)})", "temp", t)
                name = self.name(d)
                if d.name == "array":
                    # Blood has no numbers as parameters of types, so each length has its own function.
                    name = f"{name}_{self.size(self.result_of(t)[0])}"
                self.call(name)
                return self.outcome(f"{name}({', '.join(args)})", t)
            if name == "from_fn" and where == "array":
                count = self.size(t)
                if isinstance(count, int) and count <= 40:
                    out = []
                    for i in range(count):
                        lines, x = self.apply(n.args[0], [V(str(i), "temp", Ty("prim", [], "u64"), bare=True)])
                        out.append(brief(self.owned(self.scoped(lines, x))))
                    return V("[" + ", ".join(out) + "]", "temp", t, bare=True)
            if where == "slice" and name == "from_ref":
                return V(f"[{self.k(n)}]", "temp", t, bare=True)
        if d is not None and d.k == "struct" and d.name == "Reverse":
            v = self.ex(n.args[0])
            return V(v.t, v.how, t, v.p, v.parts, v.bare, v.loose, v.seen)
        if name == "cast" and names[0] == "FloatCast":
            return self.cast(self.ex(n.args[0]), t)
        if name == "default" and names[0] == "Default":
            return V(self.default(t), "temp", t, bare=True)
        if name == "new" and o in SLOTS:
            v = self.ex(n.args[0])
            return V(self.owned(v), "temp", t, v.p, bare=v.bare)
        raise Stuck(n, f"library function {'::'.join(str(x) for x in names)}")

    # -- macros -----------------------------------------------------------------------------------------------------

    def effect_macro(self, n):
        """Macros as statements. None: an ordinary value."""
        if getattr(n, "expanded", None) is not None:
            e = n.expanded
            if isinstance(e, Node) and e.k == "block":
                return [braces(self.lines(e, "unit"))]
            return self.effect(e) if isinstance(e, Node) else None
        if n.name in ("assert", "debug_assert", "assert_eq", "assert_ne", "debug_assert_eq"):
            v = self.x_mac(n)
            return [brief(v.t)]
        if n.name in ("write", "writeln"):
            v = self.x_mac(n)
            return [brief(v.t)]
        if n.name in ("eprintln", "println", "eprint", "print"):
            return [brief(self.x_mac(n).t)]
        return None

    def spoken(self, n, out):
        """One line for whoever has started the program. What it was asked for goes to stdout, the rest to stderr."""
        how = f"{KIT}.{'print' if out else 'say'}"
        self.call(how)
        return V(f"{how}({self.format_text(n, n.holes)})", "temp", UNIT)

    def format_text(self, n, holes, tail=""):
        """The text of a format macro with its holes filled in."""
        out = []
        for i, h in enumerate(holes):
            if isinstance(h, str):
                # A dollar sign is written twice where something other than a digit comes after it.
                out.append(quote(h)[1:-1] + ("$" if h.endswith("$") and i + 1 < len(holes) else ""))
                continue
            e, how = h
            how = how[1:] if how.startswith(":") else how
            v = self.ex(e)
            c = cat(e.ty)
            if c == "own" and how == "":
                raise Stuck(n, f"{show(e.ty)} as text")
            if v.bare and v.how == "temp" and c == "int" and re.fullmatch(r"\d+", v.t):
                out.append(v.t)
                continue
            if c in SHOWN and how in ("", "?") and not (how == "?" and c == "str") and strip(e.ty).d != "u128":
                t = full(self.lent(v))
                if v.how == "temp" and re.fullmatch(r'"[^"\\$]*"', t):
                    out.append(t[1:-1])
                    continue
            else:
                t = self.shown(v, e.ty, n, how)
            if '"' in t or "\n" in t or "{" in t:
                w = self.named(t, Ty("prim", [], "str") if not (c in ("int", "bool") and how == "") else e.ty, "part", "piece")
                t = w.t
            t = brief(t)
            after = ""
            out.append(("$" + t if re.fullmatch(r"[a-z_][A-Za-z0-9_]*", t) else "${" + t + "}") + after)
        # A name directly before letters needs its braces.
        text = ""
        for i, x in enumerate(out):
            nxt = out[i + 1] if i + 1 < len(out) else tail
            if re.fullmatch(r"\$[A-Za-z_]\w*", x) and nxt and (nxt[0].isalnum() or nxt[0] in "_."):
                x = "${" + x[1:] + "}"
            text += x
        return '"' + text + tail + '"'

    def x_mac(self, n):
        name = n.name
        t = n.ty
        e = getattr(n, "expanded", None)
        if e is not None:
            if isinstance(e, list):
                e = e[0]
            v = self.ex(e)
            return v
        if name == "format":
            return V(self.format_text(n, n.holes), "temp", t)
        if name in ("vec",):
            if getattr(n, "e", None) is not None and n.items is None:
                return self.x_repeat(n)
            return self.x_array(n)
        if name == "object":
            j = self.path_of(t)
            rows = []
            for key, x in n.members:
                comments = []
                notes(x, comments)
                rows.append("\n".join(comments + [f"({quote(key)}, {brief(self.json_of(x, t).t)})"]))
            return V(variant(j, "Object") + group("([", rows, "])"), "temp", t, bare=True)
        if name == "matches":
            fake = Node("is", n.pos, pat=n.pat, e=n.e)
            fake.ty = t
            if n.guard is None and plain(n.pat).k not in ("pslice",) and not self.needs_condition(plain(n.pat)):
                q = plain(n.pat)
                conds = []
                v = self.scrutinee(n.e, q)
                if v.parts is not None and v.t is None:
                    p = brief(self.pattern(q, False, conds))
                    return V(f"match {brief(self.owned(v))} {{ {p} => true, _ => false }}", "temp", t, 0)
                p = brief(self.pattern(q, False, conds))
                if not conds:
                    return V(f"{brief(full(self.paren(v, 4)))} is {p}", "temp", t, 3)
            return self.match_question(n)
        if name in ("panic", "unreachable", "todo", "unimplemented"):
            if name == "panic" and getattr(n, "holes", None):
                return V(f"{KIT}.stop({self.format_text(n, n.holes)})", "never", t)
            return V(f'{KIT}.stop("this can not happen")', "never", t)
        if name in ("assert", "debug_assert"):
            text = brief(self.lent(self.ex(n.items[0] if getattr(n, "items", None) else n.e)))
            return V("assert " + (f"({text})" if text.startswith("{") else text), "temp", UNIT, 0)
        if name in ("assert_eq", "debug_assert_eq", "assert_ne"):
            b = Node("binary", n.pos, op="==" if "eq" in name else "!=", l=n.items[0], r=n.items[1])
            b.ty = Ty("prim", [], "bool")
            return V(f"assert {brief(self.x_binary(b).t)}", "temp", UNIT, 0)
        if name in ("write", "writeln"):
            to = peel(n.items[0])
            if to.k == "call" and to.f.k == "path" and to.f.segs[-1][0] in ("stderr", "stdout"):
                return self.spoken(n, to.f.segs[-1][0] == "stdout")
            target = brief(self.ex(n.items[0]).t)
            return V(f"{target}.push({self.format_text(n, n.holes, chr(92) + 'n' if name == 'writeln' else '')})", "temp", t)
        if name in ("eprintln", "println"):
            return self.spoken(n, name == "println")
        if name == "stringify" and len(n.items) == 1 and n.items[0].k == "path":
            return V(quote("::".join(s for s, _ in n.items[0].segs)), "temp", t)
        if name == "include_str" and str(n.items[0].value).endswith(".sql"):
            return V(f"{ROOT}.app.statements.{os.path.basename(n.items[0].value)[:-4].upper()}", "place", t)
        if name == "include_str":
            with open(os.path.join(os.path.dirname(self.current.file), n.items[0].value), encoding="utf8") as f:
                return V(quote(f.read()), "temp", t)
        if name == "concat" and all(x.k == "str" for x in n.items):
            return V(quote("".join(x.value for x in n.items)), "temp", t)
        raise Stuck(n, f"macro {name}!")

    def match_question(self, n):
        """`matches!` with a range or a further question."""
        p = plain(n.pat)
        v = self.scrutinee(n.e, p)
        text = brief(self.owned(v)) if v.parts is not None and v.t is None else brief(full(self.text(v)))
        simple = re.fullmatch(r"[\w.#]+(\[[\w.]+\])?(\.\w+\(\))?", text) is not None
        if n.guard is None and simple and p.k in ("prange", "por") and self.range_only(p):
            t = self.in_words(p, text)
            return V(t, "temp", n.ty, 2 if t.startswith("(") is False and "&&" in t else 20 if t.startswith("(") else 3)
        rows = []
        alts = p.alts if p.k == "por" and any(self.needs_condition(x) for x in p.alts) and not self.range_only(p) else [p]
        for x in alts:
            conds = []
            q = brief(self.pattern(x, False, conds))
            if n.guard is not None:
                g, lines = self.condition(n.guard)
                if lines:
                    raise Stuck(n, "matches! with lines")
                conds.append(g)
                if len(alts) == 1 and re.search(rf"\b{KIT}\.|\.to_f64\(", g):
                    # A further question of `match` can't call a function for any type or turn a number into a fraction.
                    if re.fullmatch(r"\w+", q):
                        return V(braces([f"let {q} = {text}", " && ".join(conds)]), "temp", n.ty, 0)
                    return V(f"{brief(full(self.paren(v, 4))) if v.t is not None else text} is {q} && {' && '.join(conds)}", "temp", n.ty, 2)
            rows.append(q + (" if " + " && ".join(conds) if conds else "") + " => true")
        return V(f"match {text} {{ {', '.join(rows)}, _ => false }}", "temp", n.ty, 0)

    def x_member(self, n):
        raise Stuck(n, "member")


__all__ = ["Library", "is_ref", "is_unit"]
