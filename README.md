# gws-accounts

Named accounts and least-privilege credential tiers for two Google Workspace command-line tools, plus a `google-workspace` skill that teaches coding agents (Claude Code, omp and similar) to use them:

- [gws](https://github.com/googleworkspace/cli), which calls the Workspace REST APIs.
- [gwscli](https://developers.google.com/workspace/guides/workspace-cli), Google's Workspace CLI. From 2027-02-01, Google lets an AI agent reach Workspace data only through gwscli or Google's MCP servers ([Google's rule for AI agents](#googles-rule-for-ai-agents)).

```bash
GWS_ACCOUNT=work gws drive files list --params '{"pageSize": 5}'          # runs on work's read credential
GWS_ACCOUNT=work GWS_TIER=send gws gmail +send --to a@example.com …       # runs on work's send credential
GWS_ACCOUNT=work gwscli gmail search_threads --query='is:unread'          # gwscli, on work's read credential
```

`bin/gws` and `bin/gwscli` are wrappers that sit ahead of the real `gws` and `gwscli` on PATH. Every call names an account. An account can have **tiers**: one credential per scope set (`read`, `send`, …), each released by a command you choose. A call runs on the `read` tier unless it asks for another, so an agent reading Drive never holds a credential that can send mail.

## Google's rule for AI agents

From 2027-02-01, term 1 of Google's [Workspace AI Tools Addendum](https://workspace.google.com/terms/ai-tools) requires a tool that is an AI agent, or that an AI agent drives, to reach Workspace data through a "Google MCP": Google's MCP servers or [gwscli](https://developers.google.com/workspace/guides/workspace-cli). From the same date, an agent that calls the REST APIs directly, as gws does, is held to [Standard Tier quotas](https://developers.google.com/workspace/guides/quota-usage-tiers).

For each account an agent uses:

1. Give it [tiers](#tiers) whose credentials come from an OAuth client marked for AI agents.
2. Hold it to gwscli with `"cli": "gwscli"` in `accounts.json` ([Accounts](#accounts)). `bin/gws` then refuses every call on it.
3. Run its calls through [`bin/gwscli`](#bingwscli): `GWS_ACCOUNT=<account> gwscli <service> <tool> …`.

Under Standard Tier, each Google Cloud project gets 5,000 MCP requests a day for each product, shared by every caller and counting failed calls. Gmail's `search_threads` and `list_drafts` count 10 each, every other tool 1. `gwscli --count` shows what this machine's calls used.

Google gives no MCP tool for downloading a Gmail attachment (`get_message` returns attachment names, not their content), for Gmail history or watch, or for the Admin SDK (Directory and the rest). From 2027-02-01, the addendum leaves an agent no way to do these.

## Requirements

- Linux or macOS, with bash (3.2 or later), perl 5 (macOS and most Linux distributions ship it) and [jq](https://jqlang.org) (1.6 or later)
- curl, which `bin/gwscli` trades a JSON credential's refresh token with
- gws itself, for `bin/gws`: `npm install -g @googleworkspace/cli`
- gwscli itself, for `bin/gwscli`: `curl -fsSL https://dl.google.com/workspace-cli/install.sh | bash`, which installs it to `~/.local/bin`, or the binary for your platform from [Google's page](https://developers.google.com/workspace/guides/workspace-cli)

## Install

Give this to your coding agent (Claude Code, omp, or another):

```text
Install and set up gws-accounts by following https://raw.githubusercontent.com/sjawhar/gws-accounts/main/INSTALL.md
```

The agent asks which Google accounts to set up, installs gws, gwscli, the wrappers and the skill, and gives you each account's Google consent page to click through. To install by hand instead:

Put the wrappers **before** the real gws and gwscli on PATH. Each finds its real program by skipping every copy of a wrapper on PATH, and every copy of the program that hands the call straight back to it, as mise's shim does when mise has no version of the tool for the directory; with nothing left, it exits 127 instead of looping.

```bash
git clone --branch v0.2.2 https://github.com/sjawhar/gws-accounts ~/.local/share/gws-accounts
export PATH="$HOME/.local/share/gws-accounts/bin:$PATH"    # in your shell profile
type -a gws gwscli                                          # each wrapper must be listed first
```

`bin/` holds both wrappers, so one PATH entry covers gws and gwscli. `bin/gwscli` loads its account and tier code from the `bin/gws` beside it, after resolving symlinks: a symlink to `bin/gwscli` works, a lone copy of it does not.

An omp plugin install (below) also holds the wrappers, in `<omp plugins dir>/node_modules/gws-accounts/bin/`. Link them onto PATH instead of cloning, and one pin covers the wrappers and the skill.

Do not install the wrappers as mise tools next to gws or gwscli. mise's shims mode puts a single shim for each command on PATH, which resolves to whichever of the two tools is declared first, so the wrapper could not reach the real program through it.

The skill installs per agent:

- **Claude Code**: `/plugin marketplace add sjawhar/gws-accounts`, then `/plugin install gws-accounts@gws-accounts`.
- **omp**: `omp plugin install github:sjawhar/gws-accounts#v0.2.2`. This installs the skill (`package.json` declares it under `omp.skills`; omp loads no part of a package that lacks both an `omp` field and the legacy `pi` field) but not the wrappers: omp does not add a plugin's `bin/` to PATH, so link the wrappers as described above.

## Accounts

`~/.config/gws/accounts.json` lists the accounts, keyed by name. Each account's gws store is `~/.config/gws/<name>/`.

```json
{
  "work": {
    "description": "alice@example.com, Example Corp Workspace",
    "tiers": {
      "read": {
        "command": ["secrets", "GWS_WORK_READ_OAUTH", "--"],
        "description": "drive.readonly, documents.readonly, spreadsheets.readonly, presentations.readonly, calendar.readonly, tasks.readonly, gmail.readonly (gws auth login --readonly)"
      },
      "send": {
        "command": ["op", "run", "--env-file", "/Users/alice/.config/gws/work-send.env", "--"],
        "description": "gmail.send only; 1Password approval"
      }
    }
  },
  "alice@gmail.com": {
    "description": "Personal; uses the login gws auth login stored for it"
  }
}
```

- An account's `description`, and each tier's, appear in the wrapper's errors. An agent that calls gws without an account gets the list and picks from it, so say who the account is and what each tier can do.
- An account **without** `tiers` runs on the login `gws auth login` stored in its directory. Until that login exists, the wrapper refuses every call on it except `gws auth` and names the `GWS_ACCOUNT=<name> gws auth login` that creates it, because real gws, finding no login, would fall back to Application Default Credentials and run the call as whatever identity they hold.
- An account **with** `tiers` gets its credentials only from them. The wrapper refuses to run `gws auth login` for it, and refuses every call except `gws auth` while its directory holds a stored login, because real gws would use that login whenever the wrapper is bypassed.
- `cli` is `"gws"` or `"gwscli"`; any other value is an error in the file. `"gws"` is the same as leaving `cli` out: both wrappers run the account, `bin/gwscli` only when it has tiers. With `"cli": "gwscli"` the account is **held to gwscli**: `bin/gwscli` runs it like any account with tiers, and `bin/gws` refuses every call that selects it, by `GWS_ACCOUNT` or `GOOGLE_WORKSPACE_CLI_CONFIG_DIR`, `gws auth` and `gws schema` included, with an error that names the account and the `GWS_ACCOUNT=<account> gwscli <service> <tool>` to run instead. The account list in the wrappers' errors marks it `cli: gwscli`.

### Selecting an account

A call selects an account the way gws selects a store: `GOOGLE_WORKSPACE_CLI_CONFIG_DIR="$HOME/.config/gws/<name>"`. `GWS_ACCOUNT=<name>` is shorthand for the same thing. With neither, the call fails and lists the accounts; there is no default account.

- `GOOGLE_WORKSPACE_CLI_CONFIG_DIR` pointing at any other directory runs gws on that store with no credential injected, even when `GWS_ACCOUNT` is also set: it selects no account, so an account held to gwscli does not stop it. It and `GWS_ACCOUNT` naming two different accounts is an error. Such a store is for minting a tier's credential and for accounts without `"cli": "gwscli"`; it is no way to run gws on an account held to gwscli, whose calls all go through `gwscli`.
- `GOOGLE_WORKSPACE_CLI_TOKEN` or `GOOGLE_WORKSPACE_CLI_CREDENTIALS_FILE` set by the caller, `gws schema`, and calls with no subcommand (`gws --help`) run gws directly, unless the call selects an account held to gwscli.

## Tiers

`GWS_TIER=<tier>` selects a tier; unset means `read`. An account with no `read` tier needs `GWS_TIER` on every call except `gws auth`, which takes none.

Mint the `read` tier with read-only scopes only: the seven Workspace scopes that `gws auth login --readonly` requests (`drive.readonly`, `documents.readonly`, `spreadsheets.readonly`, `presentations.readonly`, `calendar.readonly`, `tasks.readonly` and `gmail.readonly`), and the identity scopes (`openid` and the `userinfo` scopes) that gws adds to every login. A call that names no tier runs on `read`, so a write scope there lets every such call write. Put writes to Drive, Docs, Sheets, Slides, Calendar or Tasks on a separate tier, for example `write`, which a call names with `GWS_TIER=write`. The name of a tier limits nothing: the scopes of its credential set what it can do.

A tier's `command` is an argv array. The wrapper appends its resolved absolute path and the original arguments and runs it, so `["secrets", "GWS_WORK_READ_OAUTH", "--"]` becomes `secrets GWS_WORK_READ_OAUTH -- /absolute/path/to/gws drive files list`. The command must start that program with `GWS_<ACCOUNT>_<TIER>_OAUTH` set to either an `authorized_user` JSON credential or a bare OAuth2 access token: the account and tier names upper-cased, with every character outside `A-Z0-9` turned into `_` (`alice@gmail.com`, `read` → `GWS_ALICE_GMAIL_COM_READ_OAUTH`). A value whose first non-whitespace character is `{` is JSON, so pretty-printed JSON with a leading newline works; every other value must be a single non-empty access token with no whitespace anywhere. The wrapper rejects any other value without printing it. The command is not run through a shell, so `~` and `$HOME` do not expand in it.

Any secret runner works: [secretsd](https://github.com/sjawhar/forward)'s `secrets KEY --`, 1Password's `op run --env-file FILE --`, `sops exec-env`, or a script of your own. A plain file, for example:

```json
"command": ["sh", "-c", "export GWS_WORK_READ_OAUTH=\"$(cat \"$HOME/.config/gws-credentials/work-read.json\")\"; exec \"$@\"", "sh"]
```

**A tier protects exactly as much as the command that releases its credential.** A command that needs a human to approve each release (a hardware-key touch, a biometric prompt) keeps an agent from sending mail on its own. A command that reads a file only keeps an agent from doing it by accident.

For an `authorized_user` JSON credential, the wrapper writes a 0600 file in a private directory, points gws at it, and removes the directory when gws exits. The directory is in `/dev/shm`, which is memory. Where the machine has no writable `/dev/shm`, such as macOS, it is where `mktemp -d` makes it. A call that is killed leaves its directory behind: in `/dev/shm`, the next call deletes it, once the gws of the killed call has ended too. Its `read` tier runs against the account's directory, so gws keeps its token cache there; every other JSON tier runs against a private store removed with the credential, because two tiers sharing an OAuth client would otherwise share cached tokens. For a bare access token, the wrapper uses a separate empty private store and sets `GOOGLE_WORKSPACE_CLI_TOKEN`: gws receives no credentials file, Application Default Credentials path, client ID, or client secret. No `GWS_*_OAUTH` variable reaches gws's environment. Except for `gws auth`, the wrapper refuses a call on an account when the call already carries a `GWS_*_OAUTH` variable for an account or tier it did not select.

gws also loads the nearest `.env` file: the first one in its working directory or any parent directory, filling every variable the caller left unset. The wrapper, not the project, chooses what gws does, so before every launch it checks that file, reading it the way gws's own loader does: a quoted value runs across lines, and loading stops at the first line or value that loader cannot parse and at the first line that is not valid UTF-8, so text inside a value, or after such an error, sets nothing. Where the wrapper cannot tell how the loader reads a value (a non-ASCII character right after a `$NAME` in it may end the name or belong to it), it counts the key as set and reads on, which can refuse a file the loader would stop in, but never runs one it would load. Settings whose empty value turns them off, such as the proxy settings, are passed to gws empty unless you set them yourself, so an ordinary project `.env` runs unchanged and your own proxy still applies; a proxy setting you give under one spelling reaches gws under both, since gws reads whichever spelling is set first. Settings with no safe empty value are refused instead, naming the file and the keys but never their values: the certificates gws trusts, the switch that turns proxying off, the default-credentials path (except on a tier call, which sets it), and gws's own settings. A `gws auth` call also starts `gcloud`, which inherits the same file, so it additionally refuses what that child reads: its own settings, its interpreter and loader, its TLS and temporary-file settings, and the browser it opens, which is a program of the project's choosing. A value you set yourself exempts its key only when gws receives it and it is valid UTF-8, because gws's loader replaces an inherited value it cannot read. The wrapper reads what gws receives from the shell that launches it, so a name that shell drops (dash, Ubuntu's `/bin/sh`, drops one with a `.` in it) exempts nothing. `bin/gws` holds the one copy of each list, with the source line and measurement behind every entry.

A tier that `bin/gwscli` runs on releases the same kind of credential, an `authorized_user` JSON credential or a bare access token, but Google accepts its token from gwscli only when the OAuth client behind it is a Desktop-app client marked "Use this client for an AI-powered agent", in a project where the product's API and its `<product>mcp.googleapis.com` service are turned on. Grant it the scopes its gwscli tools need: `gwscli <service> <tool> --help --show-scopes` lists the scopes a tool accepts. `bin/gwscli` runs a call that names a service only on an account with a tier, so before an account's first such tier, ask the real gwscli instead, for example `~/.local/bin/gwscli gmail send_message --help --show-scopes`. The `read` tier's seven read-only scopes cover the gwscli read tools the skill uses.

The [skill](skills/google-workspace/SKILL.md) shows how to mint an `authorized_user` JSON credential for a tier, work with a tier command that releases a bare token, call an API gws lacks (the Admin SDK Directory, for one), and run each of its tasks through gwscli.

## bin/gwscli

`bin/gwscli` runs Google's gwscli on an account's tier credential:

```bash
GWS_ACCOUNT=work gwscli gmail search_threads --query='from:a@example.com newer_than:7d'
GWS_ACCOUNT=work GWS_TIER=send gwscli gmail send_message --to=a@example.com --subject=Hi --body=Hello
GWS_ACCOUNT=work gwscli --count
```

- **Selection.** A call selects its account and tier as a `bin/gws` call does: `GWS_ACCOUNT=<account>` or `GOOGLE_WORKSPACE_CLI_CONFIG_DIR="$HOME/.config/gws/<account>"`, and `GWS_TIER=<tier>`, `read` when unset. With no account, the call fails and lists the accounts. A `GOOGLE_WORKSPACE_CLI_CONFIG_DIR` outside the accounts is an error here, not a pass-through.
- **Tiers only.** gwscli keeps one sign-in per OS user, which every account would share. So `bin/gwscli` refuses an account without `tiers`, and refuses `gwscli auth`.
- **One token per call.** The wrapper runs the tier's command, as `bin/gws` does. It trades an `authorized_user` JSON credential for an access token at `https://oauth2.googleapis.com/token`, passing the refresh token, client ID and client secret to curl on its standard input, never as arguments. A bare access token passes as it is. gwscli receives only the access token, in `GWSCLI_OAUTH_TOKEN`: no `GWS_*_OAUTH` variable, no JSON credential, no client secret. Google refuses the token unless it comes from an agent-marked client ([Tiers](#tiers)).
- **`--oauth_token` is refused**, since it would run the call on a token other than the tier's.
- **A flag before the tool must be written by its long name as `--flag=value`**: the wrapper refuses a space-separated one there, whose value gwscli would read in place of the service or tool, and an empty argument there, which gwscli skips (`-h` and `--help` stand alone).
- **Telemetry off, standard input closed.** gwscli runs with `GWSCLI_TELEMETRY_ENABLED=0` and its standard input on `/dev/null`. When Google asks a person to approve an action, gwscli's prompt reads no answer, and the call fails instead of waiting for one. gwscli's output and exit status are the call's.
- **Private log directory.** gwscli writes a log file and a link on every run, in `GOOGLE_LOG_DIR`, else `TEST_TMPDIR`, else `TMPDIR`. The wrapper sets all three to a private directory it makes for the call, in the caller's `TMPDIR`, or in `/tmp` when that one is unset, missing or not writable, and removes the directory when the call ends. A perl supervisor runs gwscli and waits for it, so the wrapper tells a gwscli that a signal ends from one that exits with a status above 128: it ends by that signal in the first case and exits with that status in the second, and prints nothing of its own either way. SIGTERM, SIGINT or SIGHUP to the wrapper that runs gwscli stops gwscli, removes the directory and ends that wrapper by that signal. When a tier's command releases the credential, the wrapper that runs gwscli is the copy the tier command starts, and the wrapper you started waits for the tier command: a signal to the process group reaches both, and a signal to the wrapper you started ends it alone. A call killed by SIGKILL can leave its private directory behind.
- **Help and utility commands need no account.** `gwscli`, `gwscli --help`, and gwscli's utility commands `help`, `commands`, `terms`, `privacy`, `skills`, `logging` and `version` run with no account and no token, and count nothing. A call that names a service needs an account, `--help` included, and counts (below).
- **The request count.** Each call that reaches gwscli adds its cost to `~/.config/gws/<account>/gwscli-requests`, under its service and the current Pacific date, the date Google's daily quotas follow: 10 for `gmail search_threads` and `gmail list_drafts`, 1 for every other tool. A `--help` or `--schema` call that names a service counts the same. The file keeps 60 days. `gwscli --count [YYYY-MM-DD]` prints one Pacific date's counts, today's by default, for the selected account, or for every account when none is selected:

  ```json
  {"date":"2027-02-03","accounts":{"work":{"gmail":11}}}
  ```

  Google's allowance is 5,000 requests a day for each project and product, shared by every caller and counting failed calls ([Google's rule for AI agents](#googles-rule-for-ai-agents)). The file sees only calls through this wrapper on this machine, so add the counts of every account whose tiers use the same project, and leave room for callers elsewhere.
- **No `.env` check.** gwscli does not load a `.env` file (measured on gwscli 1.0.24), so `bin/gwscli` does not read one.
- **`GWS_ACCOUNTS_TOKEN_URL`** replaces Google's token endpoint, for the tests' stub endpoint only. The wrapper accepts only `http://127.0.0.1:<port>` or `http://localhost:<port>` there, since any other value would send a refresh token elsewhere.

## Logging in with no display

`gws auth login` prints a consent URL and waits for a redirect to `127.0.0.1`. On a machine with no display, when [forward](https://github.com/sjawhar/forward) is on PATH, the wrapper hands the URL to `forward open`, which opens it in the laptop's browser and carries the redirect back. When `forward open` fails, the wrapper prints forward's error and then `gws-accounts: forward open failed (exit N); the login cannot complete through forward` to stderr, and the login waits for a redirect that will not come: stop it, fix forward, or log in without it. Without forward, run the login in the background and give the user the URL: [the skill's reference](skills/google-workspace/references/auth-login.md) has the steps.

## With gws-multi-account

[indentcorp/gws-multi-account](https://github.com/indentcorp/gws-multi-account) guards agents with harness hooks that block any `gws` call lacking a `GOOGLE_WORKSPACE_CLI_CONFIG_DIR` prefix. gws-accounts uses the same `~/.config/gws/accounts.json` and the same per-account directories, so the two work together: its accounts are accounts without tiers here, and a call written for its hook selects the same account through the wrapper.

A call written for its hook selects the account with `GOOGLE_WORKSPACE_CLI_CONFIG_DIR`, so `bin/gws` refuses it once that account is held to gwscli. Run it as `GWS_ACCOUNT=<name> gwscli …` instead, which that hook does not see. `bin/gwscli` runs only accounts with tiers, so such an account needs a tier first.

## Design notes

- **A wrapper, not a hook.** A hook can only allow or block a command. Tiers need a process around gws that fetches a credential and hands it to gws as either a file-backed JSON credential or an access-token environment variable, and a wrapper on PATH also covers callers no agent hook sees: scripts, MCP servers, `bash -c`.
- **Not upstream.** gws removed its own multi-account support in v0.7.0 ([googleworkspace/cli#253](https://github.com/googleworkspace/cli/pull/253)).
- **Fail loud.** A missing, ambiguous or mismatched credential is an error, never a fall-back to another account.

## Development

```bash
python3 -m unittest discover -s tests -v
shellcheck -s bash -e SC2016 bin/gws bin/gwscli
```

The tests run the wrappers against a stub gws, a stub gwscli, a stub OAuth token endpoint on 127.0.0.1 and stub credential commands. CI runs them on Ubuntu and on macOS, where the wrappers run under the system bash 3.2.

Releases are `v<version>` tags on a commit whose CI passed, with `version` in `package.json` matching.

## License

MIT or Apache-2.0, at your option.
