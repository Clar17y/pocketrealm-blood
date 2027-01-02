# Host this server

The image below has been open to players since 31 December 2026, at [blood.pocketrealm.gg](https://blood.pocketrealm.gg). It runs
[at Render](#at-render-and-neon), beside the original and a Rattle server on one world. In our tests it also played on a network
without internet, with an encrypted PostgreSQL 16 and an encrypted Redis 7.4. Nobody has tried payments, mail to a real mailbox
or browser push with it at a real provider yet.

This page has only what is special here. The [page of the Rattle server](https://github.com/Clar17y/PocketRealm-Rattle/blob/main/realm/online/HOSTING.md)
has the rest: the database with its roles, every setting, the proxy, payments, mail, the bot and the log. This server takes the
same settings and writes the same lines, except for the [differences](README.md#settings) in the README.

## Build the image

In the root of this repository:

```bash
docker build -t realm-blood .
```

This fetches the compiler, builds the server and needs nothing else, so a host that builds from Git can do it too. With two
processors the server alone took three minutes and 1.4 GB of memory.

The image holds the program, the C library, the public certificates of the base image and the licences, together 25 MB. It has no
shell. Build it again from a newer base image now and then, because the certificates get old.

The program needs a processor with AVX2, such as an Intel Haswell, an AMD Zen or a newer one. For an older one add
`--build-arg CPU=generic`. We have tried that build too, but only on a newer processor.

## Play in a world that is already open

Each server has an address of its own, such as `blood.example.org` beside `rattle.example.org`, and a website that was built for it.
They share the database and the Redis. Accounts, items, chat and fights are the same on all of them.

1. Prepare the database as the Rattle page says. If the world is older than the shared numbers, the bonuses of the raid sets, the
   shared turn costs, the nine attributes, the raids for one player, the scenes on the road, the announced attacks, the sets of
   jewellery or the endless dungeon, follow the order in its sections "From a version without the shared numbers", "From a version
   with the shared numbers", "From a version with six attributes", "From a version without the raids for one player", "From a version
   without scenes on the road", "From a version without announced attacks", "From a version without jewellery sets" and "From a
   version without the endless dungeon", for all servers together. Where they say `online check`, take the line of step 3.
2. Write the settings into a file that only you can read, one `NAME=value` per line and without quotes. These are enough to
   start:

   ```
   NODE_ENV=production
   HOST=0.0.0.0
   DATABASE_URL=postgresql://realm_game:PASSWORD@db.example.org/realm?sslmode=verify-full
   REDIS_URL=rediss://:PASSWORD@redis.example.org:6379
   JWT_SECRET=...
   CORS_ORIGINS=https://blood.example.org
   APP_URL=https://blood.example.org
   TRUST_PROXY=1
   ```

   `JWT_SECRET` has at least 32 characters. It can be that of the other servers or another one.

   `REDIS_URL` has to be the Redis of the other servers. With another one winning bets can be paid twice, and what happens on one
   website doesn't reach the others. A copy of the world for a test needs an empty Redis of its own.
3. Look at the world without changing it. The first line has to be `Redis 7.4 answers.` with your version, and the exit code 0.

   ```bash
   docker run --rm --env-file blood.env realm-blood check
   ```
4. Start it. Only the proxy may reach its port 4000, so publish none.

   ```bash
   docker run -d --name blood --network realm --restart unless-stopped --stop-timeout 30 --ulimit nofile=8192:8192 --env-file blood.env realm-blood
   ```

   `/health/ready` answers 200 when the database does. `docker stop` lets the server finish what it has begun, for 20 seconds at
   most. Then it exits with 0.
5. Say something in the world chat on both websites. Both have to show it. If they don't, compare the `REDIS_URL` of both. A
   Rattle server also needs `SHARED_WORLD=1`.

## At Render and Neon

What we saw on 31 December 2026:

- Render built the image from Git in about two minutes on its free plan and ran it. With one player the server took 14 MB of
  memory. Set `/health/live` as the health check, or Render restarts the server when the database is away.
- `TRUST_PROXY` has to be 3 on the free plan and 2 on a paid one. With a smaller number the limits count Render's own proxies,
  whose addresses change. With a larger one anybody can escape the limits by sending a made-up `X-Forwarded-For`. So try it on
  your own address: requests with different made-up ones have to count down the same limit, and a phone in another network has to
  begin its own. The [Rattle page](https://github.com/Clar17y/PocketRealm-Rattle/blob/main/realm/online/HOSTING.md#start-and-connect)
  has the whole test in step 3.
- Neon shows its addresses with `channel_binding=require`. Take the one without `-pooler` in its host and set
  `ALLOW_UNBOUND_DATABASE=1`.
- The server asks the database something twice a second. So a database at Neon doesn't go to sleep while the server runs.

While somebody is online, this server and a Rattle one look twice a minute which others there are, and ask them every five minutes
how many people they have. If somebody is always online, that makes about 250,000 Redis commands in a month, or 270,000 with the
TypeScript server as the third one. What people do comes on top. The free plan of Upstash ends at 500,000, and after that commands
fail. So update this server and the Rattle one together: beside the TypeScript server both ask twice a minute as long as one of
them is from before 1 January 2027, and then the three need about 690,000.

## What it keeps for itself

It keeps up to 4,096 visitors, each with an open file, and has about 20 threads, or 37 with browser push and up to 93 while a
name server doesn't answer. A pinned note is forgotten when a server restarts. The page
[One world, several servers](https://github.com/Clar17y/PocketRealm-Rattle/blob/main/realm/online/SHARED.md) of the Rattle server
lists what else stays on one website.
