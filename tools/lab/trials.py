"""Runs Rattle's trials of a running server (realm/online/trial) with our programs.

    python -B tools/lab/trials.py BLOOD STANDSTILL OUT [--helper TRIAL_PROGRAM] [--rival PROGRAM] [-w BOXES] [--unchanged] [TRIAL...]

BLOOD is the program of `realm.main` and STANDSTILL that of `realm.standstill.main`. The trials play many players at once,
cut connections at a COMMIT, refuse writes, and then look into the tables. A TRIAL is a script with its arguments in quotes,
such as "world.py lost" or "hall.py ./online race". Without any, all of Rattle's list run.

Many trials also start small programs that play one job of the server's clock or try a single part of the rules. TRIAL_PROGRAM,
the program that tools/lab/helper.py builds, stands in for all of them but `load`, `door-probe` and those with built-in faults.
A trial that compares two programs finds the other one as `./rival`, for instance "trips.py ./online 3 1 ./rival".

Rattle's server can also be alone in its world. A few scripts begin with a part for that and end there. CHANGES leaves such
parts out, so that the others run. `--unchanged` takes the scripts as they are.

Each trial gets a closed box of its own with a fresh PostgreSQL and a Redis. Its image comes from
tools/docker/Dockerfile.trials. OUT gets one text for each trial.
"""
import argparse, concurrent.futures, os, pathlib, re, secrets, shutil, socket, subprocess, sys, time

sys.dont_write_bytecode = True
WORK = pathlib.Path("/work/run")
# Rattle's server can be alone in its world, and most trials leave it so. This one always shares it, so it needs a Redis.
# Some trials put a proxy before the database that waits for the word COMMIT. A kept statement is sent without its words.
# Blood's package for PostgreSQL has no channel binding, and one trial asks for it like the address of a host.
# A trial that throws away what the server says would leave us without the reason of a failure.
LAUNCHER = """#!/bin/sh
export SHARED_WORLD="${{SHARED_WORLD-1}}" REDIS_URL="${{REDIS_URL-redis://127.0.0.1:6379}}" ALLOW_INSECURE_REDIS="${{ALLOW_INSECURE_REDIS-1}}"
export ALLOW_UNBOUND_DATABASE="${{ALLOW_UNBOUND_DATABASE-1}}"
case "$DATABASE_URL" in *@127.0.0.1:5432/*) ;; *) export KEPT_STATEMENTS="${{KEPT_STATEMENTS-0}}" ;; esac
[ "$(readlink /proc/self/fd/2)" = /dev/null ] && exec 2>>"${{0%/*}}/unread.txt"
exec /given/{} "$@"
"""
HELPER = """#!/bin/sh
export REDIS_URL="${{REDIS_URL-redis://127.0.0.1:6379}}" ALLOW_INSECURE_REDIS=1
[ -n "$QUIET" ] && export LOG_LEVEL=error
exec /given/helper {} "$@"
"""
# Rattle's small programs, and the word with which ours does the same.
HELPERS = {"awards_trial": "awards", "office_clock": "office", "rounds_clock": "rounds", "people_trial": "people", "hero_trial": "hero",
           "link_trial": "link", "row_trial": "rows", "exercise": "exercise", "goods_trial": "goods", "events_trial": "events",
           "fighter_trial": "fighter", "ground_trial": "ground", "progress_trial": "progress", "settle_trial": "settle", "tax_trial": "tax"}

