import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import entrypoint


class EntrypointTests(unittest.TestCase):
    def test_runtime_paths_follow_data_dir(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            data_dir = Path(temp_dir) / "data"
            with mock.patch.dict(os.environ, {"DATA_DIR": str(data_dir)}, clear=True):
                resolved = entrypoint.resolve_runtime_paths()

        self.assertEqual(resolved, (data_dir, data_dir / "results", data_dir / "state"))

    def test_prepare_directories_creates_results_and_state(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            results_dir = root / "data" / "results"
            state_dir = root / "data" / "state"

            entrypoint.prepare_directories(results_dir, state_dir)

            self.assertTrue(results_dir.is_dir())
            self.assertTrue(state_dir.is_dir())

    def test_root_start_prepares_volume_drops_privileges_and_execs(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            data_dir = Path(temp_dir) / "data"
            with mock.patch.dict(os.environ, {"DATA_DIR": str(data_dir)}, clear=True), mock.patch(
                "entrypoint.is_root", return_value=True
            ), mock.patch("entrypoint.prepare_as_root") as prepare_as_root, mock.patch(
                "entrypoint.drop_privileges"
            ) as drop_privileges, mock.patch("entrypoint.os.execvp") as execvp:
                entrypoint.main(["python", "/usr/src/app/bot.py"])

            prepare_as_root.assert_called_once_with(
                data_dir, data_dir / "results", data_dir / "state"
            )
            drop_privileges.assert_called_once_with()
            execvp.assert_called_once_with("python", ["python", "/usr/src/app/bot.py"])
            self.assertTrue((data_dir / "results").is_dir())
            self.assertTrue((data_dir / "state").is_dir())

    def test_non_root_start_does_not_attempt_privilege_changes(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            data_dir = Path(temp_dir) / "data"
            with mock.patch.dict(os.environ, {"DATA_DIR": str(data_dir)}, clear=True), mock.patch(
                "entrypoint.is_root", return_value=False
            ), mock.patch("entrypoint.prepare_as_root") as prepare_as_root, mock.patch(
                "entrypoint.drop_privileges"
            ) as drop_privileges, mock.patch("entrypoint.os.execvp"):
                entrypoint.main(["python", "/usr/src/app/bot.py"])

            prepare_as_root.assert_not_called()
            drop_privileges.assert_not_called()

    def test_prepare_as_root_chowns_existing_tree_and_sets_modes(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            data_dir = Path(temp_dir) / "data"
            results_dir = data_dir / "results"
            state_dir = data_dir / "state"
            results_dir.mkdir(parents=True)
            state_dir.mkdir(parents=True)
            old_result = results_dir / "old.json"
            old_result.write_text("{}", encoding="utf-8")

            with mock.patch("entrypoint.os.chown", create=True) as chown, mock.patch(
                "entrypoint.os.chmod"
            ) as chmod:
                entrypoint.prepare_as_root(data_dir, results_dir, state_dir)

            chowned_paths = {Path(call.args[0]) for call in chown.call_args_list}
            self.assertEqual(chowned_paths, {results_dir, old_result, state_dir})
            self.assertTrue(
                all(call.args[1:] == (entrypoint.APP_UID, entrypoint.APP_GID) for call in chown.call_args_list)
            )
            self.assertIn(mock.call(data_dir, 0o777), chmod.call_args_list)
            self.assertIn(mock.call(results_dir, 0o700), chmod.call_args_list)
            self.assertIn(mock.call(state_dir, 0o700), chmod.call_args_list)

    def test_drop_privileges_sets_groups_gid_and_uid(self) -> None:
        with mock.patch("entrypoint.os.setgroups", create=True) as setgroups, mock.patch(
            "entrypoint.os.setgid", create=True
        ) as setgid, mock.patch("entrypoint.os.setuid", create=True) as setuid:
            entrypoint.drop_privileges()

        setgroups.assert_called_once_with([])
        setgid.assert_called_once_with(entrypoint.APP_GID)
        setuid.assert_called_once_with(entrypoint.APP_UID)


if __name__ == "__main__":
    unittest.main()
