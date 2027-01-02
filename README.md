# PocketRealm in Blood

The online server of PocketRealm, written in [Blood](https://github.com/anomalyco/blood).

It follows the [Rattle server](https://github.com/Clar17y/PocketRealm-Rattle): the same API for the website, the same
PostgreSQL tables, the same Redis keys and the same live messages. Several servers can therefore run one world together,
each behind its own address and each in its own language: the original in TypeScript, the one in Rattle and this one.

**State:** the whole server works and passes all [tests](#tests). It has been open to players since 31 December 2026, at
[blood.pocketrealm.gg](https://blood.pocketrealm.gg). That is the same world as [www](https://www.pocketrealm.gg), where the
original runs, and [rattle.pocketrealm.gg](https://rattle.pocketrealm.gg).

## What is where

| Folder | Content |
|---|---|
| `server/src/carried` | The rules of the game, the API and the tables, with their tests. `tools/carry` has translated them from the Rattle server. Never change them here |
| `server/src` | Everything else, written by hand: the web server, the connections to PostgreSQL and Redis, workers, mail, payments, push |
| `tools/carry` | The translation program, in Python. `by_hand` has the pieces that it can't translate |
| `tools/lab` | Runs this server against recordings of the original, together with another server on one world, and through Rattle's trials, and measures its speed |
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
rules, and says for each one that it leaves out why. It also copies the mails that Rattle has recorded from the original.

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
`random_tests.blood` sends broken requests and random fields to every route. In `src/random` are random visitors, of one server
and of up to five with one Redis. `letters_tests.blood` compares the mails with those that the original's own code has written.

The large tests come from the Rattle repository too. They compare this server with the original:

```bash
# All recorded requests, each with its answer and what it changes in the tables, then the verdict.
python -B tools/lab/replay.py server/standstill OUT ordinary later tickets services
python -B tools/lab/judge.py OUT
# Two servers on one world. Each is a program, or the word `original`, or `later` for a newer version of it.
python -B tools/lab/together.py server/realm original
python -B tools/lab/together.py server/realm later --later e2bb7535e678e36c16064f05d87127edbab73c94
# 20 heroes in each of five random worlds, mostly on explorations, with two programs: every answer and every row is the same.
python -B tools/lab/trials.py server/realm server/standstill OUT --rival RATTLE_STANDSTILL "trips.py ./online 5 1 ./rival"
```

A step is right if it equals the original, or if it differs exactly where the Rattle server differs on purpose. `later` is what
only later versions of the original could record: a raid with bonuses for sets of gear, everything that costs turns at other
prices, heroes with nine attributes, gear with its new bonuses, five raids that one player fights with hired companions, scenes on
the road that ask for a decision, fights in which the monsters announce their strong attacks and the player picks moves by hand, two
visits to the Endless Dungeon, and heroes in four sets of jewellery.

Rattle also has 81 trials of a running server: many players at once, connections that break at a `COMMIT`, refused writes, a
Redis with every kind of bad day. Many of them need a small second program, which the first line builds:

```bash
docker build -t blood-trials:1 - < tools/docker/Dockerfile.trials
python -B tools/lab/helper.py HELPER
python -B tools/lab/trials.py server/realm server/standstill OUT --helper HELPER/helper
```

Some of them expect a server that is alone in its world, so `trials.py` changes a few lines of theirs and says why. 71 of the 81
pass. Of these all but the four newest, `attributes.py`, `announced.py`, `by_hand.py` and `dungeon.py`, have also run in the same box
with Rattle's own programs in place of ours, and passed. The other ten fail with both:

- `measure.py` (twice), `discord_tools.py` and `faults.py` need programs that exist only for Rattle.
- `check.py`, `link.py`, `rounds.py` and `storm.py` (twice) have parts that can't pass in a shared world.
- In `world.py crowd` 100 players set out in the same moment, and mostly one to six of them are told to try again.

## Speed

This server is about as fast as the Rattle server. On 31 December 2026 we measured both on one PC (AMD Ryzen 7 5700X3D, 16
threads) with the speed test of Rattle's laboratory, which plays the same requests on both. Everything ran twice, each server
once before the other. On average over both runs they were about 3% apart at most in requests per second, while one run of the
same server differed from its other one by up to 7%.

| | Rattle | Blood |
|---|---:|---:|
| 100 players without pauses, requests per second | 1,361 | 1,326 |
| The same with half a processor and 512 MiB for the server | 325 | 317 |
| 1,200 people who click every five seconds, half a processor: 95% of the answers within | 21 and 21 ms | 22 and 23 ms |
| 1,400 such people | 970 and 962 ms | 3,242 and 1,198 ms |
| Memory of the server with 100 players | 12 MiB | 8 MiB |

So half a processor is enough for 1,200 such people and full with 1,400. In the slower one of this server's two runs 43 of the
23,199 requests were still waiting for the answer before them when the minute was over. PostgreSQL had no limit here and kept its
data in memory, so a real host can be slower. This server spent three quarters of its processor time on the conversation with
PostgreSQL, about 16 statements per request, as many as the Rattle server. Since 1 January 2027 a request of this test costs it
about 30% less processor time than in these numbers, because [explorations](#explorations) send their statements together.

```bash
# RATTLE_STANDSTILL is the Rattle repository's program //realm/online/app:standstill. Nothing else should run meanwhile.
# People who click every five seconds, in about 23 minutes.
python -B tools/lab/speed.py RATTLE_STANDSTILL server/standstill PEOPLE --cpus 0.5 --memory 512 --people 800,1000,1200,1400
# 1, 10, 100 and 1,000 players without pauses, in about 6 minutes.
python -B tools/lab/speed.py RATTLE_STANDSTILL server/standstill PLAYERS 1 10 100 1000
```

### Explorations

An exploration needs 50 to 500 statements, and it used to wait for each answer. Since 1 January 2027 it asks ahead and sends
them in a few packets, as the Rattle server does ([what these packets
promise](https://github.com/Clar17y/PocketRealm-Rattle/blob/main/realm/online/works/CONTRACT.md#packets-of-an-action)). The
fights of a trip are counted in memory and saved once. So the way to the database counts much less. These are the medians of
five explorations each on the same PC, with a database whose answers come 15 ms late:

| | Waits before | Waits now | Time before | Time now |
|---|---:|---:|---:|---:|
| 100 turns, alone | 72 | 4 | 1,167 ms | 106 ms |
| 100 turns, in a guild | 46 | 5 | 754 ms | 101 ms |
| 1,000 turns, alone | 207 | 4 | 3,283 ms | 98 ms |
| 1,000 turns, in a guild | 160 | 5 | 2,522 ms | 102 ms |
| 2,500 turns, alone | 357 | 13 | 5,612 ms | 239 ms |
| 2,500 turns, in a guild | 302 | 6 | 4,795 ms | 126 ms |

An exploration that discovers a world event starts once more, and one that earns an achievement has more to tell. These wait 13
to 31 times. With the database right beside the server 2,500 turns take about 30 ms instead of 160 ms.

```bash
# BEFORE is the program of an older version. In about three minutes.
python -B tools/lab/together.py BEFORE server/realm --more tools/lab/scenes --late 15 --logs LOGS trips > TRIPS.txt
python -B tools/lab/packets.py TRIPS.txt LOGS
```

## Licence

[MIT](LICENSE), like PocketRealm itself. [THIRD_PARTY.md](THIRD_PARTY.md) names the three pieces that come from other projects,
with their notices.
