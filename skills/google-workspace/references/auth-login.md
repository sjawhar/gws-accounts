# Running gws auth login from an agent

`gws auth login` prints a consent URL, starts a callback server on `127.0.0.1`, and waits for the browser to redirect back to it. It never gives up on its own. An agent's command timeout (often about 60 seconds) kills a foreground login together with its callback server, and the URL the user already has then leads nowhere. Run the login in the background, with a time limit of its own, instead.

1. Start it, with its output in a log:

   ```bash
   export PATH="$HOME/.local/share/gws-accounts/bin:$HOME/.local/bin:$PATH"
   log="$(mktemp)"
   GWS_ACCOUNT=<account> nohup perl -e '$SIG{HUP} = "DEFAULT"; setpgrp; $limit = shift;
     defined($pid = fork) or die "fork: $!"; unless ($pid) { exec @ARGV or die "exec: $!" }
     $SIG{ALRM} = sub { kill TERM => -$$ }; alarm $limit; waitpid $pid, 0; exit($? & 127 ? 1 : $? >> 8)' \
     1800 gws auth login <scope flags> >"$log" 2>&1 &
   echo "$log"
   ```

   perl starts the login in a process group of its own and, after 1800 seconds, ends the whole group, gws included, whether the wrapper runs gws directly or through forward. Stock macOS has no `timeout` command; where perl is missing, `timeout 1800` (GNU coreutils) in its place does the same.

   `<scope flags>` is `--readonly` (read-only Drive, Sheets, Docs, Slides, Calendar, Tasks and Gmail) or `--scopes '<scope>,<scope>,…'`. Always pass one: with neither, gws opens an interactive scope picker whenever it has a terminal, and it has one when the wrapper runs the login through forward. gws adds `openid` and the `userinfo` scopes to either.

   For a throwaway store (minting a tier's credential), run the skill's minting block in place of this step. It starts the login the same way, and it must run whole: the store is deleted when the block ends, so a login started on its own would lose it, or leave it behind.

2. Read the URL from the log once it appears. Where each of your commands runs in a new shell, `$log` is empty here and in step 5: use the printed path in its place.

   ```bash
   sleep 2; grep -oE 'https://accounts\.google\.com/o/oauth2/[^[:space:]]+' "$log" | head -n 1
   ```

3. Give the user that URL exactly as printed, and say which Google account to choose: the consent page names the OAuth client's app, not the account.

4. The redirect goes to `127.0.0.1` on the machine running gws. When the browser runs on another machine, that port has to reach it (an `ssh -L` tunnel to the port in the URL's `redirect_uri`); `forward` does this automatically. Without it, the browser shows a connection error after consent, and the login does not complete.

5. Poll until the login finishes, then check it:

   ```bash
   export PATH="$HOME/.local/share/gws-accounts/bin:$HOME/.local/bin:$PATH"
   GWS_ACCOUNT=<account> gws auth status
   tail -n 5 "$log"
   ```

   After the minting block, read only the log: the store is gone by then.

   `gws auth status` shows a stored credential once the callback has arrived. If the background process has exited without one (after 30 minutes, the time limit ends it), read the log, fix the cause, and start again from step 1 with a fresh URL.
