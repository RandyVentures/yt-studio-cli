import csv
import io
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from yt_studio_cli import cli


class TestCLI(unittest.TestCase):
    channel = "UC" + "A" * 22
    start = date(2026, 1, 1)
    end = date(2026, 1, 7)

    def mock_api(self, url, **params):
        if url.endswith("/channels"):
            self.assertEqual(params, {"part": "id", "mine": "true"})
            return {"items": [{"id": self.channel}]}
        if url == cli.REPORTS:
            self.assertEqual(params["ids"], "channel==MINE")
            self.assertEqual(params["dimensions"], "video")
            self.assertEqual(params.get("filters"), "creatorContentType==shorts")
            self.assertEqual(params["metrics"], ",".join(cli.METRICS))
            self.assertEqual(params["sort"], "-views")
            self.assertEqual(params["maxResults"], 200)
            columns = ("video", *cli.METRICS)
            return {"columnHeaders": [{"name": k} for k in columns], "rows": [
                ["DemoVideo01", 10, 3, 80, 1],
                ["DemoVideo03", 100, 40, 120, None],
            ]}
        self.assertEqual(url, cli.DATA + "/videos")
        return {"items": [
            {"id": "DemoVideo01", "snippet": {"channelId": self.channel, "title": "=Demo"}},
            {"id": "DemoVideo03", "snippet": {"channelId": "other", "title": "Wrong owner"}},
        ]}

    def test_pull_filters_content_and_preserves_missing_values(self):
        rows, capped = cli.pull_rows(self.mock_api, self.channel, self.start, self.end, "shorts")
        self.assertFalse(capped)
        self.assertEqual([r["video"] for r in rows], ["DemoVideo01", "DemoVideo03"])
        self.assertEqual(rows[0]["creatorContentType"], "shorts")
        self.assertEqual(rows[0]["title"], "'=Demo")
        self.assertEqual(rows[1]["title"], "")
        self.assertIsNone(rows[1]["subscribersGained"])

    def test_wrong_channel_fails_before_analytics(self):
        calls = []
        def get(url, **params):
            calls.append(url)
            return {"items": [{"id": "other"}]}
        with self.assertRaisesRegex(ValueError, "does not match"):
            cli.pull_rows(get, self.channel, self.start, self.end, "all")
        self.assertEqual(calls, [cli.DATA + "/channels"])

    def test_pull_entry_point_csv_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "report.csv"
            closed = []
            args = ["pull", "--client", "unused", "--channel", self.channel,
                    "--end", "2026-01-07", "--days", "7", "--out", str(target)]
            with patch.object(cli, "make_client", return_value=(self.mock_api, lambda: closed.append(True))):
                self.assertEqual(cli.main(args), 0)
                self.assertEqual(cli.main(args), 1)
            self.assertEqual(closed, [True])
            with target.open() as file:
                rows = list(csv.DictReader(file))
            self.assertEqual(rows[1]["subscribersGained"], "")
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)

    def test_rank_and_read_studio_csv(self):
        source = io.StringIO("Content,Video title,Views,Engaged views,Average percentage viewed (%)\n"
                             "Total,,600,390,30\n"
                             "DemoVideo01,Demo one,450,90,30\n"
                             "DemoVideo02,Demo two,150,120,60\n")
        target = io.StringIO()
        cli.analyze(cli.read_rows(source), 1, target)
        output = target.getvalue()
        self.assertIn("120  DemoVideo02", output)
        self.assertIn("60%  DemoVideo02", output)
        self.assertIn("450  DemoVideo01", output)
        self.assertIn("Not available in this export.", output)
        self.assertNotIn("Total", output)

    def test_duplicate_and_invalid_window(self):
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            cli.read_rows(io.StringIO("video,views\nDemoVideo01,3\nDemoVideo01,4\n"))
        with self.assertRaises(ValueError):
            cli.date_window(2, self.end, self.end)
        self.assertEqual(cli.date_window(7, self.end, date(2026, 1, 8)), (self.start, self.end))

    def test_label_join_and_missing_reports(self):
        labels = cli.read_labels(io.StringIO("video,app,hook\nDemoVideo01,Demo,Reveal\nDemoVideo02,Demo,Walkthrough\n"))
        rows = cli.read_rows(io.StringIO("video,views\nDemoVideo01,25\n"))
        output = io.StringIO()
        cli.analyze(rows, 5, output, labels)
        self.assertIn("[local: Demo / Reveal]", output.getvalue())
        self.assertIn("Labeled videos not reported (not zero): DemoVideo02", output.getvalue())

    def test_empty_report_is_not_zero(self):
        output = io.StringIO()
        cli.analyze([], 5, output)
        self.assertIn("Missing data is not zero.", output.getvalue())


if __name__ == "__main__":
    unittest.main()
