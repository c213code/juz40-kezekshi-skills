import json
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from case import case_path, new_case  # noqa: E402


class CaseTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name) / "cases"

    def tearDown(self):
        self.tmp.cleanup()

    def test_numbers_grow_from_one(self):
        self.assertEqual([new_case(self.base, "a").name, new_case(self.base, "a").name], ["1", "2"])

    def test_meta_is_written(self):
        meta = json.loads((new_case(self.base, "Ерош") / "meta.json").read_text(encoding="utf-8"))
        self.assertEqual((meta["n"], meta["who"]), (1, "Ерош"))
        datetime.fromisoformat(meta["created"])

    def test_case_folder_is_group_writable(self):
        # на VM случай открывает один дежурный, а дописывает другой
        mode = new_case(self.base, "a").stat().st_mode
        self.assertTrue(mode & 0o020)

    def test_non_numeric_folders_are_ignored(self):
        (self.base / "_drafts").mkdir(parents=True)
        self.assertEqual(new_case(self.base, "a").name, "1")

    def test_parallel_creation_gives_distinct_numbers(self):
        with ThreadPoolExecutor(8) as pool:
            names = list(pool.map(lambda _: new_case(self.base, "x").name, range(40)))
        self.assertEqual(len(set(names)), 40)

    def test_case_path_returns_existing_folder(self):
        created = new_case(self.base, "a")
        self.assertEqual(case_path(self.base, 1), created)

    def test_path_of_missing_case_raises(self):
        with self.assertRaises(FileNotFoundError):
            case_path(self.base, 7)


if __name__ == "__main__":
    unittest.main()
