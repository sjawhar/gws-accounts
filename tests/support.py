"""Shared harness for the bin/gws and bin/gwscli tests: stubs, fixtures and the Harness base class.

Each test gets a scratch HOME holding ~/.config/gws/accounts.json and a stub
directory first on PATH. The stub `gws` stands in for real gws and prints the
environment it was given; `fake-secrets KEY -- cmd` injects KEY from
STUB_VALUE_<KEY>, the way a secret runner does. The rest of PATH is /usr/bin
and /bin only, so on macOS the wrapper runs under the system bash 3.2.
STUB_GWSCLI stands in for real gwscli, and TokenEndpoint for Google's OAuth
token endpoint, which bin/gwscli reaches through GWS_ACCOUNTS_TOKEN_URL.
"""

import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

WRAPPER = Path(__file__).resolve().parent.parent / "bin" / "gws"
GWSCLI_WRAPPER = WRAPPER.parent / "gwscli"

STUB_GWS = r"""echo "TOKEN=${GOOGLE_WORKSPACE_CLI_TOKEN:-}"
echo "FILE=${GOOGLE_WORKSPACE_CLI_CREDENTIALS_FILE:-}"
echo "ADC=${GOOGLE_APPLICATION_CREDENTIALS:-}"
echo "DIR=${GOOGLE_WORKSPACE_CLI_CONFIG_DIR:-}"
echo "HOME=${HOME:-}"
echo "CLIENT_ID=${GOOGLE_WORKSPACE_CLI_CLIENT_ID:-}"
echo "CLIENT_SECRET=${GOOGLE_WORKSPACE_CLI_CLIENT_SECRET:-}"
# gws loads a .env for each variable left unset, so the wrapper blanks a source it must
# keep from gws instead of unsetting it; EMPTY lists the credential variables set empty.
empty=""
neutral=""
set_nonempty=""
for v in GOOGLE_WORKSPACE_CLI_TOKEN GOOGLE_WORKSPACE_CLI_CREDENTIALS_FILE GOOGLE_APPLICATION_CREDENTIALS GOOGLE_WORKSPACE_CLI_CLIENT_ID GOOGLE_WORKSPACE_CLI_CLIENT_SECRET; do
  if [ -n "${!v+set}" ] && [ -z "${!v}" ]; then empty="$empty $v"; fi
done
# NEUTRAL lists every exported variable gws receives set to empty; SET lists the proxy
# variables that arrive with a value. Neither holds a copy of the wrapper's key lists.
for v in $(compgen -e); do
  if [ -z "${!v}" ]; then neutral="$neutral $v"; fi
done
for v in $(compgen -e | grep -i '_proxy$'); do
  if [ -n "${!v}" ]; then set_nonempty="$set_nonempty $v=${!v}"; fi
done
echo "NEUTRAL=${neutral# }"
echo "SET=${set_nonempty# }"
if [ -n "${STUB_HOLD:-}" ]; then
  printf '%s %s %s\n' "$$" "$PPID" "${GOOGLE_WORKSPACE_CLI_CREDENTIALS_FILE%/*}" >"$STUB_HOLD.new" && mv "$STUB_HOLD.new" "$STUB_HOLD"
  while [ -e "$STUB_HOLD" ]; do sleep 0.05; done
fi
if [ -n "${STUB_TOKEN_SCAN_DIR:-}" ]; then
  PYTHON -c 'import os, pathlib, sys
token = os.environ["GOOGLE_WORKSPACE_CLI_TOKEN"].encode()
for root in sys.argv[1:]:
    for path in pathlib.Path(root).rglob("*"):
        if path.is_file() and token in path.read_bytes():
            raise SystemExit("access token was materialized on disk")' "$STUB_TOKEN_SCAN_DIR" "${GOOGLE_WORKSPACE_CLI_CONFIG_DIR%/*}" || exit $?
fi
echo "EMPTY=${empty# }"
printf 'ARG=%s\n' "$@"
for v in $(compgen -v); do
  case "$v" in
    GWS_*_OAUTH|GWS_ACCOUNTS_REENTRY) if [ -n "${!v:-}" ]; then echo "LEAKED=$v"; fi ;;
  esac
done
if [ -n "${GOOGLE_WORKSPACE_CLI_CREDENTIALS_FILE:-}" ]; then
  echo "MODE=$(PYTHON -c 'import os, sys; print(oct(os.stat(sys.argv[1]).st_mode & 0o777)[2:])' "$GOOGLE_WORKSPACE_CLI_CREDENTIALS_FILE")"
  cat "$GOOGLE_WORKSPACE_CLI_CREDENTIALS_FILE"
  echo
fi
exit "${STUB_EXIT:-0}"
""".replace("PYTHON", sys.executable)