CHANGES = {
    # In a shared world, a server leaves a ranking that already has crowns of this week to whoever began it.
    "awards.py": [('''    assert sql("SELECT count(*) FROM player_crowns") == [["5"]]\n''',
                   '''    assert sql("UPDATE player_crowns SET week_start=week_start-INTERVAL '7 days' RETURNING 1") == [["1"]] * 5\n''')],
    "awards_kept.py": [(", seasons, payout):", ", seasons):")],
    # The name of the server in the numbers that PocketRealm compares.
    "check.py": [('[size, "rattle", *row]', '[size, "blood", *row]'), ('[size, "rattle", "2", "0", "2"]', '[size, "blood", "2", "0", "2"]')],
    # The Blood server keeps more files for itself, so with 200 of them it has room for fewer visitors.
    "door.py": [("    few_files(sys.argv[1])\n", ""), ('    trial = Server("./bin/door-probe")\n', "    sys.exit()\n")],
    # The check looks at Redis first.
    "hosted.py": [("and not checked.stdout, checked", 'and checked.stdout == "Redis 7.4 answers.\\n", checked'),
                  ('for line in run.stdout.splitlines()}', 'for line in run.stdout.splitlines() if line != "Redis 7.4 answers."}')],
    "jobs.py": [("for test in (weekly, retention, check.cleanup, check.periodic, ", "for test in (retention, check.cleanup, ")],
    # The Blood server also hands on what somebody has said while Redis was still confirming the names.
    "link.py": [('        assert not link.heard, link.heard\n        eventually(lambda: link.heard == ["joined"])\n', """
        assert not link.heard, link.heard
        eventually(lambda: link.heard in (["joined"], ["joined"] + ["room#1 early"] * 2))
        time.sleep(.1)
        del link.heard[1:]
""".lstrip("\n")),
                # Each server needs another number of files.
                ('f"The system allows too few open files. The server needs {needed}."', '"The system allows too few open files. The server needs "')],
    # In a shared world the phase of the wheel stands in Redis. There a late visitor waits for the draw of somebody else by
    # looking again, not for a lock. And the clock also draws a round of the last day that nobody has visited since.
    "office.py": [("import Proxy, Session, ids, player, server, soon, sql, token, waits\n",
                   "import Proxy, Session, ids, player, server, soon, token, waits\nfrom shared_wheel import redis, sql\n"),
                  ('''    assert not sql("SELECT 1 FROM rattle.roulette_phase WHERE round_id=(SELECT id FROM roulette_rounds ORDER BY spin_number DESC LIMIT 1)")\n''', ""),
                  ('''sql("SELECT phase FROM rattle.roulette_phase") == [["result"]]''', '''redis("GET", "roulette:last_phase") == "result"'''),
                  ("        waits(3)\n        gate.ask", "        time.sleep(0.3)\n        gate.ask"),
                  ("            forgotten_round(s, pool)\n            racing", "            independent_bet(s, pool)\n            racing"),
                  ("        forgotten_round(s, pool)\n        racing", "        independent_bet(s, pool)\n        racing"),
                  ("            crowded_wheel(program)\n            still_forgotten()\n", "            crowded_wheel(program)\n"),
                  ("    crowded_wheel(program)\n    still_forgotten()\n\n", "    crowded_wheel(program)\n\n")],
}


def inside(words):
    """In the box, as root: the services, and then the trial. It is the user of PostgreSQL, who must own the key of a certificate."""
    sys.path.insert(0, "/given")
    import closed

    shutil.copytree("/given", WORK, ignore=shutil.ignore_patterns("blood", "clock", "helper", "rival"))
    (WORK / "bin").mkdir()
    texts = {"online": LAUNCHER.format("blood"), "standstill": LAUNCHER.format("clock"), "rival": LAUNCHER.format("rival")}
    if os.path.exists("/given/helper"):
        texts.update({f"bin/{name}": HELPER.format(word) for name, word in HELPERS.items()})
    for name, text in texts.items():
        (WORK / name).write_text(text)
        (WORK / name).chmod(0o755)
    subprocess.run(["chown", "-R", "70:70", WORK], check=True)
    for root in ("/postgres", "/redis"):
        for name, minor in (("null", 3), ("zero", 5), ("random", 8), ("urandom", 9)):
            subprocess.run(["mknod", "-m", "666", f"{root}/dev/{name}", "c", "1", str(minor)], check=True)
    password = secrets.token_hex(16)
    pathlib.Path("/postgres/run/password").write_text(password)
    closed.certificates("ec")
    settings = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8"}
    postgres = ["/usr/sbin/chroot", "--userspec=70:70", "/postgres"]
    subprocess.run([*postgres, "initdb", "-D", "/var/lib/postgresql/data", "-U", "game", "--auth=scram-sha-256", "--pwfile=/run/password",
                    "--encoding=UTF8", "--no-locale", "--no-sync"], env=settings, check=True, stdout=subprocess.DEVNULL)
    log = open("/tmp/postgres.log", "wb")
    options = ["listen_addresses=127.0.0.1", "unix_socket_directories=/tmp", "log_statement=none", "jit=off", "timezone=UTC"]
    subprocess.Popen([*postgres, "postgres", "-D", "/var/lib/postgresql/data", *(word for one in options for word in ("-c", one))],
                     env=settings, stdout=log, stderr=log)
    subprocess.Popen(["/usr/sbin/chroot", "--userspec=999:1000", "/redis", "redis-server", "--bind", "127.0.0.1", "--save", "", "--appendonly", "no"],
                     env=settings, stdout=subprocess.DEVNULL)
    for port in (5432, 6379):
        for _ in range(600):
            with socket.socket() as probe:
                if probe.connect_ex(("127.0.0.1", port)) == 0:
                    break
            time.sleep(0.1)
    env = {"PATH": "/usr/bin:/bin", "HOME": "/nonexistent", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
           "DATABASE_URL": f"postgres://game:{password}@127.0.0.1:5432/postgres?sslrootcert=/tmp/ca.crt"}
    os.umask(0o077)
    code = subprocess.run([sys.executable, "-B", "exercise.py", *words], cwd=WORK, env=env, user=70, group=70, extra_groups=[]).returncode
    if (WORK / "unread.txt").exists():
        print("What the trial has not read:", (WORK / "unread.txt").read_text(errors="replace"), sep="\n", flush=True)
    return code


