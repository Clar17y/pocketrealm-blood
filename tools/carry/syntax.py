"""Reads the Rust dialect of Rattle into a small syntax tree. Proof code is skipped, comments are kept."""

import re


class Node:
    """`k` is the kind, `pos` the place in the text. Other fields depend on the kind."""

    def __init__(self, k, pos, **fields):
        self.k = k
        self.pos = pos
        self.__dict__.update(fields)
        self.names = tuple(fields)

    def add(self, **fields):
        """More of what the source says."""
        self.__dict__.update(fields)
        self.names += tuple(fields)
        return self

    def parts(self):
        """What the source says, without what later steps have noted on the node."""
        return [(n, self.__dict__[n]) for n in self.names]

    def __repr__(self):
        rest = ", ".join(f"{n}={v!r}" for n, v in self.__dict__.items() if n not in ("k", "pos", "names") and v not in (None, [], ()))
        return f"{self.k}({rest})"


class Bad(Exception):
    pass


TOKEN = re.compile(
    r"""
    (?P<space>\s+)
  | (?P<doc>//[/!][^\n]*)
  | (?P<comment>//[^\n]*)
  | (?P<block>/\*.*?\*/)
  | (?P<rawstr>b?r(?P<hash>\#*)".*?"(?P=hash))
  | (?P<bytestr>b"(?:\\.|[^"\\])*")
  | (?P<str>c?"(?:\\.|[^"\\])*")
  | (?P<byte>b'(?:\\x[0-9a-fA-F]{2}|\\.|[^'\\])')
  | (?P<char>'(?:\\u\{[0-9a-fA-F_]+\}|\\x[0-9a-fA-F]{2}|\\.|[^'\\])')
  | (?P<life>'[A-Za-z_]\w*)
  | (?P<num>0x[0-9a-fA-F_]+(?:[iu](?:8|16|32|64|128|size))?
           |0b[01_]+(?:[iu](?:8|16|32|64|128|size))?
           |0o[0-7_]+(?:[iu](?:8|16|32|64|128|size))?
           |\d[\d_]*(?:\.(?![.\w])|\.\d[\d_]*)?(?:[eE][+-]?\d[\d_]*)?_?(?:[iu](?:8|16|32|64|128|size)|f32|f64)?)
  | (?P<id>(?:r\#)?[^\W\d]\w*)
  | (?P<op><<=|>>=|\.\.\.|\.\.=|::|->|=>|&&|\|\||==|!=|<=|>=|\+=|-=|\*=|/=|%=|\^=|&=|\|=|<<|>>|\.\.|[-+*/%^!&|=<>@.,;:\#$?~(){}\[\]])
    """,
    re.X | re.S,
)

ESCAPES = {"n": "\n", "r": "\r", "t": "\t", "\\": "\\", "0": "\0", "'": "'", '"': '"'}


def unescape(body):
    """The characters of a Rust literal."""
    out = []
    i = 0
    while i < len(body):
        c = body[i]
        if c != "\\":
            out.append(c)
            i += 1
            continue
        n = body[i + 1]
        if n == "x":
            out.append(chr(int(body[i + 2 : i + 4], 16)))
            i += 4
        elif n == "u":
            e = body.index("}", i)
            out.append(chr(int(body[i + 3 : e].replace("_", ""), 16)))
            i = e + 1
        elif n == "\n":
            i += 2
            while i < len(body) and body[i] in " \t\n\r":
                i += 1
        else:
            out.append(ESCAPES[n])
            i += 2
    return "".join(out)


class Tok:
    __slots__ = ("k", "t", "pos", "end", "notes", "gap")

    def __init__(self, k, t, pos, end, notes, gap):
        self.k, self.t, self.pos, self.end, self.notes, self.gap = k, t, pos, end, notes, gap

    def __repr__(self):
        return f"{self.k}:{self.t}"


def raw_block(text, at):
    """The end of a block in braces that isn't Rust."""
    depth = 0
    i = at
    while i < len(text):
        c = text[i]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    raise Bad("open proof block")


PROOF = re.compile(r"\s*(?:[^\W\d]\w*(?:-\w+)*\s*)?\{")
GHOST = re.compile(r"\s*(?:[^\W\d]\w*(?:-\w+)*\s*=\s*)?\{")
PROVE = re.compile(r"\s*!\s*\{")


def lex(text, name="?"):
    toks = []
    notes = []
    i = 0
    gap = False
    while i < len(text):
        m = TOKEN.match(text, i)
        if not m:
            line = text.count("\n", 0, i) + 1
            raise Bad(f"{name}:{line}: unknown character {text[i]!r}")
        k = m.lastgroup
        if k == "hash":
            k = "rawstr"
        t = m.group(0)
        end = m.end()
        if k == "space":
            if t.count("\n") > 1:
                gap = True
                if notes:
                    notes.append("")
            i = end
            continue
        if k in ("doc", "comment"):
            notes.append(t.rstrip())
            i = end
            continue
        if k == "block":
            i = end
            continue
        if k == "id" and t in ("requires", "ensures", "panics_only_if") and (p := PROOF.match(text, end)):
            i = raw_block(text, p.end() - 1)
            continue
        if k == "id" and t == "ghost" and (p := GHOST.match(text, end)):
            i = raw_block(text, p.end() - 1)
            while i < len(text) and text[i] in " \t":
                i += 1
            if i < len(text) and text[i] == ";":
                i += 1
            continue
        if k == "id" and t == "prove" and (p := PROVE.match(text, end)):
            i = raw_block(text, p.end() - 1)
            while i < len(text) and text[i] in " \t":
                i += 1
            if i < len(text) and text[i] == ";":
                i += 1
            continue
        toks.append(Tok(k, t, i, end, notes, gap))
        notes = []
        gap = False
        i = end
    toks.append(Tok("end", "", i, i, notes, gap))
    return toks


