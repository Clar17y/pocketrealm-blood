"""Plays Rattle's scenes for two servers on one world (online/together) with any two programs.

    python -B tools/lab/together.py FIRST SECOND [--logs FOLDER] [SCENE...]

FIRST and SECOND are `original` or the path of a Linux program that takes the settings of the Rattle server, such as the
one of `realm.main`. FIRST is site `a` on port 4000 and SECOND site `b` on port 4001. The scenes treat every program like
a Rattle server. All of them take about ten minutes.
"""
import argparse, os, pathlib, sys

sys.dont_write_bytecode = True
parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("first")
parser.add_argument("second")
parser.add_argument("scenes", nargs="*")
parser.add_argument("--logs", type=pathlib.Path)
parser.add_argument("--public", type=pathlib.Path, default=pathlib.Path("C:/dev/PocketRealm-Rattle/public"))
parser.add_argument("--game", default="C:/dev/PocketRealm-Rattle/experiment/turns-lab")
args = parser.parse_args()
programs = {port: pathlib.Path(name).resolve() for port, name in ((4000, args.first), (4001, args.second)) if name != "original"}
logs = ["--logs", str(args.logs.resolve())] if args.logs else []
if args.logs:
    args.logs.mkdir(parents=True, exist_ok=True)
os.chdir(args.public)
sys.path.insert(0, str(args.public))
from online.sandbox import CommandError
from online.reference import lab as reference
from online.together import lab

# The original's image has no glibc. The other laboratory runs its programs in this one.
GLIBC = "swift:6.2-noble"
start, plain = lab.server, reference.IMAGE


def server(docker, kind, port, network, opt):
    """Each site has its own program."""
    reference.IMAGE = GLIBC if port in programs else plain
    try:
        return start(docker, kind, port, network, argparse.Namespace(server=programs.get(port), server_env=opt.server_env))
    finally:
        reference.IMAGE = plain


lab.server = server
kinds = ["original" if name == "original" else "rattle" for name in (args.first, args.second)]
some = ["--server", str(next(iter(programs.values())))] if programs else []
try:
    sys.exit(lab.main(["--game", args.game, *some, *logs, *kinds, *args.scenes]))
except CommandError as error:
    sys.exit(f"together: {error}")
