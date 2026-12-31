"""For Rattle's trials of the office, in a world that several servers share.

There every server counts the wheel from the start that Redis names. The trials turn the time back only in the table of the
rounds. This `sql` also tells Redis, as if the round had really begun, or ended, at that time."""
import json, socket

import check


def redis(*words):
    with socket.create_connection(("127.0.0.1", 6379), 5) as line, line.makefile("rb") as answer:
        line.sendall(b"*%d\r\n" % len(words) + b"".join(b"$%d\r\n%s\r\n" % (len(word), word) for word in map(str.encode, words)))
        head = answer.readline().rstrip()
        return answer.read(int(head[1:])).decode() if head[:1] == b"$" and head != b"$-1" else None


def sql(text):
    rows = check.sql(text)
    if "UPDATE roulette_rounds" in text or "INSERT INTO roulette_rounds" in text:
        redis("DEL", "roulette:current_round", "roulette:resolved_round")
        for name, started, result, shown in check.sql("""
                SELECT id,(extract(epoch FROM started_at)*1000)::bigint,result,
                       (5000-extract(epoch FROM now() AT TIME ZONE 'UTC'-resolved_at)*1000)::bigint
                FROM roulette_rounds ORDER BY spin_number DESC LIMIT 1"""):
            page = {"roundId": name, "startedAt": int(started)}
            if not result:
                redis("SET", "roulette:current_round", json.dumps(page, separators=(",", ":")), "EX", "70")
                # Nobody has heard of a phase of this round yet. The last one was that of the round before.
                redis("DEL", "roulette:last_phase")
            elif int(shown) > 0:
                redis("SET", "roulette:resolved_round", json.dumps(page | {"result": int(result)}, separators=(",", ":")), "PX", shown)
    return rows