BINARY = {
    "||": 1, "&&": 2,
    "==": 3, "!=": 3, "<": 3, ">": 3, "<=": 3, ">=": 3,
    "|": 4, "^": 5, "&": 6, "<<": 7, ">>": 7, "+": 8, "-": 8, "*": 9, "/": 9, "%": 9,
}
ASSIGN = {"=", "+=", "-=", "*=", "/=", "%=", "^=", "&=", "|=", "<<=", ">>="}
FORMATS = {"format", "println", "eprintln", "print", "panic", "write", "writeln", "unreachable", "assert", "assert_eq",
           "assert_ne", "debug_assert", "debug_assert_eq", "todo", "eprint", "concat", "include_str", "include_bytes",
           "env", "stringify", "line", "file"}


class Parser:
    def __init__(self, text, name="?"):
        self.text = text
        self.name = name
        self.toks = lex(text, name)
        self.i = 0

    # -- helpers ----------------------------------------------------------

    @property
    def tok(self):
        return self.toks[self.i]

    def at(self, t, ahead=0):
        k = self.toks[min(self.i + ahead, len(self.toks) - 1)]
        return k.t == t and k.k in ("op", "id")

    def bad(self, what):
        line = self.text.count("\n", 0, self.tok.pos) + 1
        raise Bad(f"{self.name}:{line}: {what}, found {self.tok.t!r}")

    def take(self):
        t = self.toks[self.i]
        self.i += 1
        return t

    def eat(self, t):
        if self.at(t):
            self.i += 1
            return True
        return False

    def need(self, t):
        if not self.eat(t):
            self.bad(f"expected {t!r}")

    def split(self, first):
        """Takes one character of a longer operator, such as the first `>` of `>>`."""
        t = self.tok
        if t.k == "op" and t.t != first and t.t.startswith(first):
            self.toks[self.i] = Tok("op", t.t[len(first):], t.pos + len(first), t.end, [], False)
            return True
        return self.eat(first)

    def ident(self):
        if self.tok.k != "id":
            self.bad("expected a name")
        return self.take().t

    # -- types ------------------------------------------------------------

    def generics_args(self):
        """After `<`."""
        out = []
        while not self.at(">") and not (self.tok.k == "op" and self.tok.t.startswith(">")):
            if self.tok.k == "life":
                self.take()
            elif self.tok.k == "num":
                out.append(Node("const", self.tok.pos, value=self.literal(self.take())))
            elif self.tok.k == "id" and self.at("=", 1):
                name = self.ident()
                self.take()
                out.append(Node("bind", self.tok.pos, name=name, ty=self.type()))
            else:
                out.append(self.type())
            if not self.eat(","):
                break
        if not self.split(">"):
            self.bad("expected '>'")
        return out

    def type_path(self):
        pos = self.tok.pos
        segs = []
        far = self.eat("::")
        while True:
            name = self.ident()
            if far and not segs:
                name = "::" + name
            args = None
            if self.at("<"):
                self.take()
                args = self.generics_args()
            elif self.at("::") and self.at("<", 1):
                self.take()
                self.take()
                args = self.generics_args()
            elif self.at("(") and name in ("Fn", "FnMut", "FnOnce"):
                self.take()
                ins = []
                while not self.at(")"):
                    ins.append(self.type())
                    if not self.eat(","):
                        break
                self.need(")")
                out = self.type() if self.eat("->") else None
                return Node("fnty", pos, ins=ins, out=out, bound=name)
            segs.append((name, args))
            if self.at("::") and self.toks[self.i + 1].k == "id":
                self.take()
                continue
            return Node("path", pos, segs=segs)

    def bounds(self):
        out = []
        while True:
            if self.tok.k == "life":
                self.take()
            else:
                self.eat("?")
                if self.eat("for"):
                    self.need("<")
                    self.generics_args()
                out.append(self.type_path())
            if not self.eat("+"):
                return out

    def type(self):
        pos = self.tok.pos
        if self.at("&") or self.at("&&"):
            twice = self.at("&&")
            self.take()
            if self.tok.k == "life":
                self.take()
            mut = self.eat("mut")
            inner = Node("ref", pos, mut=mut, ty=self.type())
            return Node("ref", pos, mut=False, ty=inner) if twice else inner
        if self.eat("("):
            items = []
            comma = False
            while not self.at(")"):
                items.append(self.type())
                comma = self.eat(",")
                if not comma:
                    break
            self.need(")")
            if len(items) == 1 and not comma:
                return items[0]
            return Node("tuple", pos, items=items)
        if self.eat("["):
            ty = self.type()
            if self.eat(";"):
                n = self.expr()
                self.need("]")
                return Node("array", pos, ty=ty, n=n)
            self.need("]")
            return Node("slice", pos, ty=ty)
        if self.eat("!"):
            return Node("never", pos)
        if self.at("_"):
            self.take()
            return Node("infer", pos)
        if self.eat("impl"):
            return Node("impl", pos, bounds=self.bounds())
        if self.eat("dyn"):
            return Node("dyn", pos, bounds=self.bounds())
        if self.at("fn") or self.at("extern") or (self.at("unsafe") and self.at("fn", 1)):
            while not self.eat("fn"):
                self.take()
            self.need("(")
            ins = []
            while not self.at(")"):
                if self.tok.k == "id" and self.at(":", 1):
                    self.take()
                    self.take()
                ins.append(self.type())
                if not self.eat(","):
                    break
            self.need(")")
            out = self.type() if self.eat("->") else None
            return Node("fnty", pos, ins=ins, out=out, bound="fn")
        if self.at("*"):
            self.take()
            mut = self.eat("mut")
            if not mut:
                self.need("const")
            return Node("ptr", pos, mut=mut, ty=self.type())
        if self.at("for"):
            self.take()
            self.need("<")
            self.generics_args()
            return self.type()
        if self.at("<"):
            self.take()
            ty = self.type()
            trait = self.type_path() if self.eat("as") else None
            self.need(">")
            self.need("::")
            return Node("assoc", pos, ty=ty, trait=trait, name=self.ident())
        return self.type_path()

    # -- patterns ---------------------------------------------------------

    def pattern(self):
        pos = self.tok.pos
        self.eat("|")
        first = self.pattern_one()
        if not self.at("|"):
            return first
        alts = [first]
        while self.eat("|"):
            alts.append(self.pattern_one())
        return Node("por", pos, alts=alts)

    def pattern_lit(self):
        neg = self.eat("-")
        t = self.take()
        node = self.literal(t)
        if neg:
            node = Node("unary", t.pos, op="-", e=node)
        return node

    def pattern_one(self):
        t = self.tok
        pos = t.pos
        if self.at("_"):
            self.take()
            return Node("pwild", pos)
        if self.at("..") and (self.at(",", 1) or self.at("]", 1) or self.at(")", 1)):
            self.take()
            return Node("prest", pos)
        if self.at("&") or self.at("&&"):
            twice = self.take().t == "&&"
            self.eat("mut")
            p = Node("pref", pos, p=self.pattern_one())
            return Node("pref", pos, p=p) if twice else p
        if self.eat("("):
            items = []
            comma = False
            while not self.at(")"):
                items.append(self.pattern())
                comma = self.eat(",")
                if not comma:
                    break
            self.need(")")
            if len(items) == 1 and not comma and items[0].k != "prest":
                return items[0]
            return Node("ptuple", pos, items=items)
        if self.eat("["):
            items = []
            while not self.at("]"):
                items.append(self.pattern())
                if not self.eat(","):
                    break
            self.need("]")
            return Node("pslice", pos, items=items)
        if t.k in ("num", "str", "rawstr", "bytestr", "byte", "char") or self.at("-") or self.at("true") or self.at("false"):
            lo = self.pattern_lit()
            if self.at("..=") or self.at(".."):
                op = self.take().t
                hi = self.pattern_lit() if self.tok.k in ("num", "byte", "char") or self.at("-") else None
                if hi is None and self.tok.k == "id" and not self.at("if"):
                    hi = self.path_expr()
                return Node("prange", pos, lo=lo, hi=hi, closed=op == "..=")
            return Node("plit", pos, e=lo)
        if self.at("..=") or self.at(".."):
            op = self.take().t
            return Node("prange", pos, lo=None, hi=self.pattern_lit(), closed=op == "..=")
        by_ref = self.eat("ref")
        mut = self.eat("mut")
        if t.k == "id" or by_ref or mut:
            plain = self.tok.k == "id" and not self.at("::", 1) and not self.at("(", 1) and not self.at("{", 1)
            if by_ref or mut or (plain and not self.at("!", 1)):
                name = self.ident()
                sub = self.pattern_one() if self.eat("@") else None
                if (self.at("..=") or self.at("..")) and sub is None:
                    op = self.take().t
                    hi = self.pattern_lit() if self.tok.k != "id" else self.path_expr()
                    return Node("prange", pos, lo=Node("path", pos, segs=[(name, None)]), hi=hi, closed=op == "..=")
                return Node("pbind", pos, name=name, mut=mut, ref=by_ref, sub=sub)
            path = self.path_expr(patterns=True)
            if self.eat("("):
                items = []
                while not self.at(")"):
                    items.append(self.pattern())
                    if not self.eat(","):
                        break
                self.need(")")
                return Node("pts", pos, path=path, items=items)
            if self.eat("{"):
                fields = []
                rest = False
                while not self.at("}"):
                    if self.eat(".."):
                        rest = True
                        break
                    fpos = self.tok.pos
                    r = self.eat("ref")
                    m = self.eat("mut")
                    name = self.take().t
                    if self.eat(":"):
                        fields.append((name, self.pattern()))
                    else:
                        fields.append((name, Node("pbind", fpos, name=name, mut=m, ref=r, sub=None)))
                    if not self.eat(","):
                        break
                self.need("}")
                return Node("pstruct", pos, path=path, fields=fields, rest=rest)
            if self.at("..=") or self.at(".."):
                op = self.take().t
                hi = self.pattern_lit() if self.tok.k != "id" else self.path_expr()
                return Node("prange", pos, lo=path, hi=hi, closed=op == "..=")
            return Node("ppath", pos, path=path)
        self.bad("expected a pattern")

    # -- expressions ------------------------------------------------------

    def literal(self, t):
        if t.k == "num":
            s = t.t
            m = re.match(r"^(0x[0-9a-fA-F_]+?|0b[01_]+?|0o[0-7_]+?|[\d_]+(?:\.[\d_]*)?(?:[eE][+-]?[\d_]+)?)_?((?:[iu](?:8|16|32|64|128|size))|f32|f64)?$", s)
            if not m:
                self.bad(f"number {s}")
            body, suffix = m.group(1), m.group(2)
            hexa = body[:2] in ("0x", "0b", "0o")
            is_float = suffix in ("f32", "f64") or (not hexa and ("." in body or "e" in body.lower()))
            return Node("num", t.pos, text=body, suffix=suffix, float=is_float)
        if t.k == "str":
            return Node("str", t.pos, value=unescape(t.t[t.t.index('"') + 1 : -1]))
        if t.k == "rawstr":
            byte = t.t.startswith("b")
            body = t.t[t.t.index('"') + 1 : len(t.t) - 1 - (t.t.index('"') - t.t.index("r") - 1)]
            return Node("bytes" if byte else "str", t.pos, value=body)
        if t.k == "bytestr":
            return Node("bytes", t.pos, value=unescape(t.t[2:-1]))
        if t.k == "byte":
            return Node("byte", t.pos, value=ord(unescape(t.t[2:-1])))
        if t.k == "char":
            return Node("char", t.pos, value=unescape(t.t[1:-1]))
        if t.t in ("true", "false"):
            return Node("bool", t.pos, value=t.t == "true")
        self.i -= 1
        self.bad("expected a literal")

    def path_expr(self, patterns=False):
        pos = self.tok.pos
        segs = []
        if self.at("<"):
            ty = self.type_assoc_head()
            segs.append((ty, None))
            while self.eat("::"):
                name = self.ident()
                segs.append((name, None))
            return Node("path", pos, segs=segs)
        far = self.eat("::")
        while True:
            name = self.ident()
            if far and not segs:
                name = "::" + name
            args = None
            if self.at("::") and self.at("<", 1):
                self.take()
                self.take()
                args = self.generics_args()
            segs.append((name, args))
            if self.at("::") and self.toks[self.i + 1].k == "id":
                self.take()
                continue
            return Node("path", pos, segs=segs)

    def type_assoc_head(self):
        pos = self.tok.pos
        self.need("<")
        ty = self.type()
        trait = self.type_path() if self.eat("as") else None
        self.need(">")
        return Node("qself", pos, ty=ty, trait=trait)

    def block(self):
        pos = self.tok.pos
        self.need("{")
        stmts = []
        tail = None
        while not self.at("}"):
            if self.eat(";"):
                continue
            notes, gap = self.tok.notes, self.tok.gap
            spos = self.tok.pos
            attrs = self.attrs()
            if self.is_item():
                item = self.item(attrs)
                item.notes = notes
                stmts.append(Node("item", spos, item=item, notes=notes, gap=gap))
                continue
            if self.eat("let"):
                pat = self.pattern()
                ty = self.type() if self.eat(":") else None
                init = self.expr() if self.eat("=") else None
                other = self.block() if self.eat("else") else None
                self.need(";")
                stmts.append(Node("let", spos, pat=pat, ty=ty, init=init, other=other, notes=notes, gap=gap))
                continue
            e = self.expr(stmt=True)
            if self.eat(";"):
                stmts.append(Node("expr", spos, e=e, semi=True, notes=notes, gap=gap))
            elif self.at("}"):
                tail = e
                tail.notes = notes
                tail.gap = gap
            elif e.k in ("if", "match", "for", "while", "loop", "block", "unsafe") or (e.k == "mac" and e.brace == "{"):
                stmts.append(Node("expr", spos, e=e, semi=False, notes=notes, gap=gap))
            else:
                self.bad("expected ';'")
        end = self.tok
        self.need("}")
        return Node("block", pos, stmts=stmts, tail=tail, last=end.notes)

    def is_item(self):
        t = self.tok
        if t.k != "id":
            return False
        if t.t in ("fn", "struct", "enum", "impl", "trait", "use", "mod", "static", "type", "pub", "macro_rules"):
            return not (t.t == "macro_rules" and not self.at("!", 1))
        if t.t == "const":
            return self.toks[self.i + 1].k == "id"
        if t.t == "unsafe":
            return self.at("fn", 1) or self.at("impl", 1)
        return False

    def expr(self, no_struct=False, stmt=False):
        return self.assign(no_struct, stmt)

    def assign(self, ns, stmt=False):
        pos = self.tok.pos
        left = self.range(ns, stmt)
        if self.tok.k == "op" and self.tok.t in ASSIGN:
            if stmt and self.blocklike(left):
                return left
            op = self.take().t
            return Node("assign", pos, op=op, l=left, r=self.assign(ns))
        return left

    def blocklike(self, e):
        return e.k in ("if", "match", "for", "while", "loop", "block", "unsafe") and not getattr(e, "paren", False)

    def range(self, ns, stmt=False):
        pos = self.tok.pos
        if self.at("..") or self.at("..="):
            op = self.take().t
            hi = None if self.ends(ns) else self.binary(1, ns)
            return Node("range", pos, lo=None, hi=hi, closed=op == "..=")
        left = self.binary(1, ns, stmt)
        if stmt and self.blocklike(left):
            return left
        if self.at("..") or self.at("..="):
            op = self.take().t
            hi = None if self.ends(ns) else self.binary(1, ns)
            return Node("range", pos, lo=left, hi=hi, closed=op == "..=")
        return left

    def ends(self, ns):
        t = self.tok
        return t.k == "end" or (t.k == "op" and t.t in (")", "]", "}", ",", ";", "=>")) or (ns and self.at("{"))

    def binary(self, level, ns, stmt=False):
        pos = self.tok.pos
        left = self.cast(ns, stmt)
        if stmt and self.blocklike(left):
            return left
        while True:
            t = self.tok
            if t.k != "op" or t.t not in BINARY or BINARY[t.t] < level:
                return left
            op = self.take().t
            right = self.binary(BINARY[op] + 1, ns)
            left = Node("binary", pos, op=op, l=left, r=right)

    def cast(self, ns, stmt=False):
        pos = self.tok.pos
        e = self.unary(ns, stmt)
        if stmt and self.blocklike(e):
            return e
        while self.at("as"):
            self.take()
            e = Node("as", pos, e=e, ty=self.type())
        return e

    def unary(self, ns, stmt=False):
        pos = self.tok.pos
        if self.at("-") or self.at("!") or self.at("*"):
            op = self.take().t
            return Node("unary", pos, op=op, e=self.unary(ns))
        if self.at("&") or self.at("&&"):
            twice = self.take().t == "&&"
            mut = self.eat("mut")
            e = Node("ref", pos, mut=mut, e=self.unary(ns))
            return Node("ref", pos, mut=False, e=e) if twice else e
        return self.postfix(ns, stmt)

    def args(self, close=")"):
        out = []
        while not self.at(close):
            notes = self.tok.notes
            e = self.expr()
            if notes and not getattr(e, "notes", None):
                e.notes = notes
            out.append(e)
            if not self.eat(","):
                break
        self.need(close)
        return out

    def postfix(self, ns, stmt=False):
        pos = self.tok.pos
        e = self.primary(ns)
        while True:
            if stmt and self.blocklike(e) and not (self.at(".") or self.at("?")):
                return e
            if self.at("?"):
                self.take()
                e = Node("try", pos, e=e)
            elif self.at("("):
                self.take()
                e = Node("call", pos, f=e, args=self.args())
            elif self.at("["):
                self.take()
                i = self.expr()
                self.need("]")
                e = Node("index", pos, e=e, i=i)
            elif self.at("."):
                notes = self.tok.notes
                self.take()
                t = self.take()
                if t.k == "num":
                    for part in t.t.split("."):
                        e = Node("field", pos, e=e, name=part)
                    continue
                if t.k != "id":
                    self.i -= 1
                    self.bad("expected a field")
                gen = None
                if self.at("::") and self.at("<", 1):
                    self.take()
                    self.take()
                    gen = self.generics_args()
                if self.at("("):
                    self.take()
                    e = Node("method", pos, e=e, name=t.t, gen=gen, args=self.args(), at=t.pos)
                else:
                    e = Node("field", pos, e=e, name=t.t)
                if notes:
                    e.inner_notes = notes
            else:
                return e

    def primary(self, ns):
        t = self.tok
        pos = t.pos
        if t.k in ("num", "str", "rawstr", "bytestr", "byte", "char"):
            return self.literal(self.take())
        if t.k == "life":
            label = self.take().t
            self.need(":")
            e = self.primary(ns)
            e.label = label[1:]
            return e
        if t.k == "op":
            if self.eat("("):
                items = []
                comma = False
                while not self.at(")"):
                    items.append(self.expr())
                    comma = self.eat(",")
                    if not comma:
                        break
                self.need(")")
                if len(items) == 1 and not comma:
                    items[0].paren = True
                    return items[0]
                return Node("tuple", pos, items=items)
            if self.eat("["):
                if self.eat("]"):
                    return Node("array", pos, items=[])
                notes = self.tok.notes
                first = self.expr()
                if notes:
                    first.notes = notes
                if self.eat(";"):
                    n = self.expr()
                    self.need("]")
                    return Node("repeat", pos, e=first, n=n)
                items = [first]
                if self.eat(","):
                    items += self.args("]")
                else:
                    self.need("]")
                return Node("array", pos, items=items)
            if self.at("{"):
                return self.block()
            if self.at("|") or self.at("||"):
                return self.closure(False)
            if self.at("::"):
                path = self.path_expr()
                return self.struct(path) if self.at("{") and not ns and self.struct_ahead(path) else path
            if self.at("<"):
                return self.path_expr()
            if self.at("#"):
                self.attrs()
                return self.primary(ns)
            self.bad("expected an expression")
        if t.k == "id":
            w = t.t
            if w in ("true", "false"):
                return self.literal(self.take())
            if w == "if":
                self.take()
                cond = self.cond()
                then = self.block()
                other = None
                if self.eat("else"):
                    other = self.primary(ns) if self.at("if") else self.block()
                return Node("if", pos, cond=cond, then=then, other=other)
            if w == "match":
                self.take()
                e = self.expr(no_struct=True)
                self.need("{")
                arms = []
                while not self.at("}"):
                    notes, gap = self.tok.notes, self.tok.gap
                    self.attrs()
                    apos = self.tok.pos
                    pat = self.pattern()
                    guard = self.cond() if self.eat("if") else None
                    self.need("=>")
                    body = self.expr(stmt=True)
                    arms.append(Node("arm", apos, pat=pat, guard=guard, body=body, notes=notes, gap=gap))
                    if not self.eat(",") and not self.at("}") and not self.blocklike(body):
                        self.bad("expected ',' after an arm")
                self.need("}")
                return Node("match", pos, e=e, arms=arms)
            if w == "for":
                self.take()
                pat = self.pattern()
                self.need("in")
                it = self.expr(no_struct=True)
                return Node("for", pos, pat=pat, it=it, body=self.block(), label=None)
            if w == "while":
                self.take()
                cond = self.cond()
                return Node("while", pos, cond=cond, body=self.block(), label=None)
            if w == "loop":
                self.take()
                return Node("loop", pos, body=self.block(), label=None)
            if w == "unsafe":
                self.take()
                return Node("unsafe", pos, body=self.block())
            if w == "const" and self.at("{", 1):
                self.take()
                return self.block()
            if w == "move":
                self.take()
                return self.closure(True)
            if w in ("return", "break"):
                self.take()
                label = None
                if w == "break" and self.tok.k == "life":
                    label = self.take().t[1:]
                e = None if self.ends(ns) else self.expr(no_struct=ns)
                return Node(w, pos, e=e, label=label)
            if w == "continue":
                self.take()
                label = self.take().t[1:] if self.tok.k == "life" else None
                return Node("continue", pos, label=label)
            path = self.path_expr()
            if self.at("!") and not self.at("=", 1) and len(path.segs) <= 2 and self.toks[self.i + 1].t in ("(", "[", "{"):
                return self.macro(path)
            if self.at("{") and not ns and self.struct_ahead(path):
                return self.struct(path)
            return path
        self.bad("expected an expression")

    def cond(self):
        """A condition with `let` parts."""
        pos = self.tok.pos
        return self.cond_or(pos)

    def cond_or(self, pos):
        left = self.cond_and(pos)
        while self.at("||"):
            self.take()
            left = Node("binary", pos, op="||", l=left, r=self.cond_and(pos))
        return left

    def cond_and(self, pos):
        left = self.cond_one()
        while self.at("&&"):
            self.take()
            left = Node("binary", pos, op="&&", l=left, r=self.cond_one())
        return left

    def cond_one(self):
        pos = self.tok.pos
        if self.eat("let"):
            pat = self.pattern()
            self.need("=")
            return Node("is", pos, pat=pat, e=self.binary(3, True))
        return self.binary(3, True)

    def struct_ahead(self, path):
        """Whether `{` after a path opens a struct value."""
        if type(path.segs[-1][0]) is not str:
            return False
        if self.at("}", 1):
            return path.segs[-1][0][0].isupper()
        if self.at("..", 1):
            return True
        n = self.toks[self.i + 1]
        if n.k not in ("id", "num"):
            return False
        if self.at(":", 2):
            return True
        return path.segs[-1][0][0].isupper() and (self.at(",", 2) or self.at("}", 2))

    def struct(self, path):
        pos = self.tok.pos
        self.need("{")
        fields = []
        base = None
        while not self.at("}"):
            if self.eat(".."):
                base = self.expr()
                break
            notes = self.tok.notes
            self.attrs()
            name = self.take().t
            fpos = self.tok.pos
            value = self.expr() if self.eat(":") else Node("path", fpos, segs=[(name, None)])
            fields.append((name, value))
            if notes:
                value.notes = notes
            if not self.eat(","):
                break
        self.need("}")
        return Node("struct", pos, path=path, fields=fields, base=base)

    def closure(self, move):
        pos = self.tok.pos
        params = []
        if not self.eat("||"):
            self.need("|")
            while not self.at("|"):
                p = self.pattern_one()
                ty = self.type() if self.eat(":") else None
                params.append((p, ty))
                if not self.eat(","):
                    break
            self.need("|")
        out = self.type() if self.eat("->") else None
        body = self.block() if out else self.expr()
        return Node("closure", pos, params=params, body=body, move=move, out=out)

    def macro(self, path):
        pos = path.pos
        name = path.segs[-1][0]
        self.need("!")
        open_ = self.take().t
        close = {"(": ")", "[": "]", "{": "}"}[open_]
        node = Node("mac", pos, name=name, brace=open_)
        if name == "vec":
            if self.eat(close):
                return node.add(items=[])
            first = self.expr()
            if self.eat(";"):
                n = self.expr()
                self.need(close)
                return Node("repeat", pos, e=first, n=n, vec=True)
            node.add(items=[first])
            if self.eat(","):
                node.items += self.args(close)
            else:
                self.need(close)
            return node
        if name == "matches":
            node.add(e=self.expr())
            self.need(",")
            node.add(pat=self.pattern(), guard=self.expr() if self.eat("if") else None)
            self.eat(",")
            self.need(close)
            return node
        if name == "object":
            node.add(members=[])
            while not self.at(close):
                notes = self.tok.notes
                key = self.literal(self.take()).value
                self.need(":")
                value = self.expr()
                if notes:
                    value.notes = notes
                node.members.append((key, value))
                if not self.eat(","):
                    break
            self.need(close)
            return node
        if name in FORMATS:
            node.add(items=[])
            while not self.at(close):
                if self.tok.k == "id" and self.at("=", 1):
                    n = self.ident()
                    self.take()
                    e = self.expr()
                    e.argname = n
                    node.items.append(e)
                else:
                    node.items.append(self.expr())
                if not self.eat(","):
                    break
            self.need(close)
            return node
        node.toks = self.raw_tokens(close)
        return node

    def raw_tokens(self, close):
        """The tokens up to the bracket that closes, which is taken too."""
        out = []
        stack = [close]
        pairs = {"(": ")", "[": "]", "{": "}"}
        while True:
            t = self.take()
            if t.k == "end":
                self.bad("open macro")
            if t.k == "op":
                if t.t in pairs:
                    stack.append(pairs[t.t])
                elif t.t == stack[-1]:
                    stack.pop()
                    if not stack:
                        return out
            out.append(t)

    # -- items ------------------------------------------------------------

    def attrs(self, head=False):
        """The attributes before an item, or with `head` only those of the whole file."""
        out = []
        while self.at("#") and (not head or self.at("!", 1)):
            self.take()
            self.eat("!")
            self.need("[")
            toks = self.raw_tokens("]")
            out.append("".join(t.t + (" " if t.t == "," else "") for t in toks))
        return out

    def file(self):
        items = []
        head = self.tok.notes
        attrs = []
        while self.at("#") and self.at("!", 1):
            attrs += self.attrs(head=True)
        while self.tok.k != "end":
            notes, gap = self.tok.notes, self.tok.gap
            a = self.attrs()
            notes = notes + (self.tok.notes if a else [])
            item = self.item(a)
            item.notes = notes
            item.gap = gap
            items.append(item)
        return Node("file", 0, items=items, attrs=attrs, notes=head, last=self.tok.notes)

    def params_generic(self):
        """`<T: A + B, const N: usize>` after a name."""
        out = []
        if not self.at("<"):
            return out
        self.take()
        while not self.at(">"):
            if self.tok.k == "life":
                self.take()
                if self.eat(":"):
                    self.bounds()
            elif self.eat("const"):
                name = self.ident()
                self.need(":")
                out.append((name, [], self.type()))
            else:
                name = self.ident()
                b = self.bounds() if self.eat(":") and not self.at(",") and not self.at(">") else []
                if self.eat("="):
                    self.type()
                out.append((name, b, None))
            if not self.eat(","):
                break
        if not self.split(">"):
            self.bad("expected '>'")
        return out

    def where(self):
        out = []
        if self.eat("where"):
            while not (self.at("{") or self.at(";")):
                if self.tok.k == "life":
                    self.take()
                    self.need(":")
                    self.bounds()
                else:
                    ty = self.type()
                    self.need(":")
                    out.append((ty, self.bounds()))
                if not self.eat(","):
                    break
        return out

    def item(self, attrs):
        pos = self.tok.pos
        public = False
        if self.eat("pub"):
            public = True
            if self.at("(") and (self.at("crate", 1) or self.at("super", 1) or self.at("in", 1) or self.at("self", 1)):
                self.take()
                public = self.take().t
                while not self.eat(")"):
                    self.take()
        node = self.item_body(pos)
        node.end = self.toks[self.i - 1].end
        node.public = public
        node.attrs = attrs
        return node

    def item_body(self, pos):
        if self.at("const") and self.at("fn", 1) or self.at("unsafe") and self.at("fn", 1) or self.at("extern") and not self.at("crate", 1):
            word = self.take().t
            if self.tok.k == "str":
                self.take()
            if self.at("{"):
                self.take()
                return Node("extern", pos, toks=self.raw_tokens("}"))
            fn = self.item_body(pos)
            setattr(fn, word, True)
            return fn
        if self.eat("fn"):
            name = self.ident()
            gen = self.params_generic()
            self.need("(")
            params = []
            me = None
            while not self.at(")"):
                self.attrs()
                p = self.tok.pos
                if self.me_ahead():
                    ref = self.eat("&")
                    if self.tok.k == "life":
                        self.take()
                    mut = self.eat("mut")
                    self.need("self")
                    ty = self.type() if self.eat(":") else None
                    me = Node("me", p, ref=ref, mut=mut, ty=ty)
                else:
                    pat = self.pattern_one()
                    self.need(":")
                    params.append((pat, self.type()))
                if not self.eat(","):
                    break
            self.need(")")
            out = self.type() if self.eat("->") else None
            where = self.where()
            body = None if self.eat(";") else self.block()
            return Node("fn", pos, name=name, gen=gen, me=me, params=params, out=out, where=where, body=body)
        if self.eat("struct"):
            name = self.ident()
            gen = self.params_generic()
            where = self.where()
            if self.eat(";"):
                return Node("structdef", pos, name=name, gen=gen, fields=[], tuple=False, unit=True)
            if self.eat("("):
                fields = []
                while not self.at(")"):
                    self.attrs()
                    pub = self.field_public()
                    fields.append(Node("fielddef", self.tok.pos, name=str(len(fields)), ty=self.type(), public=pub, notes=[]))
                    if not self.eat(","):
                        break
                self.need(")")
                self.where()
                self.need(";")
                return Node("structdef", pos, name=name, gen=gen, fields=fields, tuple=True, unit=False)
            self.need("{")
            return Node("structdef", pos, name=name, gen=gen, fields=self.fields(), tuple=False, unit=False)
        if self.eat("enum"):
            name = self.ident()
            gen = self.params_generic()
            self.where()
            self.need("{")
            variants = []
            while not self.at("}"):
                notes = self.tok.notes
                attrs = self.attrs()
                vpos = self.tok.pos
                vname = self.ident()
                v = Node("variant", vpos, name=vname, items=None, fields=None, value=None, notes=notes, attrs=attrs)
                if self.eat("("):
                    v.items = []
                    while not self.at(")"):
                        v.items.append(self.type())
                        if not self.eat(","):
                            break
                    self.need(")")
                elif self.eat("{"):
                    v.fields = self.fields()
                if self.eat("="):
                    v.value = self.expr()
                variants.append(v)
                if not self.eat(","):
                    break
            self.need("}")
            return Node("enumdef", pos, name=name, gen=gen, variants=variants)
        if self.at("impl") or self.at("unsafe") and self.at("impl", 1):
            self.eat("unsafe")
            self.need("impl")
            gen = self.params_generic()
            self.eat("!")
            ty = self.type()
            trait = None
            if self.eat("for"):
                trait = ty
                ty = self.type()
            where = self.where()
            self.need("{")
            return Node("impldef", pos, gen=gen, trait=trait, ty=ty, where=where, items=self.members())
        if self.eat("trait"):
            name = self.ident()
            gen = self.params_generic()
            bounds = self.bounds() if self.eat(":") else []
            self.where()
            self.need("{")
            return Node("traitdef", pos, name=name, gen=gen, bounds=bounds, items=self.members())
        if self.at("const") or self.at("static"):
            word = self.take().t
            mut = self.eat("mut")
            name = self.ident()
            self.need(":")
            ty = self.type()
            value = self.expr() if self.eat("=") else None
            self.need(";")
            return Node("constdef", pos, name=name, ty=ty, value=value, static=word == "static", mut=mut)
        if self.eat("type"):
            name = self.ident()
            gen = self.params_generic()
            bounds = self.bounds() if self.eat(":") else []
            ty = self.type() if self.eat("=") else None
            self.need(";")
            return Node("typedef", pos, name=name, gen=gen, ty=ty)
        if self.eat("use"):
            tree = self.use_tree()
            self.need(";")
            return Node("use", pos, tree=tree)
        if self.eat("extern"):
            self.need("crate")
            name = self.ident()
            self.need(";")
            return Node("externcrate", pos, name=name)
        if self.eat("mod"):
            name = self.ident()
            if self.eat(";"):
                return Node("moddef", pos, name=name, items=None)
            self.need("{")
            items = []
            while not self.at("}"):
                notes, gap = self.tok.notes, self.tok.gap
                a = self.attrs()
                item = self.item(a)
                item.notes = notes
                item.gap = gap
                items.append(item)
            self.need("}")
            return Node("moddef", pos, name=name, items=items)
        if self.at("macro_rules"):
            self.take()
            self.need("!")
            name = self.ident()
            self.need("{")
            return Node("macrodef", pos, name=name, toks=self.raw_tokens("}"))
        if self.tok.k == "id" and (self.at("!", 1) or self.at("::", 1)):
            path = self.path_expr()
            self.need("!")
            open_ = self.take().t
            close = {"(": ")", "[": "]", "{": "}"}[open_]
            toks = self.raw_tokens(close)
            self.eat(";")
            return Node("macitem", pos, name=path.segs[-1][0], toks=toks)
        self.bad("expected an item")

    def me_ahead(self):
        j = self.i
        t = self.toks
        if t[j].t == "&" and t[j].k == "op":
            j += 1
            if t[j].k == "life":
                j += 1
        if t[j].t == "mut":
            j += 1
        return t[j].t == "self" and t[j].k == "id"

    def field_public(self):
        if self.eat("pub"):
            if self.at("(") and (self.at("crate", 1) or self.at("super", 1) or self.at("in", 1)):
                while not self.eat(")"):
                    self.take()
            return True
        return False

    def fields(self):
        out = []
        while not self.at("}"):
            notes = self.tok.notes
            self.attrs()
            pub = self.field_public()
            pos = self.tok.pos
            name = self.ident()
            self.need(":")
            out.append(Node("fielddef", pos, name=name, ty=self.type(), public=pub, notes=notes))
            if not self.eat(","):
                break
        self.need("}")
        return out

    def members(self):
        out = []
        while not self.at("}"):
            notes, gap = self.tok.notes, self.tok.gap
            a = self.attrs()
            notes = notes + (self.tok.notes if a else [])
            item = self.item(a)
            item.notes = notes
            item.gap = gap
            out.append(item)
        self.need("}")
        return out

    def use_tree(self):
        """A list of (path, name) pairs. A glob has the name `*`."""
        prefix = []
        far = self.eat("::")
        while True:
            if self.eat("*"):
                return [(prefix, "*")]
            if self.eat("{"):
                out = []
                while not self.at("}"):
                    out += [(prefix + p, n or prefix[-1]) for p, n in self.use_tree()]
                    if not self.eat(","):
                        break
                self.need("}")
                return out
            name = self.ident()
            if self.eat("::"):
                prefix = prefix + ["::" + name if far and not prefix else name]
                continue
            shown = self.ident() if self.eat("as") else None
            if shown is None and name != "self":
                shown = name
            elif shown is None and prefix:
                shown = prefix[-1]
            if far and not prefix:
                name = "::" + name
            return [(prefix if name == "self" else prefix + [name], shown)]


def parse(text, name="?"):
    return Parser(text, name).file()
