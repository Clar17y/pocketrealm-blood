"""Builds the program that stands in for the small programs of Rattle's trials, see tools/lab/trials.py.

    python -B tools/lab/helper.py OUT [--check]

Rattle tries single parts of its rules with small programs of their own (`trials` in many folders of realm/online). The
translation program carries their actions over together with the rules. What begins them is written by hand, in
tools/lab/helper. OUT is a new folder: it gets all of this next to the server's own source, and the program as OUT/helper.
"""
import argparse, pathlib, shutil, subprocess, sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("out", type=pathlib.Path)
parser.add_argument("--check", action="store_true", help="only look for mistakes, without a program")
parser.add_argument("--rattle", type=pathlib.Path, default=pathlib.Path("C:/dev/PocketRealm-Rattle/public"))
args = parser.parse_args()
out = args.out.resolve()
if out.exists() and any(out.iterdir()):
    parser.error("OUT has to be a new folder")

shutil.copytree(ROOT / "server/src", out / "src", ignore=lambda folder, names: [x for x in names if x == "carried" or x.endswith("_tests.blood")])
for name in ("package.blood", "package.lock"):
    shutil.copy(ROOT / "server" / name, out)
shutil.copytree(ROOT / "tools/lab/helper", out / "src/trial")
subprocess.run([sys.executable, "-B", ROOT / "tools/carry/main.py", "--trials", "--out", out / "src/carried", "--rattle", args.rattle], check=True)
what = "blood check --all-errors" if args.check else "blood build realm.trial.main --dev --all-errors -o /work/helper"
sys.exit(subprocess.run(["docker", "run", "--rm", "-v", f"{out}:/work", "blood-tools:0.0.28", "bash", "-c", f"BLOOD_JOBS=8 {what} 2>&1"]).returncode)
