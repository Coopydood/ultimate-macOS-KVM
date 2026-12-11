from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import os
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import warnings


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/extras/xml-convert.py"
VIRSH = ["virsh", "-c", "qemu:///system", "define", "domain.xml"]
PERMISSION_ERROR = "error: Failed to connect socket: Permission denied"


class XmlConvertImportTests(unittest.TestCase):
    def run_import(self, mode, direct, elevated=(0, ""), sudo_available=True):
        calls = []
        stdout, stderr = StringIO(), StringIO()

        def define(args, **kwargs):
            calls.append(args)
            code, error = elevated if args[0] == "sudo" else direct
            if error and kwargs.get("stderr") != subprocess.PIPE:
                print(error, file=sys.stderr)
            return subprocess.CompletedProcess(args, code, stderr=error)

        def shell(command):
            args = shlex.split(command)
            if args[0] == "cp":
                shutil.copyfile(*args[1:])
                return 0
            if args[:2] == ["sudo", "virsh"]:
                return define(args).returncode << 8
            self.fail(f"Unexpected shell command: {command}")

        with tempfile.TemporaryDirectory() as tmp:
            previous = Path.cwd()
            os.chdir(tmp)
            try:
                Path(".version").write_text("0.14.1")
                Path("domain.xml").write_text("<domain/>")
                if mode == "--convert":
                    Path("domain.sh").write_text("# APC-RUN")
                    Path("domain.xml").unlink()
                    Path("resources/ovmf").mkdir(parents=True)
                    Path("ovmf").mkdir()
                    shutil.copyfile(ROOT / "resources/baseDomain", "resources/baseDomain")
                    Path("resources/ovmf/OVMF_VARS.fd").write_text("new vars")
                    Path("ovmf/OVMF_VARS.fd").write_text("original vars")
                    blobs = Path("blobs/user")
                    blobs.mkdir(parents=True)
                    for key, value in {
                        "TARGET_OS": "26", "TARGET_OS_NAME": "Tahoe", "ALLOCATED_RAM": "4G",
                        "CPU_CORES": "2", "CPU_THREADS": "1", "CPU_MODEL": "Haswell-noTSX",
                        "CPU_FEATURE_ARGS": "check", "NETWORK_DEVICE": "virtio-net",
                        "MAC_ADDRESS": "00:16:cb:00:21:09", "BOOT_FILE": "-2",
                        "HDD_TYPE": "SSD", "HDD_PATH": "$VM_PATH/HDD.qcow2",
                    }.items():
                        (blobs / f"USR_{key}.apb").write_text(value)
                argv = [str(SCRIPT), mode, "domain.sh" if mode == "--convert" else "domain.xml"]
                if mode == "--convert":
                    argv.append("--quiet")
                with patch.object(sys, "argv", argv), \
                        patch.object(sys, "path", [str(ROOT / "resources/python"), *sys.path]), \
                        patch("builtins.input", return_value="1"), patch.object(time, "sleep"), \
                        patch.object(os, "system", side_effect=shell), \
                        patch.object(os, "geteuid", return_value=1000), \
                        patch.object(shutil, "which", return_value="/usr/bin/sudo" if sudo_available else None), \
                        patch.object(subprocess, "run", side_effect=define), \
                        redirect_stdout(stdout), redirect_stderr(stderr), warnings.catch_warnings():
                    warnings.simplefilter("ignore", ResourceWarning)
                    try:
                        runpy.run_path(str(SCRIPT), run_name="__main__")
                    except SystemExit as exc:
                        exit_code = exc.code
                    else:
                        exit_code = 0
                if mode == "--convert":
                    expected = "original vars" if exit_code else "new vars"
                    self.assertEqual(Path("ovmf/OVMF_VARS.fd").read_text(), expected)
            finally:
                os.chdir(previous)

        return exit_code, calls, stdout.getvalue(), stderr.getvalue()

    def test_import_defines_domain_without_sudo(self):
        for mode in ("--import", "--convert"):
            with self.subTest(mode=mode):
                code, calls, stdout, _ = self.run_import(mode, (0, ""))
                self.assertEqual(calls, [VIRSH])
                self.assertEqual(code, 0)
                self.assertIn("XML domain has been defined", stdout)

    def test_permission_denied_retries_with_sudo(self):
        code, calls, stdout, _ = self.run_import("--import", (1, PERMISSION_ERROR))
        self.assertEqual(calls, [VIRSH, ["sudo", *VIRSH]])
        self.assertEqual(code, 0)
        self.assertIn("XML domain has been defined", stdout)

    def test_permission_denied_without_sudo_reports_failure(self):
        code, calls, stdout, stderr = self.run_import("--import", (1, PERMISSION_ERROR),
                                                      sudo_available=False)
        self.assertEqual(calls, [VIRSH])
        self.assertEqual(code, 1)
        self.assertNotIn("XML domain has been defined", stdout)
        self.assertIn(PERMISSION_ERROR, stderr)

    def test_virsh_failure_is_not_reported_as_success(self):
        for mode in ("--import", "--convert"):
            with self.subTest(mode=mode):
                code, calls, stdout, stderr = self.run_import(mode, (7, "error: invalid domain XML"),
                                                              elevated=(7, "error: invalid domain XML"))
                self.assertNotIn("XML domain has been defined", stdout)
                self.assertEqual(calls, [VIRSH])
                self.assertEqual(code, 7)
                self.assertIn("error: invalid domain XML", stderr)

    def test_failed_sudo_retry_reports_failure(self):
        code, calls, stdout, stderr = self.run_import("--import", (1, PERMISSION_ERROR),
                                                      elevated=(2, "sudo: authentication failed"))
        self.assertEqual(calls, [VIRSH, ["sudo", *VIRSH]])
        self.assertEqual(code, 2)
        self.assertNotIn("XML domain has been defined", stdout)
        self.assertIn("sudo: authentication failed", stderr)
