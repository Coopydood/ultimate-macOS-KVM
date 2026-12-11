import ast
import io
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
CHECKS = (
    ("scripts/extras/kvm-check.py", 1, 2, -1),
    ("scripts/extras/vfio-check.py", 1, 2, -1),
    ("scripts/sysprofiler.py", 2, 1, 0),
)


class LibvirtDaemonCheckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scripts = {path: ast.parse((ROOT / path).read_bytes(), filename=path)
                       for path, *_ in CHECKS}

    def check_daemon(self, active=None, enabled=None, systemctl_available=True,
                     processes="", expected="inactive"):
        def run(args, **kwargs):
            if args[0] == "systemctl":
                if not systemctl_available:
                    raise FileNotFoundError("systemctl")
                output = "\n\n".join(
                    "ActiveState=" + ("active" if unit == active else "inactive")
                    + "\nUnitFileState=" + ("enabled" if unit == enabled else "disabled")
                    for unit in args[3:]
                )
            elif args[0] == "ps":
                output = processes
            else:
                self.fail(f"Unexpected daemon probe: {args}")
            return subprocess.CompletedProcess(args, 0, stdout=output)

        def legacy_status(command):
            self.assertEqual(command, "systemctl status libvirtd")
            if active == "libvirtd.service":
                return io.StringIO("Active: active (running)")
            if enabled == "libvirtd.service":
                return io.StringIO("Loaded: loaded (enabled)")
            return io.StringIO("")

        for path, running, configured, inactive in CHECKS:
            with self.subTest(script=path, active=active, enabled=enabled):
                tree = self.scripts[path]
                # Run the real check without the surrounding interactive script.
                index = next(i for i, node in enumerate(tree.body)
                             if isinstance(node, ast.If)
                             and any(isinstance(child, ast.Name)
                                     and child.id == "vfcLibvirtd"
                                     and isinstance(child.ctx, ast.Store)
                                     for child in ast.walk(node)))
                setup = [node for node in tree.body[index - 2:index]
                         if isinstance(node, ast.Assign)]
                imports = [node for node in tree.body if isinstance(node, ast.ImportFrom)
                           and node.module == "libvirt_daemon"]
                check = ast.Module(body=imports + setup + [tree.body[index]], type_ignores=[])
                scope = {"os": os, "vfcScore": 0}
                with patch.object(sys, "path", [str(ROOT / "resources/python"), *sys.path]), \
                        patch.object(subprocess, "run", side_effect=run), \
                        patch.object(os, "popen", side_effect=legacy_status):
                    exec(compile(check, path, "exec"), scope)
                self.assertEqual(scope["vfcLibvirtd"],
                                 {"active": running, "enabled": configured, "inactive": inactive}[expected])

    def test_monolithic_service_running(self):
        self.check_daemon(active="libvirtd.service", expected="active")

    def test_modular_service_running(self):
        self.check_daemon(active="virtqemud.service", expected="active")

    def test_socket_activation_without_running_service(self):
        for unit in ("libvirtd.socket", "virtqemud.socket"):
            self.check_daemon(active=unit, expected="active")

    def test_enabled_but_inactive_is_reported_separately(self):
        self.check_daemon(enabled="libvirtd.service", expected="enabled")

    def test_no_active_daemon(self):
        self.check_daemon()

    def test_daemon_running_without_systemctl(self):
        self.check_daemon(systemctl_available=False, processes="sshd\nlibvirtd\n",
                          expected="active")

    def test_no_daemon_without_systemctl(self):
        self.check_daemon(systemctl_available=False, processes="sshd\nvirtqemud-helper\n")
