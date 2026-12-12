"""Fixed host ./, private aggregate identity, cleanup outcomes and batch notices."""
from contextlib import ExitStack
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from archive_delivery import archive_receipt
import tl_pptx
from tl_guard import ContractError
from tl_workspace import check_task_root, lifecycle, private_workspace, receipt


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.previous = Path.cwd()
        self.temp = tempfile.TemporaryDirectory()
        os.chdir(self.temp.name)

    def tearDown(self):
        os.chdir(self.previous)
        self.temp.cleanup()

    def test_creation_is_registered_before_mkdir(self):
        mkdir = os.mkdir
        with lifecycle() as journal:
            def observing(name, mode, *, dir_fd):
                self.assertEqual(journal[-1], {"name": name, "state": "planned"})
                return mkdir(name, mode, dir_fd=dir_fd)
            with patch("tl_workspace.os.mkdir", side_effect=observing):
                with private_workspace(prefix="tl-test-") as work:
                    (work / "owned.txt").write_text("input")
            self.assertTrue(receipt(journal)["cleanup_complete"])
            self.assertFalse(work.exists())

    def _cleanup_workspace_with_different_device(self, relative):
        real_stat = os.stat

        def stat_on_other_device(name, *, dir_fd=None, follow_symlinks=True):
            info = real_stat(name, dir_fd=dir_fd, follow_symlinks=follow_symlinks)
            if dir_fd is None or name != relative.parts[0]:
                return info
            fields = list(info)
            fields[stat.ST_DEV] = os.fstat(dir_fd).st_dev + 1
            return os.stat_result(fields)

        with patch("tl_workspace.os.stat", side_effect=stat_on_other_device), lifecycle() as journal:
            with private_workspace(prefix="tl-test-") as work:
                candidate = work / relative
                candidate.parent.mkdir(exist_ok=True)
                candidate.write_bytes(b"workspace content")
        return work, receipt(journal)

    def test_cleanup_allows_overlayfs_regular_file_on_different_device(self):
        """Ordinary files can report an upper-layer device on overlayfs."""
        work, report = self._cleanup_workspace_with_different_device(Path("candidate"))
        self.assertTrue(report["cleanup_complete"])
        self.assertEqual(report["retained"], [])
        self.assertFalse(work.exists())

    def test_cleanup_retains_subdirectory_on_different_device(self):
        """A different directory device still prevents traversal."""
        relative = Path("mounted/candidate")
        work, report = self._cleanup_workspace_with_different_device(relative)
        self.assertFalse(report["cleanup_complete"])
        self.assertEqual(report["retained"], [work.name])
        self.assertEqual((work / relative).read_bytes(), b"workspace content")

    def test_cleanup_reopens_pinned_directory_to_list_late_entries(self):
        """A stale listing leaves behind entries that a fresh descriptor sees."""
        real_open, real_listdir = os.open, os.listdir
        listing_fds = []

        def open_listing(name, flags, *, dir_fd):
            self.assertEqual(name, ".")
            self.assertTrue(os.path.samestat(os.fstat(dir_fd), work.stat()))
            fd = real_open(name, flags, dir_fd=dir_fd)
            listing_fds.append(fd)
            return fd

        def list_latest(fd):
            # Model overlayfs omitting entries from the original descriptor.
            return real_listdir(fd) if fd in listing_fds else []

        with ExitStack() as mocks, lifecycle(defer_cleanup=True) as journal:
            with private_workspace(prefix="tl-test-") as work:
                (work / "late-entry").write_bytes(b"workspace content")
            mocks.enter_context(patch("tl_workspace.os.open", side_effect=open_listing))
            list_directory = mocks.enter_context(patch("tl_workspace.os.listdir", side_effect=list_latest))

        self.assertTrue(receipt(journal)["cleanup_complete"])
        self.assertFalse(work.exists())
        self.assertEqual(len(listing_fds), 1)
        listing_fd = listing_fds[0]
        list_directory.assert_called_once_with(listing_fd)
        with self.assertRaises(OSError):
            os.fstat(listing_fd)

    def test_producer_failure_reports_cleanup_and_retains_input(self):
        Path("input.svg").write_text("original")
        def failure():
            with private_workspace(prefix="tl-test-") as work:
                (work / "owned").write_text("synthetic")
                raise ValueError("producer failed")
        result, code = tl_pptx.run_artifact("result.json", ".json", ["input.svg"], failure)
        self.assertEqual((code, result["status"]), (1, "error"))
        self.assertTrue(result["cleanup"]["cleanup_complete"])
        self.assertEqual(set(os.listdir(".")), {"input.svg"})

    def test_replaced_root_retained_success_and_failure(self):
        for failing in (False, True):
            suffix = str(failing)
            def producer():
                with private_workspace(prefix="tl-test-") as work:
                    work.rename("moved" + suffix)
                    work.mkdir()
                    (work / "preserve").write_text("not ours")
                    if failing:
                        raise ValueError("business")
                return b"deliverable", {}
            with patch("archive_delivery.archive_delivery", return_value={"archive_status":"failed","files":[]}):
                result, code = tl_pptx.run_artifact("o"+suffix+".json", ".json", [], producer)
            self.assertEqual(code, 1 if failing else 3)
            self.assertFalse(result["cleanup"]["cleanup_complete"])
            self.assertEqual((Path(result["cleanup"]["retained"][0])/"preserve").read_text(), "not ours")
            self.assertEqual(Path("o"+suffix+".json").exists(), not failing)

    def test_unexpected_link_preserved_not_followed(self):
        Path("sentinel").write_text("protected")
        with lifecycle() as journal:
            with private_workspace(prefix="tl-test-") as work:
                (work/"unexpected").symlink_to(Path("sentinel").resolve())
        self.assertFalse(receipt(journal)["cleanup_complete"])
        self.assertEqual(Path("sentinel").read_text(), "protected")

    def test_install_root_and_child_rejected_before_probe(self):
        install = Path(tl_pptx.__file__).resolve().parents[1]
        for directory in (install, install / "scripts", install / "references"):
            os.chdir(directory)
            with self.assertRaises(ContractError):
                check_task_root()
            with self.assertRaises(ContractError):
                tl_pptx.environment_check(True, require_deployment=False)

    def test_common_receipt_never_announces_unverified_batch_completion(self):
        partial = {
            'archive_contract': 'archive-delivery-v2', 'archive_status': 'partial',
            'requested_count': 2, 'completed_count': 1, 'failed_count': 1,
            'files': [
                {'output': 'a', 'archive_status': 'copied', 'archive_verified': True},
                {'output': 'b', 'archive_status': 'failed', 'archive_verified': False},
            ],
        }
        receipt = archive_receipt(partial, ['a', 'b'], attempted=True)
        self.assertIs(receipt['archive_verified'], False)
        self.assertEqual(receipt['archive_status'], 'partial')
        self.assertIn('部分文件归档成功', receipt['archive_user_notice'])

        invalid_success = {'archive_contract': 'archive-delivery-v2', 'archive_status': 'success',
                           'requested_count': 1, 'completed_count': 1, 'failed_count': 0, 'files': []}
        receipt = archive_receipt(invalid_success, ['a'], attempted=True)
        self.assertIs(receipt['archive_verified'], False)
        self.assertEqual(receipt['archive_status'], 'unknown')
        self.assertNotIn('文件归档成功', receipt['archive_user_notice'])

        valid_success = {
            'archive_contract': 'archive-delivery-v2', 'archive_status': 'success',
            'requested_count': 2, 'completed_count': 2, 'failed_count': 0,
            'files': [
                {'output': 'a', 'archive_status': 'copied', 'archive_verified': True},
                {'output': 'b', 'archive_status': 'already_archived', 'archive_verified': True},
            ],
        }
        receipt = archive_receipt(valid_success, ['a', 'b'], attempted=True)
        self.assertIs(receipt['archive_verified'], True)
        self.assertIn('文件归档成功', receipt['archive_user_notice'])
        self.assertIs(archive_receipt(valid_success, ['a', 'b', 'c'], attempted=True)['archive_verified'], False)

    def test_explicit_output_collision_is_rejected_same_and_cross_turn(self):
        import json
        previous_env = os.environ.get("ROUTER_CONFIG_VARIABLES")
        try:
            os.environ["ROUTER_CONFIG_VARIABLES"] = json.dumps(
                {"commonParam": [{"name": "questionId", "value": "tl-pptx-q1"}]}
            )
            first, first_code = tl_pptx.run_artifact(
                "deck_meta.json", ".json", (), lambda: (b'{"version": 1}', {"valid": True}),
            )
            self.assertEqual((first_code, first["status"], first["archive_status"]),
                             (0, "verified", "success"))
            self.assertEqual(first["archive"]["files"][0]["reason_code"], "copy_verified")
            main_bytes = Path("deck_meta.json").read_bytes()
            archive_bytes = Path("output/tl-pptx-q1/deck_meta.json").read_bytes()
            self.assertEqual(main_bytes, b'{"version": 1}')
            self.assertEqual(archive_bytes, main_bytes)

            # An explicitly repeated create output is rejected within this turn.
            with self.assertRaises(ContractError):
                tl_pptx.run_artifact(
                    "deck_meta.json", ".json", (), lambda: (b'{"version": 2}', {"valid": True}),
                )
            self.assertEqual(Path("deck_meta.json").read_bytes(), main_bytes)
            self.assertEqual(Path("output/tl-pptx-q1/deck_meta.json").read_bytes(), archive_bytes)

            # A new explicit name can be created and archived in the same turn.
            second, second_code = tl_pptx.run_artifact(
                "deck_meta_v2.json", ".json", (), lambda: (b'{"version": 2}', {"valid": True}),
            )
            self.assertEqual((second_code, second["status"], second["archive_status"]),
                             (0, "verified", "success"))
            self.assertEqual(Path("deck_meta_v2.json").read_bytes(), b'{"version": 2}')
            self.assertEqual(Path("output/tl-pptx-q1/deck_meta_v2.json").read_bytes(), b'{"version": 2}')
            self.assertEqual(Path("deck_meta.json").read_bytes(), main_bytes)
            self.assertEqual(Path("output/tl-pptx-q1/deck_meta.json").read_bytes(), archive_bytes)

            # Cross-turn reuse of the original explicit name also refuses overwrite.
            os.environ["ROUTER_CONFIG_VARIABLES"] = json.dumps(
                {"commonParam": [{"name": "questionId", "value": "tl-pptx-q2"}]}
            )
            with self.assertRaises(ContractError):
                tl_pptx.run_artifact("deck_meta.json", ".json", (), lambda: (b'{"version": 4}', {"valid": True}))
            self.assertEqual(Path("deck_meta.json").read_bytes(), main_bytes)
            self.assertEqual(Path("output/tl-pptx-q1/deck_meta.json").read_bytes(), archive_bytes)
        finally:
            if previous_env is None:
                os.environ.pop("ROUTER_CONFIG_VARIABLES", None)
            else:
                os.environ["ROUTER_CONFIG_VARIABLES"] = previous_env
