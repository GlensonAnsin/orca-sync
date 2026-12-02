"""Optional encryption of file contents in the sync repo using the `age` command-line tool."""
import hashlib
import os
import shlex
import shutil
import subprocess
from . import procs
from pathlib import Path

from . import gitops
from .sessions.common import read_json, write_json

MARKER = ".orca-encrypted"
_ROOTS = ("files", "memory", "agents")
_INSTALL = "Install age (https://github.com/FiloSottile/age; e.g. `winget install FiloSottile.age`, `brew install age`, `apt install age`)."


def _split(value: str) -> list:
    parts = shlex.split(value, posix=(os.name != "nt"))
    if os.name == "nt":                      # non-POSIX splitting keeps the surrounding quotes
        parts = [p[1:-1] if len(p) >= 2 and p[0] == p[-1] == '"' else p for p in parts]
    return parts


def find_age():
    env = os.environ.get("ORCA_SYNC_AGE")
    if env:
        return _split(env)
    exe = shutil.which("age")
    return [exe] if exe else None


def find_keygen():
    env = os.environ.get("ORCA_SYNC_AGE_KEYGEN")
    if env:
        return _split(env)
    exe = shutil.which("age-keygen")
    return [exe] if exe else None


def read_recipient(identity: Path) -> str:
    for line in Path(identity).read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("# public key: "):
            return line.split(": ", 1)[1].strip()
    raise RuntimeError(f"{identity} does not look like an age identity file (no '# public key:' line)")


class PlainCodec:
    encrypting = False

    def encrypt(self, data: bytes) -> bytes:
        return data

    def decrypt(self, data: bytes) -> bytes:
        return data

    def cache_get(self, cipher_sha):
        return None

    def cache_put(self, cipher_sha, plain_sha) -> None:
        pass

    def save_cache(self) -> None:
        pass


class AgeCodec:
    encrypting = True

    def __init__(self, age_cmd, keygen_cmd, identity, cache_path, runner=None):
        self.age_cmd, self.keygen_cmd = age_cmd, keygen_cmd
        self.identity = Path(identity)
        self.cache_path = Path(cache_path)
        self.recipient = read_recipient(self.identity)
        self._cache = read_json(self.cache_path) if self.cache_path.is_file() else {}
        self._dirty = False
        self._runner = runner or self._run

    @staticmethod
    def _run(argv, data):
        try:
            r = procs.run(argv, input=data, capture_output=True, timeout=120)
        except FileNotFoundError:
            raise RuntimeError(f"the age program was not found. {_INSTALL}")
        except subprocess.TimeoutExpired:
            raise RuntimeError("age timed out")
        if r.returncode != 0:
            raise RuntimeError("age failed: " + r.stderr.decode("utf-8", "replace").strip())
        return r.stdout

    def _need(self):
        if not self.age_cmd:
            raise RuntimeError(f"the age program was not found. {_INSTALL}")

    def encrypt(self, data: bytes) -> bytes:
        self._need()
        return self._runner([*self.age_cmd, "-r", self.recipient], data)

    def decrypt(self, data: bytes) -> bytes:
        self._need()
        return self._runner([*self.age_cmd, "-d", "-i", str(self.identity)], data)

    def cache_get(self, cipher_sha):
        return self._cache.get(cipher_sha)

    def cache_put(self, cipher_sha, plain_sha) -> None:
        self._cache[cipher_sha] = plain_sha
        self._dirty = True

    def save_cache(self) -> None:
        if self._dirty:
            write_json(self.cache_path, self._cache)
            self._dirty = False


def get_codec(paths):
    if not (paths.repo / MARKER).exists():
        return PlainCodec()
    if not paths.identity_file.is_file():
        raise RuntimeError("this sync repo is encrypted but there is no key on this device: copy the key "
                           f"file from another device and run `orca_sync encrypt import-key PATH` ({paths.identity_file})")
    return AgeCodec(find_age(), find_keygen(), paths.identity_file, paths.crypto_cache)


def init_key(paths) -> str:
    if paths.identity_file.exists():
        raise RuntimeError(f"a key already exists at {paths.identity_file}; refusing to overwrite it")
    keygen = find_keygen()
    if not keygen:
        raise RuntimeError(f"age-keygen was not found. {_INSTALL}")
    paths.root.mkdir(parents=True, exist_ok=True)
    r = procs.run([*keygen, "-o", str(paths.identity_file)], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("age-keygen failed: " + r.stderr.strip())
    try:
        os.chmod(paths.identity_file, 0o600)
    except OSError:
        pass
    return read_recipient(paths.identity_file)


def import_key(paths, src, force=False) -> None:
    src = Path(src)
    read_recipient(src)                                   # validates
    if paths.identity_file.exists() and not force:
        raise RuntimeError(f"a key already exists at {paths.identity_file}; use --force to replace it")
    paths.root.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, paths.identity_file)
    try:
        os.chmod(paths.identity_file, 0o600)
    except OSError:
        pass


def status_lines(paths) -> list:
    marker = (paths.repo / MARKER).exists()
    age = find_age()
    lines = [f"repo encrypted: {'yes' if marker else 'no'}",
             f"key on this device: {'yes (' + str(paths.identity_file) + ')' if paths.identity_file.is_file() else 'no'}",
             f"age program: {' '.join(age) if age else 'not found'}"]
    if paths.identity_file.is_file():
        lines.append(f"public key: {read_recipient(paths.identity_file)}")
    lines.append("Keep a backup of the key file: without it the encrypted repo contents cannot be read.")
    return lines


def _tracked_keys(repo: Path) -> list:
    keys = []
    for top in _ROOTS:
        root = repo / top
        if root.is_dir():
            keys += sorted(p.relative_to(repo).as_posix() for p in root.rglob("*") if p.is_file())
    return keys


def enable(paths, dry_run=True) -> list:
    if not paths.identity_file.is_file():
        raise RuntimeError("no key on this device: run `orca_sync encrypt init` first")
    gitops.fetch_reset(paths.repo, "main")
    gitops.ensure_exact_bytes(paths.repo)
    if (paths.repo / MARKER).exists():
        return ["already encrypted"]
    keys = _tracked_keys(paths.repo)
    lines = [f"would encrypt {k}" if dry_run else f"encrypting {k}" for k in keys]
    if dry_run:
        return lines
    codec = AgeCodec(find_age(), find_keygen(), paths.identity_file, paths.crypto_cache)
    for k in keys:
        path = paths.repo / k
        plain = path.read_bytes()
        cipher = codec.encrypt(plain)
        path.write_bytes(cipher)
        codec.cache_put(hashlib.sha256(cipher).hexdigest(), hashlib.sha256(plain).hexdigest())
    (paths.repo / MARKER).write_text("1\n", encoding="utf-8")
    codec.save_cache()
    gitops.commit_push(paths.repo, "enable encryption", "main")
    lines.append("Done. Every other device must import the key (`encrypt import-key`) before its next sync. "
                 "Git history still contains the old plaintext; use a fresh repo if that matters.")
    return lines
