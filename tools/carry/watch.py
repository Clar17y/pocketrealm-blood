"""Notices a change of a piece of Rattle that has its Blood version written by hand."""

import hashlib
import os

from syntax import lex

FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "by_hand", "originals.txt")
# Blood has packages of its own for what these do.
FOREIGN = "realm/foreign/"


def place(mod):
    return mod.file.replace("\\", "/").split("/public/")[-1]


def pieces(mod):
    """Everything in this module as (name, node)."""
    for item in mod.items:
        if item.k in ("use", "moddef"):
            continue
        if item.k != "impldef":
            yield getattr(item, "name", item.k), item
            continue
        names = [x.segs[-1][0] for x in (item.trait, item.ty) if x is not None and hasattr(x, "segs")]
        for one in item.items:
            yield ".".join([*reversed(names), getattr(one, "name", one.k)]), one


def prints(mods, left):
    """The fingerprint of each original by its file and name. `left` has those that the translator has left out for a piece in
    `by_hand`, as (module, name, node), and nothing of `mods` was translated. Comments and spaces don't count."""
    found, words = {}, {}
    for mod, name, item in [*((m, name, item) for m in mods for name, item in pieces(m)), *left]:
        if place(mod).startswith(FOREIGN):
            continue
        if mod.file not in words:
            words[mod.file] = lex(mod.text, mod.file)
        found.setdefault((place(mod), name), {})[item.pos] = " ".join(x.t for x in words[mod.file] if item.pos <= x.pos < item.end)
    return {key: hashlib.sha256("\n".join(x for _, x in sorted(texts.items())).encode()).hexdigest()[:16] for key, texts in found.items()}


def write(now):
    with open(FILE, "w", encoding="utf8", newline="\n") as f:
        f.write("".join(f"{mark} {file} {name}\n" for (file, name), mark in sorted(now.items())))


def changed(now):
    """What a person has to look at, in words."""
    before = {}
    if os.path.exists(FILE):
        with open(FILE, encoding="utf8") as f:
            for line in f:
                mark, file, name = line.rstrip("\n").split(" ", 2)
                before[file, name] = mark
    return [f"{file} {name} {'is new' if key not in before else 'is gone' if key not in now else 'has changed'}"
            for key in sorted(before.keys() | now.keys()) for file, name in [key] if before.get(key) != now.get(key)]
