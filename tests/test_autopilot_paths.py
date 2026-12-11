import ast
from datetime import datetime
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
import unittest


ROOT = Path(__file__).resolve().parents[1]
AUTOPILOT = ROOT / "scripts" / "autopilot.py"


class AutoPilotPathTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name) / "repo with spaces"
        self.repo.mkdir()
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.repo)
        self.scope = {
            "os": os,
            "shlex": shlex,
            "subprocess": subprocess,
            "datetime": datetime,
            "time": SimpleNamespace(sleep=lambda _: None, time=lambda: 0),
            "repoDir": str(self.repo),
            "nrsDir": str(self.repo),
            "cpydLog": lambda *_: None,
            "progressUpdate": lambda _: None,
            "refreshStatusGUI": lambda: None,
            "throwError": self.fail_stage,
        }

    def fail_stage(self):
        raise RuntimeError(self.scope["errorMessage"])

    def run_stage(self, name, **settings):
        # The stages are nested inside the interactive wizard, which runs on import.
        tree = ast.parse(AUTOPILOT.read_bytes())
        stage = next(node for node in ast.walk(tree)
                     if isinstance(node, ast.FunctionDef) and node.name == name)
        self.scope.update(settings)
        exec(compile(ast.Module(body=[stage], type_ignores=[]), str(AUTOPILOT), "exec"),
             self.scope)
        self.scope[name]()

    def write_fixture(self, path, contents):
        path = self.repo / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(contents)
        return path

    def test_prepare_copies_config_opencore_and_firmware(self):
        fixtures = {
            "resources/baseConfig": "config",
            "resources/oc_store/compat_new/OpenCore.qcow2": "OpenCore",
            "resources/ovmf/OVMF_CODE.fd": "firmware",
            "resources/ovmf/OVMF_VARS.fd": "default vars",
            "resources/ovmf/OVMF_VARS_1920x1080.fd": "selected vars",
        }
        for path, contents in fixtures.items():
            self.write_fixture(path, contents)
        (self.repo / "boot").mkdir()
        (self.repo / "ovmf" / "user_store").mkdir(parents=True)

        self.run_stage("apcPrepare", USR_TARGET_OS=2600, USR_SCREEN_RES="1920x1080")

        for path, contents in {
            "resources/config.sh": "config",
            "boot/OpenCore.qcow2": "OpenCore",
            "ovmf/OVMF_CODE.fd": "firmware",
            "ovmf/OVMF_VARS.fd": "selected vars",
            "ovmf/user_store/OVMF_VARS.fd": "selected vars",
        }.items():
            with self.subTest(path=path):
                self.assertEqual((self.repo / path).read_text(), contents)

    def test_local_recovery_path_can_contain_spaces(self):
        source = self.write_fixture("recovery images/macOS recovery.img", "recovery")
        self.run_stage("apcLocalCopy", USR_BOOT_FILE=str(source))
        self.assertEqual((self.repo / "BaseSystem.img").read_text(), "recovery")

    def test_missing_local_recovery_keeps_existing_error(self):
        missing = self.repo / "recovery images" / "missing.img"
        with self.assertRaisesRegex(RuntimeError, "The local recovery image could not be found"):
            self.run_stage("apcLocalCopy", USR_BOOT_FILE=str(missing))

    def test_apply_preferences_and_set_permissions_for_config_with_spaces(self):
        template = self.write_fixture("resources/config.sh", "#    THIS CONFIG FILE SHOULD NOT BE EDITED BY THE USER!    #")
        cfg = self.repo / "my boot.sh"
        self.run_stage("apcApplyPrefs", USR_CFG=cfg.name, USR_NAME="macOS")
        self.run_stage("apcFixPerms", USR_CFG=cfg.name)
        self.assertFalse(template.exists())
        self.assertIn("THIS FILE WAS GENERATED USING AUTOPILOT", cfg.read_text())
        self.assertTrue(os.access(cfg, os.X_OK))

    def test_xml_conversion_in_repo_and_config_with_spaces(self):
        for relative in ("scripts/extras/xml-convert.py", "resources/baseDomain",
                         "resources/python/cpydColours.py", ".version"):
            dest = self.repo / relative
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / relative, dest)
        cfg = self.write_fixture("my boot.sh", "# APC-RUN")
        (self.repo / "blobs" / "user").mkdir(parents=True)
        for key, value in {
            "TARGET_OS": "26", "TARGET_OS_NAME": "Tahoe", "ALLOCATED_RAM": "4G",
            "CPU_CORES": "2", "CPU_THREADS": "1", "CPU_MODEL": "Haswell-noTSX",
            "CPU_FEATURE_ARGS": "check", "NETWORK_DEVICE": "virtio-net",
            "MAC_ADDRESS": "00:16:cb:00:21:09", "BOOT_FILE": "-2",
            "HDD_TYPE": "SSD", "HDD_PATH": "$VM_PATH/HDD.qcow2",
        }.items():
            self.write_fixture(f"blobs/USR_{key}.apb", value)

        xml = cfg.with_suffix(".xml")
        self.run_stage("apcGenXML", USR_CREATE_XML="True", USR_CFG=cfg.name,
                       USR_CFG_XML=xml.name)
        self.assertIn(str(self.repo / "HDD.qcow2"), xml.read_text())
