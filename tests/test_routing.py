#!/usr/bin/env python3
"""Routing tests for bin/gws and bin/gwscli: which credential reaches the real CLI, and every error.

The stubs and the Harness base class are in support.py.
"""

import json
import os
import re
import resource
import shutil
import signal
import socket
import stat
import subprocess
import time
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from support import (ACCOUNTS, BARE_TOKEN_CALL, FAKE_ENV, GWSCLI_WRAPPER, STUB_GWS, STUB_GWSCLI, STUB_GWSCLI_LOG,
                     WRAPPER, Harness, TokenEndpoint, credential, fields, logging_stub, refreshable, secrets_cmd,
                     write_stub)


class Routing(Harness):
    # Selecting an account

    def test_no_account_lists_every_account_and_tier(self):
        result = self.run_gws()
        self.assert_fails(result, "no account selected", "personal: Personal Gmail", "GWS_TIER=send: gmail.send only",
                          "work@example.com", "sendonly", "plain@example.com")
        self.assertNotIn("FETCHED=", result.stderr)

    def test_invalid_gws_account_name_is_rejected_before_gws_or_secrets(self):
        for account in ("a/b", ".", ".."):
            with self.subTest(account=account):
                result = self.run_gws({"GWS_ACCOUNT": account})
                self.assert_rejected_before_gws_or_secrets(
                    result, 1, "GWS_ACCOUNT must be an account name", f"got '{account}'"
                )

    def test_shorthand_and_config_dir_naming_different_accounts_is_loud(self):
        result = self.run_gws({"GWS_ACCOUNT": "personal", "GOOGLE_WORKSPACE_CLI_CONFIG_DIR": str(self.gws_root / "sendonly")})
        self.assert_fails(result, "name different accounts")

    def test_config_dir_outside_the_accounts_wins_over_shorthand(self):
        # An exported GWS_ACCOUNT default must not block minting into a throwaway store.
        result = self.run_gws({"GWS_ACCOUNT": "personal", "GOOGLE_WORKSPACE_CLI_CONFIG_DIR": "/tmp/mint-store"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(fields(result.stdout)["DIR"], "/tmp/mint-store")
        self.assertEqual(fields(result.stdout)["FILE"], "")
        self.assertNotIn("FETCHED=", result.stderr)

    def test_missing_accounts_file_is_loud(self):
        (self.gws_root / "accounts.json").unlink()
        for env in ({}, {"GWS_ACCOUNT": "personal"}):
            with self.subTest(env=env):
                self.assert_fails(self.run_gws(env), "accounts.json not found")

    def test_unknown_account_lists_accounts(self):
        self.assert_fails(self.run_gws({"GWS_ACCOUNT": "work"}), "account 'work' is not in", "personal")

    def test_unlisted_gws_account_directory_is_rejected_before_gws_or_secrets(self):
        (self.gws_root / "unlisted").mkdir()
        result = self.run_gws({"GWS_ACCOUNT": "unlisted"})
        self.assert_rejected_before_gws_or_secrets(result, 1, "account 'unlisted' is not in")

    def test_shorthand_and_config_dir_select_the_same_account(self):
        selectors = (
            {"GWS_ACCOUNT": "personal"},
            {"GOOGLE_WORKSPACE_CLI_CONFIG_DIR": str(self.gws_root / "personal")},
            {"GOOGLE_WORKSPACE_CLI_CONFIG_DIR": f"{self.gws_root / 'personal'}/"},
            {"GWS_ACCOUNT": "personal", "GOOGLE_WORKSPACE_CLI_CONFIG_DIR": str(self.gws_root / "personal")},
        )
        for selector in selectors:
            with self.subTest(selector=selector):
                result = self.run_gws({**selector, "STUB_VALUE_GWS_PERSONAL_READ_OAUTH": credential("personal")})
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("FETCHED=GWS_PERSONAL_READ_OAUTH", result.stderr)
                self.assertEqual(fields(result.stdout)["DIR"], str(self.gws_root / "personal"))

    def test_config_dir_outside_the_accounts_passes_through(self):
        for directory in ("/tmp/some-store", str(self.gws_root / "unlisted")):
            with self.subTest(directory=directory):
                result = self.run_gws({"GOOGLE_WORKSPACE_CLI_CONFIG_DIR": directory})
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(fields(result.stdout)["DIR"], directory)
                self.assertEqual(fields(result.stdout)["FILE"], "")
                self.assertNotIn("FETCHED=", result.stderr)

    def test_tier_with_a_pass_through_dir_is_loud(self):
        result = self.run_gws({"GOOGLE_WORKSPACE_CLI_CONFIG_DIR": "/tmp/some-store", "GWS_TIER": "send"})
        self.assert_fails(result, "GWS_TIER=send needs an account")

    def test_literal_tilde_is_loud(self):
        self.assert_fails(self.run_gws({"GOOGLE_WORKSPACE_CLI_CONFIG_DIR": "~/.config/gws/personal"}), "literal ~")

    def test_email_account_maps_to_its_credential_variable(self):
        result = self.run_gws({"GWS_ACCOUNT": "work@example.com", "STUB_VALUE_GWS_WORK_EXAMPLE_COM_READ_OAUTH": credential("work")})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("FETCHED=GWS_WORK_EXAMPLE_COM_READ_OAUTH", result.stderr)

    def test_invalid_accounts_file_is_rejected_before_gws_or_secrets(self):
        cases = {
            "not json": ("{", "not valid JSON"),
            "top level array": ([], "must be a JSON object keyed by account name"),
            "command is a string": ({"a": {"tiers": {"read": {"command": "secrets X --"}}}}, "command must be a non-empty array"),
            "unknown tier field": ({"a": {"tiers": {"read": {"command": ["x"], "scopes": []}}}}, 'unknown field "scopes"'),
            "empty tiers": ({"a": {"tiers": {}}}, "tiers must be a non-empty object"),
            "slash in name": ({"a/b": {}}, "is not a directory name"),
            "non-string account description": ({"a": {"description": ["not", "a", "string"]}}, "description must be a string"),
            "invalid tier name": ({"a": {"tiers": {"read!": {"command": ["x"]}}}}, 'tier name "read!" must match'),
            "same account token": ({"a.b": {"tiers": {"read": {"command": ["x"]}}}, "a_b": {"tiers": {"send": {"command": ["x"]}}}},
                                   'accounts "a.b" and "a_b" both map to A_B'),
            "same credential variable": ({"a_b": {"tiers": {"c": {"command": ["x"]}}}, "a": {"tiers": {"b_c": {"command": ["x"]}}}},
                                         "both use the credential variable GWS_A_B_C_OAUTH"),
        }
        for name, (accounts, needle) in cases.items():
            with self.subTest(name):
                self.write_accounts(accounts)
                self.assert_rejected_before_gws_or_secrets(self.run_gws({"GWS_ACCOUNT": "a"}), 1, needle)

    def link_system_tools(self, *names):
        """Link NAMES from /usr/bin:/bin into the stub directory, for a PATH of that directory alone."""
        for name in names:
            target = shutil.which(name, path="/usr/bin:/bin")
            self.assertIsNotNone(target, f"the test host needs {name}")
            (self.stub_dir / name).symlink_to(target)

    def test_missing_jq_is_rejected_before_gws_or_secrets(self):
        (self.stub_dir / "jq").unlink()
        self.link_system_tools("bash", "head", "tr")
        result = self.run_gws({"PATH": str(self.stub_dir), "GWS_ACCOUNT": "personal"})
        self.assert_rejected_before_gws_or_secrets(result, 127, "jq is not on PATH")

    def test_missing_perl_is_rejected_before_gws(self):
        # The .env search needs perl's stat, which reads the errno bash's file tests hide.
        self.link_system_tools("bash", "head", "tr")
        result = self.run_gws({"PATH": str(self.stub_dir)}, args=["--version"])
        self.assert_rejected_before_gws_or_secrets(result, 127, "perl is not on PATH")

    def test_a_locale_the_host_lacks_adds_no_perl_warning(self):
        # macOS forwards LC_CTYPE=UTF-8 over ssh by default and most Linux hosts have no
        # such locale, so perl warned four lines per helper run, 31 stderr lines a call.
        # PERL_BADLANG=0 silences that; the helper reads and writes bytes either way.
        work = self.dotenv_tree("APP_ENV=dev\n")
        env = {**BARE_TOKEN_CALL, "LC_CTYPE": "gws-accounts-no-such.locale"}
        result = self.run_gws(env, cwd=work)
        self.assert_ran_on_the_bare_token(result)
        self.assertNotIn("Setting locale failed", result.stderr)
        self.assertEqual([l for l in result.stderr.splitlines() if l.startswith("perl:")], [])

    # Tiers

    def test_read_tier_runs_by_default_on_the_account_store(self):
        for exit_code in (0, 42):
            with self.subTest(exit_code=exit_code):
                result = self.run_gws({
                    "GWS_ACCOUNT": "personal",
                    "STUB_VALUE_GWS_PERSONAL_READ_OAUTH": credential("personal-read"),
                    "STUB_EXIT": str(exit_code),
                })
                self.assertEqual(result.returncode, exit_code, result.stderr)
                got = fields(result.stdout)
                self.assertEqual(got["TOKEN"], "")
                self.assertIn('"id": "personal-read"', result.stdout)
                self.assertEqual(got["MODE"], "600")
                self.assertEqual(got["DIR"], str(self.gws_root / "personal"))
                self.assertEqual(got["ADC"], got["FILE"])
                self.assertEqual(got["CLIENT_ID"], "personal-read-client-id")
                self.assertEqual(got["CLIENT_SECRET"], "personal-read-client-secret")
                self.assertNotIn("LEAKED=", result.stdout)
                self.assert_in_memory_and_gone(got["FILE"])

    def assert_in_memory_and_gone(self, path):
        """PATH was in /dev/shm during the call, where the machine has one, and its directory is deleted."""
        if os.path.isdir("/dev/shm") and os.access("/dev/shm", os.W_OK):
            self.assertTrue(Path(path).is_relative_to("/dev/shm"), path)
        self.assertFalse(Path(path).parent.exists(), path)

    @unittest.skipUnless(os.access("/dev/shm", os.W_OK), "the machine has no /dev/shm")
    def test_the_next_call_deletes_what_a_killed_call_left_and_nothing_in_use(self):
        def start(name):
            """Start a call whose gws waits until HOLD is deleted. Returns HOLD, the pids of gws and its wrapper, and their directory."""
            hold = self.root / name
            proc = subprocess.Popen(
                [str(WRAPPER), "drive", "files", "list"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, cwd=self.root, start_new_session=True,
                env={**self.env, "GWS_ACCOUNT": "personal", "STUB_HOLD": str(hold),
                     "STUB_VALUE_GWS_PERSONAL_READ_OAUTH": credential("personal-read")},
            )
            self.addCleanup(proc.wait, 10)
            self.addCleanup(lambda: proc.poll() is None and os.killpg(proc.pid, signal.SIGKILL))
            self.wait_until(hold.exists)
            gws, wrapper, directory = hold.read_text(encoding="utf-8").split()
            return hold, int(gws), int(wrapper), Path(directory)

        def next_call():
            result = self.run_gws({"GWS_ACCOUNT": "personal",
                                   "STUB_VALUE_GWS_PERSONAL_READ_OAUTH": credential("personal-read")})
            self.assertEqual(result.returncode, 0, result.stderr)

        _, gws, wrapper, killed = start("killed")
        running_hold, _, running_wrapper, running = start("running")
        os.kill(wrapper, signal.SIGKILL)
        os.kill(gws, signal.SIGKILL)
        self.assertTrue((killed / "credential.json").exists())
        next_call()
        self.assertFalse(killed.exists())
        self.assertTrue((running / "credential.json").exists())

        os.kill(running_wrapper, signal.SIGKILL)
        next_call()
        self.assertTrue((running / "credential.json").exists(), "its gws still runs")
        running_hold.unlink()
        self.wait_until(lambda: next_call() or not running.exists())

    def wait_until(self, condition):
        deadline = time.monotonic() + 10
        while not condition():
            self.assertLess(time.monotonic(), deadline, "nothing happened within 10 seconds")
            time.sleep(0.02)

    def test_json_credential_clears_an_inherited_access_token(self):
        result = self.run_gws({
            "GWS_ACCOUNT": "personal",
            "STUB_VALUE_GWS_PERSONAL_READ_OAUTH": credential("personal-read"),
            "STUB_INHERITED_GOOGLE_WORKSPACE_CLI_TOKEN": "inherited-bearer-value",
        })
        self.assertEqual(result.returncode, 0, result.stderr)
        got = fields(result.stdout)
        self.assertEqual(got["TOKEN"], "")
        # Set empty, not unset, so a .env in gws's working directory cannot supply a token.
        self.assertEqual(got["EMPTY"], "GOOGLE_WORKSPACE_CLI_TOKEN")
        self.assertIn('"id": "personal-read"', result.stdout)

    def test_json_credential_after_leading_whitespace_takes_the_json_route(self):
        # A pretty-printed login a secret runner emits with a leading newline is still JSON:
        # classification goes by the first non-whitespace character.
        result = self.run_gws({
            "GWS_ACCOUNT": "personal",
            "STUB_VALUE_GWS_PERSONAL_READ_OAUTH": "\n  \t" + json.dumps(
                {"type": "authorized_user", "id": "pretty", "client_id": "pretty-client-id",
                 "client_secret": "pretty-client-secret"}, indent=2),
        })
        self.assertEqual(result.returncode, 0, result.stderr)
        got = fields(result.stdout)
        self.assertEqual(got["TOKEN"], "")
        self.assertEqual(got["MODE"], "600")
        self.assertIn('"id": "pretty"', result.stdout)
        self.assertEqual(got["CLIENT_ID"], "pretty-client-id")
        self.assertEqual(got["CLIENT_SECRET"], "pretty-client-secret")
        self.assertEqual(got["DIR"], str(self.gws_root / "personal"))

    def test_named_tier_runs_its_command_on_a_private_store(self):
        for exit_code in (0, 42):
            with self.subTest(exit_code=exit_code):
                result = self.run_gws({
                    "GWS_ACCOUNT": "personal",
                    "GWS_TIER": "send",
                    "STUB_VALUE_GWS_PERSONAL_SEND_OAUTH": credential("personal-send"),
                    "STUB_EXIT": str(exit_code),
                }, args=["gmail", "+send", "--to", "a@example.com"])
                self.assertEqual(result.returncode, exit_code, result.stderr)
                self.assertIn("FETCHED=GWS_PERSONAL_SEND_OAUTH", result.stderr)
                self.assertNotIn("FETCHED=GWS_PERSONAL_READ_OAUTH", result.stderr)
                got = fields(result.stdout)
                self.assertFalse(Path(got["DIR"]).is_relative_to(self.gws_root))
                self.assert_in_memory_and_gone(got["DIR"])
                self.assert_in_memory_and_gone(got["FILE"])
                self.assertNotIn("LEAKED=", result.stdout)

    def test_bare_access_token_reaches_gws_without_credential_variables(self):
        env_log = self.stub_dir / "env-arguments"
        token_scan_dir = self.stub_dir.parent / "token-scan"
        token_scan_dir.mkdir()
        write_stub(self.stub_dir, "env", FAKE_ENV)
        result = self.run_gws({
            "GWS_ACCOUNT": "personal",
            "TMPDIR": str(token_scan_dir),
            "STUB_TOKEN_SCAN_DIR": str(token_scan_dir),
            "STUB_VALUE_GWS_PERSONAL_READ_OAUTH": "fixture-bearer-value",
            "STUB_INHERITED_GOOGLE_APPLICATION_CREDENTIALS": "/inherited/adc.json",
            "STUB_INHERITED_GOOGLE_WORKSPACE_CLI_CREDENTIALS_FILE": "/inherited/credentials.json",
            "STUB_INHERITED_GOOGLE_WORKSPACE_CLI_CLIENT_ID": "inherited-client-id",
            "STUB_INHERITED_GOOGLE_WORKSPACE_CLI_CLIENT_SECRET": "inherited-client-secret",
            "STUB_INHERITED_GOOGLE_WORKSPACE_CLI_TOKEN": "inherited-bearer-value",
            "STUB_ARG_LOG": str(env_log),
        })
        self.assertEqual(result.returncode, 0, result.stderr)
        got = fields(result.stdout)
        self.assertEqual(got["TOKEN"], "fixture-bearer-value")
        self.assertEqual(got["FILE"], "")
        self.assertEqual(got["ADC"], "")
        self.assertEqual(got["CLIENT_ID"], "")
        self.assertEqual(got["CLIENT_SECRET"], "")
        # Set empty, not unset, so a .env in gws's working directory cannot supply any of them.
        self.assertEqual(
            got["EMPTY"].split(),
            [
                "GOOGLE_WORKSPACE_CLI_CREDENTIALS_FILE",
                "GOOGLE_APPLICATION_CREDENTIALS",
                "GOOGLE_WORKSPACE_CLI_CLIENT_ID",
                "GOOGLE_WORKSPACE_CLI_CLIENT_SECRET",
            ],
        )
        store = Path(got["DIR"])
        self.assertFalse(store.is_relative_to(self.gws_root))
        # HOME stays the caller's: gws's npm launcher runs node through mise's shim, which
        # needs the caller's mise config. The empty ADC variable keeps gws off ~/.config/gcloud.
        self.assertEqual(got["HOME"], str(self.home))
        self.assertFalse(store.exists())
        self.assertNotIn("LEAKED=", result.stdout)
        self.assertNotIn(
            "GOOGLE_WORKSPACE_CLI_TOKEN=fixture-bearer-value",
            env_log.read_text(encoding="utf-8"),
        )

    def test_bare_access_token_runs_the_selected_named_tier(self):
        result = self.run_gws({
            "GWS_ACCOUNT": "personal",
            "GWS_TIER": "send",
            "STUB_VALUE_GWS_PERSONAL_SEND_OAUTH": "fixture-bearer-value",
        }, args=["gmail", "+send", "--to", "a@example.com"])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("FETCHED=GWS_PERSONAL_SEND_OAUTH", result.stderr)
        self.assertNotIn("FETCHED=GWS_PERSONAL_READ_OAUTH", result.stderr)
        got = fields(result.stdout)
        self.assertEqual(got["TOKEN"], "fixture-bearer-value")
        self.assertEqual(got["FILE"], "")
        store = Path(got["DIR"])
        self.assertFalse(store.is_relative_to(self.gws_root))
        self.assertFalse(store.exists())

    def test_bare_access_token_cannot_bypass_tier_selection(self):
        value = "fixture-bearer-value"
        result = self.run_gws({
            "GWS_ACCOUNT": "personal",
            "GWS_PERSONAL_SEND_OAUTH": value,
        })
        self.assert_rejected_before_gws_or_secrets(
            result, 1, "GWS_PERSONAL_SEND_OAUTH", "GWS_PERSONAL_READ_OAUTH"
        )
        self.assertNotIn(value, result.stdout)
        self.assertNotIn(value, result.stderr)

    def test_invalid_tier_values_are_refused_without_echoing_them(self):
        for value in ("fixture bearer value", "fixture\nbearer\nvalue", "{not-json",
                      " fixture-bearer-value", "fixture-bearer-value\n", "  \t ", "\n  {not-json"):
            with self.subTest(value=value):
                result = self.run_gws({
                    "GWS_ACCOUNT": "personal",
                    "STUB_VALUE_GWS_PERSONAL_READ_OAUTH": value,
                })
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("gws-accounts:", result.stderr)
                self.assertNotIn("ARG=", result.stdout)
                self.assertNotIn(value, result.stdout)
                self.assertNotIn(value, result.stderr)

    def test_reentry_with_an_empty_tier_value_is_refused(self):
        result = self.run_gws({
            "GWS_ACCOUNT": "personal",
            "GWS_ACCOUNTS_REENTRY": str(self.stub_dir / "reentered"),
            "GWS_PERSONAL_READ_OAUTH": "",
        })
        self.assert_rejected_before_gws_or_secrets(
            result, 1, "ran gws without setting GWS_PERSONAL_READ_OAUTH"
        )

    def test_unknown_tier_lists_the_account_tiers(self):
        result = self.run_gws({"GWS_ACCOUNT": "personal", "GWS_TIER": "admin"})
        self.assert_fails(result, "no tier 'admin'", "GWS_TIER=read", "GWS_TIER=send")
        self.assertNotIn("FETCHED=", result.stderr)

    def test_account_without_a_read_tier_needs_a_tier(self):
        self.assert_fails(self.run_gws({"GWS_ACCOUNT": "sendonly"}), "no read tier", "GWS_TIER=send")
        result = self.run_gws({"GWS_ACCOUNT": "sendonly", "GWS_TIER": "send",
                               "STUB_VALUE_GWS_SENDONLY_SEND_OAUTH": credential("sendonly")})
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_account_without_tiers_runs_on_its_own_store(self):
        for stored in ("credentials.enc", "credentials.json"):
            with self.subTest(stored=stored):
                path = self.store_login("plain@example.com", stored)
                result = self.run_gws({"GWS_ACCOUNT": "plain@example.com"})
                path.unlink()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(fields(result.stdout)["DIR"], str(self.gws_root / "plain@example.com"))
                self.assertEqual(fields(result.stdout)["FILE"], "")
                self.assertNotIn("FETCHED=", result.stderr)

    def test_account_without_tiers_and_no_stored_login_is_loud(self):
        # Real gws falls back to Application Default Credentials on a store
        # with no login, which would run the call as another identity.
        adc = self.stub_dir / "adc.json"
        adc.write_text(credential("adc"), encoding="utf-8")
        store = self.gws_root / "plain@example.com"
        for name, prepare in (("no store", lambda: None), ("empty store", lambda: store.mkdir(exist_ok=True))):
            with self.subTest(name):
                prepare()
                result = self.run_gws({"GWS_ACCOUNT": "plain@example.com", "GOOGLE_APPLICATION_CREDENTIALS": str(adc)})
                self.assert_fails(result, str(store), "no stored login", "GWS_ACCOUNT=plain@example.com gws auth login")

    def test_tier_on_an_account_without_tiers_is_loud(self):
        self.assert_fails(self.run_gws({"GWS_ACCOUNT": "plain@example.com", "GWS_TIER": "read"}), "has no tiers")

    def test_credential_on_an_account_without_tiers_is_loud(self):
        for key in ("GWS_PERSONAL_SEND_OAUTH", "GWS_PLAIN_EXAMPLE_COM_READ_OAUTH"):
            with self.subTest(key=key):
                result = self.run_gws({"GWS_ACCOUNT": "plain@example.com", key: credential("other")})
                self.assert_fails(result, "gws-accounts: ", key, "has no tiers", str(self.gws_root / "plain@example.com"))

    def test_stored_login_in_a_tiered_account_is_loud(self):
        for stored in ("credentials.enc", "credentials.json"):
            with self.subTest(stored=stored):
                path = self.store_login("personal", stored)
                result = self.run_gws({"GWS_ACCOUNT": "personal", "STUB_VALUE_GWS_PERSONAL_READ_OAUTH": credential("p")})
                path.unlink()
                # A deleted credential cannot be restored, so the fix offered first keeps it.
                self.assert_fails(result, stored, f"mv '{path}' '{path}.pre-gws-accounts'")
                self.assertNotIn("FETCHED=", result.stderr)

    def test_credential_for_an_unselected_tier_or_account_is_loud(self):
        for key in ("GWS_PERSONAL_SEND_OAUTH", "GWS_SENDONLY_SEND_OAUTH", "GWS_OTHER_ADMIN_OAUTH"):
            with self.subTest(key=key):
                result = self.run_gws({"GWS_ACCOUNT": "personal", key: credential("other")})
                self.assert_fails(result, key, "GWS_PERSONAL_READ_OAUTH")
                self.assertNotIn("FETCHED=", result.stderr)

    def test_selected_credential_already_set_is_used_without_the_command(self):
        result = self.run_gws({"GWS_ACCOUNT": "personal", "GWS_TIER": "send",
                               "GWS_PERSONAL_SEND_OAUTH": credential("caller-injected")})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('"id": "caller-injected"', result.stdout)
        self.assertNotIn("FETCHED=", result.stderr)

    def test_tier_command_that_never_runs_gws_is_loud(self):
        self.write_accounts({"a": {"tiers": {"read": {"command": ["true"]}}}})
        self.assert_fails(self.run_gws({"GWS_ACCOUNT": "a"}), "exited 0 without running gws")

    def test_tier_command_that_does_not_set_the_credential_is_loud(self):
        self.write_accounts({"a": {"tiers": {"read": {"command": ["env"]}}}})
        self.assert_fails(self.run_gws({"GWS_ACCOUNT": "a"}), "ran gws without setting GWS_A_READ_OAUTH")

    def test_failing_tier_command_keeps_its_exit_status(self):
        self.write_accounts({"a": {"tiers": {"read": {"command": ["sh", "-c", "exit 7"]}}}})
        result = self.run_gws({"GWS_ACCOUNT": "a"})
        self.assertEqual(result.returncode, 7)
        self.assertIn("failed (exit 7) before running gws", result.stderr)

    def test_credential_without_client_id_is_loud(self):
        bad = json.dumps({"type": "authorized_user", "client_secret": "s", "refresh_token": "r"})
        self.assert_fails(self.run_gws({"GWS_ACCOUNT": "personal", "STUB_VALUE_GWS_PERSONAL_READ_OAUTH": bad}), "client_id")

    def test_credential_without_client_secret_is_rejected_before_gws_or_secrets(self):
        bad = json.dumps({"type": "authorized_user", "client_id": "id", "refresh_token": "r"})
        result = self.run_gws({"GWS_ACCOUNT": "personal", "GWS_PERSONAL_READ_OAUTH": bad})
        self.assert_rejected_before_gws_or_secrets(result, 1, "GWS_PERSONAL_READ_OAUTH is missing a non-empty client_secret")

    def test_argument_with_spaces_survives_the_tier_command(self):
        result = self.run_gws(
            {"GWS_ACCOUNT": "personal", "STUB_VALUE_GWS_PERSONAL_READ_OAUTH": credential("p")},
            args=["drive", "files", "list", "--params", '{"q": "name contains hello there"}'],
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('ARG={"q": "name contains hello there"}\n', result.stdout)
        self.assertEqual(result.stdout.count("ARG="), 5)

    # Calls that need no account

    def test_schema_and_bare_flags_need_no_account(self):
        for args in (["schema", "drive.files.list"], ["--help"], []):
            with self.subTest(args=args):
                result = self.run_gws(args=args)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(fields(result.stdout)["FILE"], "")

    def test_caller_credentials_pass_through_scrubbed(self):
        creds = self.stub_dir / "caller.json"
        creds.write_text(credential("caller"), encoding="utf-8")
        for env, field, value in (
            ({"GOOGLE_WORKSPACE_CLI_TOKEN": "preset-token"}, "TOKEN", "preset-token"),
            ({"GOOGLE_WORKSPACE_CLI_CREDENTIALS_FILE": str(creds)}, "FILE", str(creds)),
        ):
            with self.subTest(field=field):
                result = self.run_gws({**env, "GWS_PERSONAL_READ_OAUTH": credential("x")})
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(fields(result.stdout)[field], value)
                self.assertNotIn("LEAKED=", result.stdout)

    def test_every_copy_of_the_wrapper_on_path_is_skipped(self):
        copy_dir = self.stub_dir.parent / "copy"
        copy_dir.mkdir()
        shutil.copy(WRAPPER, copy_dir / "gws")
        env = {"PATH": f"{copy_dir}:{self.stub_dir}:/usr/bin:/bin", "GOOGLE_WORKSPACE_CLI_TOKEN": "t"}
        result = self.run_gws(env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(fields(result.stdout)["TOKEN"], "t")

    def test_missing_real_gws_is_loud(self):
        (self.stub_dir / "gws").unlink()
        result = self.run_gws({"GOOGLE_WORKSPACE_CLI_TOKEN": "t"})
        self.assertEqual(result.returncode, 127)
        self.assertIn("real gws is not on PATH", result.stderr)

    def test_a_gws_that_hands_the_call_back_is_skipped_for_the_gws_past_it(self):
        path = self.hand_back_path(self.stub_dir, "/usr/bin", "/bin")
        result = self.run_gws({"PATH": path, "GOOGLE_WORKSPACE_CLI_TOKEN": "t"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(fields(result.stdout)["TOKEN"], "t")

    def test_a_tier_call_through_a_gws_that_hands_it_back_reaches_the_gws_past_it(self):
        # A tier call runs real gws in a child of the wrapper, not in the wrapper's own pid.
        path = self.hand_back_path(self.stub_dir, "/usr/bin", "/bin")
        result = self.run_gws({"PATH": path, "GWS_ACCOUNT": "personal",
                               "STUB_VALUE_GWS_PERSONAL_READ_OAUTH": credential("personal-read")})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('"id": "personal-read"', result.stdout)
        self.assertNotIn("LEAKED=", result.stdout)

    def test_when_every_gws_hands_the_call_back_the_wrapper_fails_instead_of_looping(self):
        path = self.hand_back_path("/usr/bin", "/bin")
        result = self.run_gws({"PATH": path, "GOOGLE_WORKSPACE_CLI_TOKEN": "t"})
        self.assertEqual(result.returncode, 127, result.stderr)
        self.assertIn(f"{self.hand_back_dir / 'gws'} handed the call back", result.stderr)

    # gws auth

    def test_auth_status_uses_the_account_store_without_a_credential(self):
        for account in ("personal", "plain@example.com"):
            with self.subTest(account=account):
                result = self.run_gws({"GWS_ACCOUNT": account}, args=["auth", "status"])
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(fields(result.stdout)["DIR"], str(self.gws_root / account))
                self.assertEqual(fields(result.stdout)["FILE"], "")
                self.assertNotIn("FETCHED=", result.stderr)

    def test_auth_login_on_a_tiered_account_is_loud(self):
        self.assert_fails(self.run_gws({"GWS_ACCOUNT": "personal"}, args=["auth", "login"]), "throwaway store")

    def test_auth_with_a_tier_is_loud(self):
        self.assert_fails(self.run_gws({"GWS_ACCOUNT": "personal", "GWS_TIER": "send"}, args=["auth", "status"]),
                          "GWS_TIER does not apply")

    # Headless gws auth login through forward

    def test_headless_login_hands_the_oauth_url_to_forward(self):
        url = "https://accounts.google.com/o/oauth2/auth?x=1&redirect_uri=http://localhost:4321"
        selectors = ({"GWS_ACCOUNT": "plain@example.com"}, {"GOOGLE_WORKSPACE_CLI_CONFIG_DIR": "/tmp/mint-store"})
        for selector in selectors:
            for exit_code in (0, 3):
                with self.subTest(selector=selector, exit_code=exit_code):
                    received = self.stub_dir / f"forward-{len(selector)}-{exit_code}"
                    received.unlink(missing_ok=True)
                    write_stub(self.stub_dir, "forward", f'printf %s "$2" > "{received}"')
                    # Like gws auth login waiting for its callback, the stub
                    # keeps running until forward has the URL, or 5 seconds.
                    write_stub(self.stub_dir, "gws", f'''echo "Open this URL: {url}"
for ((i = 0; i < 50; i++)); do [ -e "{received}" ] && break; sleep 0.1; done
[ -e "{received}" ] && echo "FORWARDED=while-gws-ran" || echo "FORWARDED=not-while-gws-ran"
exit {exit_code}''')
                    result = self.run_gws(selector, args=["auth", "login"])
                    self.assertEqual(result.returncode, exit_code, result.stderr)
                    self.assertIn("FORWARDED=while-gws-ran", result.stdout)
                    self.assertEqual(received.read_text(), url)

    def test_headless_login_reports_a_failed_forward(self):
        url = "https://accounts.google.com/o/oauth2/auth?x=1&redirect_uri=http://localhost:4321"
        # forward prints the URL it could not deliver to stdout, and why to stderr.
        write_stub(self.stub_dir, "forward", 'echo "$2"; echo "forward: the opener channel is down" >&2; exit 5')
        write_stub(self.stub_dir, "gws", f'echo "Open this URL: {url}"')
        result = self.run_gws({"GWS_ACCOUNT": "plain@example.com"}, args=["auth", "login"])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("gws-accounts: forward open failed (exit 5); the login cannot complete through forward\n", result.stderr)
        self.assertIn("forward: the opener channel is down", result.stderr)
        self.assertEqual(result.stdout.count(url), 1, result.stdout)

    def test_login_with_a_display_or_without_forward_runs_plain(self):
        url = "https://accounts.google.com/o/oauth2/auth?x=1&redirect_uri=http://localhost:4321"
        ran = self.stub_dir / "forward-ran"
        write_stub(self.stub_dir, "forward", f': > "{ran}"')
        write_stub(self.stub_dir, "gws", f'echo "Open this URL: {url}"\n{STUB_GWS}')
        # Control: these stubs reach forward when nothing stops them.
        result = self.run_gws({"GWS_ACCOUNT": "plain@example.com"}, args=["auth", "login"])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(ran.exists(), "the stub forward never ran without a display")
        ran.unlink()
        for env, args in (
            ({"DISPLAY": ":0"}, ["auth", "login"]),
            ({"WAYLAND_DISPLAY": "wayland-0"}, ["auth", "login"]),
            ({"MIR_SOCKET": "/run/mir_socket"}, ["auth", "login"]),
            ({}, ["auth", "status"]),
        ):
            with self.subTest(env=env, args=args):
                result = self.run_gws({"GWS_ACCOUNT": "plain@example.com", **env}, args=args)
                forwarded = ran.exists()
                ran.unlink(missing_ok=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(f"ARG={args[1]}", result.stdout)
                self.assertFalse(forwarded, f"forward ran with {env or 'no display'} for {args}")
        (self.stub_dir / "forward").unlink()
        result = self.run_gws({"GWS_ACCOUNT": "plain@example.com"}, args=["auth", "login"])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ARG=login", result.stdout)


# An account held to gwscli: bin/gws refuses it and bin/gwscli runs it.
WREN = {
    "description": "Held to gwscli",
    "cli": "gwscli",
    "tiers": {
        "read": {"command": secrets_cmd("GWS_WREN_READ_OAUTH"), "description": "gmail.readonly"},
        "send": {"command": secrets_cmd("GWS_WREN_SEND_OAUTH"), "description": "gmail.send"},
    },
}


def pacific_today() -> date:
    return datetime.now(ZoneInfo("America/Los_Angeles")).date()


class GwscliRouting(Harness):
    """bin/gwscli: Google's gwscli on a named account and tier, and bin/gws refusing an account held to it."""

    def setUp(self) -> None:
        super().setUp()
        write_stub(self.stub_dir, "gwscli", STUB_GWSCLI)
        self.write_accounts({**ACCOUNTS, "wren": WREN})
        self.endpoint = TokenEndpoint()
        self.addCleanup(self.endpoint.close)
        self.env["GWS_ACCOUNTS_TOKEN_URL"] = self.endpoint.url
        self.requests_file = self.gws_root / "wren" / "gwscli-requests"

    def wren(self, **extra) -> dict:
        """A call on wren, whose read and send tier commands release refreshable credentials."""
        return {"GWS_ACCOUNT": "wren", "STUB_VALUE_GWS_WREN_READ_OAUTH": refreshable("wren-read"),
                "STUB_VALUE_GWS_WREN_SEND_OAUTH": refreshable("wren-send"), **extra}

    def assert_ran_on_the_granted_token(self, result) -> None:
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(fields(result.stdout)["GWSCLI_TOKEN"], TokenEndpoint.ACCESS_TOKEN)
        self.assertNotIn("LEAKED=", result.stdout)
        self.assertNotIn("SECRET=", result.stdout)

    def assert_gwscli_refused(self, result, *needles: str) -> None:
        """Refused before any secret, token exchange, gwscli run or count."""
        self.assert_fails(result, "gws-accounts: ", *needles)
        self.assertNotIn("FETCHED=", result.stderr)
        self.assertEqual(self.endpoint.bodies, [])
        self.assertEqual(list(self.gws_root.glob("*/gwscli-requests")), [])

    def assert_exchange_failed(self, result, *needles: str) -> None:
        """The token exchange failed: gwscli never ran, nothing was counted, and no secret was printed."""
        self.assertEqual(result.returncode, 1, result.stderr)
        for needle in ("gws-accounts: the token exchange for account wren, tier read ", *needles):
            self.assertIn(needle, result.stderr)
        self.assertNotIn("ARG=", result.stdout)
        for secret in (TokenEndpoint.ACCESS_TOKEN, "wren-read-refresh-token", "wren-read-client-secret"):
            self.assertNotIn(secret, result.stdout + result.stderr)
        self.assertFalse(self.requests_file.exists())

    def counts(self, env: dict, *args: str) -> dict:
        result = self.run_gwscli(env, args=["--count", *args])
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    # The token gwscli gets

    def test_json_tier_runs_on_the_access_token_the_endpoint_grants(self):
        result = self.run_gwscli(self.wren())
        self.assert_ran_on_the_granted_token(result)
        self.assertIn("FETCHED=GWS_WREN_READ_OAUTH", result.stderr)
        self.assertEqual(len(self.endpoint.bodies), 1)
        self.assertEqual(self.endpoint.form(), {
            "grant_type": "refresh_token",
            "client_id": "wren-read-client-id",
            "client_secret": "wren-read-client-secret",
            "refresh_token": "wren-read-refresh-token",
        })
        self.assertIn("ARG=gmail\nARG=list_labels\n", result.stdout)

    def test_a_call_with_no_tier_runs_on_the_read_tier(self):
        result = self.run_gwscli(self.wren())
        self.assert_ran_on_the_granted_token(result)
        self.assertIn("FETCHED=GWS_WREN_READ_OAUTH", result.stderr)
        self.assertNotIn("FETCHED=GWS_WREN_SEND_OAUTH", result.stderr)
        self.assertEqual(self.endpoint.form()["refresh_token"], "wren-read-refresh-token")
        result = self.run_gwscli(self.wren(GWS_TIER="send"), args=["gmail", "send_message", "--to=a@example.com"])
        self.assert_ran_on_the_granted_token(result)
        self.assertIn("FETCHED=GWS_WREN_SEND_OAUTH", result.stderr)
        self.assertNotIn("FETCHED=GWS_WREN_READ_OAUTH", result.stderr)
        self.assertEqual(self.endpoint.form()["refresh_token"], "wren-send-refresh-token")

    def test_selected_credential_already_set_is_used_without_the_command(self):
        result = self.run_gwscli({"GWS_ACCOUNT": "wren", "GWS_WREN_READ_OAUTH": refreshable("caller")})
        self.assert_ran_on_the_granted_token(result)
        self.assertNotIn("FETCHED=", result.stderr)
        self.assertEqual(self.endpoint.form()["refresh_token"], "caller-refresh-token")

    def test_config_dir_selects_the_account(self):
        for directory in (str(self.gws_root / "wren"), f"{self.gws_root / 'wren'}/"):
            with self.subTest(directory=directory):
                result = self.run_gwscli({"GOOGLE_WORKSPACE_CLI_CONFIG_DIR": directory,
                                          "STUB_VALUE_GWS_WREN_READ_OAUTH": refreshable("wren-read")})
                self.assert_ran_on_the_granted_token(result)
                self.assertIn("FETCHED=GWS_WREN_READ_OAUTH", result.stderr)

    def test_no_credential_reaches_an_argument_vector(self):
        # curl, jq and env log their arguments: the form goes to curl on its stdin, the
        # credential to jq the same way, and the token to gwscli through the environment.
        log = self.stub_dir.parent / "arguments"
        jq = os.path.realpath(self.stub_dir / "jq")
        (self.stub_dir / "jq").unlink()
        write_stub(self.stub_dir, "jq", logging_stub(jq))
        write_stub(self.stub_dir, "curl", logging_stub("/usr/bin/curl"))
        write_stub(self.stub_dir, "env", FAKE_ENV)
        for name, env in (("tier command", self.wren()),
                          ("already set", {"GWS_ACCOUNT": "wren", "GWS_WREN_READ_OAUTH": refreshable("wren-read")})):
            with self.subTest(name):
                log.unlink(missing_ok=True)
                result = self.run_gwscli({**env, "STUB_ARG_LOG": str(log)})
                self.assert_ran_on_the_granted_token(result)
                arguments = log.read_text(encoding="utf-8")
                self.assertIn("--data-binary", arguments)
                self.assertIn("-u\nGWS_WREN_READ_OAUTH\n", arguments)
                for secret in ("wren-read-refresh-token", "wren-read-client-secret", "wren-read-client-id",
                               TokenEndpoint.ACCESS_TOKEN, self.endpoint.bodies[-1]):
                    self.assertNotIn(secret, arguments)

    def test_bare_token_tier_passes_as_it_is_without_a_token_exchange(self):
        result = self.run_gwscli({"GWS_ACCOUNT": "wren", "STUB_VALUE_GWS_WREN_READ_OAUTH": "fixture-bearer-value"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(fields(result.stdout)["GWSCLI_TOKEN"], "fixture-bearer-value")
        self.assertEqual(self.endpoint.bodies, [])
        self.assertNotIn("LEAKED=", result.stdout)

    def test_an_account_without_the_cli_key_runs_too(self):
        # "cli" decides only whether bin/gws refuses an account.
        result = self.run_gwscli(BARE_TOKEN_CALL)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(fields(result.stdout)["GWSCLI_TOKEN"], "fixture-bearer-value")

    def test_no_credential_reaches_gwscli(self):
        for name, env in (
            ("tier command", self.wren()),
            ("already set", {"GWS_ACCOUNT": "wren", "GWS_WREN_READ_OAUTH": refreshable("wren-read")}),
            ("bare token", {"GWS_ACCOUNT": "wren", "STUB_VALUE_GWS_WREN_READ_OAUTH": "fixture-bearer-value"}),
        ):
            with self.subTest(name):
                result = self.run_gwscli(env)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotIn("LEAKED=", result.stdout)
                self.assertNotIn("SECRET=", result.stdout)
        # Control: the stub reports a fixture secret that does reach it.
        result = self.run_gwscli({"UNRELATED": "wren-read-refresh-token"}, args=["--help"])
        self.assertIn("SECRET=UNRELATED", result.stdout)

    def test_no_token_appears_in_the_calls_output(self):
        # This gwscli prints no token, so any token in the output came from the wrapper.
        write_stub(self.stub_dir, "gwscli", 'printf "ARG=%s\\n" "$@"; echo "gwscli-stub: done" >&2')
        secrets = (TokenEndpoint.ACCESS_TOKEN, "fixture-bearer-value", "wren-read-refresh-token",
                   "wren-read-client-secret", "caller-refresh-token", "caller-client-secret")
        for name, env in (
            ("json tier", self.wren()),
            ("already set", {"GWS_ACCOUNT": "wren", "GWS_WREN_READ_OAUTH": refreshable("caller")}),
            ("bare token", {"GWS_ACCOUNT": "wren", "STUB_VALUE_GWS_WREN_READ_OAUTH": "fixture-bearer-value"}),
        ):
            with self.subTest(name):
                result = self.run_gwscli(env)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("ARG=list_labels\n", result.stdout)
                self.assertIn("gwscli-stub: done\n", result.stderr)
                for secret in secrets:
                    self.assertNotIn(secret, result.stdout + result.stderr)

    def test_telemetry_is_off_on_every_route(self):
        for name, env, args in (
            ("account", self.wren(), None),
            ("help", {}, ["--help"]),
            ("no arguments", {}, []),
            ("version", {}, ["version"]),
        ):
            with self.subTest(name):
                result = self.run_gwscli({**env, "GWSCLI_TELEMETRY_ENABLED": "1"}, args=args)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(fields(result.stdout)["TELEMETRY"], "0")

    def test_help_and_utility_commands_run_with_no_account_and_no_token(self):
        # gwscli's utility commands reach no account's data; auth stays refused (below).
        for args in (["--help"], [], ["version"], ["help"], ["help", "gmail"], ["commands"], ["terms"],
                     ["privacy"], ["skills"], ["logging"]):
            with self.subTest(args=args):
                result = self.run_gwscli({"GWSCLI_OAUTH_TOKEN": "caller-token", "GWSCLI_TELEMETRY_ENABLED": "1",
                                          "GWS_WREN_READ_OAUTH": refreshable("wren-read")},
                                         args=args, stdin="ALLOW_ONCE\n")
                self.assertEqual(result.returncode, 0, result.stderr)
                got = fields(result.stdout)
                self.assertEqual(got["GWSCLI_TOKEN"], "")
                self.assertEqual(got["TELEMETRY"], "0")
                self.assertEqual(got["STDIN"], "")
                for arg in args:
                    self.assertIn(f"ARG={arg}\n", result.stdout)
                self.assertNotIn("FETCHED=", result.stderr)
                self.assertNotIn("LEAKED=", result.stdout)
                self.assertNotIn("SECRET=", result.stdout)
                self.assertEqual(self.endpoint.bodies, [])
                self.assertEqual(list(self.gws_root.glob("*/gwscli-requests")), [])

    def log_paths(self, report):
        return report.read_text(encoding="utf-8").splitlines() if report.exists() else []

    def clean_log_paths(self, report):
        for path in self.log_paths(report):
            if os.path.lexists(path):
                os.unlink(path)

    def test_gwscli_removes_logs_on_every_route(self):
        write_stub(self.stub_dir, "gwscli", STUB_GWSCLI_LOG)
        caller_dirs = {name: self.root / f"caller-{name.lower()}"
                       for name in ("TMPDIR", "TEST_TMPDIR", "GOOGLE_LOG_DIR")}
        for directory in caller_dirs.values():
            directory.mkdir()
        routes = [(str(args), {}, args) for args in
                  ([], ["version"], ["help"], ["commands"], ["terms"], ["privacy"], ["skills"], ["logging"])]
        routes.append(("account", self.wren(), None))
        for index, (name, env, args) in enumerate(routes):
            for log_dir in (None, "TMPDIR", "TEST_TMPDIR", "GOOGLE_LOG_DIR"):
                with self.subTest(route=name, caller_sets=log_dir):
                    report = self.root / f"log-report-{index}-{log_dir}"
                    variables = {**env, "STUB_LOG_REPORT": str(report), "STUB_EXIT": "3"}
                    if log_dir:
                        variables[log_dir] = str(caller_dirs[log_dir])
                    result = self.run_gwscli(variables, args=args)
                    paths = self.log_paths(report)
                    remaining = [path for path in paths if os.path.lexists(path)]
                    leftovers = [path for path in self.root.rglob("*")
                                 if path.name == "gwscli.INFO"
                                 or any(f".log.{level}." in path.name for level in ("INFO", "WARNING", "ERROR"))
                                 or path.name.endswith((".INFO", ".WARNING", ".ERROR"))]
                    # A row's leftovers would fail every later row's scan of the scratch root.
                    self.clean_log_paths(report)
                    self.assertGreaterEqual(len(paths), 2, "stub did not report its log and link")
                    self.assertTrue(all(os.path.isabs(path) for path in paths), paths)
                    self.assertEqual(remaining, [], "log paths remain")
                    self.assertEqual(leftovers, [])
                    self.assertEqual(result.stdout, "gwscli-log: stdout\n")
                    prefix = "FETCHED=GWS_WREN_READ_OAUTH\n" if name == "account" else ""
                    self.assertEqual(result.stderr, prefix + "gwscli-log: stderr\n")
                    self.assertEqual(result.returncode, 3)

    def test_signals_stop_gwscli_and_remove_logs(self):
        write_stub(self.stub_dir, "gwscli", STUB_GWSCLI_LOG)
        routes = (("version", {}, ["version"]),
                  ("account", {"GWS_ACCOUNT": "wren", "GWS_WREN_READ_OAUTH": refreshable("caller")},
                   ["gmail", "list_labels"]))
        for name, env, args in routes:
            for sig in (signal.SIGTERM, signal.SIGINT):
                with self.subTest(route=name, sig=sig.name):
                    report = self.root / f"signal-report-{name}-{sig.name}"
                    pid_file = self.root / f"signal-pid-{name}-{sig.name}"
                    self.addCleanup(self.clean_log_paths, report)
                    proc = subprocess.Popen(
                        [str(GWSCLI_WRAPPER), *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE, text=True, cwd=self.root, start_new_session=True,
                        env={**self.env, **env, "TMPDIR": str(self.root), "STUB_LOG_REPORT": str(report),
                             "STUB_PID_FILE": str(pid_file)},
                    )
                    pid = None
                    passed = False
                    try:
                        deadline = time.monotonic() + 10
                        while time.monotonic() < deadline:
                            text = pid_file.read_text(encoding="utf-8").strip() if pid_file.exists() else ""
                            if text:
                                pid = int(text)
                                break
                            if proc.poll() is not None:
                                break
                            time.sleep(0.02)
                        self.assertIsNotNone(pid, "stub did not report its pid within 10 seconds")
                        sent = time.monotonic()
                        os.kill(proc.pid, sig)
                        try:
                            proc.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            self.fail("wrapper did not exit within 5 seconds of the signal")
                        self.assertEqual(proc.returncode, -sig)
                        while True:
                            try:
                                os.kill(pid, 0)
                            except ProcessLookupError:
                                break
                            if time.monotonic() - sent >= 5:
                                state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True,
                                                       text=True).stdout.strip()
                                self.assertTrue(state.startswith("Z"), f"stub pid {pid} still running: {state}")
                                break
                            time.sleep(0.02)
                        paths = self.log_paths(report)
                        self.assertGreaterEqual(len(paths), 2, "stub did not report its log and link")
                        for path in paths:
                            self.assertFalse(os.path.lexists(path), f"log path remains: {path}")
                        passed = True
                    finally:
                        if not passed:
                            try:
                                os.killpg(proc.pid, signal.SIGKILL)
                            except ProcessLookupError:
                                pass
                            if pid is not None:
                                try:
                                    os.kill(pid, signal.SIGKILL)
                                except ProcessLookupError:
                                    pass
                        proc.communicate()

    def test_a_gwscli_a_signal_ends_ends_the_wrapper_by_that_signal(self):
        write_stub(self.stub_dir, "gwscli", STUB_GWSCLI_LOG)
        for sig in (signal.SIGTERM, signal.SIGKILL):
            with self.subTest(sig=sig.name):
                report = self.root / f"self-signal-report-{sig.name}"
                self.addCleanup(self.clean_log_paths, report)
                result = self.run_gwscli({"STUB_LOG_REPORT": str(report), "STUB_SELF_SIGNAL": sig.name[3:]},
                                         args=["version"])
                self.assertEqual(result.returncode, -sig, result.stderr)
                self.assertEqual(result.stdout, "gwscli-log: stdout\n")
                paths = self.log_paths(report)
                self.assertGreaterEqual(len(paths), 2, "stub did not report its log and link")
                for path in paths:
                    self.assertFalse(os.path.lexists(path), f"log path remains: {path}")

    def test_a_gwscli_a_signal_ends_adds_no_line_to_stderr(self):
        write_stub(self.stub_dir, "gwscli", STUB_GWSCLI_LOG)
        for sig in (signal.SIGKILL, signal.SIGUSR1):
            with self.subTest(sig=sig.name):
                report = self.root / f"stderr-signal-report-{sig.name}"
                self.addCleanup(self.clean_log_paths, report)
                result = self.run_gwscli({"STUB_LOG_REPORT": str(report), "STUB_SELF_SIGNAL": sig.name[3:]},
                                         args=["version"])
                self.assertEqual(result.returncode, -sig, result.stderr)
                self.assertEqual(result.stdout, "gwscli-log: stdout\n")
                self.assertEqual(result.stderr, "gwscli-log: stderr\n")

    def test_a_signal_death_while_the_wrapper_is_stopped_adds_no_line_to_stderr(self):
        # gwscli dies while the wrapper's shell is stopped, so the shell meets the death wherever it
        # stands when it runs again.
        write_stub(self.stub_dir, "gwscli", STUB_GWSCLI_LOG)
        report, pid_file = self.root / "stopped-report", self.root / "stopped-pid"
        self.addCleanup(self.clean_log_paths, report)
        proc = subprocess.Popen(
            [str(GWSCLI_WRAPPER), "version"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, cwd=self.root, start_new_session=True,
            env={**self.env, "STUB_LOG_REPORT": str(report), "STUB_PID_FILE": str(pid_file)},
        )
        self.addCleanup(lambda: proc.poll() is None and os.killpg(proc.pid, signal.SIGKILL))
        deadline = time.monotonic() + 10
        while not (pid_file.exists() and pid_file.read_text(encoding="utf-8").strip()):
            self.assertLess(time.monotonic(), deadline, "stub did not report its pid within 10 seconds")
            time.sleep(0.02)
        os.kill(proc.pid, signal.SIGSTOP)
        os.kill(int(pid_file.read_text(encoding="utf-8")), signal.SIGKILL)
        time.sleep(0.5)
        os.kill(proc.pid, signal.SIGCONT)
        out, err = proc.communicate(timeout=10)
        self.assertEqual(proc.returncode, -signal.SIGKILL, err)
        self.assertEqual(out, "gwscli-log: stdout\n")
        self.assertEqual(err, "gwscli-log: stderr\n")

    def test_an_exit_status_above_128_is_an_exit_not_a_signal(self):
        write_stub(self.stub_dir, "gwscli", STUB_GWSCLI_LOG)
        for exit_code in (130, 137):
            with self.subTest(exit_code=exit_code):
                report = self.root / f"exit-report-{exit_code}"
                self.addCleanup(self.clean_log_paths, report)
                result = self.run_gwscli({"STUB_LOG_REPORT": str(report), "STUB_EXIT": str(exit_code)},
                                         args=["version"])
                self.assertEqual(result.returncode, exit_code, result.stderr)
                self.assertEqual(result.stdout, "gwscli-log: stdout\n")
                self.assertEqual(result.stderr, "gwscli-log: stderr\n")

    def test_a_core_dumping_signal_adds_no_core_of_the_wrappers_own(self):
        # The stub drops its own core limit before SIGSEGV, and the wrapper starts with the hard
        # limit, so a core dump on the wrapper's status is the wrapper's own. When core_pattern
        # pipes the dump to a program, Linux dumps whatever the core limit is but 1 (fs/coredump.c)
        # and leaves that program to honour the limit, so the status cannot show it there.
        if resource.getrlimit(resource.RLIMIT_CORE)[1] == 0:
            self.skipTest("this host allows no core dumps")
        pattern = Path("/proc/sys/kernel/core_pattern")
        if pattern.exists() and pattern.read_text(encoding="utf-8").startswith("|"):
            self.skipTest("core_pattern pipes core dumps to a program, which applies the core limit itself")
        write_stub(self.stub_dir, "gwscli", STUB_GWSCLI_LOG)
        report = self.root / "core-report"
        self.addCleanup(self.clean_log_paths, report)
        proc = subprocess.Popen(
            ["/bin/sh", "-c", 'ulimit -c "$(ulimit -H -c)" && exec "$@"', "sh", str(GWSCLI_WRAPPER), "version"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=self.root,
            env={**self.env, "STUB_LOG_REPORT": str(report), "STUB_SELF_SIGNAL": "SEGV"}, start_new_session=True,
        )
        _, status = os.waitpid(proc.pid, 0)
        proc.returncode = os.waitstatus_to_exitcode(status)
        self.assertTrue(os.WIFSIGNALED(status), status)
        self.assertEqual(os.WTERMSIG(status), signal.SIGSEGV)
        self.assertFalse(os.WCOREDUMP(status), "the wrapper dumped a core of its own")

    def test_a_made_directory_that_fails_the_check_leaves_nothing(self):
        # A copy of the wrappers whose perl mkdir helper makes something the type or owner check
        # refuses, as a file system that reports another owner for a new directory would.
        faults = {
            "type": (re.compile(r'(\$mode eq "mkdir"\) \{.*?)mkdir\((\$\w+(?:\[0\])?), 0700\)', re.S),
                     lambda m: f'{m.group(1)}open(my $fh, ">", {m.group(2)})'),
            "owner": (re.compile(r"\$made\[4\] == \$>"), lambda m: "$made[4] == $> + 1"),
        }
        for name, (pattern, fault) in faults.items():
            with self.subTest(fault=name):
                copy_dir = self.root / f"faulty-{name}"
                copy_dir.mkdir()
                text, count = pattern.subn(fault, WRAPPER.read_text(encoding="utf-8"))
                self.assertEqual(count, 1, "fault point not found")
                (copy_dir / "gws").write_text(text, encoding="utf-8")
                (copy_dir / "gws").chmod(0o755)
                shutil.copy(GWSCLI_WRAPPER, copy_dir / "gwscli")
                tmpdir = self.root / f"faulty-tmp-{name}"
                tmpdir.mkdir()
                proc = subprocess.Popen(
                    [str(copy_dir / "gwscli"), "version"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, text=True, cwd=self.root, start_new_session=True,
                    env={**self.env, "TMPDIR": str(tmpdir)},
                )
                _, err = proc.communicate(timeout=30)
                left = [*tmpdir.iterdir(), *Path("/tmp").glob(f"gwscli.{proc.pid}.*")]
                for path in left:
                    shutil.rmtree(path) if path.is_dir() and not path.is_symlink() else path.unlink()
                self.assertEqual(left, [])
                self.assertEqual(proc.returncode, 1, err)
                self.assertIn("could not make a private directory for gwscli", err)

    def test_a_utility_call_under_a_tmpdir_the_wrapper_cannot_write_still_runs(self):
        # A tier command's call makes its marker directory in TMPDIR (run_tier_command), so it needs
        # one it can write; every other call runs under any TMPDIR.
        write_stub(self.stub_dir, "gwscli", STUB_GWSCLI_LOG)
        unwritable = self.root / "read-only-tmp"
        unwritable.mkdir(mode=0o500)
        self.addCleanup(unwritable.chmod, 0o700)
        for kind, tmpdir in (("missing", self.root / "no-such-tmp"), ("unwritable", unwritable)):
            for name, env, args in (("[]", {}, []), ("version", {}, ["version"]), ("help", {}, ["help"]),
                                    ("caller credential", {"GWS_ACCOUNT": "wren",
                                                           "GWS_WREN_READ_OAUTH": refreshable("caller")}, None)):
                with self.subTest(tmpdir=kind, call=name):
                    report = self.root / f"tmpdir-report-{kind}-{name}"
                    self.addCleanup(self.clean_log_paths, report)
                    result = self.run_gwscli({**env, "TMPDIR": str(tmpdir), "STUB_LOG_REPORT": str(report),
                                              "STUB_EXIT": "3"}, args=args)
                    self.assertEqual(result.returncode, 3, result.stderr)
                    self.assertEqual(result.stdout, "gwscli-log: stdout\n")
                    self.assertEqual(result.stderr, "gwscli-log: stderr\n")
                    paths = self.log_paths(report)
                    self.assertGreaterEqual(len(paths), 2, "stub did not report its log and link")
                    for path in paths:
                        self.assertFalse(os.path.lexists(path), f"log path remains: {path}")

    def test_gwscli_reads_nothing_from_the_callers_stdin(self):
        # A sensitive action prompts on stderr and reads its approval from stdin.
        for name, env, args in (("account", self.wren(), None), ("help", {}, ["--help"])):
            with self.subTest(name):
                result = self.run_gwscli(env, args=args, stdin="ALLOW_ONCE\n")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(fields(result.stdout)["STDIN"], "")
        # Control: the stub reads a stdin it is given.
        proc = subprocess.run([str(self.stub_dir / "gwscli")], input="ALLOW_ONCE\n", capture_output=True, text=True,
                              env=self.env, timeout=30)
        self.assertEqual(fields(proc.stdout)["STDIN"], "ALLOW_ONCE")

    def test_output_and_exit_status_pass_through(self):
        for exit_code in (0, 42):
            with self.subTest(exit_code=exit_code):
                result = self.run_gwscli(self.wren(STUB_EXIT=str(exit_code)))
                self.assertEqual(result.returncode, exit_code, result.stderr)
                self.assertEqual(fields(result.stdout)["GWSCLI_TOKEN"], TokenEndpoint.ACCESS_TOKEN)
                self.assertIn("gwscli-stub: done\n", result.stderr)

    def test_argument_with_spaces_survives_the_tier_command(self):
        result = self.run_gwscli(self.wren(), args=["drive", "search_files", "--query=name contains 'hello there'"])
        self.assert_ran_on_the_granted_token(result)
        self.assertIn("ARG=drive\nARG=search_files\nARG=--query=name contains 'hello there'\n", result.stdout)

    # bin/gws and an account held to gwscli

    def test_gws_refuses_an_account_held_to_gwscli_on_every_call(self):
        wren_dir = self.gws_root / "wren"
        cases = (
            ("drive call", {"GWS_ACCOUNT": "wren"}, ["drive", "files", "list"]),
            ("auth status", {"GWS_ACCOUNT": "wren"}, ["auth", "status"]),
            ("auth login", {"GWS_ACCOUNT": "wren"}, ["auth", "login"]),
            ("schema", {"GWS_ACCOUNT": "wren"}, ["schema", "drive.files.list"]),
            ("no subcommand", {"GWS_ACCOUNT": "wren"}, ["--help"]),
            ("caller token", {"GWS_ACCOUNT": "wren", "GOOGLE_WORKSPACE_CLI_TOKEN": "preset-token"}, ["drive", "files", "list"]),
            ("config dir", {"GOOGLE_WORKSPACE_CLI_CONFIG_DIR": str(wren_dir)}, ["drive", "files", "list"]),
            ("config dir with a slash", {"GOOGLE_WORKSPACE_CLI_CONFIG_DIR": f"{wren_dir}/"}, ["auth", "status"]),
        )
        for name, env, args in cases:
            with self.subTest(name):
                result = self.run_gws({"STUB_VALUE_GWS_WREN_READ_OAUTH": refreshable("wren-read"), **env}, args=args)
                self.assert_rejected_before_gws_or_secrets(
                    result, 1, "account wren is held to gwscli", '"cli": "gwscli"',
                    "Run the call with gwscli instead: GWS_ACCOUNT=wren gwscli <service> <tool>")
        # The refusal comes before bin/gws looks for real gws.
        (self.stub_dir / "gws").unlink()
        self.assert_rejected_before_gws_or_secrets(self.run_gws({"GWS_ACCOUNT": "wren"}), 1, "held to gwscli")
        self.assertEqual(self.endpoint.bodies, [])
        # bin/gwscli runs the same account.
        self.assert_ran_on_the_granted_token(self.run_gwscli(self.wren()))

    def test_gws_runs_an_account_without_the_key_or_with_cli_gws(self):
        env = {"GWS_ACCOUNT": "personal", "STUB_VALUE_GWS_PERSONAL_READ_OAUTH": credential("personal-read")}
        for name, personal in (("no key", ACCOUNTS["personal"]), ("cli gws", {**ACCOUNTS["personal"], "cli": "gws"})):
            with self.subTest(name):
                self.write_accounts({**ACCOUNTS, "personal": personal, "wren": WREN})
                result = self.run_gws(env)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('"id": "personal-read"', result.stdout)

    def test_gws_runs_a_store_outside_the_accounts_when_gws_account_names_a_held_one(self):
        # Minting a credential into a throwaway store: as in resolve_selection, the store wins
        # over an exported GWS_ACCOUNT, and gws runs on it with no credential injected.
        env = {"GWS_ACCOUNT": "wren", "GOOGLE_WORKSPACE_CLI_CONFIG_DIR": "/tmp/mint-store",
               "STUB_VALUE_GWS_WREN_READ_OAUTH": refreshable("wren-read")}
        for args in (["drive", "files", "list"], ["auth", "login"]):
            with self.subTest(args=args):
                result = self.run_gws(env, args=args)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(fields(result.stdout)["DIR"], "/tmp/mint-store")
                self.assertEqual(fields(result.stdout)["FILE"], "")
                self.assertIn(f"ARG={args[-1]}\n", result.stdout)
                self.assertNotIn("FETCHED=", result.stderr)
                self.assertNotIn("held to gwscli", result.stderr)

    def test_gws_lists_an_account_held_to_gwscli_as_such(self):
        result = self.run_gws()
        self.assert_fails(result, "no account selected",
                          "  wren: Held to gwscli\n      cli: gwscli: bin/gws refuses it; run it with gwscli\n")

    def test_an_invalid_cli_value_is_an_accounts_file_error(self):
        for value in ("gcloud", "", 1, None, ["gwscli"]):
            with self.subTest(value=value):
                self.write_accounts({"a": {"cli": value, "tiers": {"read": {"command": secrets_cmd("GWS_A_READ_OAUTH")}}}})
                for run in (self.run_gws, self.run_gwscli):
                    result = run({"GWS_ACCOUNT": "a", "STUB_VALUE_GWS_A_READ_OAUTH": "fixture-bearer-value"})
                    self.assert_rejected_before_gws_or_secrets(result, 1, 'account a: cli must be "gws" or "gwscli"')

    def test_invalid_json_keeps_its_error_for_a_held_account(self):
        self.write_accounts("{")
        result = self.run_gws({"GWS_ACCOUNT": "wren"})
        self.assert_rejected_before_gws_or_secrets(result, 1, "not valid JSON")
        self.assertNotIn("held to gwscli", result.stderr)

    def test_another_accounts_error_does_not_lift_the_hold(self):
        # The hold reads only the selected entry, so a broken entry elsewhere cannot open the
        # routes that run gws before the file is checked: a caller's token, gws schema.
        self.write_accounts({"wren": WREN, "b": {"tiers": {}}})
        for name, env, args in (
            ("drive call", {"GWS_ACCOUNT": "wren"}, ["drive", "files", "list"]),
            ("caller token", {"GWS_ACCOUNT": "wren", "GOOGLE_WORKSPACE_CLI_TOKEN": "preset-token"}, ["drive", "files", "list"]),
            ("schema", {"GWS_ACCOUNT": "wren"}, ["schema", "drive.files.list"]),
            ("config dir", {"GOOGLE_WORKSPACE_CLI_CONFIG_DIR": str(self.gws_root / "wren")}, ["drive", "files", "list"]),
        ):
            with self.subTest(name):
                result = self.run_gws({"STUB_VALUE_GWS_WREN_READ_OAUTH": refreshable("wren-read"), **env}, args=args)
                self.assert_rejected_before_gws_or_secrets(result, 1, "account wren is held to gwscli",
                                                           "GWS_ACCOUNT=wren gwscli <service> <tool>")

    # Errors

    def test_no_account_lists_every_account(self):
        self.assert_gwscli_refused(self.run_gwscli(), "no account selected", "personal: Personal Gmail",
                                   "wren: Held to gwscli", "GWS_TIER=send: gmail.send")

    def test_unknown_account_lists_accounts(self):
        self.assert_gwscli_refused(self.run_gwscli({"GWS_ACCOUNT": "nobody"}), "account 'nobody' is not in", "wren")

    def test_account_without_tiers_is_refused(self):
        self.assert_gwscli_refused(self.run_gwscli({"GWS_ACCOUNT": "plain@example.com"}),
                                   "account plain@example.com has no tiers", "one sign-in per OS user")

    def test_unknown_tier_lists_the_account_tiers(self):
        self.assert_gwscli_refused(self.run_gwscli(self.wren(GWS_TIER="admin")),
                                   "no tier 'admin'", "GWS_TIER=read", "GWS_TIER=send")

    def test_account_without_a_read_tier_needs_a_tier(self):
        self.assert_gwscli_refused(self.run_gwscli({"GWS_ACCOUNT": "sendonly"}), "no read tier", "GWS_TIER=send")
        result = self.run_gwscli({"GWS_ACCOUNT": "sendonly", "GWS_TIER": "send",
                                  "STUB_VALUE_GWS_SENDONLY_SEND_OAUTH": refreshable("sendonly")})
        self.assert_ran_on_the_granted_token(result)

    def test_a_config_dir_outside_the_accounts_is_refused(self):
        for env in ({"GOOGLE_WORKSPACE_CLI_CONFIG_DIR": "/tmp/some-store"},
                    {"GWS_ACCOUNT": "wren", "GOOGLE_WORKSPACE_CLI_CONFIG_DIR": "/tmp/some-store"}):
            with self.subTest(env=env):
                self.assert_gwscli_refused(self.run_gwscli(env), "runs only on an account listed", "/tmp/some-store")

    def test_a_credential_for_an_unselected_tier_is_refused(self):
        result = self.run_gwscli({"GWS_ACCOUNT": "wren", "GWS_WREN_SEND_OAUTH": refreshable("wren-send")})
        self.assert_gwscli_refused(result, "GWS_WREN_SEND_OAUTH is set", "GWS_WREN_READ_OAUTH")

    def test_tier_command_that_never_runs_gwscli_is_loud(self):
        for command, needle in ((["true"], "exited 0 without running gwscli"),
                                (["env"], "ran gwscli without setting GWS_A_READ_OAUTH"),
                                (["sh", "-c", "exit 7"], "failed (exit 7) before running gwscli")):
            with self.subTest(command=command):
                self.write_accounts({"a": {"tiers": {"read": {"command": command}}}})
                self.assert_gwscli_refused(self.run_gwscli({"GWS_ACCOUNT": "a"}), needle)

    def test_a_refused_token_exchange_names_the_cause(self):
        self.endpoint.status = 400
        self.endpoint.body = json.dumps({"error": "invalid_grant", "error_description": "Token has been expired or revoked.",
                                         "access_token": TokenEndpoint.ACCESS_TOKEN})
        result = self.run_gwscli(self.wren())
        self.assert_exchange_failed(result, "failed: HTTP 400 invalid_grant: Token has been expired or revoked.")
        self.assertEqual(len(self.endpoint.bodies), 1)

    def test_an_error_answer_that_is_not_json_names_its_status(self):
        self.endpoint.status = 503
        self.endpoint.body = f"<html>{TokenEndpoint.ACCESS_TOKEN}</html>"
        self.assert_exchange_failed(self.run_gwscli(self.wren()), "failed: HTTP 503\n")

    def test_an_unreachable_token_endpoint_is_loud(self):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            url = f"http://127.0.0.1:{listener.getsockname()[1]}/token"
        self.assert_exchange_failed(self.run_gwscli(self.wren(GWS_ACCOUNTS_TOKEN_URL=url)),
                                    f"could not reach {url} (curl exit ")

    def test_a_grant_without_an_access_token_is_loud(self):
        for body in ({"token_type": "Bearer", "expires_in": 3599}, {"access_token": ""}, {"access_token": "two words"}):
            with self.subTest(body=body):
                self.endpoint.body = json.dumps(body)
                self.assert_exchange_failed(self.run_gwscli(self.wren()), "answered HTTP 200 without an access_token")

    def test_a_json_credential_missing_a_field_is_refused_before_the_exchange(self):
        for field in ("refresh_token", "client_id", "client_secret"):
            for missing in ("absent", "empty"):
                with self.subTest(field=field, missing=missing):
                    value = json.loads(refreshable("wren-read"))
                    if missing == "absent":
                        del value[field]
                    else:
                        value[field] = ""
                    result = self.run_gwscli({"GWS_ACCOUNT": "wren", "STUB_VALUE_GWS_WREN_READ_OAUTH": json.dumps(value)})
                    self.assert_fails(result, f"GWS_WREN_READ_OAUTH is missing a non-empty {field}")
                    self.assertEqual(self.endpoint.bodies, [])
                    for secret in ("wren-read-refresh-token", "wren-read-client-secret"):
                        self.assertNotIn(secret, result.stderr)

    def test_invalid_tier_values_are_refused_without_echoing_them(self):
        for value in ("fixture bearer value", "fixture\nbearer\nvalue", "{not-json", "  \t ", "\n  {not-json",
                      '{"client_id": "x"} {"client_id": "y"}'):
            with self.subTest(value=value):
                result = self.run_gwscli({"GWS_ACCOUNT": "wren", "STUB_VALUE_GWS_WREN_READ_OAUTH": value})
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("gws-accounts: GWS_WREN_READ_OAUTH ", result.stderr)
                self.assertNotIn("ARG=", result.stdout)
                self.assertNotIn(value, result.stdout + result.stderr)
                self.assertEqual(self.endpoint.bodies, [])

    def test_a_token_url_off_this_host_is_refused_before_any_secret(self):
        for url in ("https://oauth2.example.com/token", "http://127.0.0.1:80@evil.example/token",
                    "http://localhost.evil.example:80/token", "http://127.0.0.1/token", "http://127.0.0.1:8080token"):
            with self.subTest(url=url):
                self.assert_gwscli_refused(self.run_gwscli(self.wren(GWS_ACCOUNTS_TOKEN_URL=url)),
                                           f"GWS_ACCOUNTS_TOKEN_URL={url} is not")

    def test_gwscli_auth_is_refused(self):
        for env in ({}, self.wren()):
            for args in (["auth", "login"], ["auth", "status"]):
                with self.subTest(env=env, args=args):
                    self.assert_gwscli_refused(self.run_gwscli(env, args=args), "does not run gwscli auth")

    def test_a_bad_service_name_is_refused_before_any_secret(self):
        for args in (["gm ail", "list_labels"], ["gmail\tlist_labels"], ["../gmail", "list_labels"]):
            with self.subTest(args=args):
                self.assert_gwscli_refused(self.run_gwscli(self.wren(), args=args), "is not a gwscli service name")

    def test_a_space_separated_flag_before_the_tool_is_refused(self):
        # gwscli would take the next word as the flag's value, so the service and tool it runs
        # are not the ones the wrapper reads: help or skills would skip the account, a wrong
        # service or tool would be counted.
        for args, flag in ((["--query", "help", "gmail", "search_threads"], "--query"),
                           (["--oauth_client_file", "skills", "auth", "setup"], "--oauth_client_file"),
                           (["gmail", "--query", "x", "search_threads"], "--query"),
                           (["gmail", "-q", "x", "search_threads"], "-q"),
                           (["drive", "-o", "out.txt", "download_file_content"], "-o")):
            with self.subTest(args=args):
                result = self.run_gwscli(self.wren(), args=args)
                self.assert_gwscli_refused(result, f"'{flag}' before the gwscli tool: write the flag's long name as "
                                                   "--flag=value, or put the flag after the tool.")
                self.assertNotIn(f"{flag}=value", result.stderr)
        self.assert_gwscli_refused(self.run_gwscli(self.wren(), args=["--", "gmail", "list_labels"]),
                                   "'--' cannot come before the gwscli tool")

    def test_an_empty_argument_before_the_tool_is_refused(self):
        # gwscli skips an empty word when it looks for the command, so it would run auth, or
        # another tool, than the wrapper reads.
        for args in (["", "auth", "status"], ["", "auth", "logout"], ["gmail", "", "search_threads"]):
            with self.subTest(args=args):
                self.assert_gwscli_refused(self.run_gwscli(self.wren(), args=args),
                                           "an empty argument before the gwscli tool: gwscli skips it")

    def test_a_joined_flag_or_help_before_the_tool_runs(self):
        today = pacific_today().isoformat()
        for args in (["gmail", "--pageSize=5", "search_threads"], ["--query=from:a", "gmail", "search_threads"],
                     ["gmail", "search_threads", "--query", "from:a"]):
            with self.subTest(args=args):
                result = self.run_gwscli(self.wren(), args=args)
                self.assert_ran_on_the_granted_token(result)
                self.assertIn("".join(f"ARG={arg}\n" for arg in args), result.stdout)
        self.assertEqual(self.requests_lines(), [f"{today}\tgmail\t30"])
        for args in (["gmail", "--help"], ["gmail", "-h"], ["--help", "gmail"]):
            with self.subTest(args=args):
                result = self.run_gwscli(self.wren(), args=args)
                self.assert_ran_on_the_granted_token(result)
                self.assertIn("FETCHED=GWS_WREN_READ_OAUTH", result.stderr)
                self.assertIn("".join(f"ARG={arg}\n" for arg in args), result.stdout)
        self.assertEqual(self.requests_lines(), [f"{today}\tgmail\t33"])

    def test_oauth_token_flag_is_refused(self):
        for args in (["gmail", "list_labels", "--oauth_token=caller-token"],
                     ["--oauth_token", "caller-token", "gmail", "list_labels"], ["--oauth_token=caller-token", "--help"]):
            with self.subTest(args=args):
                result = self.run_gwscli(self.wren(), args=args)
                self.assert_gwscli_refused(result, "--oauth_token would run the call on a token other than")
                self.assertNotIn("caller-token", result.stderr)

    def test_missing_real_gwscli_is_loud(self):
        (self.stub_dir / "gwscli").unlink()
        for args in (None, ["--help"]):
            with self.subTest(args=args):
                result = self.run_gwscli(self.wren(), args=args)
                self.assertEqual(result.returncode, 127, result.stderr)
                self.assertIn("gws-accounts: the real gwscli is not on PATH "
                              "(https://developers.google.com/workspace/guides/workspace-cli)", result.stderr)
                self.assertNotIn("FETCHED=", result.stderr)
                self.assertEqual(self.endpoint.bodies, [])
                self.assertFalse(self.requests_file.exists())

    def test_every_copy_of_the_wrapper_on_path_is_skipped(self):
        copy_dir = self.stub_dir.parent / "copy"
        copy_dir.mkdir()
        shutil.copy(GWSCLI_WRAPPER, copy_dir / "gwscli")
        result = self.run_gwscli(self.wren(PATH=f"{copy_dir}:{self.stub_dir}:/usr/bin:/bin"))
        self.assert_ran_on_the_granted_token(result)

    def test_runs_through_a_symlink_and_needs_bin_gws_beside_it(self):
        linked = self.stub_dir.parent / "linked"
        linked.mkdir()
        (linked / "gwscli").symlink_to(GWSCLI_WRAPPER)
        self.assert_ran_on_the_granted_token(self.run_gwscli(self.wren(), wrapper=linked / "gwscli"))
        alone = self.stub_dir.parent / "alone"
        alone.mkdir()
        shutil.copy(GWSCLI_WRAPPER, alone / "gwscli")
        result = self.run_gwscli(self.wren(), wrapper=alone / "gwscli")
        # The wrapper names the resolved path: on macOS the temporary directory is under /var,
        # a symlink to /private/var.
        self.assert_fails(result, f"gws-accounts: {alone.resolve() / 'gws'} is missing")
        self.assertNotIn("FETCHED=", result.stderr)
        self.assertEqual(len(self.endpoint.bodies), 1)

    # Request counts

    def requests_lines(self) -> list[str]:
        return self.requests_file.read_text(encoding="utf-8").splitlines()

    def test_each_call_adds_its_daily_request_cost(self):
        today = pacific_today().isoformat()
        for args in (["gmail", "list_labels"], ["gmail", "search_threads", "--query=from:a@example.com"],
                     ["gmail", "list_drafts"], ["drive", "search_files"]):
            with self.subTest(args=args):
                result = self.run_gwscli(self.wren(), args=args)
                self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.requests_lines(), [f"{today}\tgmail\t21", f"{today}\tdrive\t1"])
        self.assertEqual(stat.S_IMODE(self.requests_file.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.requests_file.parent.stat().st_mode), 0o700)
        self.assertEqual(self.counts({"GWS_ACCOUNT": "wren"}),
                         {"date": today, "accounts": {"wren": {"gmail": 21, "drive": 1}}})

    def test_count_of_another_date_needs_no_gwscli(self):
        (self.stub_dir / "gwscli").unlink()
        self.requests_file.parent.mkdir(mode=0o700)
        earlier = (pacific_today() - timedelta(days=30)).isoformat()
        self.requests_file.write_text(f"{earlier}\tgmail\t5\n{earlier}\tcalendar\t2\n", encoding="utf-8")
        self.assertEqual(self.counts({"GWS_ACCOUNT": "wren"}, earlier),
                         {"date": earlier, "accounts": {"wren": {"gmail": 5, "calendar": 2}}})
        self.assertEqual(self.counts({"GOOGLE_WORKSPACE_CLI_CONFIG_DIR": str(self.gws_root / "wren")}, "2000-01-01"),
                         {"date": "2000-01-01", "accounts": {"wren": {}}})

    def test_count_with_no_account_selected_prints_every_account(self):
        today = pacific_today().isoformat()
        self.assertEqual(self.run_gwscli(self.wren()).returncode, 0)
        result = self.run_gwscli(BARE_TOKEN_CALL, args=["drive", "search_files"])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.counts({}), {"date": today, "accounts": {
            "personal": {"drive": 1}, "work@example.com": {}, "sendonly": {}, "plain@example.com": {},
            "wren": {"gmail": 1}}})

    def test_count_keeps_account_names_that_start_with_a_dash(self):
        # jq would read such a name after --args as an option.
        today = pacific_today().isoformat()
        self.write_accounts({"-c": {}, "-work": {}, "wren": WREN})
        for account, line in (("-c", f"{today}\tgmail\t3\n"), ("-work", f"{today}\tdrive\t4\n"),
                              ("wren", f"{today}\tgmail\t5\n")):
            (self.gws_root / account).mkdir(mode=0o700)
            (self.gws_root / account / "gwscli-requests").write_text(line, encoding="utf-8")
        self.assertEqual(self.counts({}), {"date": today, "accounts": {
            "-c": {"gmail": 3}, "-work": {"drive": 4}, "wren": {"gmail": 5}}})
        self.assertEqual(self.counts({"GWS_ACCOUNT": "-c"}), {"date": today, "accounts": {"-c": {"gmail": 3}}})
        self.assertEqual(self.counts({"GWS_ACCOUNT": "-work"}), {"date": today, "accounts": {"-work": {"drive": 4}}})

    def test_a_call_drops_counts_older_than_the_kept_window(self):
        today = pacific_today()
        kept = (today - timedelta(days=30)).isoformat()
        dropped = (today - timedelta(days=90)).isoformat()
        self.requests_file.parent.mkdir(mode=0o700)
        self.requests_file.write_text(f"{dropped}\tdrive\t7\n{kept}\tgmail\t5\n", encoding="utf-8")
        result = self.run_gwscli(self.wren())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.requests_lines(), [f"{kept}\tgmail\t5", f"{today.isoformat()}\tgmail\t1"])

    def test_a_call_the_wrapper_refuses_adds_nothing(self):
        for name, env, args in (
            ("unknown tier", self.wren(GWS_TIER="admin"), None),
            ("invalid bare token", {"GWS_ACCOUNT": "wren", "STUB_VALUE_GWS_WREN_READ_OAUTH": "two words"}, None),
            ("oauth_token flag", self.wren(), ["gmail", "list_labels", "--oauth_token=x"]),
        ):
            with self.subTest(name):
                result = self.run_gwscli(env, args=args)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertFalse(self.requests_file.exists())
        self.endpoint.status = 400
        self.assertEqual(self.run_gwscli(self.wren()).returncode, 1)
        self.assertFalse(self.requests_file.exists())

    def test_a_count_that_cannot_be_written_stops_the_call(self):
        with self.subTest("unreadable count file"):
            self.requests_file.parent.mkdir(mode=0o700)
            self.requests_file.write_text("not a count\n", encoding="utf-8")
            result = self.run_gwscli(self.wren())
            self.assert_fails(result, f"{self.requests_file} line 1 is not DATE<TAB>PRODUCT<TAB>COUNT",
                              "could not add this call to the request count of account wren, so gwscli did not run")
            self.requests_file.unlink()
        with self.subTest("count file is a directory"):
            self.requests_file.mkdir()
            self.assert_fails(self.run_gwscli(self.wren()), "could not add this call to the request count")

    def test_count_refuses_a_bad_date_or_account(self):
        for args, needle in ((["2026-1-02"], "YYYY-MM-DD, got '2026-1-02'"), (["today"], "YYYY-MM-DD"),
                             (["2026-01-02", "extra"], "at most one argument")):
            with self.subTest(args=args):
                self.assert_fails(self.run_gwscli({"GWS_ACCOUNT": "wren"}, args=["--count", *args]), needle)
        self.assert_fails(self.run_gwscli({"GWS_ACCOUNT": "nobody"}, args=["--count"]), "account 'nobody' is not in")
        self.assert_fails(self.run_gwscli({"GOOGLE_WORKSPACE_CLI_CONFIG_DIR": "/tmp/some-store"}, args=["--count"]),
                          "runs only on an account listed")


if __name__ == "__main__":
    unittest.main()
