#!/usr/bin/env bash
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$DIR/../.." && pwd)"
INSTALLER="$REPO_ROOT/linux/install.sh"
unset HERDR_APP_HOME XDG_CONFIG_HOME

tmp="$(cd "$(mktemp -d "${TMPDIR:-/tmp}/install-linux.XXXXXX")" && pwd -P)"
cleanup() {
    rm -rf -- "$tmp"
}
trap cleanup EXIT

fail() {
    printf 'install-linux test failed: %s\n' "$*" >&2
    exit 1
}

assert_contains() {
    local needle="$1" file="$2"
    grep -Fq -- "$needle" "$file" || fail "expected '$needle' in $file"
}

assert_not_contains() {
    local needle="$1" file="$2"
    if grep -Fq -- "$needle" "$file"; then
        fail "did not expect '$needle' in $file"
    fi
}

assert_symlink_to() {
    local link="$1" expected="$2" actual
    [ -L "$link" ] || fail "expected $link to be a symlink"
    actual="$(readlink "$link")"
    [ "$actual" = "$expected" ] || fail "expected $link -> $expected, got $actual"
}

FISH_X86_64_SHA256=8f643d10ad1abb0ef7072764c01ceb5cf61b2d373fda400cf60f0bad69b7e095
FISH_AARCH64_SHA256=57349f0111728c64b703a84e611aa97ff4d1fa8466385d64e67bd5bc3ffa49fc

# Build a stand-in release archive; sha256sum is mocked to report the pinned digest.
write_fish_archive() {
    local archive="$1" version="${2:-4.9.3}" extra="${3:-}"
    python3 - "$archive" "$version" "$extra" <<'PY'
import io, sys, tarfile
archive, version, extra = sys.argv[1:]
with tarfile.open(archive, "w:xz") as release:
    names = ["fish"] + ([extra] if extra else [])
    for name in names:
        data = f'#!/bin/sh\necho "fish, version {version}"\n'.encode()
        member = tarfile.TarInfo(name)
        member.size = len(data)
        member.mode = 0o755
        release.addfile(member, io.BytesIO(data))
PY
}

write_common_mocks() {
    local bin="$1" log="$2"
    mkdir -p "$bin"
    local case_dir
    case_dir="$(dirname "$bin")"
    printf 'x86_64\n' >"$case_dir/machine"
    printf '%s\n' "$FISH_X86_64_SHA256" >"$case_dir/fish-sha256"
    mkdir -p "$case_dir/usr-local-bin"
    write_fish_archive "$case_dir/fish-release.tar.xz"
    cat >"$bin/uname" <<MOCK
#!/usr/bin/env bash
set -euo pipefail
case "\${1:-}" in
    -s) printf 'Linux\\n' ;;
    -m) cat "$case_dir/machine" ;;
    *) printf 'Linux\\n' ;;
esac
MOCK
    cat >"$bin/curl" <<MOCK
#!/usr/bin/env bash
set -euo pipefail
printf 'curl:%s\n' "\${*: -1}" >>"$log"
output=""
while [ \$# -gt 0 ]; do
    if [ "\$1" = --output ]; then output="\$2"; shift; fi
    shift
done
[ -n "\$output" ]
cp "$case_dir/fish-release.tar.xz" "\$output"
MOCK
    cat >"$bin/sha256sum" <<MOCK
#!/usr/bin/env bash
set -euo pipefail
# The downloaded archive reports the pinned digest; an existing-fish-sha256
# file stands in for the digest of other files (default: an unknown digest).
case "\$1" in
    *.tar.xz) printf '%s  %s\\n' "\$(cat "$case_dir/fish-sha256")" "\$1" ;;
    *)
        if [ -f "$case_dir/existing-fish-sha256" ]; then
            printf '%s  %s\\n' "\$(cat "$case_dir/existing-fish-sha256")" "\$1"
        else
            printf '%064d  %s\\n' 0 "\$1"
        fi ;;
esac
MOCK
    cat >"$bin/id" <<'MOCK'
#!/usr/bin/env bash
set -euo pipefail
case "${1:-}" in
    -u) printf '1000\n' ;;
    *) exec /usr/bin/id "$@" ;;
esac
MOCK
    cat >"$bin/sudo" <<'MOCK'
#!/usr/bin/env bash
set -euo pipefail
if [ "${1:-}" = "-n" ] && [ "${2:-}" = "true" ]; then
    exit 0
fi
exec "$@"
MOCK
    cat >"$bin/apt-get" <<MOCK
#!/usr/bin/env bash
set -euo pipefail
printf 'apt-get:%s\n' "\$*" >>"$log"
MOCK
    cat >"$bin/pacman" <<MOCK
#!/usr/bin/env bash
set -euo pipefail
printf 'pacman:%s\n' "\$*" >>"$log"
MOCK
    # Terminfo names present on the mocked host; Debian 13 / Ubuntu 26.04
    # ncurses-term ships only `ghostty`. The tic mock records the alias input.
    mkdir -p "$case_dir/terminfo"
    : >"$case_dir/terminfo/ghostty"
    cat >"$bin/infocmp" <<MOCK
#!/usr/bin/env bash
[ -e "$case_dir/terminfo/\${1:-}" ]
MOCK
    cat >"$bin/tic" <<MOCK
#!/usr/bin/env bash
set -euo pipefail
printf 'tic:%s\n' "\$*" >>"$log"
cat >"$case_dir/tic-input"
# A tic-fails marker simulates tic failing (for example an unwritable target).
[ ! -e "$case_dir/tic-fails" ] || exit 1
: >"$case_dir/terminfo/xterm-ghostty"
MOCK
    cat >"$bin/mise" <<MOCK
#!/usr/bin/env bash
set -euo pipefail
if [ "\${1:-}" = "--version" ]; then
    printf 'mise 2026.11.15\n'
    exit 0
fi
if [ "\${1:-}" = config ]; then
    case "\${2:-}:\${4:-}" in
        ls:*)
            python3 -c 'import json, os; print(json.dumps([{
                "path": os.environ["MISE_GLOBAL_CONFIG_FILE"],
                "tools": ["node", "npm:@mermaid-js/mermaid-cli"]
            }]))' ;;
        get:'tools."npm:@mermaid-js/mermaid-cli".version') printf '11.15.0\n' ;;
        get:'tools."npm:@mermaid-js/mermaid-cli"')
            printf 'version = "11.15.0"\nnode = "24"\nallow_builds = ["puppeteer"]\n' ;;
        *) exit 1 ;;
    esac
    exit 0
