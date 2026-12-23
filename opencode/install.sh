#!/usr/bin/env bash
set -euo pipefail
umask 077
script_path="${BASH_SOURCE[0]}"
script_dir="$(cd -L -- "$(dirname -- "$script_path")" && pwd -L)"
exec python3 -B - "$script_dir" "$(basename -- "$script_path")" "$@" <<'PY'
import hashlib, json, os, secrets, stat, sys, time
from pathlib import Path

KNOWN_SHAS = frozenset({"bd3893fc6258f426be0063c75c67248df6e2c2712d49b8cb13daf202367b7e82",
                        "fe316de5f31de8a12847a31fa6582824f5e7050579f03147706c3d4ad1db79eb"})
FORBIDDEN_KEYS = frozenset({"authtoken", "accesstoken", "refreshtoken", "token", "secret", "password",
                            "passwd", "clientsecret", "privatekey", "authorization", "xapikey", "cookie", "credentials"})
USAGE = "Usage: opencode/install.sh --check | --apply | --help"
class GuardError(Exception): pass
def fail(msg): raise GuardError(msg)
def same_id(a, b): return (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino)
def rm_quiet(p: Path) -> None:
    try: os.unlink(p)
    except OSError: pass

def is_safe_ancestor_stat(st: os.stat_result, euid: int) -> bool:
    if not stat.S_ISDIR(st.st_mode): return False
    writable = bool(st.st_mode & 0o022)
    return ((not writable) or bool(st.st_mode & stat.S_ISVTX)) if st.st_uid == 0 else (st.st_uid == euid and not writable)

def check_ancestors(path: Path, label: str) -> None:
    euid = os.geteuid()
    for anc in path.parents:
        if not is_safe_ancestor_stat(os.lstat(anc), euid): fail(f"REFUSED: unsafe ancestor in {label} path: {anc}")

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
        if not stat.S_ISREG(fst.st_mode) or not same_id(fst, lst): fail(f"REFUSED: {label} changed while reading: {path}")
        return b"".join(iter(lambda: os.read(fd, 65536), b"")), fst
    finally: os.close(fd)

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
            or not isinstance(data.get("providers"), dict) or not data["providers"] or not isinstance(data.get("agents"), dict) or not data["agents"]):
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

def capture_dest(dest_dir: Path, dest: Path) -> Path:
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    for _ in range(16):
        backup = dest_dir / f"opencode.json.bak.{stamp}.{secrets.token_hex(4)}"
        try: os.close(os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)); break
        except FileExistsError: continue
    else: fail("REFUSED: could not allocate unique backup filename")
    try: os.rename(dest, backup)
    except OSError: rm_quiet(backup); raise
    return backup

def restore_captured(backup: Path, dest: Path) -> bool:
    try: os.link(backup, dest, follow_symlinks=False)
    except FileExistsError: return False
    os.unlink(backup); return True

