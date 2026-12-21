import tempfile
import unittest
from unittest.mock import patch
import fetch_lco as f


def row(i):
    return dict(zip(f.FIELDS, ["【1T】授業", "担当", "01", "2026年度 教育学部", str(i), "1年", "春学期", "水3"]))


class Tests(unittest.TestCase):
    def test_detail(self):
        data = dict(row(1), 講義室="Ｎ３０１")
        page = "".join(f"<tr><th>{k}</th><td>{v}</td></tr>" for k,v in data.items())
        self.assertEqual(f.detail(page, row(1)), "N301")
        for text in (page, "error"):
            with self.assertRaises(ValueError):
                f.detail(text, row(2))

    def test_resume(self):
        with tempfile.TemporaryDirectory() as d, patch.object(f, "ROOT", f.Path(d)), patch.object(
                f.Client, "search", return_value=(1001, {str(i):row(i) for i in range(1001)})) as search, patch.object(
                f.Client, "room", return_value="S301") as get:
            search.side_effect = lambda q: (1001,{}) if not q[1] else (1000,{str(i):row(i) for i in range(q[1]>1,1000+(q[1]>1))})
            checks = []
            self.assertEqual(len(f.inventory(f.Client(1), (2413,"","",""), checks)),1001)
            jobs = [[[2413,3,"",""],row(i)] for i in range(3)]
            folder = f.ROOT/"lco-runs"/"trial"
            folder.mkdir(parents=True)
            f.save(folder/"inventory.json", dict(sample=False, rows=jobs, checks=checks))
            with patch("sys.argv", ["tool","--mode","full","--run","trial","--limit","2"]):
                f.main()
                self.assertFalse((folder/"candidate").exists())
                f.main()
            self.assertEqual(get.call_count, 3)
            result = f.json.loads((folder/"candidate"/"room-schedule-2026.json").read_text(encoding="utf8"))
            self.assertEqual(result["courses"][0]["term"], "第1ターム")
            self.assertEqual(len(result["courses"]),3)
