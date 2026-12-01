"""Reversible, non-deterministic stand-in for `age` (a random nonce per encryption, like real age)."""
import base64
import os
import sys

args = sys.argv[1:]
if "-d" in args:
    ident = args[args.index("-i") + 1]
    recipient = [l.split(": ", 1)[1].strip() for l in open(ident, encoding="utf-8")
                 if l.startswith("# public key: ")][0]
    head, _, body = sys.stdin.buffer.read().partition(b"\n")
    parts = head.split(b":")
    if len(parts) != 3 or parts[0] != b"FAKEAGE" or parts[1].decode() != recipient:
        sys.stderr.write("age: no identity matched any of the recipients\n")
        sys.exit(1)
    sys.stdout.buffer.write(base64.b64decode(body))
elif "-r" in args:
    recipient = args[args.index("-r") + 1]
    data = sys.stdin.buffer.read()
    sys.stdout.buffer.write(b"FAKEAGE:" + recipient.encode() + b":" + os.urandom(6).hex().encode()
                            + b"\n" + base64.b64encode(data))
else:
    sys.exit(2)
