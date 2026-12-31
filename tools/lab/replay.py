"""Replays recorded suites against a test server, several labs at once.

    python -B tools/lab/replay.py PROGRAM OUT [-w LABS] [-g SUITES PER LAB] [--env NAME=VALUE]... SUITE...

PROGRAM is a Linux program such as the one of `realm.standstill.main`. The lab is Rattle's (online/reference/lab.py). It
starts the server, PostgreSQL and Redis afresh for each group, so a crash costs only the rest of its group. OUT gets
`NN.out` with one line per difference and `NN.err` with the summaries, for `judge.py`.

`ordinary` stands for all suites without outside services, and `services` for those with them. `tickets` is the export of
support tickets, a command of the program instead of a server. It needs the image of tools/docker/Dockerfile.tickets.
`later` stands for what a later version of the original has recorded (online/reference/later).
"""
import argparse, concurrent.futures, pathlib, re, shutil, subprocess, sys, time

ORDINARY = """admin auth baglimits boss bossfall brews casino catalog chat closed combat conquest contention contracts crafting
    craftlimits degraded draining escapes expedition finale forage found-fights found-odd found-old found-roads found-trade
    found-twins friends gifts guards guild interruptions inventory journey limits loot membership missing outside overview
    player protocol pvp questing quests ranks rechecks recovery rooms seasons shop spar stale support tavern tax templates
    travel unseeded validation versions-missing versions walk-crowd-5 walk-crowd-9 walk-fights-1 walk-fights-5 walk-guild-26
    walk-odd-6 walk-odd-limits walk-office-1 walk-roads-8 walk-trade-2""".split()
# As in Rattle's own check (scripts/verify-server.sh). Nobody listens where the letters of a comparison go.
ALWAYS = "HOME=/nonexistent", "RESEND_API_KEY=re_local_fixture", "RANKING_SECONDS=0"
SERVICES = "pay-", "push-", "discord-"
# The export runs in the image of the original, which lacks the C library of our programs.
OTHER_IMAGE = "import sys; from online.reference import lab; lab.IMAGE = 'blood-tickets:49b2bb4e'; sys.exit(lab.main())"

parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("program", type=pathlib.Path)
parser.add_argument("out", type=pathlib.Path)
parser.add_argument("suites", nargs="+")
parser.add_argument("-w", type=int, default=2)
parser.add_argument("-g", type=int, default=4)
parser.add_argument("--env", action="append", default=[])
parser.add_argument("--public", type=pathlib.Path, default=pathlib.Path("C:/dev/PocketRealm-Rattle/public"))
parser.add_argument("--game", default="C:/dev/PocketRealm-Rattle/experiment/turns-lab")
args = parser.parse_args()
recorded = args.public / "online/reference/recordings"
later = sorted(p.name.split(".")[0] for p in (args.public / "online/reference/later").glob("*.json.gz"))
wanted = []
for name in args.suites:
    if name == "ordinary":
        wanted += ORDINARY
    elif name == "services":
        wanted += sorted({p.name.split(".")[0] for p in recorded.iterdir() if p.name.startswith(SERVICES)})
    elif name == "later":
        wanted += later
    else:
        wanted.append(name)
args.out.mkdir(parents=True, exist_ok=True)
# A new build must not change the program of a run that is under way.
program = args.out / "program"
shutil.copy(args.program, program)


def kind(suite):
    """These need a server with settings of their own, or another laboratory."""
    if suite in ("degraded", "draining", "tickets"):
        return suite
    return "services" if suite.startswith(SERVICES) else "later" if suite in later else ""


groups = []
for mode in ("", "later", "degraded", "draining", "tickets", "services"):
    own = [s for s in wanted if kind(s) == mode]
    groups += [(mode, own[i:i + args.g]) for i in range(0, len(own), args.g)]


def run(i, mode, group):
    settings = [*ALWAYS, *args.env]
    extra = []
    if mode in ("degraded", "draining"):
        settings.append(f"REFERENCE_{mode.upper()}=1")
    if mode == "services":
        settings.append("APP_URL=http://127.0.0.1:3002")
        extra.append("--services")
    lab = ["-c", OTHER_IMAGE] if mode == "tickets" else ["-m", "online.reference.later.lab" if mode == "later" else "online.reference.lab"]
    command = [sys.executable, "-B", *lab, "--game", args.game, "--server", str(program.resolve()), *extra]
    for setting in settings:
        command += ["--server-env", setting]
    since = time.time()
    out, err = args.out / f"{i:02}.out", args.out / f"{i:02}.err"
    with out.open("w", encoding="utf-8") as o, err.open("w", encoding="utf-8") as e:
        try:
            code = subprocess.run([*command, "replay", *group], cwd=args.public, stdin=subprocess.DEVNULL, stdout=o, stderr=e, timeout=1800).returncode
        except subprocess.TimeoutExpired:
            code = "none, too slow"
    text = err.read_text(encoding="utf-8")
    ended = re.findall(r"^(\S+) \d+ steps?,? ", text + out.read_text(encoding="utf-8"), re.M)
    return i, group, code, time.time() - since, [s for s in group if s not in ended], text.strip()[-500:]


with concurrent.futures.ThreadPoolExecutor(args.w) as pool:
    for done in concurrent.futures.as_completed([pool.submit(run, i, *g) for i, g in enumerate(groups)]):
        i, group, code, took, missing, text = done.result()
        print(f"{i:02} exit {code} after {took:.0f} s: {' '.join(group)}", flush=True)
        if missing:
            print(f"   WITHOUT A RESULT: {' '.join(missing)}\n   {text}", flush=True)
