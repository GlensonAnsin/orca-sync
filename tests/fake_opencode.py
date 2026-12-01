"""Stand-in for the opencode CLI, backed by a folder of JSON documents (FAKE_OPENCODE_STORE)."""
import json
import os
import pathlib
import sys

store = pathlib.Path(os.environ["FAKE_OPENCODE_STORE"])
store.mkdir(parents=True, exist_ok=True)
args = sys.argv[1:]


def norm(p):
    return os.path.realpath(p).replace("\\", "/").rstrip("/").lower()


def sessions():
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(store.glob("*.json"))]


if args[:2] == ["session", "list"]:
    cwd = norm(os.getcwd())
    print(json.dumps([{"id": s["info"]["id"], "directory": s["info"]["location"]["directory"]}
                      for s in sessions() if norm(s["info"]["location"]["directory"]) == cwd]))
elif args[:2] == ["session", "export"]:
    path = store / f"{args[2]}.json"
    if not path.exists():
        sys.stderr.write(f"Session not found: {args[2]}\n")
        sys.exit(1)
    sys.stdout.write(path.read_text(encoding="utf-8"))
elif args[:2] == ["session", "import"]:
    directory = args[args.index("--directory") + 1] if "--directory" in args else os.getcwd()
    doc = json.load(open(args[-1], encoding="utf-8"))
    path = store / f"{doc['info']['id']}.json"
    if path.exists():
        print("Session already exists")
        sys.exit(0)
    doc["info"]["location"]["directory"] = directory
    path.write_text(json.dumps(doc), encoding="utf-8")
    print(f"Imported session: {doc['info']['id']}")
else:
    sys.exit(2)
