import base64
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from netdash import saved_login
from netdash.adapters import load_adapter
from tests.test_openwrt_probe import SESSION, reply

CONFIG = {"adapter": "openwrt", "host": "https://router.test"}
LOGIN = [0, {"ubus_rpc_session": SESSION}]
REJECTED = [6]
USERNAME_PROMPT = "OpenWrt username: "


def isolate(test):
    """No network, no real login file. The username typed is "monitor"
    and the answer to the offer to save is test.answer."""
    folder = tempfile.TemporaryDirectory()
    test.addCleanup(folder.cleanup)
    test.login_file = Path(folder.name) / "settings" / "env"
    test.answer = ""

    def typed(prompt):
        if prompt == USERNAME_PROMPT:
            return "monitor"
        if isinstance(test.answer, Exception):
            raise test.answer
        return test.answer

    started = {}
    for name, patcher in (("transport", patch("http.client.HTTPSConnection")),
                          ("path", patch.object(saved_login, "DEFAULT_PATH", test.login_file)),
                          ("print", patch("builtins.print")),
                          ("input", patch("builtins.input", side_effect=typed))):
        started[name] = patcher.start()
        test.addCleanup(patcher.stop)
    test.connection, test.input = started["transport"].return_value, started["input"]


class SavedLoginTest(unittest.TestCase):
    def setUp(self):
        isolate(self)

    def start(self, login, answer="", **config):
        """Start the app once. Returns the login in use, and what was
        asked for: "username", "password" and "save"."""
        self.connection.getresponse = Mock(side_effect=[
            result if isinstance(result, Exception) else reply(result) for result in login])
        self.answer = answer
        self.input.reset_mock()
        with patch("getpass.getpass", return_value="typed-password") as password_prompt:
            adapter = load_adapter(dict(CONFIG, **config))
        asked = ["username" if call.args[0] == USERNAME_PROMPT else "save"
                 for call in self.input.call_args_list]
        return (adapter.username, adapter.password), sorted(
            asked + ["password"] * password_prompt.call_count)

    def write(self, text):
        self.login_file.parent.mkdir(exist_ok=True)
        self.login_file.write_text(text, encoding="utf-8")

    def saved(self):
        username, password = saved_login.load(self.login_file)
        return {"username": username, "password": password}

    def test_an_accepted_offer_saves_the_login_for_the_next_start(self):
        login = ("monitor", "typed-password")
        self.assertEqual(self.start([LOGIN], "y"), (login, ["password", "save", "username"]))
        self.assertEqual(self.saved(), {"username": "monitor", "password": "typed-password"})
        if os.name != "nt":
            self.assertEqual(self.login_file.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.start([LOGIN]), (login, []))
        sent = json.loads(self.connection.request.call_args.args[2])["params"][3]
        self.assertEqual(sent, {"username": "monitor", "password": "typed-password"})

    def test_a_file_with_only_a_password_asks_for_the_username_and_keeps_the_password(self):
        self.write('{"password": "saved-password"}')
        self.assertEqual(self.start([LOGIN], "y"),
                         (("monitor", "saved-password"), ["save", "username"]))
        self.assertEqual(self.saved(), {"username": "monitor", "password": "saved-password"})

    @unittest.skipUnless(sys.platform == "win32", "Windows encrypts the login")
    def test_windows_stores_nothing_readable(self):
        self.start([LOGIN], "y")
        text = self.login_file.read_text(encoding="utf-8")
        self.assertEqual(list(json.loads(text)), ["encrypted"])
        for private in ("monitor", "typed-password", "username", "password"):
            self.assertNotIn(private, text)
            self.assertNotIn(private.encode(), base64.b64decode(json.loads(text)["encrypted"]))

    @unittest.skipUnless(sys.platform == "win32", "Windows encrypts the login")
    def test_windows_encrypts_a_login_saved_as_plain_text(self):
        for text, asked in (('{"username": "saved", "password": "p\u0103ss"}', []),
                            ('{"password": "p\u0103ss"}', ["save", "username"])):
            self.write(text)
            login, questions = self.start([LOGIN])  # the offer to save is declined
            self.assertEqual((login[1], questions), ("p\u0103ss", asked))
            self.assertEqual(list(json.loads(self.login_file.read_text(encoding="utf-8"))),
                             ["encrypted"])
            self.assertEqual(self.saved()["password"], "p\u0103ss")

    @unittest.skipUnless(sys.platform == "win32", "Windows encrypts the login")
    def test_a_failed_encryption_never_falls_back_to_plain_text(self):
        with patch.object(saved_login, "_dpapi", side_effect=OSError):
            self.start([LOGIN], "y")
            self.assertFalse(self.login_file.exists())

    def test_a_login_that_cannot_be_decrypted_counts_as_not_found(self):
        for value in ("", "bm90IGEgbG9naW4=", "not base64!", 5):
            self.write(json.dumps({"encrypted": value}))
            self.assertEqual(self.start([LOGIN])[1], ["password", "save", "username"])

    def test_a_declined_or_unanswered_offer_saves_nothing(self):
        for answer in ("", "n", "what", EOFError()):
            self.start([LOGIN], answer)
            self.assertFalse(self.login_file.exists())

    def test_a_login_that_did_not_work_is_not_offered_for_saving(self):
        for result in (REJECTED, TimeoutError()):
            self.assertEqual(self.start([result], "y"),
                             (("monitor", "typed-password"), ["password", "username"]))
            self.assertFalse(self.login_file.exists())

    def test_a_rejected_saved_login_is_asked_for_again_and_replaced(self):
        for text in ('{"username": "old", "password": "old"}', '{"password": "old"}'):
            self.write(text)
            login, _ = self.start([REJECTED, LOGIN], "yes")
            self.assertEqual(login, ("monitor", "typed-password"))
            self.assertEqual(self.saved(), {"username": "monitor", "password": "typed-password"})

    def test_an_unreachable_router_does_not_discard_the_saved_login(self):
        self.write('{"username": "saved", "password": "good"}')
        self.assertEqual(self.start([TimeoutError()]), (("saved", "good"), []))
        self.assertEqual(self.saved(), {"username": "saved", "password": "good"})

    def test_an_unusable_file_counts_as_not_found(self):
        for text in ("", "not json", "[]", "{}", '{"username": "alone"}',
                     '{"username": "u", "password": ""}', '{"username": "u", "password": 5}'):
            self.write(text)
            self.assertEqual(self.start([LOGIN])[1], ["password", "save", "username"])

    def test_a_file_that_cannot_be_written_does_not_stop_the_app(self):
        self.login_file.parent.write_text("in the way", encoding="utf-8")
        self.assertEqual(self.start([LOGIN], "y")[0], ("monitor", "typed-password"))

    def test_config_chooses_the_file_and_may_use_a_variable(self):
        folder = self.login_file.parent.parent / "elsewhere"
        variable = "%FIXTURE%" if os.name == "nt" else "$FIXTURE"
        with patch.dict(os.environ, FIXTURE=str(folder)):
            for name, path in (("one", str(folder / "one")), ("two", variable + "/two")):
                self.start([LOGIN], "y", env_file=path)
                self.assertTrue((folder / name).is_file())
                self.assertEqual(self.start([LOGIN], env_file=path)[1], [])
        self.assertFalse(self.login_file.exists())

    def test_an_unusable_env_file_setting_is_rejected(self):
        for value in ("", 5, "relative/env"):
            with self.assertRaisesRegex(SystemExit, "env_file"):
                self.start([LOGIN], env_file=value)
