from pathlib import Path
from subprocess import CalledProcessError
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from ai_data import gemma_pilot


class GemmaPreflightTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.include = self.root / "include"
        self.platform_include = self.root / "platinclude"
        self.platform_include.mkdir()
        self.header = self.platform_include / "Python.h"
        self.enterContext(patch.object(gemma_pilot.sysconfig, "get_path", side_effect={
            "include": str(self.include), "platinclude": str(self.platform_include),
        }.get))

    def test_missing_python_header_stops_before_package_import(self):
        with patch.object(gemma_pilot, "import_module") as importer:
            with self.assertRaisesRegex(RuntimeError, "Python.h missing"):
                gemma_pilot.check_environment()
            importer.assert_not_called()

    def test_import_success_reports_processor_and_installed_pillow_version(self):
        self.header.touch()
        processor = type("Gemma4UnifiedProcessor", (), {})
        with (
            patch.object(gemma_pilot, "import_module",
                         return_value=SimpleNamespace(Gemma4UnifiedProcessor=processor)) as importer,
            patch.object(gemma_pilot, "version", side_effect=lambda package: f"mock-{package}"),
        ):
            result = gemma_pilot.check_environment()
        self.assertEqual(result["python_header"], str(self.header))
        self.assertEqual(result["processor"], "Gemma4UnifiedProcessor")
        self.assertEqual(result["packages"]["Pillow"], "mock-Pillow")
        importer.assert_any_call("PIL.Image")
        importer.assert_any_call("torchvision")

    def test_missing_vision_dependency_identifies_failing_import(self):
        self.header.touch()
        for package in ("PIL.Image", "torchvision"):
            with self.subTest(package=package):
                def import_package(name):
                    if name == package:
                        raise ImportError("synthetic missing module")
                    return SimpleNamespace()

                with patch.object(gemma_pilot, "import_module", side_effect=import_package):
                    with self.assertRaisesRegex(RuntimeError, f"Cannot import {package}"):
                        gemma_pilot.check_environment()

    def test_processor_must_be_importable_not_just_transformers(self):
        self.header.touch()
        with patch.object(gemma_pilot, "import_module", return_value=SimpleNamespace()):
            with self.assertRaisesRegex(RuntimeError, "Gemma4UnifiedProcessor import failed"):
                gemma_pilot.check_environment()

    def test_triton_uses_current_visible_device(self):
        active = Mock()
        active.get_current_device.return_value = 0
        with patch.object(gemma_pilot, "import_module",
                          return_value=SimpleNamespace(driver=SimpleNamespace(active=active))):
            gemma_pilot.check_triton_driver()
        active.utils.get_device_properties.assert_called_once_with(0)

    def test_triton_compiler_failure_is_reported(self):
        active = Mock()
        active.get_current_device.side_effect = CalledProcessError(1, ["synthetic-compiler"])
        with patch.object(gemma_pilot, "import_module",
                          return_value=SimpleNamespace(driver=SimpleNamespace(active=active))):
            with self.assertRaisesRegex(RuntimeError, "Triton NVIDIA driver build or initialization failed"):
                gemma_pilot.check_triton_driver()
        active.utils.get_device_properties.assert_not_called()