if sys.argv[1:2] == ["--inside"]:
    sys.exit(inside(sys.argv[2:]))

parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("blood", type=pathlib.Path)
parser.add_argument("standstill", type=pathlib.Path)
parser.add_argument("out", type=pathlib.Path)
parser.add_argument("trials", nargs="*")
parser.add_argument("--helper", type=pathlib.Path)
parser.add_argument("--rival", type=pathlib.Path)
parser.add_argument("-w", type=int, default=2)
parser.add_argument("--unchanged", action="store_true")
parser.add_argument("--public", type=pathlib.Path, default=pathlib.Path("C:/dev/PocketRealm-Rattle/public"))
parser.add_argument("--game", type=pathlib.Path, default=pathlib.Path("C:/dev/PocketRealm-Rattle/experiment/turns-lab"))
args = parser.parse_args()
sys.path.insert(0, str(args.public))
from online.postgres import schema

given = args.out.resolve() / "given"
given.mkdir(parents=True, exist_ok=True)
online = args.public / "realm/online"
for file in [*(online / "trial").glob("*.py"), *(online / "trial").glob("*.sql"), *online.glob("*.sql"),
             *(args.public / "online/server" / name for name in ("exercise.py", "near.py", "psql", "closed.py")),
             args.public / "online/postgres/validate.sql", pathlib.Path(__file__), pathlib.Path(__file__).with_name("shared_wheel.py")]:
    shutil.copy(file, given)
for name, changes in ({} if args.unchanged else CHANGES).items():
    text = (given / name).read_text(encoding="utf-8")
    for old, new in changes:
        assert text.count(old) == 1, f"Rattle has changed {name}: {old}"
        text = text.replace(old, new)
    (given / name).write_text(text, encoding="utf-8", newline="\n")
(given / "schema.sql").write_bytes(schema.bootstrap(args.game))
# A new build must not change the programs of a run that is under way.
shutil.copy(args.blood, given / "blood")
shutil.copy(args.standstill, given / "clock")
if args.helper:
    shutil.copy(args.helper, given / "helper")
if args.rival:
    shutil.copy(args.rival, given / "rival")


def known():
    listed = subprocess.run([sys.executable, "-B", "online/server/record.py", "trials"], cwd=args.public, capture_output=True, text=True, check=True)
    return listed.stdout.splitlines()


def run(trial):
    name = re.sub(r"\W+", "-", trial.replace("./", "").replace(".py", ""))
    box = f"blood-trial-{secrets.token_hex(4)}"
    command = ["docker", "run", "--rm", "--init", "--name", box, "--network", "none", "-v", f"{given}:/given:ro",
               "-v", f"{(args.public / 'online/reference/recordings').resolve()}:/work/tree/online/reference/recordings:ro",
               "--tmpfs", "/postgres/var/lib/postgresql/data:rw,size=4g,uid=70,gid=70,mode=700", "--tmpfs", "/postgres/dev/shm:rw,size=1g,mode=1777",
               "blood-trials:1", "python3", "-B", "/given/trials.py", "--inside", *trial.split()]
    since = time.time()
    with (args.out / f"{name}.txt").open("w", encoding="utf-8") as text:
        try:
            code = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=text, stderr=subprocess.STDOUT, timeout=1800).returncode
        except subprocess.TimeoutExpired:
            subprocess.run(["docker", "kill", box], capture_output=True)
            code = "none, too slow"
    return trial, name, code, time.time() - since


bad = 0
with concurrent.futures.ThreadPoolExecutor(args.w) as pool:
    for done in concurrent.futures.as_completed([pool.submit(run, trial) for trial in args.trials or known()]):
        trial, name, code, took = done.result()
        bad += code != 0
        print(f"{'good' if code == 0 else 'BAD '} {trial} ({took:.0f} s)" + ("" if code == 0 else f", exit {code}, {name}.txt"), flush=True)
sys.exit(bad > 0)
