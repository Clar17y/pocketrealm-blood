"""Plays Rattle's scenes for two servers on one world (online/together) with any two programs.

    python -B tools/lab/together.py FIRST SECOND [--later COMMIT] [--logs FOLDER] [SCENE...]

FIRST and SECOND are `original`, `later` for the TypeScript server of the commit after `--later`, or the path of a Linux
program that takes the settings of the Rattle server, such as the one of `realm.main`. FIRST is site `a` on port 4000 and
SECOND site `b` on port 4001. The scenes treat every program like a Rattle server. All of them take about ten minutes. The
original has no shared numbers, so it can't play `numbers`, `sets`, `costs` and `balance`. More scenes can come from the
folder of `--more`. With `--statements` the folder of `--logs` also gets what PostgreSQL has written, with every statement.
With `--late MS` each answer of the database comes so many milliseconds later, and the folder gets every packet (late.mjs).
"""
import argparse, contextlib, os, pathlib, subprocess, sys, time

sys.dont_write_bytecode = True
parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("first")
parser.add_argument("second")
parser.add_argument("scenes", nargs="*")
parser.add_argument("--later", metavar="COMMIT")
parser.add_argument("--logs", type=pathlib.Path)
parser.add_argument("--more", type=pathlib.Path)
parser.add_argument("--statements", action="store_true")
parser.add_argument("--late", type=float, metavar="MS")
parser.add_argument("--public", type=pathlib.Path, default=pathlib.Path("C:/dev/PocketRealm-Rattle/public"))
parser.add_argument("--game", default="C:/dev/PocketRealm-Rattle/experiment/turns-lab")
args = parser.parse_args()
sites = {4000: args.first, 4001: args.second}
programs = {port: pathlib.Path(name).resolve() for port, name in sites.items() if name not in ("original", "later")}
logs = ["--logs", str(args.logs.resolve())] if args.logs else []
more = args.more and args.more.resolve()
folder = args.logs and args.logs.resolve()
late = pathlib.Path(__file__).resolve().parent / "late.mjs"
if args.logs:
    args.logs.mkdir(parents=True, exist_ok=True)
os.chdir(args.public)
sys.path.insert(0, os.getcwd())
from online.sandbox import CommandError
from online.reference import lab as reference
from online.together import lab

# The original's image has no glibc. The other laboratory runs its programs in this one.
GLIBC = "swift:6.2-noble"
start, plain = lab.server, reference.IMAGE
direct, settings = reference.DATABASE, reference.SERVER_ENV


@contextlib.contextmanager
def server(docker, kind, port, network, opt, image):
    """Each site has its own program, and with `--late` its own way to the database."""
    with contextlib.ExitStack() as stack:
        if args.late is not None:
            files = tar({"late.mjs": late.read_bytes()})
            way = stack.enter_context(plainly(docker, plain, ["--entrypoint", "node"], ["/tmp/late.mjs", str(port + 1000), str(args.late)],
                                              network=network, archive=files))
            while b"ready" not in written(docker, way).stdout:
                time.sleep(0.05)
            reference.DATABASE = direct.replace(":5432/", f":{port + 1000}/")
            reference.SERVER_ENV = settings | {"DATABASE_URL": reference.DATABASE}
        reference.IMAGE = GLIBC if port in programs else plain
        try:
            site = start(docker, kind, port, network, argparse.Namespace(server=programs.get(port), server_env=opt.server_env), image)
        finally:
            reference.IMAGE, reference.DATABASE, reference.SERVER_ENV = plain, direct, settings
        yield stack.enter_context(site)
        if args.late is not None and folder:
            (folder / f"packets-{port}.log").write_bytes(written(docker, way).stdout)


def written(docker, cid):
    return subprocess.run([*docker, "logs", cid], capture_output=True, timeout=120)


def run(*command, **more):
    """An image of a later version that is there already is not built again."""
    if "build" in command:
        image = command[command.index("-t") + 1]
        if subprocess.run([*command[:command.index("build")], "image", "inspect", image], capture_output=True).returncode == 0:
            return ""
    return simply(*command, **more)


def pack(files):
    """The scenes on their way into the container."""
    if any(name.startswith("together/") for name in files):
        files = files | {f"together/scenarios/{path.name}": path.read_bytes() for path in more}
    return tar(files)


@contextlib.contextmanager
def container(docker, image, options, command, **more):
    """Lets PostgreSQL write down every statement with its time and its connection."""
    is_database = args.statements and image == lab.PG_IMAGE
    if is_database:
        command = [*command, "-c", "log_statement=all", "-c", "log_line_prefix=%m %p "]
    with plainly(docker, image, options, command, **more) as cid:
        yield cid
        if is_database:
            (folder / "statements.log").write_bytes(written(docker, cid).stderr)


plainly, lab.container = lab.container, container
simply, lab._run = lab._run, run
more = sorted(more.glob("*.mjs")) if more else []
tar, known = reference.tar, lab.scenarios()
reference.tar = pack
lab.scenarios = lambda: known if not args.scenes else sorted({*known, *(path.stem for path in more)})
lab.server = server
kinds = ["rattle" if port in programs else name for port, name in sites.items()]
some = ["--server", str(next(iter(programs.values())))] if programs else []
some += ["--later", args.later] if args.later else []
try:
    sys.exit(lab.main(["--game", args.game, *some, *logs, *kinds, *args.scenes]))
except CommandError as error:
    sys.exit(f"together: {error}")
