import importlib.util
import unittest
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "merge_articles.py"
spec = importlib.util.spec_from_file_location("merge_articles", MODULE_PATH)
merge_articles = importlib.util.module_from_spec(spec)
spec.loader.exec_module(merge_articles)


class MergeArticlesTests(unittest.TestCase):
    def test_normalize_cnn(self):
        row = merge_articles.normalize_cnn({
            "url": "https://example.test/a",
            "judul": "Judul",
            "tanggal": "Selasa, 1 Jan 2026",
            "kata_kunci": "PLTU",
            "target": "PLTU",
            "isi": "Isi",
        })
        self.assertEqual(row["source"], "cnnindonesia")
        self.assertEqual(row["title"], "Judul")
        self.assertEqual(row["content"], "Isi")

    def test_normalize_detik_joins_tags(self):
        row = merge_articles.normalize_detik({
            "url": "https://example.test/b",
            "title": "T",
            "date": "2026-01-01",
            "keyword": "PLTN",
            "target": "PLTN",
            "tags": ["A", "B"],
            "body": "Body",
        })
        self.assertEqual(row["tags"], "A | B")
        self.assertEqual(row["content"], "Body")

    def test_normalize_kompas_prefers_date_raw(self):
        row = merge_articles.normalize_kompas({
            "url": "https://example.test/c",
            "title": "T",
            "date": "1 Jan 2026",
            "date_raw": "5 April 2026",
            "keyword": "PLTU",
            "target": "PLTU",
            "content": "C",
        })
        self.assertEqual(row["date"], "5 April 2026")
        self.assertEqual(row["author"], "")


if __name__ == "__main__":
    unittest.main()
