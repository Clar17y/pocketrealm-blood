# PocketRealm in Blood

The online server of PocketRealm, written in [Blood](https://github.com/anomalyco/blood).

It follows the [Rattle server](https://github.com/Clar17y/PocketRealm-Rattle): the same API for the website, the same
PostgreSQL tables, the same Redis keys and the same live messages. Several servers can therefore run one world together,
each behind its own address and each in its own language: the original in TypeScript, the one in Rattle and this one.

**State:** the whole server works and passes all [tests](#tests). It isn't open to players yet.

## What is where

| Folder | Content |
|---|---|
| `server/src/carried` | The rules of the game, the API and the tables, with their tests. `tools/carry` has translated them from the Rattle server. Never change them here |
| `server/src` | Everything else, written by hand: the web server, the connections to PostgreSQL and Redis, workers, mail, payments, push |
| `tools/carry` | The translation program, in Python. `by_hand` has the pieces that it can't translate |
| `tools/lab` | Runs this server against recordings of the original, together with another server on one world, and through Rattle's trials |
| `Dockerfile` | The Blood compiler as a Docker image, and the image of the server for a host |
| `tools/docker` | The surroundings of some tests |
| `deps` | Files that `tools/carry` derives, not in Git |

There are two programs. `realm.main` is the server for players. `realm.standstill.main` is for comparisons only: its clock
stands still, its random numbers follow from the requests, and it refuses every database but the one of the lab.

## Build

This needs Docker and about 6 GB for the image. Only the first line uses the network, and it checks each download of Blood
against a fixed checksum.

```bash
docker build -t blood-tools:0.0.28 --target tools .
docker run --rm -v "$PWD/server:/work" blood-tools:0.0.28 blood build realm.main --release -o realm
```

The program needs Linux on x86-64 with glibc, so it doesn't start in an Alpine image. A build takes under a minute on 16
threads. `blood check` finds nearly every mistake faster, but only the build checks everything.

[HOSTING.md](HOSTING.md) shows how to make a small image of the server alone and start it beside the other servers.

## Settings

They are those of the Rattle server (`realm/online/HOSTING.md` there), with these differences:

- `REDIS_URL` is always needed. This server is made for a shared world, so `SHARED_WORLD` may only be 1, and may be left out.
- `channel_binding=require` in `DATABASE_URL` is refused, because Blood's packages lack it. Neon shows its addresses with this
  option. Remove it, or set `ALLOW_UNBOUND_DATABASE=1` if you can't change the address. The server checks the certificate and the
  name of the host in any case.
- Each worker needs a thread of its own. If the system gives too few, the server says so and doesn't start. Browser push takes
  17 more threads, and up to 56 others while a name server doesn't answer.
- The server keeps more open files for itself, about 190 with the usual settings and 128 more with browser push. Under a low
  limit it takes fewer visitors.

Encrypted connections speak TLS 1.3 only, like those of the Rattle server. The package behind them uses AWS-LC, but nobody has
audited the package itself yet, and the same holds for the P-256 code that push messages need.

The server listens to Redis on a connection of its own. After 50 silent seconds it sends itself a message there instead of a
`PING`, and after 80 it connects again. While nobody plays, that is nearly all it asks Redis, about 52,000 messages in a month.
Now and then a line of the world chat joins, when an event begins or a boss appears.

`realm check` looks at the database and at Redis without changing anything. The other commands are `health`, `tickets` and
`link verify NAME` or `link reset NAME`.

## After a change of the Rattle server

```bash
python -B tools/carry/main.py --rattle C:/dev/PocketRealm-Rattle/public
python -B tools/carry/main.py --rattle C:/dev/PocketRealm-Rattle/public --tests
```

The first line writes `server/src/carried` anew in about half a minute. It lists every piece that needs a person, and it stops
if a place has changed that `tools/carry/edits.py` rewrites. The second line does the same for the tests that belong to these
rules, and says for each one that it leaves out why.

The first line also names every piece of Rattle that has changed since and is written by hand here. Bring that up to date in
`tools/carry/by_hand` or in `server/src`, then run the line again with `--seen`, so that the next run compares with this state.
Then build, and run the tests below.

## Tests

```bash
docker run --rm -v "$PWD/server:/work" blood-tools:0.0.28 bash -c 'blood test $(find src -name "*_tests.blood")'
```

This takes about a minute. Most of these tests are Rattle's own, with the numbers that were written down there. Those for the
rules are translated like the rules. Those for the parts that are written by hand are written by hand too, and stand beside
them. If such a test has another name here, a line above it names the one of Rattle. `pretend_tests.blood` and `src/pretend`
have a database, a Redis and a web service that only pretend, and a diary of everything that the server says to them.
`random_tests.blood` sends broken requests and random fields to every route.

The large tests come from the Rattle repository too. They compare this server with the original:

```bash
# All recorded requests, each with its answer and what it changes in the tables, then the verdict.
python -B tools/lab/replay.py server/standstill OUT ordinary later tickets services
python -B tools/lab/judge.py OUT
# Two servers on one world. Each is a program, or the word `original`, or `later` for a newer version of it.
python -B tools/lab/together.py server/realm original
python -B tools/lab/together.py server/realm later --later 6f1f06a31dbf1476d23539ad28f830222d954085
```

A step is right if it equals the original, or if it differs exactly where the Rattle server differs on purpose. `later` is what
only a later version of the original could record, a raid with bonuses for sets of gear.

Rattle also has 73 trials of a running server: many players at once, connections that break at a `COMMIT`, refused writes, a
Redis with every kind of bad day. Many of them need a small second program, which the first line builds:

```bash
docker build -t blood-trials:1 - < tools/docker/Dockerfile.trials
python -B tools/lab/helper.py HELPER
python -B tools/lab/trials.py server/realm server/standstill OUT --helper HELPER/helper
```

Some of them expect a server that is alone in its world, so `trials.py` changes a few lines of theirs and says why. 63 of the 73
pass, and the same 63 pass in the same box with Rattle's own programs in place of ours. The other ten fail with both:

- `measure.py` (twice), `discord_tools.py` and `faults.py` need programs that exist only for Rattle.
- `check.py`, `link.py`, `rounds.py` and `storm.py` (twice) have parts that can't pass in a shared world.
- In `world.py crowd` 100 players set out in the same moment, and mostly one to six of them are told to try again.

## Licence

[MIT](LICENSE), like PocketRealm itself. [THIRD_PARTY.md](THIRD_PARTY.md) names the three pieces that come from other projects,
with their notices.
