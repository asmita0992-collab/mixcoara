import tempfile
import threading
import time
import unittest
from pathlib import Path

from mixcoara_inbox import InboxMonitor


class InboxMonitorTests(unittest.TestCase):
    def test_activity_restarts_the_full_quiet_period(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            inbox = Path(temp_dir)
            source = inbox / "documento.txt"
            source.write_text("primera parte", encoding="utf-8")
            imported = threading.Event()
            calls = []

            def import_file(path):
                calls.append(path.read_text(encoding="utf-8"))
                imported.set()
                return True

            monitor = InboxMonitor(
                inbox,
                import_file,
                quiet_seconds=0.3,
                poll_seconds=0.01,
            )
            monitor.start()
            try:
                time.sleep(0.2)
                source.write_text("archivo completo", encoding="utf-8")
                time.sleep(0.2)
                self.assertFalse(imported.is_set())
                self.assertTrue(imported.wait(0.3))
                self.assertEqual(calls, ["archivo completo"])
                deadline = time.monotonic() + 1
                while source.exists() and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertFalse(source.exists())
            finally:
                monitor.stop(1)

    def test_failed_import_keeps_original(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            inbox = Path(temp_dir)
            source = inbox / "documento.txt"
            source.write_text("contenido", encoding="utf-8")
            attempted = threading.Event()
            errors = []

            def import_file(_path):
                attempted.set()
                return False

            monitor = InboxMonitor(
                inbox,
                import_file,
                quiet_seconds=0.05,
                poll_seconds=0.01,
                on_error=lambda path, error: errors.append((path, str(error))),
            )
            monitor.start()
            try:
                self.assertTrue(attempted.wait(1))
                self.assertTrue(source.is_file())
                self.assertTrue(errors)
            finally:
                monitor.stop(1)

    def test_changed_source_is_not_deleted_after_import(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            inbox = Path(temp_dir)
            source = inbox / "documento.txt"
            source.write_text("contenido inicial", encoding="utf-8")
            attempted = threading.Event()
            errors = []

            def import_file(path):
                path.write_text("contenido nuevo", encoding="utf-8")
                attempted.set()
                return True

            monitor = InboxMonitor(
                inbox,
                import_file,
                quiet_seconds=0.05,
                poll_seconds=0.01,
                on_error=lambda path, error: errors.append((path, str(error))),
            )
            monitor.start()
            try:
                self.assertTrue(attempted.wait(1))
                deadline = time.monotonic() + 1
                while not errors and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertTrue(source.is_file())
                self.assertEqual(source.read_text(encoding="utf-8"), "contenido nuevo")
                self.assertTrue(errors)
            finally:
                monitor.stop(1)

    def test_folder_import_waits_for_nested_changes_and_preserves_structure(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            inbox = Path(temp_dir)
            source = inbox / "Carpeta"
            nested = source / "Subcarpeta" / "documento.txt"
            nested.parent.mkdir(parents=True)
            nested.write_text("primera parte", encoding="utf-8")
            imported = threading.Event()
            captured = []

            def import_entry(path):
                captured.extend(
                    (item.relative_to(path).as_posix(), item.read_text(encoding="utf-8"))
                    for item in path.rglob("*")
                    if item.is_file()
                )
                imported.set()
                return True

            monitor = InboxMonitor(
                inbox,
                import_entry,
                quiet_seconds=0.3,
                poll_seconds=0.01,
            )
            monitor.start()
            try:
                time.sleep(0.2)
                nested.write_text("archivo completo", encoding="utf-8")
                time.sleep(0.2)
                self.assertFalse(imported.is_set())
                self.assertTrue(imported.wait(0.3))
                self.assertEqual(
                    captured,
                    [("Subcarpeta/documento.txt", "archivo completo")],
                )
                deadline = time.monotonic() + 1
                while source.exists() and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertFalse(source.exists())
            finally:
                monitor.stop(1)

    def test_changed_folder_is_not_deleted_after_import(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            inbox = Path(temp_dir)
            source = inbox / "Carpeta"
            source.mkdir()
            nested = source / "documento.txt"
            nested.write_text("contenido inicial", encoding="utf-8")
            attempted = threading.Event()
            errors = []

            def import_entry(_path):
                nested.write_text("contenido nuevo", encoding="utf-8")
                attempted.set()
                return True

            monitor = InboxMonitor(
                inbox,
                import_entry,
                quiet_seconds=0.05,
                poll_seconds=0.01,
                on_error=lambda path, error: errors.append((path, str(error))),
            )
            monitor.start()
            try:
                self.assertTrue(attempted.wait(1))
                deadline = time.monotonic() + 1
                while not errors and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertTrue(source.is_dir())
                self.assertEqual(nested.read_text(encoding="utf-8"), "contenido nuevo")
                self.assertTrue(errors)
            finally:
                monitor.stop(1)


if __name__ == "__main__":
    unittest.main()