def run(src_dir_raw: str, script_name: str, args: list[str]) -> int:
    if args in (["-h"], ["--help"]): print(USAGE); return 0
    if args not in (["--check"], ["--apply"]): print(USAGE, file=sys.stderr); return 2
    mode, src_dir = args[0], Path(src_dir_raw)
    if not src_dir.is_absolute() or ".." in src_dir.parts or (src_dir / script_name).is_symlink(): fail(f"REFUSED: unsafe source path: {src_dir_raw}")
    check_ancestors(src_dir, "source")
    src_dir_st, source = check_dir(src_dir, "source directory"), src_dir / "opencode.json"
    src_bytes, src_st = read_regular(source, "source config")
    if src_st.st_uid != os.geteuid() or (src_st.st_mode & 0o022): fail(f"REFUSED: unsafe source config: {source}")
    src_sha = hashlib.sha256(src_bytes).hexdigest(); validate_config(src_bytes)

    raw_home = os.environ.get("HOME", "")
    trimmed = raw_home[:-1] if raw_home.endswith("/") and raw_home != "/" else raw_home
    if (not raw_home.startswith("/") or any(c in raw_home for c in ("\x00", "\r", "\n"))
            or trimmed in ("", "/") or any(s in ("", ".", "..") for s in trimmed.split("/")[1:])):
        fail(f"REFUSED: unsafe or unset HOME: {raw_home!r}")
    home = Path(trimmed); check_ancestors(home, "HOME"); check_dir(home, "HOME")
    cfg_dir, dest_dir = home / ".config", home / ".config" / "opencode"
    dest = dest_dir / "opencode.json"
    if str(dest) == str(source) or str(dest_dir) == str(src_dir): fail("REFUSED: source and destination match")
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
            state = "linked" if (raw_target == str(source) and tst and same_id(tst, src_st)) else fail(f"CONFLICT: {dest} links to {raw_target!r} (expected {source})")
        elif dlst and stat.S_ISREG(dlst.st_mode):
            if same_id(dlst, src_st): fail("REFUSED: destination and source are the same file")
            dest_bytes, dest_st = read_regular(dest, "destination config")
            if dest_st.st_uid != os.geteuid(): fail(f"CONFLICT: destination config not owned by current user: {dest}")
            if dest_st.st_nlink != 1: fail(f"CONFLICT: destination config has multiple hard links: {dest}")
            dest_sha = hashlib.sha256(dest_bytes).hexdigest()
            state = "known_regular" if (dest_sha == src_sha or dest_sha in KNOWN_SHAS) else fail(f"CONFLICT: unrecognized regular file at {dest} (sha256={dest_sha})")
        elif dlst: fail(f"REFUSED: {dest} is not a regular file or symlink")

    if state == "linked" or mode == "--check":
        note = " (would back up known regular file)" if state == "known_regular" else ""
        print(f"{'LINKED' if state == 'linked' else 'WOULD_LINK'}: {dest} -> {source}{note}"); return 0
    if os.link not in os.supports_follow_symlinks: fail("REFUSED: platform lacks os.link(follow_symlinks=False)")
    for d, lbl in ((cfg_dir, "~/.config"), (dest_dir, "~/.config/opencode")):
        try: os.mkdir(d, 0o700); os.chmod(d, 0o700)
        except FileExistsError: pass
        final_dir_st = check_dir(d, lbl)
    if same_id(final_dir_st, src_dir_st): fail("REFUSED: destination is source directory")

    tmp = dest_dir / f".opencode.json.tmp.{os.getpid()}.{secrets.token_hex(4)}"
    os.symlink(str(source), tmp)
    try:
        if state == "missing":
            try: os.link(tmp, dest, follow_symlinks=False)
            except FileExistsError: fail(f"CONFLICT: {dest} was created during apply; preserved new destination")
            print(f"LINKED: {dest} -> {source}"); return 0
        backup = capture_dest(dest_dir, dest)
        valid, cap_st = False, None
        try:
            if stat.S_ISREG(os.lstat(backup).st_mode):
                cap_bytes, cap_st = read_regular(backup, "captured destination")
                valid = same_id(cap_st, dest_st) and cap_st.st_uid == os.geteuid() and cap_st.st_nlink == 1 and cap_st.st_mtime_ns == dest_st.st_mtime_ns and cap_bytes == dest_bytes
        except BaseException: valid = False
        if not valid:
            if restore_captured(backup, dest): fail(f"CONFLICT: {dest} changed during apply; restored captured original")
            fail(f"CONFLICT: {dest} changed during apply; preserved new destination and captured file {backup}")
        orig_mode = stat.S_IMODE(cap_st.st_mode); os.chmod(backup, 0o600)
        try: os.link(tmp, dest, follow_symlinks=False)
        except FileExistsError: fail(f"CONFLICT: {dest} was created during apply; preserved new destination and backup {backup}")
        except BaseException:
            try: os.chmod(backup, orig_mode); restore_captured(backup, dest)
            except OSError: pass
            raise
        print(f"BACKUP: {backup}\nLINKED: {dest} -> {source}"); return 0
    finally: rm_quiet(tmp)

if __name__ == "__main__":
    try: sys.exit(run(sys.argv[1], sys.argv[2], sys.argv[3:]))
    except (GuardError, OSError) as exc: print(str(exc), file=sys.stderr); sys.exit(1)
PY
