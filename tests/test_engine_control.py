import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app_settings import AppSettings
from engine_control import EngineController, autostart_path, log_path


class EngineControlTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.repo = self.root / "phonon-dictation"
        self.repo.mkdir()
        (self.repo / "start.sh").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        (self.repo / "stop.sh").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        (self.repo / "start.sh").chmod(0o755)
        (self.repo / "stop.sh").chmod(0o755)
        self.environment = {"XDG_CACHE_HOME": str(self.root / "cache"),
                            "XDG_CONFIG_HOME": str(self.root / "config")}
        self.patch = mock.patch.dict(os.environ, self.environment)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.temporary.cleanup()

    def test_status_reads_the_same_pid_file_start_sh_uses(self):
        pid_file = self.root / "cache" / "phonon-dictation" / "engine.pid"
        pid_file.parent.mkdir(parents=True)
        pid_file.write_text(str(os.getpid()), encoding="utf-8")

        state = EngineController(self.repo).status()

        self.assertFalse(state.running)  # this test process is not dictate.py
        self.assertNotEqual(state.pid, os.getpid())

    def test_start_passes_the_ui_flags_and_python(self):
        controller = EngineController(self.repo, python="/opt/venv/bin/python")
        settings = AppSettings(tap_sec=0.6, pause_sec=1.3, insert="type", hud=False)

        with mock.patch("engine_control.subprocess.run") as run:
            run.return_value = mock.Mock(returncode=0, stdout="", stderr="")
            ok, message = controller.start(settings)

        self.assertTrue(ok)
        self.assertEqual(message, "engine started")
        command = run.call_args.args[0]
        self.assertEqual(command[:2], [str(self.repo / "start.sh"), "start"])
        self.assertIn("--no-hud", command)
        self.assertEqual(run.call_args.kwargs["env"]["PHONON_PYTHON"], "/opt/venv/bin/python")

    def test_start_refuses_while_running(self):
        controller = EngineController(self.repo)
        with mock.patch.object(controller, "status", return_value=mock.Mock(running=True)):
            with mock.patch("engine_control.subprocess.run") as run:
                ok, message = controller.start(AppSettings())

        self.assertTrue(ok)
        self.assertIn("already running", message)
        run.assert_not_called()

    def test_running_hotkey_reads_the_engine_command_line(self):
        controller = EngineController(self.repo)

        with mock.patch.object(controller, "running_argv", return_value=[
                "/usr/bin/python", "dictate.py", "--insert", "paste",
                "--hotkey", "alt+shift+d"]):
            self.assertEqual(controller.running_hotkey(), "Alt+Shift+D")

        with mock.patch.object(controller, "running_argv",
                               return_value=["/usr/bin/python", "dictate.py"]):
            self.assertEqual(controller.running_hotkey(), "Ctrl+Space")

        with mock.patch.object(controller, "running_argv", return_value=[]):
            self.assertEqual(controller.running_hotkey(), "")

    def test_restart_waits_for_the_old_engine_to_exit(self):
        controller = EngineController(self.repo)
        running = mock.Mock(running=True, pid=999999)
        stopped = mock.Mock(running=False, pid=None)

        with mock.patch.object(controller, "status",
                               side_effect=[running, running, stopped]):
            with mock.patch.object(controller, "_run", return_value=(True, "engine stopped")):
                with mock.patch.object(controller, "_wait_for_exit") as wait:
                    ok, message = controller.restart(AppSettings())

        self.assertTrue(ok, message)
        wait.assert_called_once_with(999999)

    def test_startup_error_reports_a_shortcut_that_could_not_be_grabbed(self):
        path = log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("loading phonon-2...\nready: hold F9 to dictate\n", encoding="utf-8")
        controller = EngineController(self.repo)
        self.assertEqual(controller.startup_error(), "")

        path.write_text(
            "loading phonon-2...\n"
            "\x1b[91mcannot grab F9: another app owns the shortcut\x1b[0m\n",
            encoding="utf-8",
        )
        self.assertEqual(controller.startup_error(),
                         "cannot grab F9: another app owns the shortcut")

    def test_autostart_file_runs_start_sh_with_flags(self):
        controller = EngineController(self.repo, python="/opt/venv/bin/python")

        path = controller.write_autostart(AppSettings(hud=False, device=1))

        self.assertEqual(path, autostart_path())
        content = path.read_text(encoding="utf-8")
        self.assertIn("Exec=env PHONON_PYTHON=/opt/venv/bin/python", content)
        self.assertIn(str(self.repo / "start.sh") + " start", content)
        self.assertIn("--no-hud", content)
        self.assertIn("--device 1", content)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)

        controller.remove_autostart()
        self.assertFalse(path.exists())

    def test_is_ready_waits_for_the_ready_line(self):
        path = log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        controller = EngineController(self.repo)
        path.write_text("loading phonon-2...\nphonon-2 ready in 46.6s\n", encoding="utf-8")
        self.assertFalse(controller.is_ready())

        path.write_text("phonon-2 ready in 46.6s\nready: hold Ctrl+Space to dictate\n", encoding="utf-8")
        self.assertTrue(controller.is_ready())

    def test_tail_log_returns_the_newest_lines(self):
        path = log_path()
        path.parent.mkdir(parents=True)
        path.write_text("one\ntwo\nthree\n", encoding="utf-8")

        self.assertEqual(EngineController(self.repo).tail_log(2), "two\nthree")
        path.unlink()
        self.assertEqual(EngineController(self.repo).tail_log(2), "")


if __name__ == "__main__":
    unittest.main()
