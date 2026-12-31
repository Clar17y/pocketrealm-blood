"""Compares replays of the recorded suites with the differences that are accepted for the Rattle server.

    python -B tools/lab/judge.py FOLDER... [--public DIR]

Every folder holds the outputs of `suites.py`. One line per suite: its steps, what differs from the original, and whether
exactly the same differs in the Rattle server. The comparison itself is Rattle's own (realm/online/compare/named.py).

Rattle's list comes from a server that is alone in its world. This one always shares its world through Redis, so it also
keeps the locks of the original there. Where a step of the list is missing for that reason, it equals the original.
"""
import argparse, collections, json, pathlib, sys

sys.dont_write_bytecode = True
parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("folders", nargs="+", type=pathlib.Path)
parser.add_argument("--public", type=pathlib.Path, default=pathlib.Path("C:/dev/PocketRealm-Rattle/public"))
parser.add_argument("--most", type=int, default=6, help="shown errors per suite")
parser.add_argument("--quiet", action="store_true", help="only suites with errors")
args = parser.parse_args()
sys.path.insert(0, str(args.public / "realm/online/compare"))
import named

groups = named.decode((args.public / "online/server/differences.json").read_text(encoding="utf-8"))
found = {}
for folder in args.folders:
    for path in sorted(folder.glob("*.out")):
        rows = collections.defaultdict(list)
        ends = {}
        # The lab writes the rows to one stream and the summaries to the other.
        for line in path.read_text(encoding="utf-8").splitlines() + path.with_suffix(".err").read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if match := named.SUMMARY.fullmatch(line):
                ends[match[1]] = line
            elif line.startswith("{"):
                rows[json.loads(line)["suite"]].append(line)
        # A later folder replaces the result of an earlier one.
        for suite, end in ends.items():
            found[suite] = rows[suite] + [end]
good = 0
for suite, lines in sorted(found.items()):
    ours = [g for g in groups if g["suite"] == suite]
    try:
        errors, turned = named.compare(lines, ours)
    except ValueError as why:
        errors, turned = [("unreadable", suite, str(why), "")], {}
    all_fields = collections.Counter((suite, g["step"]) for g in ours for _ in g["fields"])
    missing = collections.Counter(e[1:3] for e in errors if e[0] == "unused")
    # A step that shows only a part of an accepted difference is neither the original nor Rattle.
    partly = [("partly", *step, f" {n} of {all_fields[step]} fields are missing") for step, n in missing.items() if n != all_fields[step]]
    errors = [e for e in errors if e[0] != "unused"] + partly
    steps = named.SUMMARY.fullmatch(lines[-1])
    good += not errors
    if errors:
        word = f"{len(errors)} ERRORS"
    elif steps[3] == "0":
        word = "as the original" + (f", also in {len(missing)} steps where Rattle alone differs" if missing else "")
    else:
        word = f"as Rattle, {len(all_fields) - len(missing)} accepted steps" + (f", and {len(missing)} more as the original" if missing else "")
    if errors or not args.quiet:
        print(f"{suite:22} {steps[2]:>4} steps  {steps[3]:>4} fields differ  {word}{'  (a race in its other order)' if turned else ''}")
    for error in errors[:args.most]:
        print("      ", *(str(x) for x in error))
print(f"{good} of {len(found)} suites are right, {sum(int(named.SUMMARY.fullmatch(x[-1])[2]) for x in found.values())} steps")
sys.exit(good != len(found))
