"""Structs that keep a reference to something they change.

Blood has no such fields. Here the reference is a parameter of its own: a function that gets such a struct and needs
what it refers to also gets the thing itself, in front of the other parameters.
"""

from base import Stuck, brief, is_ref, nodes, plain, word
from infer import short, strip


class Lenses:

    def lens_of(self, t):
        """The field with the reference that a type keeps, also further inside: its name and type."""
        t = strip(t) if t is not None else None
        if t is None or t.k != "adt":
            return None
        if t.d.mod.pkg.name == "std":
            return self.lens_of(t.a[0]) if t.d.name == "Option" else None
        if t.d.k != "struct":
            return None
        if t.d not in self.lenses:
            self.lenses[t.d] = None
            for name, f in self.w.fields(t).items():
                found = (name, f) if self.is_lens(f) else self.lens_of(f)
                if found is not None:
                    self.lenses[t.d] = found
                    break
        return self.lenses[t.d]

    def is_lens(self, t):
        """Whether a field of this type is such a reference."""
        return is_ref(t) and bool(short(t).d) and not self.is_connection(t)

    def lens_in(self, tys):
        """The place of the first such struct in a list of types."""
        return next((i for i, t in enumerate(tys) if short(t).k != "fn" and self.lens_of(t) is not None), None)

    def lens_sources(self, f):
        """Where the names of a function that hold such structs come from."""
        def note(p, e):
            for x in nodes(p):
                if x.k == "pbind" and self.lens_of(x.local.ty) is not None:
                    self.lens_from[x.local] = e
        for n in nodes(f):
            if n.k == "let" and n.init is not None:
                p, e = plain(n.pat), n.init
                if p.k == "ptuple" and e.k == "tuple":
                    for a, b in zip(p.items, e.items):
                        note(a, b)
                else:
                    note(p, e)
            elif n.k == "is":
                note(n.pat, n.e)
            elif n.k == "match":
                for a in n.arms:
                    note(a.pat, n.e)
            elif n.k == "method" and self.is_library(n):
                for a in n.args:
                    if a.k == "closure":
                        for p, _ in a.params:
                            note(p, n.e)
                    elif a.k == "path":
                        self.lens_from[a] = n.e

    def lens_root(self, n):
        """The thing itself, for an expression that gives such a struct."""
        n = self.bare(n)
        if n.k == "given":
            return self.lens_root(n.source)
        if n.k == "path":
            local = getattr(n, "local", None)
            if local in self.lens:
                if self.lens[local] == self.lens_own:
                    self.lens_users.add(self.node)
                return self.lens[local]
            if local in self.lens_from:
                return self.lens_root(self.lens_from[local])
        elif n.k in ("field", "ref", "unary", "try", "index"):
            return self.lens_root(n.e)
        elif n.k == "struct":
            for name, x in n.fields:
                if self.is_lens(self.w.fields(n.ty)[name]):
                    return brief(self.ex(x).t)
                if self.lens_of(x.ty) is not None:
                    return self.lens_root(x)
        elif n.k == "method":
            if self.lens_of(n.e.ty) is not None:
                return self.lens_root(n.e)
            return brief(self.paren(self.ex(n.e), 20))
        elif n.k == "call":
            for x in n.args:
                if self.lens_of(x.ty) is not None:
                    return self.lens_root(x)
        raise Stuck(n, "a struct that changes something unknown")

    def lens_argument(self, tys, args, fn=None):
        """The additional argument of a call, if one is needed."""
        i = self.lens_in(tys)
        if i is None or fn is not None and fn not in self.lens_users:
            return []
        return ["mut " + self.lens_root(args[i])]

    def lens_parameter(self, tys, locals_, fn=None):
        """The additional parameter of a function or closure, and what the names of the others stand for."""
        i = self.lens_in(tys)
        if i is None:
            return []
        name, t = self.lens_of(tys[i])
        name = self.fresh(word(name))
        if fn is not None:
            self.lens_own = name
        for local, x in zip(locals_, tys):
            if local is not None and self.lens_of(x) is not None:
                self.lens[local] = name
        return [f"mut {name}: {self.ty(t, True)}"] if fn is None or fn in self.lens_users else []


__all__ = ["Lenses"]
