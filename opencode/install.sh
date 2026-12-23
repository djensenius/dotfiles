#!/usr/bin/env bash
set -euo pipefail
umask 077
script_path="${BASH_SOURCE[0]}"
script_dir="$(cd -L -- "$(dirname -- "$script_path")" && pwd -L)"
exec python3 -B - "$script_dir" "$(basename -- "$script_path")" "$@" <<'PY'
import hashlib, json, os, secrets, stat, sys, time
from pathlib import Path

KNOWN_SHAS = frozenset({
    "bd3893fc6258f426be0063c75c67248df6e2c2712d49b8cb13daf202367b7e82",
    "fe316de5f31de8a12847a31fa6582824f5e7050579f03147706c3d4ad1db79eb",
})
FORBIDDEN_KEYS = frozenset({
    "authtoken", "accesstoken", "refreshtoken", "token", "secret", "password",
    "passwd", "clientsecret", "privatekey", "authorization", "xapikey", "cookie", "credentials",
})
USAGE = "Usage: opencode/install.sh --check | --apply | --help"
class GuardError(Exception): pass
def fail(msg): raise GuardError(msg)
def same_id(a, b): return (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino)

def check_dir(path: Path, label: str, allow_missing: bool = False):
    try: st = os.lstat(path)
    except FileNotFoundError: return None if allow_missing else fail(f"REFUSED: missing {label}: {path}")
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.geteuid() or (st.st_mode & 0o022):
        fail(f"REFUSED: unsafe {label} directory: {path}")
    return st

def read_regular(path: Path, label: str):
    lst = os.lstat(path)
    if not stat.S_ISREG(lst.st_mode): fail(f"REFUSED: {label} is not a regular file: {path}")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode) or not same_id(fst, lst):
            fail(f"REFUSED: {label} changed while reading: {path}")
        return b"".join(iter(lambda: os.read(fd, 65536), b"")), fst
    finally:
        os.close(fd)

def validate_config(raw: bytes) -> None:
    def no_dupes(pairs):
        obj = {}
        for k, v in pairs:
            if k in obj: fail(f"REFUSED: duplicate JSON key: {k}")
            obj[k] = v
        return obj
    try: data = json.loads(raw.decode("utf-8"), object_pairs_hook=no_dupes)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc: fail(f"REFUSED: invalid source JSON: {exc}")
    if (not isinstance(data, dict) or data.get("$schema") != "https://opencode.ai/config.json"
            or not isinstance(data.get("providers"), dict) or not data["providers"]
            or not isinstance(data.get("agents"), dict) or not data["agents"]):
        fail("REFUSED: source config missing required OpenCode V2 $schema/providers/agents")
    def walk(node, trail=()):
        if isinstance(node, dict):
            pset = len(trail) == 3 and trail[0] == "providers" and trail[2] == "settings"
            for k, v in node.items():
                nk = k.lower().replace("-", "").replace("_", "")
                if nk in FORBIDDEN_KEYS: fail(f"REFUSED: credential key in source config: {k}")
                if nk == "apikey" and not (k == "apiKey" and pset and v == "not-required"):
                    fail("REFUSED: apiKey must be literal 'not-required' under providers.*.settings")
                if pset and isinstance(v, str) and ("{env:" in v or "{file:" in v):
                    fail(f"REFUSED: dynamic substitution in provider settings: {k}")
                walk(v, (*trail, k))
        elif isinstance(node, list):
            for item in node: walk(item, trail)
    walk(data)

def write_backup(dest_dir: Path, data: bytes, orig_st: os.stat_result) -> Path:
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    for _ in range(16):
        backup = dest_dir / f"opencode.json.bak.{stamp}.{secrets.token_hex(4)}"
        try: fd = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600); break
        except FileExistsError: continue
    else: fail("REFUSED: could not allocate unique backup filename")
    try:
        view = memoryview(data)
        while view: view = view[os.write(fd, view):]
        os.fsync(fd)
    except BaseException:
        os.close(fd)
        try: os.unlink(backup)
        except OSError: pass
        raise
    os.close(fd); os.chmod(backup, 0o600)
    os.utime(backup, ns=(orig_st.st_atime_ns, orig_st.st_mtime_ns))
    return backup

def replace_with_symlink(dest_dir: Path, dest: Path, source: Path) -> None:
    tmp = dest_dir / f".opencode.json.tmp.{os.getpid()}.{secrets.token_hex(4)}"
    os.symlink(str(source), tmp)
    try: os.replace(tmp, dest)
    except BaseException:
        try: os.unlink(tmp)
        except FileNotFoundError: pass
        raise

