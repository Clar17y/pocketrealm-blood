# PocketRealm in Blood

The online server of PocketRealm, written in [Blood](https://github.com/anomalyco/blood).

It follows the [Rattle server](https://github.com/Clar17y/PocketRealm-Rattle): the same API for the website, the same
PostgreSQL tables, the same Redis keys and the same live messages. Several servers can therefore run one world together,
each behind its own address and each in its own language: the original in TypeScript, the one in Rattle and this one.

**State:** the whole server works. Nothing is hosted yet. The last results of all tests are at the [end](#tests).

## What is where

| Folder | Content |
|---|---|
| `server/src/carried` | The rules of the game, the API and the tables. `tools/carry` has translated them from the Rattle server. Never change them here |
| `server/src` | Everything else, written by hand: the web server, the connections to PostgreSQL and Redis, workers, mail, payments, push |
| `tools/carry` | The translation program, in Python. `by_hand` has the pieces that it can't translate |
| `tools/lab` | Runs this server against recordings of the original, and together with another server on one world |
| `tools/docker` | The Blood compiler as a Docker image |
| `deps` | Downloads, not in Git |

There are two programs. `realm.main` is the server for players. `realm.standstill.main` is for comparisons only: its clock
stands still, its random numbers follow from the requests, and it refuses every database but the one of the lab.

## Build

This needs Docker and about 6 GB for the image. Only the first line and the base image use the network.

```bash
bash tools/docker/fetch.sh
docker build -t blood-tools:0.0.28 -f tools/docker/Dockerfile deps
docker run --rm -v "$PWD/server:/work" blood-tools:0.0.28 blood build realm.main --release -o realm
```

The program needs Linux on x86-64 with glibc, so it doesn't start in an Alpine image. A build takes under a minute on 16
threads. `blood check` finds nearly every mistake faster, but only the build checks everything.

## Settings

They are those of the Rattle server (`realm/online/HOSTING.md` there), with these differences:

- `REDIS_URL` is always needed. This server is made for a shared world, so `SHARED_WORLD` may only be 1, and may be left out.
- `channel_binding=require` in `DATABASE_URL` is refused, because Blood's package for PostgreSQL lacks it. Remove that option from
  an address that Neon shows. The server still checks the certificate and the name of the host.
- Each worker needs a thread of its own. If the system gives too few, the server says so and doesn't start.

Encrypted connections speak TLS 1.3 only, like those of the Rattle server. The package behind them uses AWS-LC, but nobody has
audited the package itself yet, and the same holds for the P-256 code that push messages need.

`realm check` looks at the database and at Redis without changing anything. The other commands are `health`, `tickets` and
`link verify NAME` or `link reset NAME`.

## After a change of the Rattle server

```bash
python -B tools/carry/main.py --rattle C:/dev/PocketRealm-Rattle/public
```

This writes `server/src/carried` anew in about half a minute. It lists every piece that needs a person, and it stops if a
place has changed that `tools/carry/edits.py` rewrites. A change of a piece that is written by hand goes unnoticed, so look
for its name in `tools/carry/by_hand` and in `server/src`. Then build, and run the tests below.

## Tests

`blood test` runs the tests in `server/src/*_tests.blood`. The large ones come from the Rattle repository and compare
this server with the original:

```bash
# All recorded requests, each with its answer and what it changes in the tables, then the verdict.
python -B tools/lab/replay.py server/standstill OUT ordinary tickets services
python -B tools/lab/judge.py OUT
# Two servers on one world. Each is a program, or the word `original`.
python -B tools/lab/together.py server/realm original
```

A step is right if it equals the original, or if it differs exactly where the Rattle server differs on purpose.
