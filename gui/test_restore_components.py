import io
import json
import shlex
import stat
import unittest
from contextlib import ExitStack
from unittest.mock import Mock, MagicMock, patch

from gui.ui import app
from gui.ssh_client import SSHClient
from restore.restore_components import FILES, AVAILABLE


class RestoreSelection(unittest.TestCase):
    def test_dialog_blocks_mismatches_and_empty_selection(self):
        items = {"database": AVAILABLE, "extrabase": "File missing", "extracode": "Not in manifest"}
        with ExitStack() as stack:
            for name in ("__init__", "title", "resizable", "transient", "grab_set", "wait_window"):
                stack.enter_context(patch.object(app.tk.Toplevel, name, return_value=None))
            widgets = stack.enter_context(patch.object(app, "ttk"))
            for name in ("StringVar", "BooleanVar"):
                stack.enter_context(patch.object(app.tk, name, side_effect=lambda value: Mock(get=lambda: value)))
            checks = [Mock() for _ in range(4)]
            widgets.Checkbutton.side_effect = checks
            dialog = app.RestoreDialog(Mock(), "/site", "", items)
            self.assertTrue(dialog.components["database"].get())
            checks[0].state.assert_not_called()
            for i, key in enumerate(("extrabase", "extracode"), 1):
                self.assertFalse(dialog.components[key].get())
                checks[i].state.assert_called_once_with(["disabled"])
            dialog.components["database"].get = lambda: False
            dialog._selection_changed()
            dialog.run_button.configure.assert_called_with(state="disabled")

    def test_sftp_missing_extra(self):
        ssh = SSHClient("example", "user", "password")
        connection = MagicMock()
        sftp = connection.__enter__.return_value
        sftp.listdir_attr.return_value = [Mock(filename=n, st_mode=stat.S_IFREG)
                                          for n in ("manifest.json", "database.sql.gz")]
        sftp.open.return_value = io.BytesIO(json.dumps({"components": list(FILES.values())}).encode())
        with patch.object(ssh, "expand_path", return_value="/archive"), \
                patch.object(ssh, "_sftp", return_value=connection):
            folder, items = ssh.restore_inventory("/archive")
        self.assertEqual(folder, "/archive")
        self.assertEqual(items["database"], AVAILABLE)
        self.assertEqual(items["extrabase"], "File missing")
        self.assertEqual(len(items), 6)

    def test_single_component_command(self):
        window = Mock()
        window.config_data.remote_restore_script.return_value = "~/bin/moodle-restore.sh"
        window.after.side_effect = lambda delay, fn, *args: fn(*args)
        with patch.object(app, "RestoreDialog") as dialog, patch.object(app, "SSHClient") as ssh, \
                patch.object(app, "ensure_dependency", return_value=True), \
                patch.object(app, "messagebox"), patch.object(app.threading, "Thread") as thread:
            thread.side_effect = lambda target, daemon: Mock(start=target)
            ssh.return_value.exec_restore.return_value = 0
            for key in FILES:
                dialog.return_value.result = dict(
                    components=[key], login="user", password="secret", keep=True,
                    webroot="/site", dataroot="/data", extra_code="/app code", extra_data="/app data",
                    new_url="https://new.example/moodle",
                    extra_password="db-secret", moodle_password="db-secret")
                app.BackuperApp._restore_dialog(window, "test", "/backup/test", {key: AVAILABLE})
                command, values, _ = ssh.return_value.exec_restore.call_args.args
                args = shlex.split(shlex.split(command)[2])
                self.assertEqual(args[args.index("--components") + 1], key)
                self.assertIn("--keep-previous", args)
                self.assertNotIn("--only", args)
                self.assertNotIn("secret", command)
                self.assertEqual("--extra-code-path" in args, key == "extracode")
                self.assertEqual("--extra-data-path" in args, key == "extradata")
                self.assertEqual("--sslproxy" in args, key == "moodlecode")
                self.assertEqual("--reverseproxy" in args, key == "moodlecode")
                self.assertNotIn("--replace-with", args)
                if key in ("moodledata", "extracode", "extradata"):
                    self.assertFalse(any(values))
            window._on_restore_error.assert_not_called()

    def test_url_restore_retries_with_selected_proxy_and_warns_about_remaining_matches(self):
        window = Mock()
        window.config_data.remote_restore_script.return_value = "~/bin/moodle-restore.sh"
        window.after.side_effect = lambda delay, fn, *args: fn(*args)
        settings = [{"id": 13, "plugin": "", "name": "example", "count": 1, "safe": True}]
        commands = []

        def exec_restore(command, values, output, select):
            commands.append(shlex.split(shlex.split(command)[2]))
            if len(commands) == 1:
                output("@SHORTEN|choose")
                return 11
            if len(commands) == 2:
                output("@PROXY|choose")
                return 10
            if len(commands) == 3:
                output("@REVERSE|choose")
                return 12
            output('@URL_PAIR|["https://old.example","https://new.example/moodle"]')
            self.assertEqual(select(json.dumps(settings)), "13")
            output("@URL_REMAINING|2")
            return 0

        with patch.object(app, "RestoreDialog") as dialog, patch.object(app, "SSHClient") as ssh, \
                patch.object(app, "SslProxyDialog") as proxy_dialog, \
                patch.object(app, "UrlSettingsDialog") as settings_dialog, \
                patch.object(app, "ensure_dependency", return_value=True), \
                patch.object(app, "messagebox") as messages, patch.object(app.threading, "Thread") as thread:
            thread.side_effect = lambda target, daemon: Mock(start=target)
            ssh.return_value.exec_restore.side_effect = exec_restore
            dialog.return_value.result = dict(
                components=sorted(app.MOODLE_COMPONENTS), login="user", password="secret", keep=False,
                webroot="/site", dataroot="/data", new_url="https://new.example/moodle", reverseproxy="auto")
            messages.askyesno.return_value = True
            messages.askyesnocancel.return_value = False
            proxy_dialog.return_value.result = "tls"
            settings_dialog.return_value.result = "13"
            app.BackuperApp._restore_dialog(window, "test", "/backup/test", {})
            settings_dialog.assert_called_once_with(window, settings, ("https://old.example", "https://new.example/moodle"))
            self.assertIn("2 matching entries", messages.showwarning.call_args.args[1])

        self.assertEqual(len(commands), 4)
        for i, (args, sslproxy) in enumerate(zip(commands, ("auto", "auto", "tls", "tls"))):
            self.assertEqual(args[args.index("--sslproxy") + 1], sslproxy)
            self.assertEqual(args[args.index("--reverseproxy") + 1], "off" if i == 3 else "auto")
            self.assertEqual("--allow-shorten" in args, i > 0)
            self.assertEqual(args[args.index("--replace-with") + 1], "https://new.example/moodle")
            self.assertEqual(args[args.index("--url-settings") + 1], "gui")
            self.assertNotIn("--replace-url", args)
        window._on_restore_error.assert_not_called()

    def test_interactive_restore_keeps_stdin_open_until_settings_reply(self):
        ssh = SSHClient("example", "user", "password")
        connection = MagicMock()
        channel = connection.get_transport.return_value.open_session.return_value.__enter__.return_value
        choose = Mock(return_value="")
        output = Mock()

        def server_output():
            channel.shutdown_write.assert_not_called()
            yield b"@URL_SETTINGS|[]\n"
            choose.assert_called_once_with("[]")
            channel.sendall.assert_called_with(b"\n")
            channel.shutdown_write.assert_called_once_with()
            yield b"@URL_REMAINING|2\n"

        channel.makefile.return_value.__enter__.return_value = server_output()
        channel.recv_exit_status.return_value = 0
        with patch.object(ssh, "_ensure", return_value=connection):
            self.assertEqual(ssh.exec_restore("command", ["db", ""], output, choose), 0)
        self.assertEqual(channel.sendall.call_args_list[0].args, (b"db\0\0",))
        output.assert_called_once_with("@URL_REMAINING|2")
