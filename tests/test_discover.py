import io
import json
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from yt_studio_cli import cli


class DiscoverTests(unittest.TestCase):
    channel = "UC" + "B" * 22
    other = "UC" + "C" * 22

    def test_search_uses_only_public_read_and_excludes_own_channel(self):
        calls = []
        closed = []
        def get(url, **params):
            calls.append(url)
            self.assertEqual(params["videoDuration"], "short")
            self.assertEqual(params["q"], "retro desktop")
            self.assertEqual(params["maxResults"], 5)
            return {"items": [
                {"id": {"videoId": "DemoVideo01"}, "snippet": {"channelId": self.channel}},
                {"id": {"videoId": "DemoVideo02"}, "snippet": {
                    "channelId": self.other, "title": "Tape &amp; disk"}},
                {"id": {"videoId": "bad"}, "snippet": {}},
            ]}
        output = io.StringIO()
        with patch.object(cli, "make_client", return_value=(get, lambda: closed.append(True))) as auth:
            with redirect_stdout(output):
                code = cli.main(["discover", "--client", "unused", "--query", "retro desktop",
                                 "--exclude-channel", self.channel])
            self.assertEqual(auth.call_args.kwargs["scopes"], (cli.SCOPES[0],))
        self.assertEqual(code, 0)
        self.assertEqual(calls, [cli.DATA + "/search"])
        self.assertEqual(closed, [True])
        payload = json.loads(output.getvalue())
        self.assertEqual([r["title"] for r in payload["candidates"]], ["Tape & disk"])
        self.assertIn("not verified Shorts", payload["note"])

    def test_reads_sample_without_author_metadata(self):
        def get(url, **params):
            if url.endswith("/videos"):
                return {"items": [{"id": "DemoVideo01", "snippet": {"title": "Demo"}}]}
            self.assertEqual(params["textFormat"], "plainText")
            return {"items": [{"snippet": {"topLevelComment": {"snippet": {
                "authorDisplayName": "Do not include", "textDisplay": "That disk boot!"}}}}]}
        payload = cli.discover(get, video="DemoVideo01")
        self.assertEqual(payload["comments"], ["That disk boot!"])
        self.assertNotIn("Do not include", str(payload))

    def test_unavailable_comments_are_not_zero(self):
        def get(url, **params):
            if url.endswith("/videos"):
                return {"items": [{"id": "DemoVideo01", "snippet": {"title": "Demo"}}]}
            raise ValueError("comments disabled")
        payload = cli.discover(get, video="DemoVideo01")
        self.assertIsNone(payload["comments"])
