"""The list of all actions. Rattle keeps an action as "something that can act", Blood as one of the kinds listed here."""

from base import braces, brief, full
from change import DESK
from infer import Ty
from spell import ROOT

# The functions of an action: parameters, result, failure, and what an action does that doesn't say it itself.
TX = f"mut tx: {ROOT}.works.Tx"
FAULT = f"{ROOT}.works.Fault"
FUNCTIONS = [
    ("players", "", "Vec<str>", None, None),
    ("shared_keys", "", "Vec<str>", None, "[]"),
    ("mode", "", f"{ROOT}.works.Mode", None, None),
    ("may_have_saved", "", "bool", None, "false"),
    ("seed", "", "u32", None, None),
    ("locks", TX + ", as_of: u64", f"{ROOT}.works.Locks", FAULT, f"{ROOT}.works.Locks.default()"),
    ("roster", TX + f", roots: [{ROOT}.works.Root]", "Vec<str>", FAULT, "x.players()"),
    ("guilds", TX + ", ids: [str]", "Vec<str>", FAULT, "[]"),
    ("as_saved", "", "bool", None, "false"),
    ("enter", TX, f"Option<{ROOT}.works.Done>", f"{ROOT}.works.Failure", ".None"),
    ("leave", "known: bool", None, None, "()"),
    ("run", TX, f"{ROOT}.works.Done", FAULT, None),
]
# What is said about the place of an action that has been taken out.
GONE = {"players": "[]", "mode": ".One", "seed": "0"}


def find_acts(world, mods, writer):
    """The implementations of `Act`, and a name for each."""
    found = []
    for m in mods:
        for imp in m.impls:
            if imp.trait is not None and imp.trait.segs[-1][0] == "Act" and getattr(imp, "me_ty", None) is not None:
                if imp.me_ty.k == "adt" and writer.space(imp.me_ty.d.mod) == DESK:
                    imp.me_ty = Ty("adt", [], imp.me_ty.d)
                if imp.me_ty.k == "adt" and not imp.me_ty.a:
                    found.append((m, imp))
    names = [imp.me_ty.d.name for _, imp in found]
    for m, imp in found:
        d = imp.me_ty.d
        name = d.name
        if writer.space(d.mod) == DESK:
            name = "Errand"
        if names.count(name) > 1:
            space = writer.space(d.mod).split(".")
            name = space[-1].replace("r#", "").capitalize() + name
        writer.acts[d] = name
    return found


def errands_text(writer):
    """What a bot can ask for, and who answers it."""
    out = ["/// What a bot asks for, with the checked fields of its request.\nenum Errand " + braces(
        [kind + (" { " + ", ".join(f"{a}: {b}" for a, b in fields) + " }" if fields else "") + "," for kind, fields, _ in writer.errands], 0)]
    node = ("errand", "run")
    writer.names[DESK + ".Action.run"] = node
    writer.calls[node] = {name for _, _, name in writer.errands}
    rows = []
    for kind, fields, name in writer.errands:
        names = ", ".join(a for a, _ in fields)
        rows.append(f".{kind}{' { ' + names + ' }' if names else ''} => {name}(mut tx, me.request{', ' + names if names else ''})?")
    head = f"fn Action.run(me: Action, {TX}) -> {ROOT}.works.Done\ue300{len(writer.heads)}\ue300 fails {{ {FAULT} }}"
    writer.heads.append(node)
    out.append(head + " {\n    match me.errand " + indented(braces(rows, 0)) + "\n}")
    return "\n" + "\n\n".join(out) + "\n"


def acts_text(writer, impls):
    writer.here = ROOT + ".acts"
    rows = ["/// An action that is away while it changes itself.", "Gone,"]
    rows += [f"{writer.acts[imp.me_ty.d]}({writer.ty(imp.me_ty)})," for _, imp in impls]
    out = ["/// Everything that the board can carry out.\nenum Act " + braces(rows, 0)]
    for name, params, value, error, default in FUNCTIONS:
        fns = {}
        for _, imp in impls:
            f = next((x for x in imp.items if x.k == "fn" and x.name == name), None)
            fns[imp.me_ty.d] = f
        changes = any(f is not None and (f, 0) in writer.changes for f in fns.values())
        args = ", ".join(("mut " if p.startswith("mut ") else "") + p.replace("mut ", "").split(":")[0] for p in split(params))
        node = ("act", name)
        writer.names[f"{writer.here}.Act.{name}"] = node
        called = {imp.me_ty.d: writer.own_name(imp, fns[imp.me_ty.d]) for _, imp in impls if fns[imp.me_ty.d] is not None}
        writer.calls[node] = {f"{writer.space(d.mod)}.{d.name}.{x}" for d, x in called.items()}
        head = f"fn Act.{name}({'mut ' if changes else ''}me: Act{', ' + params if params else ''})"
        head += f" -> {value}" if value else ""
        head += f"\ue300{len(writer.heads)}\ue300"
        writer.heads.append(node)
        head += f" fails {{ {error} }}" if error else ""
        rows = []
        for _, imp in impls:
            d = imp.me_ty.d
            f = fns[d]
            own = f is not None
            call = f"x.{called[d]}({args})" if own else default
            if not changes:
                asks = "x" if "x." in call else "_"
                rows.append(f".{writer.acts[d]}({asks}) => {call}{'?' if own and error else ''}")
                continue
            lines = ["let x = move x"]
            if own and error:
                lines += [f"let r = try {call}", f"me = .{writer.acts[d]}(move x)", "r?"]
            elif value is None:
                lines += [call] if own else []
                lines += [f"me = .{writer.acts[d]}(move x)"]
            else:
                lines += [f"let r: {value} = {call}", f"me = .{writer.acts[d]}(move x)", "r"]
            rows.append(f".{writer.acts[d]}(x) => " + braces(lines, 0))
        gone = "fail .BadRow" if name == "run" else GONE.get(name, "[]" if name == "roster" else default)
        rows.append(f".Gone => {gone}")
        at = "std.mem.replace(mut me, .Gone)" if changes else "me"
        out.append(f"{head} {{\n    match {at} " + indented(braces(rows, 0)) + "\n}")
    return brief(full("\n\n".join(out))) + "\n"


def indented(text):
    head, *rest = text.split("\n")
    return "\n".join([head] + ["    " + x if x else x for x in rest])


def split(params):
    """Parameters, cut at the commas between them."""
    out, depth, last = [], 0, 0
    for i, c in enumerate(params):
        depth += c in "<[(" 
        depth -= c in ">])"
        if c == "," and depth == 0:
            out.append(params[last:i].strip())
            last = i + 1
    if params[last:].strip():
        out.append(params[last:].strip())
    return out
