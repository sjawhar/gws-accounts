---
name: google-workspace
description: Use when running gws or gwscli; reading, searching, sending, or changing Gmail; reading, searching, uploading, downloading, sharing, or organizing Google Drive files; reading or editing Google Docs, Sheets, or Slides; reading Calendar or Tasks; or calling a Google Workspace API gws lacks, such as the Admin SDK Directory. Covers choosing an account and credential tier (GWS_ACCOUNT, GWS_TIER, ~/.config/gws/accounts.json), choosing between gws and Google's gwscli (an account held to gwscli, and Google's rule that AI agents use gwscli or its MCP servers from 2027-02-01), gws auth login with no display, and minting a credential for a tier. Triggers on "gws", "gwscli", "gmail", "read Gmail", "search Gmail", "google drive", "gdrive", "google docs", "google sheets", "workspace", drive.google.com or docs.google.com URLs, Drive file IDs, and requests to find, list, export, share, or manage documents, spreadsheets, and slides.
---

# Google Workspace (gws and gwscli)

Two CLIs reach Google Workspace, and this skill runs both through the gws-accounts wrappers installed ahead of them on PATH. Every call names an account, and the account's tier decides which credential the call runs on.

- `gws` ([googleworkspace/cli](https://github.com/googleworkspace/cli)) calls every Workspace REST API and prints JSON. Real gws ignores `GWS_ACCOUNT` and `GWS_TIER`, but honors `GOOGLE_WORKSPACE_CLI_CONFIG_DIR` to select its store, so run the check below before any other call.
- `gwscli` ([Google's Workspace CLI](https://developers.google.com/workspace/guides/workspace-cli)) runs a set of tools for each service, as `gwscli <service> <tool> --flag=value`, and prints JSON. Its services are calendar, chat, docs, drive, gmail, people, sheets, slides and tasks. Real gwscli runs every call on one sign-in per OS user, whatever account the call names, so run its own check ([gwscli](#gwscli), below) before its first call.

## gws or gwscli

From 2027-02-01, term 1 of Google's [Workspace AI Tools Addendum](https://workspace.google.com/terms/ai-tools) requires an AI agent to reach Workspace data through a "Google MCP": Google's MCP servers or gwscli. An agent that calls the REST APIs directly, as gws does, is held to Standard Tier quotas from that date. You are such an agent.

- **The account is held to gwscli:** use gwscli. The account list in the wrappers' errors shows `cli: gwscli: bin/gws refuses it; run it with gwscli` under it, and gws refuses every call on it with `account <account> is held to gwscli`.
- **From 2027-02-01:** use gwscli for every account. If gwscli answers `account <account> has no tiers`, stop and tell the user that the account needs a tier whose credential comes from an OAuth client marked for AI agents (the gws-accounts README, Tiers).
- **Otherwise** (before 2027-02-01, on an account not held to gwscli): gws, as the rest of this skill teaches. gwscli also works there when the account has tiers.

```bash
GWS_ACCOUNT=<account> [GWS_TIER=<tier>] gwscli <service> <tool> --flag=value …
```

Google gives no MCP tool for downloading a Gmail attachment (`get_message` returns its name, not its content), for Gmail history or watch, or for the Admin SDK (Directory and the rest). Where gwscli is the rule, an agent cannot do these: tell the user, and do not fall back to gws or a REST call.

## Choose an account and a tier

`~/.config/gws/accounts.json` lists the accounts. Before the first call, check what calls will run on:

```bash
preflight_failed=0
for v in GWS_TIER GOOGLE_WORKSPACE_CLI_TOKEN GOOGLE_WORKSPACE_CLI_CREDENTIALS_FILE GOOGLE_WORKSPACE_CLI_CONFIG_DIR; do
  if [ "$(printenv "$v" | wc -c)" -gt 1 ]; then echo "$v is set to a value"; preflight_failed=1; fi
done
[ "$preflight_failed" -eq 0 ] && env -u GWS_ACCOUNT gws drive about get
```

- `<variable> is set to a value`: an exported `GWS_TIER` changes the tier that a later call omitting it would use; `GOOGLE_WORKSPACE_CLI_CONFIG_DIR` selects gws's store; and `GOOGLE_WORKSPACE_CLI_TOKEN` or `GOOGLE_WORKSPACE_CLI_CREDENTIALS_FILE` makes the wrapper pass the call through. Stop and tell the user which variable is set and how it changes the call before clearing it. The check does not call gws while any of them is set to a value.
- `gws-accounts: no account selected`, followed by every account and tier with its description: the wrapper is in place. Pick an account from those descriptions. Never invent an account, and when the user's words fit more than one, ask.
- Any other `gws-accounts:` error: the wrapper is in place but its setup is not (a missing `accounts.json`, for one). Stop and tell the user what it says.
- Anything else, success included: `gws` on PATH is not the wrapper. A call selected with `GWS_ACCOUNT` would run on real gws's default store, because real gws ignores `GWS_ACCOUNT`; `GOOGLE_WORKSPACE_CLI_CONFIG_DIR` still selects the store it names. Stop, run `type -a gws`, and tell the user the gws-accounts wrapper is not first on PATH.

```bash
GWS_ACCOUNT=personal gws drive files list --params '{"pageSize": 10}'
GWS_ACCOUNT=personal GWS_TIER=send gws gmail +send --to a@example.com --subject Hi --body Hello
```

- `GWS_ACCOUNT=<account>` is shorthand for `GOOGLE_WORKSPACE_CLI_CONFIG_DIR="$HOME/.config/gws/<account>"`. Either works. Write `$HOME`, never a quoted `~`, which does not expand.
- `GWS_TIER` picks the credential. Unset means `read`. The usual tiers are `read` (`drive.readonly`, `documents.readonly`, `spreadsheets.readonly`, `presentations.readonly`, `calendar.readonly`, `tasks.readonly` and `gmail.readonly`: the scopes of `gws auth login --readonly`), `modify` (Gmail labels, archive, drafts, `+reply`, `+forward`), `send` (`+send` alone; a `gmail.send` credential cannot read mail, so `+reply` fails under it with `insufficient authentication scopes`) and a tier for writes to Drive, Docs, Sheets, Slides, Calendar or Tasks, such as `write`: name that tier on each call that changes those files, and never write on `read`. The name of a tier limits nothing: the scopes of its credential set what it can do. The account's descriptions in the error say what each of its tiers grants.
- A tier's description may say that releasing its credential needs a human: a hardware-key touch, a biometric prompt. Tell the human which account and tier you are about to use before the call, run such calls one at a time, and front-load them before any long unattended work.
- When a tier's command asks a secrets broker for the credential, as `agent-secrets <KEY> --reason '<why>' --` does, the approver sees the reason in the tier's command, which is the same for every call on that tier. `agent-secrets` reads no reason from the environment, so no call can add its own: tell the human what the call changes before you make it.
- An account without tiers runs on the login `gws auth login` stored in its directory. `GWS_TIER` on it is an error. Until that login exists, every call on it except `gws auth` fails with `holds no stored login`; the login is `GWS_ACCOUNT=<account> gws auth login`, which needs the user to consent in a browser (gws auth, below). gwscli refuses such an account with `has no tiers`.
- Never set a `GWS_*_OAUTH` variable yourself. The wrapper runs the tier's command, which injects it, and, except for `gws auth`, refuses a call on an account that carries one for a tier or account it did not select.
- A tier command may inject either an `authorized_user` JSON credential or a bare OAuth2 access token. A value whose first non-whitespace character is `{` is JSON; a bare token must be non-empty and have no whitespace anywhere. The wrapper gives gws a JSON credential through a temporary credentials file, or a bare token through `GOOGLE_WORKSPACE_CLI_TOKEN` in an empty private store with no credentials file, Application Default Credentials path, client ID, or client secret. Do not expose either value in a command line, file, or transcript.

`GOOGLE_WORKSPACE_CLI_CONFIG_DIR` pointing anywhere outside `~/.config/gws/<account>` runs gws on that store with no credential injected. That is how minting works (below). It is no way to run gws on an account held to gwscli: for such an account, a throwaway store only mints a tier's credential, and every call goes through gwscli. `GOOGLE_WORKSPACE_CLI_TOKEN` or `GOOGLE_WORKSPACE_CLI_CREDENTIALS_FILE` set by the caller bypass account selection entirely, unless the call selects an account held to gwscli.

A `403 Caller does not have required permission to use project <project>` means gws sent `<project>` as the call's quota project and the account may not use that project. For an `authorized_user` JSON credential, gws takes the quota project from the first of: `GOOGLE_WORKSPACE_PROJECT_ID`; `installed.project_id` in `client_secret.json` in the store gws runs on (`~/.config/gws/<account>` for the JSON read tier; `gws auth setup` and the console's client download both write it, so an OAuth client shared from someone else's project names their project); the `quota_project_id` of Application Default Credentials. A bare-token tier runs in an empty private store and sets the credential variables empty, including `GOOGLE_APPLICATION_CREDENTIALS`, so only `GOOGLE_WORKSPACE_PROJECT_ID` can supply a quota project, and only from the caller's environment: a `.env` cannot, because the wrapper refuses a call whose `.env` sets a `GOOGLE_WORKSPACE_*` key (below). Clear the source that names `<project>`: unset `GOOGLE_WORKSPACE_PROJECT_ID`, or for the JSON read tier set `installed.project_id` to `""` (keep the key: gws ignores a `client_secret.json` without it, and `gws auth login` then finds no OAuth client). If no later source supplies a quota project, Drive and Gmail calls run without one. If a JSON retry names the Application Default Credentials' project, or that is the source, have the project's owner grant the account `roles/serviceusage.serviceUsageConsumer` on it rather than changing a setting other tools share.

gws loads the nearest `.env` in its working directory or any parent directory, taking any variable the caller left unset, and the wrapper reads that file the way gws's loader does: a quoted value runs across lines, and loading stops at the first line or value the loader cannot parse and at the first line that is not valid UTF-8. An ordinary project `.env` runs: the wrapper passes settings such as the proxy variables empty unless the caller set them, and a proxy the caller set under one spelling reaches gws under both. A setting with no safe empty value is refused with `gws-accounts: <file> sets <keys>`: trusted certificates, the proxy-off switch, the default-credentials path off a tier call, and any gws setting. A `gws auth` call starts `gcloud`, and also refuses what that child reads, the browser it opens included. A caller's own value exempts its key only when gws receives it and it is valid UTF-8, since the loader replaces a value it cannot read; a name the launching shell drops (dash drops one with a `.` in it) exempts nothing. `bin/gws` lists the keys. Those settings would re-trust, re-route or run code for a call that carries a credential. Tell the user which file and keys the error names; do not edit their `.env`, and do not set the keys yourself to get past it. Running gws from a directory outside that `.env` also works.

## gwscli

### Check before the first gwscli call

After the check above passes, check gwscli the same way:

```bash
env -u GWS_ACCOUNT gwscli gmail list_labels
```

- `gws-accounts: no account selected`, followed by the accounts: the wrapper is first on PATH and finds the real gwscli behind it.
- `gws-accounts: the real gwscli is not on PATH (…)`: the wrapper is in place, but Google's gwscli is not installed behind it. Stop and tell the user.
- `gws-accounts: <path>/gws is missing; bin/gwscli runs only from a checkout that holds bin/gws next to it`: the wrapper was copied away from the `bin/gws` it needs. Stop and tell the user.
- Any other `gws-accounts:` error: the wrapper is in place but its setup is not. Stop and tell the user what it says.
- Anything else, labels included: `gwscli` on PATH is not the wrapper, and a call would run on gwscli's own sign-in for this OS user, whatever `GWS_ACCOUNT` says. Stop, run `type -a gwscli`, and tell the user the gws-accounts wrapper is not first on PATH.

### How the wrapper runs it

- Select the account and tier as for gws: `GWS_ACCOUNT=<account>` (or `GOOGLE_WORKSPACE_CLI_CONFIG_DIR="$HOME/.config/gws/<account>"`) and `GWS_TIER=<tier>`, `read` when unset. The wrapper runs only accounts with tiers.
- The wrapper runs the tier's command, trades an `authorized_user` JSON credential for an access token (a bare token passes as it is), and gives gwscli that token alone, in `GWSCLI_OAUTH_TOKEN`, for this one call.
- Never run `gwscli auth`, never pass `--oauth_token`, and never set `GWSCLI_OAUTH_TOKEN`. The wrapper refuses the first two and sets the third itself.
- Write a flag that comes before the tool by its long name as `--flag=value`, or put it after the tool: the wrapper refuses a space-separated one there, and an empty argument.
- `gwscli`, `gwscli --help`, and gwscli's utility commands `help`, `commands`, `terms`, `privacy`, `skills`, `logging` and `version` need no account. Every call that names a service needs one, `--help` and `--schema` included, and the wrapper adds it to the account's request count (below).
- Standard input is closed. When Google asks a person to approve an action, the call fails instead of waiting. Tell the user which call needed approval and what it would have done; do not retry it.
- The `read` tier's scopes cover the read tools. For a write, `gwscli <service> <tool> --help --show-scopes` lists the scopes the tool accepts: pick the tier whose description grants one of them, and never write on `read`. gwscli's `reply` accepts `gmail.send`, unlike gws's `+reply`.

### Output

stdout is JSON. A tool error is JSON too, with `"isError": true`, and the call exits 1:

```json
{"content":[{"text":"…","type":"text"}],"isError":true,…}
```

Check the exit status or `isError` before using a result. An empty object, `{}`, from a Gmail search or list tool means nothing matched, not an error. The wrapper's own errors go to stderr and start with `gws-accounts:`; keep stderr out of the JSON, as with gws.

### Discover tools

```bash
GWS_ACCOUNT=<account> gwscli gmail --help                               # the service's tools
GWS_ACCOUNT=<account> gwscli gmail get_thread --help                    # the tool's flags
GWS_ACCOUNT=<account> gwscli gmail get_thread --schema                  # the structure of its output
GWS_ACCOUNT=<account> gwscli gmail send_message --help --show-scopes    # the scopes it accepts
```

The wrapper counts each like a call of the tool, so `gmail search_threads --help` counts 10.

### The daily allowance

Under Standard Tier, each Google Cloud project gets 5,000 MCP requests a day for each product, shared by every caller and counting failed calls. Gmail's `search_threads` and `list_drafts` count 10, every other tool 1. Search Gmail once with a precise `--query`, then read threads by ID.

```bash
GWS_ACCOUNT=<account> gwscli --count              # the account's counts today (Pacific date)
env -u GWS_ACCOUNT gwscli --count 2027-02-03      # every account's counts on that date
```

`--count` prints `{"date":"2027-02-03","accounts":{"work":{"gmail":11}}}`. It counts only calls through this wrapper on this machine. Before a long run of calls, check it, and tell the user when the run would take a large share of what is left.

### Commands for each task

[references/gwscli.md](references/gwscli.md) gives the gwscli command for each task this skill teaches for gws: Gmail, Drive, Docs (formatting and tabs included), Sheets, Slides, Calendar and Tasks, with the gotchas that still apply. Read it before a task's first gwscli call. The common reads:

```bash
GWS_ACCOUNT=<account> gwscli gmail search_threads --query='from:a@example.com newer_than:7d'
GWS_ACCOUNT=<account> gwscli gmail get_thread --threadId=<thread id>
GWS_ACCOUNT=<account> gwscli drive search_files --query="title contains 'Q3'"
GWS_ACCOUNT=<account> gwscli drive read_file_content --fileId=<file id>
```

## stdout is pure JSON; never merge stderr into it

Advisories (`Using keyring backend: keyring`, `Tip: ...`) go to stderr. With stderr kept apart, stdout always parses as JSON.

```bash
gws … | jq .                      # correct
gws … 2>/dev/null | jq .          # correct, advisories dropped
gws … >out.json 2>err.txt         # correct, both kept and separate
gws … 2>&1 | jq .                 # WRONG: the advisories break the parse
```

A habitual `2>&1` is the easiest way to break a gws pipeline, and the error looks like a gws bug.

## Discover API methods (gws)

```bash
gws schema drive.files.list                      # params and types; needs no account
gws schema docs.documents.batchUpdate --resolve-refs
GWS_ACCOUNT=<account> gws drive --help           # resources and methods
```

Build `--params` and `--json` from `gws schema` output.

## Docs and Sheets formatting

Formatting mistakes in documents people read are recurring and costly. Follow these without exception:

- **Native structure, not lookalike characters.** Make bullet lists through the API (`createParagraphBullets`), never with literal `•` or `◦` in the text.
- **Hyperlinked display text, not bare URLs.** Write "transcript" or "link" with a hyperlink, not the whole Drive URL.
- **Match adjacent content.** Before inserting rows, cells or sections, read the formatting of their neighbors and copy it: text style, hyperlink pattern, column conventions. Table cells use normal text, never a heading style (Heading 2 in a table cell renders huge).
- **Never overwrite concurrent human edits.** People edit shared documents while you work. Re-read the target range right before writing, and merge around their changes.

With gwscli, these are `docs update_doc` requests: [references/gwscli.md](references/gwscli.md) shows them.

## gws auth

`gws auth status` reports the selected account's store. `gws auth login` refuses a tiered account, because a login stored in its directory would be used whenever the wrapper is bypassed; mint into a throwaway store instead (below). For an account without tiers, `GWS_ACCOUNT=<account> gws auth login` stores its login.

`gws auth login` starts a localhost callback server and prints the consent URL. Without a display:

- With `forward` on PATH and no display variable set (`DISPLAY`, `WAYLAND_DISPLAY`, `MIR_SOCKET`), the wrapper opens the URL in the laptop's browser through it, and the callback comes back the same way. If forward fails, the wrapper prints forward's error and then `gws-accounts: forward open failed (exit N); the login cannot complete through forward`, and the login waits for a callback that will not come. Stop it, tell the user what forward said, and follow [references/auth-login.md](references/auth-login.md) instead.
- Otherwise, follow [references/auth-login.md](references/auth-login.md): run the login in the background with a time limit, give the user the URL, and poll. A foreground login dies with your command timeout, and the URL then leads nowhere.

To undo a login into the wrong store, delete that store's files. Do not revoke the grant at Google: Google may revoke every token issued under the same grant (RFC 7009 permits it), taking the stored credentials for that client and account with it.

## Mint a JSON credential for a tier

A tier command may instead release a bare, short-lived OAuth2 access token; the wrapper passes it directly to gws and does not need a client ID, client secret, refresh token, or temporary credentials file. The steps below mint an `authorized_user` JSON credential (`client_id`, `client_secret`, `refresh_token`) when the tier command needs a renewable credential. Mint each tier as its own consent, with exactly that tier's scopes, on a Desktop-app OAuth client from a Google Cloud project the account's organization trusts (`gws auth setup` creates one with gcloud):

```bash
log="$(mktemp)"
(
  set -euo pipefail
  trap '' HUP
  dir=/dev/shm; [[ -d "$dir" && -w "$dir" ]] || dir="${TMPDIR:-/tmp}"
  store="$dir/gws-mint.$EUID"
  rm -rf "$store"; mkdir -m 700 "$store"
  trap 'rm -rf "$store"; echo ended' EXIT
  trap 'exit 1' INT TERM
  export GOOGLE_WORKSPACE_CLI_CONFIG_DIR="$store"
  client_id=<client id>
  client_secret="$(<command that prints the client secret>)"
  GOOGLE_WORKSPACE_CLI_CLIENT_ID="$client_id" GOOGLE_WORKSPACE_CLI_CLIENT_SECRET="$client_secret" \
    perl -e '$SIG{HUP} = "DEFAULT"; setpgrp; warn "to stop this login: kill -- -$$\n"; $limit = shift;
      defined($pid = fork) or die "fork: $!";
      unless ($pid) { exec @ARGV or die "exec: $!" }
      $SIG{ALRM} = sub { kill TERM => -$$ }; alarm $limit; waitpid $pid, 0; exit($? & 127 ? 1 : $? >> 8)' \
    1800 gws auth login --readonly
  login="$(gws auth export --unmasked | jq -ce .)"
  printf '%s\n' "$login" | <store it where the tier's command reads it> >/dev/null
  echo stored
) >"$log" 2>&1 &
echo "$log"
```

Run the block whole, in one command. It works in the background, prints the log's path and writes the consent URL to that log: go on with steps 2 to 4 of [references/auth-login.md](references/auth-login.md), then read the log. Its last line is `ended` once the block is over, and the line before that is `stored` after a success only. Run one block at a time: it first deletes the store that an earlier, killed block left. The block deletes the store when it ends, also after a failure or when the login's 30 minutes are over. To stop it early, run the `kill` that the log names, and do not end the block. A killed block leaves the login running and the store in place: end the login in that way before you run the block again, because a login that completes later writes into the new block's store.

This mints the `read` tier. For another tier, pass `--scopes` with exactly that tier's Workspace scopes in place of `--readonly`.

- Pass the client through the environment, and have a command print its secret, as above: a secret typed into the block is in the transcript and in the shell's arguments. gws also reads a `client_secret.json` in the console's download format, but ignores one missing a required field (`installed.client_id`, `client_secret`, `project_id`, `auth_uri`, or `token_uri`).
- The consent page names the OAuth client's app, not the account. Tell the human which Google account to choose before they open it.
- `gws auth login` always adds `openid` and the `userinfo` scopes. If a consumer needs a credential with exactly one scope, mint it with a tool that requests only the scopes given.
- Pipe the value into the store. Never put it in argv, a file you leave behind, or the transcript. The block throws away what the store command prints, because some commands repeat their input. Use one whose error messages do not hold the value: those go to the log.
- A credential that cannot read (`gmail.send` alone) proves its identity by sending one message to the account's own address; find it in Sent with the read tier.
- For a tier that gwscli runs on, use a Desktop-app client marked "Use this client for an AI-powered agent", in a project where the product's API and its `<product>mcp.googleapis.com` service are turned on: Google refuses a token from any other client. Pass `--scopes` with the scopes the tier's tools accept (`--help --show-scopes`). Before the account has a tier, the wrapper runs no call that names a service, so ask the real gwscli, which `type -a gwscli` lists after the wrapper.
- For an account held to gwscli, the throwaway store runs only `gws auth login` and `gws auth export`. Make no Workspace call with gws in it, the Admin SDK and mail attachments included: the credential goes to a gwscli tier, and every call goes through gwscli.

## Call an API gws lacks

This is a direct REST call. Google's rule forbids it to an agent from 2027-02-01, and for an account held to gwscli, now: for such an account, tell the user instead. Google gives no MCP tool for the Admin SDK, so gwscli cannot do it either.

For an account not held to gwscli, before 2027-02-01: gws 0.22.5 has no Admin SDK Directory service (`gws admin:directory_v1 …` fails with `Unknown service 'admin'`), and other APIs may be missing too. Run the tier's command from `accounts.json` around a script that uses a bare access token directly, or trades an `authorized_user` JSON credential's refresh token for one, then calls the REST API. Never print the token or the credential.

```bash
cmd=()
while IFS= read -r arg; do cmd+=("$arg"); done < <(jq -r --arg a <account> --arg t <tier> '.[$a].tiers[$t].command[]' ~/.config/gws/accounts.json)
"${cmd[@]}" python3 - <<'EOF'
import json, os, urllib.parse, urllib.request
value = os.environ["GWS_<ACCOUNT>_<TIER>_OAUTH"]
if value.lstrip().startswith("{"):
    cred = json.loads(value)
    form = {k: cred[k] for k in ("client_id", "client_secret", "refresh_token")} | {"grant_type": "refresh_token"}
    token = json.load(urllib.request.urlopen("https://oauth2.googleapis.com/token", urllib.parse.urlencode(form).encode()))["access_token"]
else:
    if not value or any(character.isspace() for character in value):
        raise SystemExit("tier command returned an invalid credential")
    token = value
req = urllib.request.Request(
    "https://admin.googleapis.com/admin/directory/v1/users?customer=my_customer&maxResults=10&fields=users(primaryEmail,suspended)",
    headers={"Authorization": f"Bearer {token}"},
)
print(json.dumps(json.load(urllib.request.urlopen(req)), indent=2))
EOF
```

The variable name is `GWS_<ACCOUNT>_<TIER>_OAUTH`, with the account and tier upper-cased and every character outside `A-Z0-9` turned into `_` (`alice@example.com`, `admin` → `GWS_ALICE_EXAMPLE_COM_ADMIN_OAUTH`).

Admin SDK Directory behavior worth knowing:

- `DELETE /groups/<group>/members/<member>` returns 204 with an empty body, and a member list read right after can still show the member for about 20 seconds. The 204 is the truth; re-read after a pause.
- `POST /users/<key>/signOut` (204) ends every session, but neither it nor a password reset revokes an OAuth grant whose scopes include no Gmail scope.
- A user in an OU that enforces 2-Step Verification who has not enrolled cannot sign in at all. Changing who is enforced (group or OU membership) takes minutes to propagate, in both directions: re-read `isEnforcedIn2Sv` after a pause before concluding.
- Admin calls need a credential consented by an administrator. A credential minted by a regular user of the same domain has no admin authority.

## Gotchas

These are gws's. [references/gwscli.md](references/gwscli.md) has the ones that apply to gwscli.

- **`fields` is required** by some methods (`about.get`, `comments.*`). An empty response usually means it is missing; check `gws schema`.
- **A name you guessed that is not there proves nothing.** gws mirrors Google's APIs, so methods and request types carry Google's names. `gws schema <service.resource.method> --resolve-refs` lists every request type and field, and `gws --help` lists the services. Enumerate, then conclude.
- **Google Docs tabs are supported under names you would not guess.** Create one with a `docs.documents.batchUpdate` request keyed `addDocumentTab` (not `createTab`), whose `tabProperties` carry `title`, `iconEmoji` and `parentTabId`; there are also `deleteTab` and `updateDocumentTabProperties`. `docs.documents.get` leaves tab content out unless you pass `includeTabsContent: true`, and requests target a tab through `TabsCriteria` / `tabId`.
- **Sheets ranges contain `!`**, which bash treats as history expansion. Single-quote them: `'Sheet1!A1:C10'`.
- **Unverified OAuth apps are limited to about 25 scopes.** Request the scopes a tier needs, not all of them.
- **Getting a file's content depends on how it was stored.** Native Docs and Sheets are exported: `files.export` with a target MIME type (`application/pdf`, `text/csv`). Office files uploaded to Drive (`.docx`, `.xlsx`; `rtpof=true` in the browser URL) are the reverse: `files.export` returns `403 fileNotExportable`, and `files.get` with `alt: media` returns the bytes.
- **A `404 File not found` for a file you can open in the browser usually means a missing `supportsAllDrives: true`.** Shared-drive files are invisible without it. Pass it on every Drive call: get, list, copy, delete.
- **A file with `canDownload: false` / `canCopy: false` can still be converted.** `files.copy` with `mimeType: application/vnd.google-apps.document` produces a new file you own. Check that the user is entitled to a copy before making one.
- **gws is pre-1.0.** Flags change between releases.

## Full API reference

The upstream skills cover every gws service:

- [gws-drive](https://github.com/googleworkspace/cli/blob/main/skills/gws-drive/SKILL.md): every Drive resource and method
- [gws-shared](https://github.com/googleworkspace/cli/blob/main/skills/gws-shared/SKILL.md): auth, global flags, security rules
- [Skills index](https://github.com/googleworkspace/cli/blob/main/docs/skills.md): every service, helper and recipe

For gwscli, [Google's guide](https://developers.google.com/workspace/guides/workspace-cli) covers installing it, and `gwscli <service> --help` lists each service's tools.