FAKE_SECRETS = r"""key="$1"; shift
[ "$1" = "--" ] && shift
echo "FETCHED=$key" >&2
value_var="STUB_VALUE_$key"
if [ -z "${!value_var:-}" ]; then echo "fake-secrets: no value for $key" >&2; exit 1; fi
export "$key=${!value_var}"
for name in GOOGLE_APPLICATION_CREDENTIALS GOOGLE_WORKSPACE_CLI_TOKEN GOOGLE_WORKSPACE_CLI_CREDENTIALS_FILE GOOGLE_WORKSPACE_CLI_CLIENT_ID GOOGLE_WORKSPACE_CLI_CLIENT_SECRET; do
  inherited="STUB_INHERITED_$name"
  [ -z "${!inherited:-}" ] || export "$name=${!inherited}"
done
exec "$@"
"""


def logging_stub(target: str) -> str:
    """A stub that appends its arguments to $STUB_ARG_LOG, one per line, then execs TARGET."""
    return f'printf \'%s\\n\' "$@" >>"$STUB_ARG_LOG"\nexec "{target}" "$@"'


FAKE_ENV = logging_stub("/usr/bin/env")

# What mise's shim does when mise has no gws version for the directory (a relocated HOME or
# XDG_CONFIG_HOME hides mise's global config): exec the first gws on PATH outside its own
# directory, which is this wrapper when it is installed ahead of mise's shims.
HAND_BACK = r"""own="${BASH_SOURCE[0]%/*}"
IFS=':'
for d in $PATH; do
    [[ "$d" -ef "$own" ]] && continue
    [[ -x "$d/gws" ]] && exec "$d/gws" "$@"
done
echo "hand-back: no gws on PATH" >&2
exit 127"""

# Stands in for real gwscli: prints the token it was given, the telemetry setting, what it
# read from stdin and its arguments. LEAKED names each credential variable that reached it,
# and SECRET each variable whose value holds a fixture refresh token, client id or client
# secret; the tests' own STUB_ settings, which hand those to fake-secrets, are left out.
STUB_GWSCLI = r"""echo "GWSCLI_TOKEN=${GWSCLI_OAUTH_TOKEN:-}"
echo "TELEMETRY=${GWSCLI_TELEMETRY_ENABLED-unset}"
echo "STDIN=$(cat)"
printf 'ARG=%s\n' "$@"
for v in $(compgen -v); do
  case "$v" in
    GWS_*_OAUTH|GWS_ACCOUNTS_REENTRY) if [ -n "${!v:-}" ]; then echo "LEAKED=$v"; fi ;;
  esac
done
for v in $(compgen -e); do
  case "$v" in STUB_*) continue ;; esac
  case "${!v}" in *-refresh-token*|*-client-secret*|*-client-id*) echo "SECRET=$v" ;; esac
done
echo "gwscli-stub: done" >&2
exit "${STUB_EXIT:-0}"
"""

# Mimic gwscli's glog file and link: in GOOGLE_LOG_DIR when that names a directory, else in
# TEST_TMPDIR when that is set, else in TMPDIR (or /tmp), the real binary's order, and in the
# directory of a --log_dir argument.
# STUB_PID_FILE makes it wait for a signal; STUB_SELF_SIGNAL makes it end by that signal, with
# no core dump of its own.
STUB_GWSCLI_LOG = r"""write_logs() {
  local dir="$1" file="$1/gwscli.host.user.log.INFO.20261226-000000.$$"
  : >"$file"
  ln -sf "${file##*/}" "$dir/gwscli.INFO"
  printf '%s\n%s\n' "$file" "$dir/gwscli.INFO" >>"$STUB_LOG_REPORT"
}
if [ -n "${GOOGLE_LOG_DIR:-}" ] && [ -d "$GOOGLE_LOG_DIR" ]; then
  write_logs "$GOOGLE_LOG_DIR"
elif [ -n "${TEST_TMPDIR:-}" ]; then
  write_logs "$TEST_TMPDIR"
else
  write_logs "${TMPDIR:-/tmp}"
fi
for arg in "$@"; do
  case "$arg" in --log_dir=*) write_logs "${arg#--log_dir=}" ;; esac
done
echo "gwscli-log: stdout"
echo "gwscli-log: stderr" >&2
if [ -n "${STUB_PID_FILE:-}" ]; then
  echo "$$" >"$STUB_PID_FILE"
  exec sleep 30
fi
if [ -n "${STUB_SELF_SIGNAL:-}" ]; then
  ulimit -c 0
  kill -s "$STUB_SELF_SIGNAL" "$$"
fi
exit "${STUB_EXIT:-0}"
"""


