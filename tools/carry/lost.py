"""Looks for things that Rattle's text says and the written text doesn't: calls, fields, texts, numbers and sums.

A rule that gets lost on the way still compiles, so nobody would notice. This compares each function with what was
made of it. A line is a hint for a person: some things are said in another way on purpose.
"""

import re
from collections import Counter

from infer import short

LIBRARY = ("std", "postgres", "crypto")
# Steps of the library that keep their names.
SAME = re.compile(r"(checked|saturating|wrapping)_\w+|min|max|clamp|abs|round|floor|ceil|trunc|sqrt|powi|powf|sort\w*|dedup|retain|truncate|reverse|push|extend|insert|remove|rev")
OTHER = {"powi": "pow", "powf": "pow", "extend": "extend|append|push", "insert": "insert|put|set", "remove": "remove|take|delete", "retain": "retain",
         "rev": "rev|reverse|down|- 1", "sort_unstable": "sort|best|key_order", "push": "push|\\["}
WORD = re.compile(r"[A-Za-z][A-Za-z0-9]*")


def nodes(root):
    """Everything below a node, with what macros stand for."""
    todo = [root]
    while todo:
        n = todo.pop()
        if isinstance(n, (list, tuple)):
            todo.extend(n)
            continue
        if not hasattr(n, "parts"):
            continue
        yield n
        if n.k == "mac" and getattr(n, "expanded", None) is not None:
            todo.append(n.expanded)
            continue
        for name, x in n.parts():
            if name not in ("attrs", "ty", "gen", "out"):
                todo.append(x)


def acts(fn):
    """Whether a function changes something that it gets."""
    tys = list(getattr(fn, "param_tys", None) or [])
    if getattr(fn, "me", None) is not None and getattr(fn.me, "local", None) is not None:
        tys.append(fn.me.local.ty)
    return any(t.k == "ref" and t.d for t in map(short, tys))


def said(f):
    """What a function says, as counted words, and the names of the called functions that change something."""
    calls, fields, words, numbers, steps, acting = Counter(), Counter(), Counter(), Counter(), Counter(), set()
    for n in nodes(f.body):
        if n.k == "call" and n.f.k == "path" and getattr(n.f, "fn", None) is not None:
            mod = getattr(n.f.fn, "mod", None)
            if mod is None or mod.pkg.name not in LIBRARY:
                calls[n.f.fn.name] += 1
                if acts(n.f.fn):
                    acting.add(n.f.fn.name)
        elif n.k == "method":
            if getattr(n, "fn", None) is not None and n.fn_mod.pkg.name not in LIBRARY:
                calls[n.name] += 1
                if acts(n.fn):
                    acting.add(n.name)
            elif SAME.fullmatch(n.name):
                steps[n.name] += 1
        elif n.k == "field" and not n.name.isdigit():
            fields[n.name] += 1
        elif n.k == "str":
            words.update(WORD.findall(n.value))
        elif n.k == "num":
            numbers[plain_number(n.text)] += 1
    return calls, fields, words, numbers, steps, acting


def plain_number(text):
    text = text.replace("_", "").lower()
    try:
        if text[:2] in ("0x", "0b"):
            return str(int(text, 0))
        x = float(text)
        return str(int(x)) if x == int(x) else repr(x)
    except (ValueError, OverflowError):
        return text


def lost(f, text):
    """Lines about one function."""
    if f.body is None:
        return []
    calls, fields, words, numbers, steps, acting = said(f)
    body = text[text.find("{") + 1:] if "{" in text else text
    out = []
    for name, n in calls.items():
        have = len(re.findall(rf"(?<![A-Za-z0-9])(?:\w*_)?{re.escape(name)}(?:_\d+)?\b", body))
        if have < n:
            out.append(f"call {name} {n} > {have}")
        elif name in acting:
            have = len(re.findall(rf"(?<![A-Za-z0-9])(?:\w*_)?{re.escape(name)}(?:_\d+)?\(", body))
            if have > n:
                out.append(f"again {name} {n} < {have}")
    for name, n in fields.items():
        have = len(re.findall(rf"\b{re.escape(name)}\b", body))
        if have < n:
            out.append(f"field {name} {n} > {have}")
    have = Counter(WORD.findall(re.sub(r"\\u\{\w+\}|\\.", " ", body)))
    gone = [w for w, n in words.items() if have[w] < n]
    if gone:
        out.append("words " + " ".join(gone[:12]))
    have = Counter(plain_number(x) for x in re.findall(r"(?<![\w.])\d[\w.]*\b", re.sub(r"(?<=\d)[ui](?:8|16|32|64)\b", "", body)))
    gone = [x for x, n in numbers.items() if x not in ("0", "1") and have[x] < n]
    if gone:
        out.append("numbers " + " ".join(gone[:12]))
    for name, n in steps.items():
        have = len(re.findall(rf"(?:\b|_)(?:{OTHER.get(name, re.escape(name))})", body))
        if have < n:
            out.append(f"step {name} {n} > {have}")
    return out