fi
printf 'mise:%s\n' "\$*" >>"$log"
MOCK
    chmod 755 "$bin"/*
}

write_root_id_mock() {
    local bin="$1"
    cat >"$bin/id" <<'MOCK'
#!/usr/bin/env bash
set -euo pipefail
case "${1:-}" in
    -u) printf '0\n' ;;
    *) exec /usr/bin/id "$@" ;;
esac
MOCK
    chmod 755 "$bin/id"
}

write_os_release() {
    local file="$1" content="$2"
    printf '%s\n' "$content" >"$file"
}

run_installer() {
    local os_release="$1" log="$2" output="$3" home="$4" bin="$5"
    shift 5
    INSTALL_LINUX_OS_RELEASE="$os_release" \
    INSTALL_LINUX_FISH_PATH="$(dirname "$bin")/usr-local-bin/fish" \
    HOME="$home" \
    PATH="$bin:/usr/bin:/bin:/usr/sbin:/sbin" \
        "$INSTALLER" --skip-links --skip-mise --skip-plugins --yes "$@" >"$output" 2>&1
}

run_debian_family_uses_apt() {
    local case_dir="$tmp/debian" bin="$tmp/debian/bin" log="$tmp/debian/commands.log"
    local output="$tmp/debian/output.txt" os_release="$tmp/debian/os-release" home="$tmp/debian/home"
    mkdir -p "$case_dir" "$home"
    : >"$log"
    write_common_mocks "$bin" "$log"
    write_os_release "$os_release" 'ID=ubuntu
ID_LIKE=debian
PRETTY_NAME="Ubuntu Test"'

    run_installer "$os_release" "$log" "$output" "$home" "$bin"

    assert_contains 'OS: Ubuntu Test (debian family)' "$output"
    assert_contains 'apt-get:update' "$log"
    assert_contains 'apt-get:install -y --no-install-recommends ca-certificates curl wget gpg git git-lfs unzip' "$log"
    grep -qw iputils-ping <<<"$(grep '^apt-get:install' "$log")" || fail 'Debian packages omit iputils-ping for gping'
    grep -qw fish <<<"$(grep '^apt-get:install' "$log")" && fail 'Debian packages still include apt fish'
    grep -qw kitty-terminfo <<<"$(grep '^apt-get:install' "$log")" || fail 'Debian packages omit kitty-terminfo'
    grep -qw ncurses-term <<<"$(grep '^apt-get:install' "$log")" || fail 'Debian packages omit ncurses-term'
    assert_contains 'tic:-x -o /etc/terminfo -' "$log"
    [ "$(cat "$case_dir/tic-input")" = $'xterm-ghostty|Ghostty terminal emulator (alias),\n\tuse=ghostty,' ] ||
        fail 'unexpected xterm-ghostty alias source'
    assert_contains "Added xterm-ghostty terminfo alias of ncurses' ghostty in /etc/terminfo" "$output"
    assert_not_contains 'pacman:' "$log"
    assert_contains 'curl:https://github.com/fish-shell/fish-shell/releases/download/4.9.3/fish-4.9.3-linux-x86_64.tar.xz' "$log"
    assert_contains "Installed official Fish 4.9.3 at $case_dir/usr-local-bin/fish" "$output"
    local fish="$case_dir/usr-local-bin/fish"
    [ -f "$fish" ] && [ ! -L "$fish" ] || fail 'official Fish was not installed as a regular file'
    [ "$(stat -c %a "$fish" 2>/dev/null || stat -f %Lp "$fish")" = 755 ] || fail 'official Fish is not mode 0755'
    [ "$("$fish" --version)" = 'fish, version 4.9.3' ] || fail 'installed Fish reports the wrong version'
    [ "$(ls -A "$case_dir/usr-local-bin")" = fish ] || fail 'Fish staging files were left behind'
}

run_debian_id_like_uses_apt() {
    local case_dir="$tmp/debian-like" bin="$tmp/debian-like/bin" log="$tmp/debian-like/commands.log"
    local output="$tmp/debian-like/output.txt" os_release="$tmp/debian-like/os-release" home="$tmp/debian-like/home"
    mkdir -p "$case_dir" "$home"
    : >"$log"
    write_common_mocks "$bin" "$log"
    write_os_release "$os_release" 'ID=pop
ID_LIKE="ubuntu debian"
PRETTY_NAME="Pop Test"'

    run_installer "$os_release" "$log" "$output" "$home" "$bin"

    assert_contains 'OS: Pop Test (debian family)' "$output"
    assert_contains 'apt-get:update' "$log"
}

run_arch_family_uses_pacman() {
    local case_dir="$tmp/arch" bin="$tmp/arch/bin" log="$tmp/arch/commands.log"
    local output="$tmp/arch/output.txt" os_release="$tmp/arch/os-release" home="$tmp/arch/home"
    mkdir -p "$case_dir" "$home"
    : >"$log"
    write_common_mocks "$bin" "$log"
    write_os_release "$os_release" 'ID=arch
PRETTY_NAME="Arch Test"'
    : >"$case_dir/terminfo/xterm-ghostty"

    run_installer "$os_release" "$log" "$output" "$home" "$bin"

    assert_contains 'OS: Arch Test (arch family)' "$output"
    assert_contains 'pacman:-Syu --needed --noconfirm ca-certificates curl wget gnupg git git-lfs fish' "$log"
    grep -qw iputils <<<"$(grep '^pacman:' "$log")" || fail 'Arch packages omit iputils for gping'
    grep -qw kitty-terminfo <<<"$(grep '^pacman:' "$log")" || fail 'Arch packages omit kitty-terminfo'
    grep -qw ghostty-terminfo <<<"$(grep '^pacman:' "$log")" || fail 'Arch packages omit ghostty-terminfo'
    assert_not_contains 'apt-get:' "$log"
    assert_not_contains 'tic:' "$log"
    assert_contains 'Ghostty terminfo (xterm-ghostty) already installed' "$output"
}

run_debian_without_ghostty_terminfo_warns() {
    local case_dir="$tmp/no-ghostty" bin="$tmp/no-ghostty/bin" log="$tmp/no-ghostty/commands.log"
    local output="$tmp/no-ghostty/output.txt" os_release="$tmp/no-ghostty/os-release" home="$tmp/no-ghostty/home"
    mkdir -p "$case_dir" "$home"
    : >"$log"
    write_common_mocks "$bin" "$log"
    rm "$case_dir/terminfo/ghostty"
    write_os_release "$os_release" 'ID=ubuntu
VERSION_ID="24.04"
PRETTY_NAME="Ubuntu Old"'

    local status=0
    run_installer "$os_release" "$log" "$output" "$home" "$bin" || status=$?

    [ "$status" -eq 0 ] || fail "installer exited $status after the missing Ghostty terminfo warning"
    assert_not_contains 'tic:' "$log"
    assert_contains 'No Ghostty terminfo on this host; from your local Ghostty client run: infocmp -x xterm-ghostty | ssh THIS-HOST -- tic -x -' "$output"
}

run_debian_ghostty_alias_failure_warns() {
    local case_dir="$tmp/tic-fails" bin="$tmp/tic-fails/bin" log="$tmp/tic-fails/commands.log"
    local output="$tmp/tic-fails/output.txt" os_release="$tmp/tic-fails/os-release" home="$tmp/tic-fails/home"
    mkdir -p "$case_dir" "$home"
    : >"$log"
    write_common_mocks "$bin" "$log"
    : >"$case_dir/tic-fails"
    write_os_release "$os_release" 'ID=ubuntu
PRETTY_NAME="Ubuntu Tic Fails"'

    local status=0
    run_installer "$os_release" "$log" "$output" "$home" "$bin" || status=$?

    [ "$status" -eq 0 ] || fail "installer exited $status after the xterm-ghostty alias failed"
    assert_contains 'tic:-x -o /etc/terminfo -' "$log"
    [ ! -e "$case_dir/terminfo/xterm-ghostty" ] || fail 'failed tic still produced xterm-ghostty'
    assert_contains 'Could not add the xterm-ghostty terminfo alias in /etc/terminfo; from your local Ghostty client run: infocmp -x xterm-ghostty | ssh THIS-HOST -- tic -x -' "$output"
    assert_not_contains 'Added xterm-ghostty terminfo alias' "$output"
}

run_unsupported_is_guarded() {
    local case_dir="$tmp/unsupported" bin="$tmp/unsupported/bin" log="$tmp/unsupported/commands.log"
    local output="$tmp/unsupported/output.txt" os_release="$tmp/unsupported/os-release" home="$tmp/unsupported/home"
    local status
    mkdir -p "$case_dir" "$home"
    : >"$log"
    write_common_mocks "$bin" "$log"
    write_os_release "$os_release" 'ID=fedora
ID_LIKE="rhel fedora"
PRETTY_NAME="Fedora Test"'

    set +e
    run_installer "$os_release" "$log" "$output" "$home" "$bin"
    status=$?
    set -e

    [ "$status" -ne 0 ] || fail 'unsupported distro unexpectedly succeeded'
    assert_contains "Unsupported Linux distro family 'fedora'" "$output"
    [ ! -s "$log" ] || fail 'unsupported distro ran package-manager commands'
}

run_raspberry_pi_os_is_redirected() {
    local case_dir="$tmp/raspbian" bin="$tmp/raspbian/bin" log="$tmp/raspbian/commands.log"
    local output="$tmp/raspbian/output.txt" os_release="$tmp/raspbian/os-release" home="$tmp/raspbian/home"
    local status
    mkdir -p "$case_dir" "$home"
    : >"$log"
    write_common_mocks "$bin" "$log"
    write_os_release "$os_release" 'ID=raspbian
ID_LIKE=debian
PRETTY_NAME="Raspberry Pi OS"'

    set +e
    run_installer "$os_release" "$log" "$output" "$home" "$bin"
    status=$?
    set -e

    [ "$status" -ne 0 ] || fail 'Raspberry Pi OS unexpectedly used install-linux'
    assert_contains 'Raspberry Pi OS detected (Raspberry Pi OS); use ./install-pi' "$output"
    [ ! -s "$log" ] || fail 'Raspberry Pi OS ran package-manager commands'
}

run_os_release_is_parsed_as_text() {
    local case_dir="$tmp/text-parse" bin="$tmp/text-parse/bin" log="$tmp/text-parse/commands.log"
    local output="$tmp/text-parse/output.txt" os_release="$tmp/text-parse/os-release" home="$tmp/text-parse/home"
    local marker="$tmp/text-parse/sourced-marker"
    mkdir -p "$case_dir" "$home"
    : >"$log"
    write_common_mocks "$bin" "$log"
    write_os_release "$os_release" "ID=ubuntu
ID_LIKE=\"\$(touch '$marker') debian\"
PRETTY_NAME=\"Ubuntu Text Parse\""

    run_installer "$os_release" "$log" "$output" "$home" "$bin"

    assert_contains 'OS: Ubuntu Text Parse (debian family)' "$output"
    [ ! -e "$marker" ] || fail '/etc/os-release was sourced as shell code'
}

run_refuses_sudo_root() {
    local case_dir="$tmp/root" bin="$tmp/root/bin" log="$tmp/root/commands.log"
    local output="$tmp/root/output.txt" os_release="$tmp/root/os-release" home="$tmp/root/home"
    local status
    mkdir -p "$case_dir" "$home"
    : >"$log"
    write_common_mocks "$bin" "$log"
    write_root_id_mock "$bin"
    write_os_release "$os_release" 'ID=ubuntu
ID_LIKE=debian
PRETTY_NAME="Ubuntu Test"'

    set +e
    INSTALL_LINUX_OS_RELEASE="$os_release" \
    HOME="$home" \
    SUDO_USER=alice \
    PATH="$bin:/usr/bin:/bin:/usr/sbin:/sbin" \
        "$INSTALLER" --skip-packages --skip-links --skip-mise --skip-plugins --yes >"$output" 2>&1
    status=$?
    set -e

    [ "$status" -ne 0 ] || fail 'root/sudo invocation unexpectedly succeeded'
    assert_contains 'Do not run install-linux as root or with sudo' "$output"
    [ ! -s "$log" ] || fail 'root/sudo invocation ran commands'
}

run_links_herdr_config_as_real_dir() {
    local case_dir="$tmp/herdr" bin="$tmp/herdr/bin" log="$tmp/herdr/commands.log"
    local output="$tmp/herdr/output.txt" os_release="$tmp/herdr/os-release" home="$tmp/herdr/home"
    mkdir -p "$case_dir" "$home"
    : >"$log"
    write_common_mocks "$bin" "$log"
    write_os_release "$os_release" 'ID=debian
PRETTY_NAME="Debian Test"'

    INSTALL_LINUX_OS_RELEASE="$os_release" \
    HOME="$home" \
    PATH="$bin:/usr/bin:/bin:/usr/sbin:/sbin" \
        "$INSTALLER" --skip-packages --skip-mise --skip-plugins --yes >"$output" 2>&1

    [ -d "$home/.config/herdr" ] && [ ! -L "$home/.config/herdr" ] || fail 'Herdr config directory is not a real directory'
    assert_symlink_to "$home/.config/herdr/config.toml" "$REPO_ROOT/herdr/config.toml"
    assert_symlink_to "$home/.config/herdr/scripts" "$REPO_ROOT/herdr/scripts"
    [ -d "$home/.config/herdr-app" ] && [ ! -L "$home/.config/herdr-app" ] || fail 'Desktop Herdr App config directory is not real'
    assert_symlink_to "$home/.config/herdr-app/settings.json" "$REPO_ROOT/herdr-app/settings.json"
}

run_mise_links_global_config_and_installs_from_home() {
    local case_dir="$tmp/mise" bin="$tmp/mise/bin" log="$tmp/mise/commands.log"
    local output="$tmp/mise/output.txt" os_release="$tmp/mise/os-release" home="$tmp/mise/home"
    mkdir -p "$case_dir" "$home"
    : >"$log"
    write_common_mocks "$bin" "$log"
    write_os_release "$os_release" 'ID=debian
PRETTY_NAME="Debian Test"'

    INSTALL_LINUX_OS_RELEASE="$os_release" \
    HOME="$home" \
    PATH="$bin:/usr/bin:/bin:/usr/sbin:/sbin" \
        "$INSTALLER" --skip-packages --skip-links --skip-plugins --yes >"$output" 2>&1

    assert_symlink_to "$home/.config/mise" "$REPO_ROOT/mise"
    assert_contains "mise:trust $REPO_ROOT/mise/config.toml" "$log"
    assert_contains "mise:install -C $home" "$log"
    assert_contains 'Open a new shell and ensure ~/.local/bin plus ~/.local/share/mise/shims are on PATH.' "$output"
}

run_ai_tools_dry_run_message() {
    local case_dir="$tmp/ai-tools" bin="$tmp/ai-tools/bin" log="$tmp/ai-tools/commands.log"
    local output="$tmp/ai-tools/output.txt" os_release="$tmp/ai-tools/os-release" home="$tmp/ai-tools/home"
    mkdir -p "$case_dir" "$home"
    : >"$log"
    write_common_mocks "$bin" "$log"
    write_os_release "$os_release" 'ID=debian
PRETTY_NAME="Debian Test"'

    INSTALL_LINUX_OS_RELEASE="$os_release" \
    HOME="$home" \
    PATH="$bin:/usr/bin:/bin:/usr/sbin:/sbin" \
        "$INSTALLER" --skip-packages --skip-links --skip-mise --skip-plugins --ai-tools --dry-run --yes >"$output" 2>&1

    assert_contains "[dry-run] env DOTFILES_AI_TOOLS_SKIP_APERTURE=1 $REPO_ROOT/ai-tools/install.sh" "$output"
    assert_contains 'AI/coding-agent tooling was requested with ./install-linux --ai-tools.' "$output"
    [ ! -s "$log" ] || fail 'dry-run ai-tools path ran package-manager commands'
}

fish_case() {
    local name="$1"
    case_dir="$tmp/$name" bin="$tmp/$name/bin" log="$tmp/$name/commands.log"
    output="$tmp/$name/output.txt" os_release="$tmp/$name/os-release" home="$tmp/$name/home"
    managed="$tmp/$name/usr-local-bin/fish"
    mkdir -p "$case_dir" "$home"
    : >"$log"
    write_common_mocks "$bin" "$log"
    write_os_release "$os_release" 'ID=debian
PRETTY_NAME="Debian Test"'
}

expect_fish_failure() {
    local message="$1" status
    shift
    set +e
    run_installer "$os_release" "$log" "$output" "$home" "$bin" "$@"
    status=$?
    set -e
    [ "$status" -ne 0 ] || fail "expected failure: $message"
    assert_contains "$message" "$output"
}

run_fish_aarch64_uses_matching_asset() {
    local case_dir bin log output os_release home managed
    fish_case fish-aarch64
    printf 'aarch64\n' >"$case_dir/machine"
    printf '%s\n' "$FISH_AARCH64_SHA256" >"$case_dir/fish-sha256"
    run_installer "$os_release" "$log" "$output" "$home" "$bin"
    assert_contains 'curl:https://github.com/fish-shell/fish-shell/releases/download/4.9.3/fish-4.9.3-linux-aarch64.tar.xz' "$log"
    [ -f "$managed" ] || fail 'aarch64 official Fish was not installed'
}

run_fish_checksum_mismatch_stops_before_install() {
    local case_dir bin log output os_release home managed
    fish_case fish-checksum
    printf '%064d\n' 0 >"$case_dir/fish-sha256"
    expect_fish_failure 'Fish 4.9.3 release checksum mismatch; refusing to install'
    [ ! -e "$managed" ] || fail 'checksum mismatch installed Fish'
    [ -z "$(ls -A "$case_dir/usr-local-bin")" ] || fail 'checksum mismatch staged files'
}

run_fish_unexpected_archive_is_refused() {
    local case_dir bin log output os_release home managed
    fish_case fish-archive
    write_fish_archive "$case_dir/fish-release.tar.xz" 4.9.3 extra
    expect_fish_failure 'Unexpected Fish 4.9.3 release archive contents'
    [ ! -e "$managed" ] || fail 'unexpected archive installed Fish'
    write_fish_archive "$case_dir/fish-release.tar.xz" 4.9.2
    expect_fish_failure "Downloaded Fish reports 'fish, version 4.9.2', expected 4.9.3"
    [ -z "$(ls -A "$case_dir/usr-local-bin")" ] || fail 'wrong release version staged files'
}

run_fish_unsupported_arch_stops_before_changes() {
    local case_dir bin log output os_release home managed
    fish_case fish-arch
    printf 'riscv64\n' >"$case_dir/machine"
    expect_fish_failure "Official Fish 4.9.3 is published only for Linux x86_64 and aarch64; found 'riscv64'"
    [ ! -s "$log" ] || fail 'unsupported architecture ran package-manager or download commands'
    [ ! -e "$managed" ] || fail 'unsupported architecture installed Fish'
}

run_fish_dry_run_makes_no_changes() {
    local case_dir bin log output os_release home managed
    fish_case fish-dry-run
    run_installer "$os_release" "$log" "$output" "$home" "$bin" --dry-run
    assert_contains '[dry-run] Download https://github.com/fish-shell/fish-shell/releases/download/4.9.3/fish-4.9.3-linux-x86_64.tar.xz' "$output"
    grep -qw ncurses-term <<<"$(grep -F '[dry-run] sudo env DEBIAN_FRONTEND=noninteractive apt-get install' "$output")" ||
        fail 'dry run does not show the terminfo packages'
    assert_contains "[dry-run] Alias xterm-ghostty to ncurses' ghostty terminfo in /etc/terminfo if packages provide only ghostty" "$output"
    [ ! -s "$log" ] || fail 'dry run ran package-manager or download commands'
    [ ! -e "$managed" ] || fail 'dry run installed Fish'
}

run_fish_existing_pinned_release_is_skipped() {
    local case_dir bin log output os_release home managed
    fish_case fish-existing
    printf '#!/bin/sh\necho "fish, version 4.9.3"\n' >"$managed"
    chmod 755 "$managed"
    cp "$managed" "$case_dir/expected-fish"
    run_installer "$os_release" "$log" "$output" "$home" "$bin"
    assert_contains "Official Fish 4.9.3 already installed at $managed" "$output"
    assert_not_contains 'curl:' "$log"
    cmp -s "$managed" "$case_dir/expected-fish" || fail 'existing pinned Fish was changed'
}

run_fish_foreign_existing_binary_is_preserved() {
    local case_dir bin log output os_release home managed
    fish_case fish-foreign
    printf '#!/bin/sh\necho "fish, version 3.7.0"\n' >"$managed"
    chmod 755 "$managed"
    cp "$managed" "$case_dir/expected-fish"
    expect_fish_failure "Existing $managed is not a regular Fish 4.9.3 executable (fish, version 3.7.0); preserving it."
    [ ! -s "$log" ] || fail 'foreign Fish check ran package-manager or download commands'
    cmp -s "$managed" "$case_dir/expected-fish" || fail 'foreign Fish was changed'
    rm "$managed"
    ln -s "$case_dir/expected-fish" "$managed"
    printf '#!/bin/sh\necho "fish, version 4.9.3"\n' >"$case_dir/expected-fish"
    expect_fish_failure "Existing $managed is not a regular Fish 4.9.3 executable; preserving it."
    [ -L "$managed" ] || fail 'Fish symlink was replaced'
    [ ! -s "$log" ] || fail 'Fish symlink check ran package-manager or download commands'
    # Users managing Fish themselves can still skip package installation.
    run_installer "$os_release" "$log" "$output" "$home" "$bin" --skip-packages
    [ ! -s "$log" ] || fail '--skip-packages ran package-manager or download commands'
}

# Uses case_dir variables from the calling run_flag_validation.
expect_flag_failure() {
    local expected_status="$1" message="$2"
    shift 2
    set +e
    HOME="$home" PATH="$bin:/usr/bin:/bin:/usr/sbin:/sbin" "$INSTALLER" "$@" >"$output" 2>&1
    status=$?
    set -e
    [ "$status" -eq "$expected_status" ] || fail "expected status $expected_status for $*, got $status"
    assert_contains "$message" "$output"
    assert_not_contains 'Linux dotfiles setup' "$output"
}

run_fish_arm64_alias_uses_aarch64_asset() {
    local case_dir bin log output os_release home managed
    fish_case fish-arm64
    printf 'arm64\n' >"$case_dir/machine"
    printf '%s\n' "$FISH_AARCH64_SHA256" >"$case_dir/fish-sha256"
    run_installer "$os_release" "$log" "$output" "$home" "$bin"
    assert_contains 'curl:https://github.com/fish-shell/fish-shell/releases/download/4.9.3/fish-4.9.3-linux-aarch64.tar.xz' "$log"
    [ "$("$managed" --version)" = 'fish, version 4.9.3' ] || fail 'arm64 alias did not install aarch64 Fish'
}

run_fish_managed_earlier_release_is_replaced() {
    local case_dir bin log output os_release home managed
    fish_case fish-managed
    printf '#!/bin/sh\necho "fish, version 4.9.0"\n' >"$managed"
    chmod 755 "$managed"
    # Pretend the file hashes to the recorded 4.9.3 x86_64 managed binary.
    printf '95f99899a210debeb483a6d63cc4d713b394037581833ec19c32f3cfd07f78ee\n' >"$case_dir/existing-fish-sha256"
    run_installer "$os_release" "$log" "$output" "$home" "$bin" --dry-run
    assert_contains "it will be replaced with Fish 4.9.3" "$output"
    assert_contains "[dry-run] Replace the earlier managed Fish at $managed" "$output"
    [ "$("$managed" --version)" = 'fish, version 4.9.0' ] || fail 'dry run replaced managed Fish'
    run_installer "$os_release" "$log" "$output" "$home" "$bin"
    assert_contains "Existing $managed is an earlier official Fish installed by this setup (fish, version 4.9.0)" "$output"
    assert_contains 'curl:https://github.com/fish-shell/fish-shell/releases/download/4.9.3/fish-4.9.3-linux-x86_64.tar.xz' "$log"
    assert_contains "Installed official Fish 4.9.3 at $managed" "$output"
    [ -f "$managed" ] && [ ! -L "$managed" ] || fail 'managed Fish was not replaced by a regular file'
    [ "$("$managed" --version)" = 'fish, version 4.9.3' ] || fail 'managed Fish was not replaced'
    [ "$(ls -A "$case_dir/usr-local-bin")" = fish ] || fail 'Fish staging files were left behind'

    # A symlink is preserved even if its target hashes to a managed binary.
    printf '#!/bin/sh\necho "fish, version 4.9.0"\n' >"$case_dir/link-target"
    chmod 755 "$case_dir/link-target"
    rm "$managed"
    ln -s "$case_dir/link-target" "$managed"
    : >"$log"
    expect_fish_failure "Existing $managed is not a regular Fish 4.9.3 executable; preserving it."
    [ -L "$managed" ] || fail 'managed-hash symlink was replaced'
    [ ! -s "$log" ] || fail 'managed-hash symlink check ran package-manager or download commands'

    # An unknown digest for another version is preserved.
    rm "$managed" "$case_dir/existing-fish-sha256"
    printf '#!/bin/sh\necho "fish, version 4.9.0"\n' >"$managed"
    chmod 755 "$managed"
    cp "$managed" "$case_dir/expected-fish"
    expect_fish_failure "Existing $managed is not a regular Fish 4.9.3 executable (fish, version 4.9.0); preserving it."
    cmp -s "$managed" "$case_dir/expected-fish" || fail 'unknown Fish was changed'
    [ ! -s "$log" ] || fail 'unknown Fish check ran package-manager or download commands'
}

run_fish_path_hook_is_validated() {
    local case_dir bin log output os_release home managed bad status
    fish_case fish-path-hook
    for bad in relative/fish '/tmp/a:b/fish' $'/tmp/a\nb/fish' $'/tmp/a\rb/fish'; do
        set +e
        INSTALL_LINUX_OS_RELEASE="$os_release" INSTALL_LINUX_FISH_PATH="$bad" HOME="$home" \
            PATH="$bin:/usr/bin:/bin:/usr/sbin:/sbin" \
            "$INSTALLER" --skip-links --skip-mise --skip-plugins --yes >"$output" 2>&1
        status=$?
        set -e
        [ "$status" -eq 1 ] || fail "invalid INSTALL_LINUX_FISH_PATH was accepted: $bad"
        assert_contains 'INSTALL_LINUX_FISH_PATH must' "$output"
        assert_not_contains 'Linux dotfiles setup' "$output"
    done
    [ ! -s "$log" ] || fail 'invalid INSTALL_LINUX_FISH_PATH ran commands'
}

run_flag_validation() {
    local case_dir="$tmp/flags" bin="$tmp/flags/bin" log="$tmp/flags/commands.log"
    local home="$tmp/flags/home" output status
    mkdir -p "$case_dir" "$home"
    : >"$log"
    write_common_mocks "$bin" "$log"
    output="$case_dir/output.txt"

    expect_flag_failure 1 '--agents already includes the AI sandbox; omit --ai-sandbox.' --agents --ai-sandbox
    expect_flag_failure 1 '--agents cannot be combined with --sandbox-mise' --agents --sandbox-mise
    expect_flag_failure 1 '--agents cannot be combined with --sandbox-mise' --sandbox-mise --agents
    expect_flag_failure 1 '--agents cannot be combined with --ai-tools' --agents --ai-tools
    expect_flag_failure 1 '--agents requires shared links; omit --skip-links.' --skip-links --agents
    expect_flag_failure 1 '--aperture requires --agents or --ai-sandbox' --aperture
    expect_flag_failure 1 '--aperture requires --agents or --ai-sandbox' --aperture --ai-tools
    expect_flag_failure 1 'Unknown option: --full-setup' --full-setup
    CODESPACES=true expect_flag_failure 1 '--agents is for non-Codespaces Linux only' --agents
    assert_not_contains '--ai-sandbox is for' "$output"
    CODESPACES=true expect_flag_failure 1 '--ai-sandbox is for non-Codespaces Linux only' --ai-sandbox
    expect_flag_failure 1 'Unknown option: --full-setup' --ai-sandbox --full-setup
    expect_flag_failure 2 'Unsupported option with --remote: --ai-sandbox' --remote --ai-sandbox

    local before="$case_dir/help-before.txt" after="$case_dir/help-after.txt"
    HOME="$home" PATH="$bin:/usr/bin:/bin:/usr/sbin:/sbin" "$INSTALLER" --help --agents >"$before" 2>&1
    HOME="$home" PATH="$bin:/usr/bin:/bin:/usr/sbin:/sbin" "$INSTALLER" --agents --help >"$after" 2>&1
    cmp -s "$before" "$after" || fail '--help --agents differs from --agents --help'
    assert_contains 'install-linux --agents — full Linux dotfiles and AI agent setup' "$before"
    assert_contains '--skip-plugins' "$before"
    HOME="$home" PATH="$bin:/usr/bin:/bin:/usr/sbin:/sbin" "$INSTALLER" --agents --skip-links --help >"$output" 2>&1
    assert_contains 'install-linux --agents — full Linux dotfiles and AI agent setup' "$output"
    HOME="$home" PATH="$bin:/usr/bin:/bin:/usr/sbin:/sbin" "$INSTALLER" --help >"$output" 2>&1
    assert_contains '--agents ' "$output"
    assert_contains '--remote ' "$output"
    assert_contains '--skip-plugins ' "$output"
    assert_contains 'repository configs require usable tools' "$output"
    assert_contains 'Advanced:' "$output"
    assert_contains '--ai-sandbox --sandbox-mise' "$output"
    assert_not_contains 'full-setup' "$output"
    HOME="$home" PATH="$bin:/usr/bin:/bin:/usr/sbin:/sbin" "$INSTALLER" --help --remote >"$output" 2>&1
    assert_contains 'Usage: ./install-linux --remote' "$output"
    assert_contains '--skip-plugins' "$output"
    [ ! -s "$log" ] || fail 'flag validation ran commands'
}

write_opencode_sandbox_mocks() {
    local bin="$1" home="$2" case_dir
    case_dir="$(dirname "$bin")"
    cat >"$bin/copilot" <<'MOCK'
#!/bin/sh
echo "1.0.119"
MOCK
    cat >"$bin/codex" <<'MOCK'
#!/bin/sh
echo "codex 1.0"
MOCK
    cat >"$bin/pi" <<'MOCK'
#!/bin/sh
echo "1.7.0"
MOCK
    cat >"$bin/package.json" <<'JSON'
{"name":"@earendil-works/pi-coding-agent","version":"1.7.0","bin":{"pi":"pi"}}
JSON
    mkdir -p "$home/.local/bin"
    cat >"$home/.local/bin/claude" <<'MOCK'
#!/bin/sh
echo "2.1.335 (Claude Code)"
MOCK
    cat >"$bin/kilo" <<'MOCK'
#!/bin/sh
echo "7.8.40"
MOCK
    mkdir -p "$case_dir/existing-hermes/.hermes/bin"
    local py
    py="$(command -v python3)"
    cat >"$case_dir/existing-hermes/.hermes/bin/hermes" <<MOCK
#!/bin/sh
exec "$py" -I -c "import os, re, sys, contextlib, hashlib, io, pathlib, shutil, subprocess
os.environ.pop('PYTHONHOME', None)
os.environ.pop('PYTHONPATH', None)
sys.path.insert(0, '$case_dir/existing-hermes')
print('Hermes Agent v0.23.6')" "\$@"
MOCK
    cat >"$bin/hermes" <<MOCK
#!/bin/sh
exec "$case_dir/existing-hermes/.hermes/bin/hermes" "\$@"
MOCK
    chmod 755 "$bin/copilot" "$bin/codex" "$bin/pi" "$home/.local/bin/claude" \
        "$bin/kilo" "$case_dir/existing-hermes/.hermes/bin/hermes" "$bin/hermes"
}

run_opencode_preflight_and_preservation() {
    local case_dir="$tmp/opencode-preflight" bin="$tmp/opencode-preflight/bin"
    local log="$tmp/opencode-preflight/commands.log" output="$tmp/opencode-preflight/output.txt"
    local os_release="$tmp/opencode-preflight/os-release" home="$tmp/opencode-preflight/home"
    local status
    mkdir -p "$case_dir" "$home"
    : >"$log"
    write_common_mocks "$bin" "$log"
    write_opencode_sandbox_mocks "$bin" "$home"
    write_os_release "$os_release" 'ID=ubuntu
ID_LIKE=debian
PRETTY_NAME="Ubuntu Test"'

    # 1. Existing legacy 1.19.6 and unknown binaries in ~/.local/bin and PATH are rejected and preserved.
    local bad_ver location target
    for location in local path; do
        for bad_ver in "1.19.6" "opencode v1.19.6" "2.0.0" "2.6.7" "opencode 2.6.7" "opencode v2.6.7-dev"; do
            rm -f "$home/.local/bin/opencode" "$bin/opencode"
            if [ "$location" = local ]; then
                target="$home/.local/bin/opencode"
            else
                target="$bin/opencode"
            fi
            printf '#!/bin/sh\nprintf "%%s\\n" %s\n' "'$bad_ver'" >"$target"
            chmod 755 "$target"
            cp "$target" "$case_dir/expected-opencode"
            : >"$log"
            set +e
            INSTALL_LINUX_OS_RELEASE="$os_release" \
            HOME="$home" \
            PATH="$bin:/usr/bin:/bin:/usr/sbin:/sbin" \
                "$INSTALLER" --ai-sandbox --yes >"$output" 2>&1
            status=$?
            set -e
            [ "$status" -ne 0 ] || fail "incompatible OpenCode ($location: $bad_ver) unexpectedly succeeded"
            assert_contains "Existing OpenCode at $target is unusable or incompatible; expected 2.6.7. Preserving it; back up or remove/migrate the existing OpenCode binary manually before installing 2.6.7." "$output"
            cmp -s "$target" "$case_dir/expected-opencode" || fail "existing OpenCode ($location: $bad_ver) was modified"
            [ ! -s "$log" ] || fail "incompatible OpenCode ($location: $bad_ver) ran package/download commands"
        done
    done

    # 2. Non-executable and broken symlink targets in ~/.local/bin/opencode are rejected and preserved.
    rm -f "$home/.local/bin/opencode" "$bin/opencode"
    printf 'preserve-nonexec\n' >"$home/.local/bin/opencode"
    chmod 600 "$home/.local/bin/opencode"
    : >"$log"
    set +e
    INSTALL_LINUX_OS_RELEASE="$os_release" HOME="$home" PATH="$bin:/usr/bin:/bin:/usr/sbin:/sbin" \
        "$INSTALLER" --ai-sandbox --yes >"$output" 2>&1
    status=$?
    set -e
    [ "$status" -ne 0 ] || fail 'non-executable ~/.local/bin/opencode unexpectedly succeeded'
    assert_contains 'expected 2.6.7. Preserving it; back up or remove/migrate' "$output"
    [ "$(cat "$home/.local/bin/opencode")" = 'preserve-nonexec' ] || fail 'non-executable opencode was modified'
    [ ! -s "$log" ] || fail 'non-executable opencode ran commands'

    rm -f "$home/.local/bin/opencode"
    ln -s "$case_dir/missing-target" "$home/.local/bin/opencode"
    set +e
    INSTALL_LINUX_OS_RELEASE="$os_release" HOME="$home" PATH="$bin:/usr/bin:/bin:/usr/sbin:/sbin" \
        "$INSTALLER" --ai-sandbox --yes >"$output" 2>&1
    status=$?
    set -e
    [ "$status" -ne 0 ] || fail 'broken opencode symlink unexpectedly succeeded'
    assert_contains 'expected 2.6.7. Preserving it; back up or remove/migrate' "$output"
    [ -L "$home/.local/bin/opencode" ] || fail 'broken opencode symlink was removed'
    [ ! -s "$log" ] || fail 'broken opencode symlink ran commands'

    # 3. Exact pinned opencode v2.6.7 passes isolated --probe-opencode (no user config/auth read, no FORCE_COLOR leak).
    rm -f "$home/.local/bin/opencode" "$bin/opencode"
    mkdir -p "$home/.config/opencode" "$home/.local/share/opencode"
    printf '{"sentinel":true}\n' >"$home/.config/opencode/opencode.json"
    printf '{"token":"keep"}\n' >"$home/.local/share/opencode/auth.json"
    printf 'unchanged\n' >"$home/.bashrc"
    cat >"$home/.local/bin/opencode" <<MOCK
#!/bin/sh
set -eu
[ "\$HOME" != "$home" ] || exit 11
[ "\${XDG_CONFIG_HOME:-}" != "$home/.config" ] || exit 12
[ "\${XDG_DATA_HOME:-}" != "$home/.local/share" ] || exit 13
[ "\${NO_COLOR:-}" = "1" ] || exit 14
[ -z "\${FORCE_COLOR:-}" ] || exit 15
[ -z "\${OPENCODE_CONFIG:-}" ] || exit 16
printf 'opencode v2.6.7\n'
MOCK
    chmod 755 "$home/.local/bin/opencode"
    cp "$home/.local/bin/opencode" "$case_dir/expected-opencode"
    : >"$log"
    local probe_out
    probe_out="$(
        FORCE_COLOR=1 \
        OPENCODE_CONFIG="$home/.config/opencode/opencode.json" \
        HOME="$home" \
            python3 "$REPO_ROOT/linux/sandbox-config.py" --probe-opencode "$home/.local/bin/opencode"
    )"
    [ "$probe_out" = "opencode v2.6.7" ] || fail "unexpected --probe-opencode output: $probe_out"
    cmp -s "$home/.local/bin/opencode" "$case_dir/expected-opencode" || fail 'pinned 2.6.7 opencode was modified'
    [ "$(cat "$home/.bashrc")" = 'unchanged' ] || fail '.bashrc was modified'
    [ "$(cat "$home/.config/opencode/opencode.json")" = '{"sentinel":true}' ] || fail 'user opencode.json was modified'
    [ "$(cat "$home/.local/share/opencode/auth.json")" = '{"token":"keep"}' ] || fail 'user auth.json was modified'
    if [ -d /proc ]; then
        FORCE_COLOR=1 \
        OPENCODE_CONFIG="$home/.config/opencode/opencode.json" \
        INSTALL_LINUX_OS_RELEASE="$os_release" \
        HOME="$home" \
        PATH="$bin:/usr/bin:/bin:/usr/sbin:/sbin" \
            "$INSTALLER" --ai-sandbox --skip-packages --dry-run --yes >"$output" 2>&1
        assert_contains 'Using existing OpenCode CLI in ~/.local/bin' "$output"
        [ ! -s "$log" ] || fail 'reusing existing 2.6.7 opencode ran commands'
    fi
}

run_opencode_dry_run_and_pure_shell_preflight() {
    local case_dir="$tmp/opencode-shell" bin="$tmp/opencode-shell/bin"
    local log="$tmp/opencode-shell/commands.log" output="$tmp/opencode-shell/output.txt"
    local os_release="$tmp/opencode-shell/os-release" home="$tmp/opencode-shell/home"
    local status
    mkdir -p "$case_dir" "$home"
    : >"$log"
    write_common_mocks "$bin" "$log"
    write_os_release "$os_release" 'ID=ubuntu
ID_LIKE=debian
PRETTY_NAME="Ubuntu Test"'
    # Construct a minimal PATH without python3 to exercise the pure-shell preflight path.
    local bare_bin="$case_dir/bare-bin"
    mkdir -p "$bare_bin"
    local cmd resolved
    for cmd in awk bash sh env cat chmod cp cut date dirname basename grep head id ln ls mkdir mktemp mv printf readlink rm rmdir sed sort stat tail touch tr uname wc; do
        if [ -x "$bin/$cmd" ]; then
            ln -s "$bin/$cmd" "$bare_bin/$cmd"
        elif resolved="$(command -v "$cmd" 2>/dev/null)"; then
            ln -s "$resolved" "$bare_bin/$cmd"
        fi
    done
    ln -s "$bin/sudo" "$bare_bin/sudo"
    ln -s "$bin/apt-get" "$bare_bin/apt-get"
    ln -s "$bin/curl" "$bare_bin/curl"
    printf '#!/bin/sh\necho "1.0.119"\n' >"$bare_bin/copilot"
    printf '#!/bin/sh\necho "codex 1.0"\n' >"$bare_bin/codex"
    printf '#!/bin/sh\necho "1.7.0"\n' >"$bare_bin/pi"
    printf '#!/bin/sh\necho "2.1.335 (Claude Code)"\n' >"$bare_bin/claude"
    printf '#!/bin/sh\necho "7.8.40"\n' >"$bare_bin/kilo"
    printf '#!/bin/sh\necho "Hermes Agent v0.23.6"\n' >"$bare_bin/hermes"
    chmod 755 "$bare_bin/copilot" "$bare_bin/codex" "$bare_bin/pi" \
        "$bare_bin/claude" "$bare_bin/kilo" "$bare_bin/hermes"

    # Dry-run without OpenCode succeeds for x86_64 and aarch64 without creating files or downloading.
    local arch
    for arch in x86_64 aarch64; do
        printf '%s\n' "$arch" >"$case_dir/machine"
        : >"$log"
        INSTALL_LINUX_OS_RELEASE="$os_release" HOME="$home" PATH="$bare_bin" \
            "$INSTALLER" --ai-sandbox --dry-run --yes >"$output" 2>&1
        assert_contains '[dry-run] Download and verify the pinned OpenCode release' "$output"
        [ -z "$(ls -A "$home")" ] || fail "dry-run ($arch) created files in HOME"
        [ ! -s "$log" ] || fail "dry-run ($arch) ran external commands"
    done

    # Unsupported architecture stops before package or download operations.
    printf 'riscv64\n' >"$case_dir/machine"
    set +e
    INSTALL_LINUX_OS_RELEASE="$os_release" HOME="$home" PATH="$bin:/usr/bin:/bin:/usr/sbin:/sbin" \
        "$INSTALLER" --ai-sandbox --skip-packages --dry-run --yes >"$output" 2>&1
    status=$?
    set -e
    [ "$status" -ne 0 ] || fail 'unsupported arch unexpectedly succeeded for OpenCode'
    assert_contains 'OpenCode requires Linux x86_64 or aarch64' "$output"
    [ ! -s "$log" ] || fail 'unsupported arch ran commands'

    # Pure-shell preflight also rejects and preserves legacy 1.19.6 and accepts isolated opencode v2.6.7.
    printf 'x86_64\n' >"$case_dir/machine"
    mkdir -p "$home/.local/bin"
    printf '#!/bin/sh\nprintf "1.19.6\\n"\n' >"$home/.local/bin/opencode"
    chmod 755 "$home/.local/bin/opencode"
    cp "$home/.local/bin/opencode" "$case_dir/expected-opencode"
    set +e
    INSTALL_LINUX_OS_RELEASE="$os_release" HOME="$home" PATH="$bare_bin" \
        "$INSTALLER" --ai-sandbox --dry-run --yes >"$output" 2>&1
    status=$?
    set -e
    [ "$status" -ne 0 ] || fail 'pure-shell preflight accepted 1.19.6'
    assert_contains 'expected 2.6.7. Preserving it; back up or remove/migrate' "$output"
    cmp -s "$home/.local/bin/opencode" "$case_dir/expected-opencode" || fail 'pure-shell preflight modified 1.19.6'

    cat >"$home/.local/bin/opencode" <<MOCK
#!/bin/sh
set -eu
[ "\$HOME" != "$home" ] || exit 21
[ "\${NO_COLOR:-}" = "1" ] || exit 22
[ -z "\${FORCE_COLOR:-}" ] || exit 23
printf 'opencode v2.6.7\n'
MOCK
    chmod 755 "$home/.local/bin/opencode"
    FORCE_COLOR=1 INSTALL_LINUX_OS_RELEASE="$os_release" HOME="$home" PATH="$bare_bin" \
        "$INSTALLER" --ai-sandbox --dry-run --yes >"$output" 2>&1
    assert_contains 'Using existing OpenCode CLI in ~/.local/bin' "$output"

    # Preflight recheck after package operations catches an incompatible binary introduced during apt-get.
    rm -f "$home/.local/bin/opencode"
    printf '#!/bin/sh\nprintf "opencode v2.6.7\\n"\n' >"$bare_bin/opencode"
    chmod 755 "$bare_bin/opencode"
    printf '#!/bin/sh\necho "fish, version 4.9.3"\n' >"$case_dir/usr-local-bin/fish"
    chmod 755 "$case_dir/usr-local-bin/fish"
    local real_py
    real_py="$(command -v python3)"
    rm -f "$bare_bin/apt-get"
    cat >"$bare_bin/apt-get" <<MOCK
#!/usr/bin/env bash
set -euo pipefail
printf 'apt-get:%s\n' "\$*" >>"$log"
ln -sf "$real_py" "$bare_bin/python3"
printf '#!/bin/sh\nprintf "1.19.6\\n"\n' >"$bare_bin/opencode"
chmod 755 "$bare_bin/opencode"
MOCK
    chmod 755 "$bare_bin/apt-get"
    : >"$log"
    set +e
    INSTALL_LINUX_OS_RELEASE="$os_release" \
    INSTALL_LINUX_FISH_PATH="$case_dir/usr-local-bin/fish" \
    HOME="$home" PATH="$bare_bin" \
        "$INSTALLER" --ai-sandbox --yes >"$output" 2>&1
    status=$?
    set -e
    [ "$status" -ne 0 ] || fail 'post-package incompatible OpenCode unexpectedly succeeded'
    assert_contains 'apt-get:install' "$log"
    assert_contains "Existing OpenCode at $bare_bin/opencode is unusable or incompatible; expected 2.6.7. Preserving it; back up or remove/migrate" "$output"
    assert_not_contains 'curl:' "$log"
}

run_debian_family_uses_apt
run_debian_id_like_uses_apt
run_arch_family_uses_pacman
run_debian_without_ghostty_terminfo_warns
run_debian_ghostty_alias_failure_warns
run_unsupported_is_guarded
run_raspberry_pi_os_is_redirected
run_os_release_is_parsed_as_text
run_refuses_sudo_root
run_links_herdr_config_as_real_dir
run_mise_links_global_config_and_installs_from_home
run_ai_tools_dry_run_message
run_fish_aarch64_uses_matching_asset
run_fish_checksum_mismatch_stops_before_install
run_fish_unexpected_archive_is_refused
run_fish_unsupported_arch_stops_before_changes
run_fish_dry_run_makes_no_changes
run_fish_existing_pinned_release_is_skipped
run_fish_foreign_existing_binary_is_preserved
run_fish_arm64_alias_uses_aarch64_asset
run_fish_managed_earlier_release_is_replaced
run_fish_path_hook_is_validated
run_flag_validation
run_opencode_preflight_and_preservation
run_opencode_dry_run_and_pure_shell_preflight

printf 'install-linux tests passed\n'
