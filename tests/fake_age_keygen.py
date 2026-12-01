import secrets
import sys

args = sys.argv[1:]
if args[:1] == ["-y"]:
    for line in open(args[1], encoding="utf-8"):
        if line.startswith("# public key: "):
            print(line.split(": ", 1)[1].strip())
            sys.exit(0)
    sys.exit(1)
out = args[args.index("-o") + 1]
recipient = "age1fake" + secrets.token_hex(8)
with open(out, "w", encoding="utf-8") as f:
    f.write(f"# created: fake\n# public key: {recipient}\nAGE-SECRET-KEY-FAKE-{secrets.token_hex(8)}\n")
sys.stderr.write(f"Public key: {recipient}\n")
