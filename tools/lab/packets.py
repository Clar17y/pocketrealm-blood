"""How often explorations wait for the database, and how long they take.

    python -B tools/lab/packets.py OUTPUT FOLDER

OUTPUT is what together.py has printed for the scene `trips` of tools/lab/scenes with `--late`, and FOLDER is that of its
`--logs`. Gives the median of each kind, and the most waits of one exploration. What the rest of the server asks in the same
time doesn't count.
"""
import collections, json, pathlib, statistics, sys

output, folder = map(pathlib.Path, sys.argv[1:])
checks = [json.loads(line) for line in output.read_text(encoding="utf-8").splitlines() if line.startswith('{"scenario"')]
[trips] = [check["seen"] for check in checks if (check["scenario"], check["check"]) == ("trips", "explorations")]
packets = {site: [json.loads(line) for line in (folder / f"packets-{port}.log").read_text(encoding="utf-8").splitlines() if line[0] == "{"]
           for site, port in (("a", 4000), ("b", 4001))}
kinds = collections.defaultdict(list)
for trip in trips:
    near = [packet for packet in packets[trip["site"]] if trip["begin"] - 1 <= packet["at"] <= trip["end"] + 1]
    # An action that saves something makes a receipt.
    links = {packet["link"] for packet in near if any("rattle.receipts" in statement for statement in packet["said"])}
    said = [len(packet["said"]) for packet in near if packet["link"] in links]
    kinds[trip["site"], trip["who"], trip["turns"]].append((len(said), sum(said), trip["end"] - trip["begin"]))
print("site  who    turns  waits  most  statements     ms")
for (site, who, turns), runs in kinds.items():
    waits, statements, times = map(statistics.median, zip(*runs))
    print(f"{site:5} {who:5} {turns:6} {waits:6.0f} {max(run[0] for run in runs):5} {statements:11.0f} {times:6.0f}")