def secrets_cmd(key: str) -> list[str]:
    return ["fake-secrets", key, "--"]


ACCOUNTS = {
    "personal": {
        "description": "Personal Gmail",
        "tiers": {
            "read": {"command": secrets_cmd("GWS_PERSONAL_READ_OAUTH"), "description": "drive.readonly, documents.readonly, gmail.readonly"},
            "send": {"command": secrets_cmd("GWS_PERSONAL_SEND_OAUTH"), "description": "gmail.send only"},
        },
    },
    "work@example.com": {
        "description": "Work",
        "tiers": {"read": {"command": secrets_cmd("GWS_WORK_EXAMPLE_COM_READ_OAUTH")}},
    },
    "sendonly": {"tiers": {"send": {"command": secrets_cmd("GWS_SENDONLY_SEND_OAUTH")}}},
    "plain@example.com": {"description": "An account gws auth login manages"},
}

# A tier call whose secret runner releases a bare token.
BARE_TOKEN_CALL = {"GWS_ACCOUNT": "personal", "STUB_VALUE_GWS_PERSONAL_READ_OAUTH": "fixture-bearer-value"}


def credential(tag: str) -> str:
    return json.dumps(
        {"type": "authorized_user", "id": tag, "client_id": f"{tag}-client-id", "client_secret": f"{tag}-client-secret"}
    )


def refreshable(tag: str) -> str:
    """An authorized_user JSON credential with a refresh token, which bin/gwscli trades for an access token."""
    return json.dumps({
        "type": "authorized_user",
        "client_id": f"{tag}-client-id",
        "client_secret": f"{tag}-client-secret",
        "refresh_token": f"{tag}-refresh-token",
    })


