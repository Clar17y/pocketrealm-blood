"""Compares the speed of two servers with the speed test of Rattle's laboratory (online/reference, `bench`).

    python -B tools/lab/speed.py FIRST SECOND OUT [--public DIR] [OPTION...] [PLAYERS... | --people LIST]

FIRST and SECOND are Linux programs like the one of `realm.standstill.main`. Rattle's page about its measurements explains the
options, such as `--cpus 0.5 --memory 512`, and what the players do. Both servers get the same settings, share their world and
use Redis. They take turns, and each trial starts with a fresh copy of the same data. Whoever goes first in a pair can be faster
for no better reason, so everything runs twice, the second time the other way round.

OUT/1 and OUT/2 keep every number. There FIRST is called `original` and SECOND `candidate`. At the end come Rattle's tables of both
runs. Nothing else should run on the machine meanwhile.
"""
import argparse, contextlib, dataclasses, io, os, pathlib, sys

sys.dont_write_bytecode = True
parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False)
parser.add_argument("first", type=pathlib.Path)
parser.add_argument("second", type=pathlib.Path)
parser.add_argument("out", type=pathlib.Path)
parser.add_argument("--public", type=pathlib.Path, default=pathlib.Path("C:/dev/PocketRealm-Rattle/public"))
parser.add_argument("--game", default="C:/dev/PocketRealm-Rattle/experiment/turns-lab")
for name in ("--cpus", "--memory", "--storage"):
    parser.add_argument(name)
args, players = parser.parse_known_args()
first, second, out, public = (path.resolve() for path in (args.first, args.second, args.out, args.public))
os.chdir(public)
sys.path.insert(0, str(public))
from online.reference import lab, timings

lab.original = lambda docker, opt: dataclasses.replace(
    lab.candidate(docker, argparse.Namespace(**{**vars(opt), "server": first})), name="original")
settings = ["SHARED_WORLD=1", "ALLOW_INSECURE_REDIS=1", "CONNECTIONS=16384"]
options = [word for one in settings for word in ("--server-env", one)]
options += [word for name in ("cpus", "memory", "storage") if getattr(args, name) for word in (f"--{name}", getattr(args, name))]
runs = [out / "1", out / "2"]
for run, turned in zip(runs, ([], ["--reverse"])):
    if lab.main(["--game", args.game, "--server", str(second), *options, "--output", str(run), "bench", *players, *turned]):
        sys.exit(f"speed: the run {run} has failed")
with contextlib.redirect_stdout(io.StringIO()) as tables:
    timings.main([str(run) for run in runs])
text = tables.getvalue()
for old, new in {"Original": "First", "original": "first", "Candidate": "Second", "candidate": "second"}.items():
    text = text.replace(old, new)
print(text)