def run(src_dir_raw: str, script_name: str, args: list[str]) -> int:
    if args in (["-h"], ["--help"]): print(USAGE); return 0
    if args not in (["--check"], ["--apply"]): print(USAGE, file=sys.stderr); return 2
    mode, src_dir = args[0], Path(src_dir_raw)
    if (not src_dir.is_absolute() or ".." in src_dir.parts
            or any(p.is_symlink() for p in (src_dir, *src_dir.parents))
            or (src_dir / script_name).is_symlink()):
        fail(f"REFUSED: unsafe source path: {src_dir_raw}")
    src_dir_st, source = check_dir(src_dir, "source directory"), src_dir / "opencode.json"
    src_bytes, src_st = read_regular(source, "source config")
    if src_st.st_uid != os.geteuid() or (src_st.st_mode & 0o022): fail(f"REFUSED: unsafe source config: {source}")
    src_sha = hashlib.sha256(src_bytes).hexdigest()
    validate_config(src_bytes)

    raw_home = os.environ.get("HOME", "")
    trimmed = raw_home[:-1] if raw_home.endswith("/") and raw_home != "/" else raw_home
    if (not raw_home.startswith("/") or any(c in raw_home for c in ("\x00", "\r", "\n"))
            or trimmed in ("", "/") or any(s in ("", ".", "..") for s in trimmed.split("/")[1:])):
        fail(f"REFUSED: unsafe or unset HOME: {raw_home!r}")
    home = Path(trimmed)
    if any(p.is_symlink() for p in (home, *home.parents)): fail(f"REFUSED: symlink in HOME path: {home}")
    check_dir(home, "HOME")

    cfg_dir, dest_dir = home / ".config", home / ".config" / "opencode"
    dest = dest_dir / "opencode.json"
    if str(dest) == str(source) or str(dest_dir) == str(src_dir):
        fail("REFUSED: source and destination refer to the same path")
    cfg_st = check_dir(cfg_dir, "~/.config", allow_missing=True)
    dest_dir_st = check_dir(dest_dir, "~/.config/opencode", allow_missing=True) if cfg_st else None
    if dest_dir_st and same_id(dest_dir_st, src_dir_st): fail("REFUSED: destination is source directory")

    state, dest_bytes, dest_st = "missing", b"", None
    if dest_dir_st:
        try: dlst = os.lstat(dest)
        except FileNotFoundError: dlst = None
        if dlst and stat.S_ISLNK(dlst.st_mode):
            raw_target = os.readlink(dest)
            try: tst = os.stat(dest)
            except OSError: tst = None
            if raw_target == str(source) and tst and same_id(tst, src_st): state = "linked"
            else: fail(f"CONFLICT: {dest} links to {raw_target!r} (expected {source})")
        elif dlst and stat.S_ISREG(dlst.st_mode):
            if same_id(dlst, src_st): fail("REFUSED: destination and source are the same file")
            dest_bytes, dest_st = read_regular(dest, "destination config")
            dest_sha = hashlib.sha256(dest_bytes).hexdigest()
            if dest_sha == src_sha or dest_sha in KNOWN_SHAS: state = "known_regular"
            else: fail(f"CONFLICT: unrecognized regular file at {dest} (sha256={dest_sha})")
        elif dlst:
            fail(f"REFUSED: {dest} is not a regular file or symlink")

    if state == "linked" or mode == "--check":
        tag = "LINKED" if state == "linked" else "WOULD_LINK"
        note = " (would back up known regular file)" if state == "known_regular" else ""
        print(f"{tag}: {dest} -> {source}{note}"); return 0

    for d, lbl in ((cfg_dir, "~/.config"), (dest_dir, "~/.config/opencode")):
        try: os.mkdir(d, 0o700); os.chmod(d, 0o700)
        except FileExistsError: pass
        final_dir_st = check_dir(d, lbl)
    if same_id(final_dir_st, src_dir_st): fail("REFUSED: destination is source directory")
    if state == "missing":
        os.symlink(str(source), dest); print(f"LINKED: {dest} -> {source}"); return 0

    backup = write_backup(dest_dir, dest_bytes, dest_st)
    cur_bytes, cur_st = read_regular(dest, "destination config")
    if not same_id(cur_st, dest_st) or cur_st.st_mtime_ns != dest_st.st_mtime_ns or cur_bytes != dest_bytes:
        fail(f"CONFLICT: {dest} changed during apply; preserved original and backup {backup}")
    replace_with_symlink(dest_dir, dest, source)
    print(f"BACKUP: {backup}\nLINKED: {dest} -> {source}")
    return 0

if __name__ == "__main__":
    try: sys.exit(run(sys.argv[1], sys.argv[2], sys.argv[3:]))
    except (GuardError, OSError) as exc: print(str(exc), file=sys.stderr); sys.exit(1)
PY