def write_stub(directory: Path, name: str, body: str) -> Path:
    path = directory / name
    path.write_text(f"#!/bin/bash\n{body}\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return path


def fields(stdout: str) -> dict[str, str]:
    out = {}
    for line in stdout.splitlines():
        key, sep, value = line.partition("=")
        if sep and key.isupper() and key not in out:
            out[key] = value
    return out


class TokenEndpoint:
    """A stub OAuth token endpoint on 127.0.0.1 that records each POST body and answers with
    `status` and `body`, by default a grant of ACCESS_TOKEN."""

    ACCESS_TOKEN = "fixture-access-token"

    def __init__(self) -> None:
        self.bodies: list[str] = []
        self.status = 200
        self.body = json.dumps({"access_token": self.ACCESS_TOKEN, "expires_in": 3599, "token_type": "Bearer",
                                "scope": "https://www.googleapis.com/auth/gmail.readonly"})
        endpoint = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                endpoint.bodies.append(self.rfile.read(length).decode("utf-8"))
                payload = endpoint.body.encode("utf-8")
                self.send_response(endpoint.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, format, *args) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}/token"

    def form(self) -> dict[str, str]:
        """The form fields of the last POST."""
        return dict(urllib.parse.parse_qsl(self.bodies[-1], keep_blank_values=True, strict_parsing=True))

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class Harness(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.root = root
        self.home = root / "home"
        self.gws_root = self.home / ".config" / "gws"
        self.gws_root.mkdir(parents=True)
        self.stub_dir = root / "stubs"
        self.stub_dir.mkdir()
        write_stub(self.stub_dir, "gws", STUB_GWS)
        write_stub(self.stub_dir, "fake-secrets", FAKE_SECRETS)
        # jq joins the stubs from a system location, so PATH stays minimal
        # whether the host keeps jq in /usr/bin (Linux, macOS 15) or Homebrew.
        # GWS_TEST_JQ names another jq to run the suite on instead, such as the
        # jq 1.6 that Debian 12 and Ubuntu 22.04 ship, which CI downloads.
        jq = os.environ.get("GWS_TEST_JQ") or shutil.which("jq", path="/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin")
        self.assertIsNotNone(jq, "the test host needs jq")
        self.assertTrue(os.access(jq, os.X_OK), f"{jq} is not an executable jq")
        (self.stub_dir / "jq").symlink_to(jq)
        self.write_accounts(ACCOUNTS)
        self.env = {"PATH": f"{self.stub_dir}:/usr/bin:/bin", "HOME": str(self.home)}

    def write_accounts(self, accounts) -> None:
        text = accounts if isinstance(accounts, str) else json.dumps(accounts)
        (self.gws_root / "accounts.json").write_text(text, encoding="utf-8")

    def run_gws(self, env=None, args=None, cwd=None, wrapper=None) -> subprocess.CompletedProcess:
        return self.run_wrapper(wrapper or WRAPPER, ["drive", "files", "list"] if args is None else args, env, cwd)

    def run_gwscli(self, env=None, args=None, stdin="", wrapper=None) -> subprocess.CompletedProcess:
        """Run bin/gwscli with STDIN on a pipe, so a gwscli that read it would get it, not block."""
        return self.run_wrapper(wrapper or GWSCLI_WRAPPER, ["gmail", "list_labels"] if args is None else args,
                                env, None, stdin)

    def run_wrapper(self, wrapper, args, env, cwd, stdin=None) -> subprocess.CompletedProcess:
        # A session of its own, so a wrapper that loops fails the test at the timeout and leaves
        # no process behind, even where the loop runs in a child of the wrapper. The scratch
        # root is the default working directory, so no .env above the checkout reaches a test.
        proc = subprocess.Popen(
            [str(wrapper), *args],
            stdin=None if stdin is None else subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env={**self.env, **(env or {})},
            cwd=cwd or self.root,
            start_new_session=True,
        )
        try:
            out, err = proc.communicate(input=stdin, timeout=30)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.communicate()
            raise
        return subprocess.CompletedProcess(proc.args, proc.returncode, out, err)

    def hand_back_path(self, *after) -> str:
        """PATH with a copy of this wrapper first, then a gws that hands every call back to it."""
        copy_dir = self.stub_dir.parent / "copy"
        copy_dir.mkdir()
        shutil.copy(WRAPPER, copy_dir / "gws")
        self.hand_back_dir = self.stub_dir.parent / "hand-back"
        self.hand_back_dir.mkdir()
        write_stub(self.hand_back_dir, "gws", HAND_BACK)
        return ":".join(map(str, [copy_dir, self.hand_back_dir, *after]))

    def assert_fails(self, result, *needles: str) -> None:
        self.assertNotEqual(result.returncode, 0, result.stdout)
        for needle in needles:
            self.assertIn(needle, result.stderr)
        self.assertNotIn("ARG=", result.stdout)

    def assert_rejected_before_gws_or_secrets(self, result, exit_status: int, *needles: str) -> None:
        self.assertEqual(result.returncode, exit_status, result.stderr)
        self.assertIn("gws-accounts:", result.stderr)
        for needle in needles:
            self.assertIn(needle, result.stderr)
        self.assertNotIn("ARG=", result.stdout)
        self.assertNotIn("FETCHED=", result.stderr)

    def assert_ran_on_the_bare_token(self, result) -> None:
        """The call reached real gws with the bare token BARE_TOKEN_CALL releases."""
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(fields(result.stdout)["TOKEN"], "fixture-bearer-value")

    def store_login(self, account: str, stored: str = "credentials.enc") -> Path:
        store = self.gws_root / account
        store.mkdir(exist_ok=True)
        path = store / stored
        path.write_text("x", encoding="utf-8")
        return path

    def dotenv_dir(self, name: str, content: "str | bytes") -> Path:
        """A directory NAME under the scratch root holding .env with CONTENT, which a call runs from."""
        work = self.root / name
        work.mkdir()
        if isinstance(content, bytes):
            (work / ".env").write_bytes(content)
        else:
            (work / ".env").write_text(content, encoding="utf-8")
        return work

    def dotenv_tree(self, text: str) -> Path:
        """A project directory holding .env with TEXT, and the subdirectory a call runs from."""
        work = self.dotenv_dir("project", text) / "sub" / "work"
        work.mkdir(parents=True)
        return work

    def tree_dotenv(self) -> str:
        """The resolved path of the .env that dotenv_tree writes, as the wrapper names it."""
        return os.path.realpath(self.root / "project" / ".env")
