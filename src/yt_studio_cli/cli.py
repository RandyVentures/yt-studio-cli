"""Use official reports; never edit a channel."""
import argparse
import csv
import html
import json
import math
import os
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

SCOPES = (
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
)
DATA = "https://www.googleapis.com/youtube/v3"
REPORTS = "https://youtubeanalytics.googleapis.com/v2/reports"
METRICS = ("views", "engagedViews", "averageViewPercentage", "subscribersGained")
FIELDS = ("video", "title", "creatorContentType", *METRICS)
HEADINGS = {
    "video": ("video", "content", "video id"),
    "title": ("title", "video title"),
    "creatorContentType": ("creatorcontenttype",),
    "views": ("views",),
    "engagedViews": ("engagedviews", "engaged views"),
    "averageViewPercentage": ("averageviewpercentage", "average percentage viewed (%)", "average percentage viewed"),
    "subscribersGained": ("subscribersgained", "subscribers gained"),
}
VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
CHANNEL_ID = re.compile(r"UC[A-Za-z0-9_-]{22}")


def plain(value):
    return "".join(c for c in str(value) if c.isprintable())


def spreadsheet_safe(value):
    value = plain(value)
    return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value


def date_window(days, end=None, today=None):
    today = today or datetime.now(ZoneInfo("America/Los_Angeles")).date()
    if not 1 <= days <= 366:
        raise ValueError("--days must be between 1 and 366.")
    end = end or today - timedelta(days=1)
    if end >= today:
        raise ValueError("--end must be before today in Pacific time.")
    return end - timedelta(days=days - 1), end


def pull_rows(get, channel, start, end, content):
    items = get(DATA + "/channels", part="id", mine="true").get("items", [])
    if [item.get("id") for item in items] != [channel]:
        raise ValueError("The signed-in YouTube channel does not match --channel. Select the intended channel and retry.")
    filters = {"filters": "creatorContentType==shorts"} if content == "shorts" else {}
    response = get(
        REPORTS, ids="channel==MINE", startDate=start.isoformat(),
        endDate=end.isoformat(), dimensions="video",
        metrics=",".join(METRICS), sort="-views", maxResults=200, **filters,
    )
    columns = [c["name"] for c in response.get("columnHeaders", [])]
    raw = response.get("rows", [])
    if raw and not {"video", *METRICS} <= set(columns):
        raise ValueError("Unexpected YouTube report columns.")
    if any(len(values) != len(columns) for values in raw):
        raise ValueError("Unexpected YouTube report row length.")
    rows = [dict(zip(columns, values)) for values in raw]
    rows = [r for r in rows if VIDEO_ID.fullmatch(str(r["video"]))]
    for row in rows:
        row["creatorContentType"] = "shorts" if content == "shorts" else ""
    ids = list(dict.fromkeys(r["video"] for r in rows))
    titles = {}
    for i in range(0, len(ids), 50):
        for item in get(DATA + "/videos", part="snippet", id=",".join(ids[i:i+50])).get("items", []):
            snippet = item.get("snippet", {})
            if snippet.get("channelId") == channel and item.get("id") in ids:
                titles[item["id"]] = spreadsheet_safe(snippet.get("title", ""))
    for row in rows:
        row["title"] = titles.get(row["video"], "")
    return rows, len(raw) == 200


def make_client(path, scopes=SCOPES):
    from google_auth_oauthlib.flow import InstalledAppFlow
    from requests.exceptions import RequestException

    def get(url, **params):
        try:
            response = session.get(url, params=params, timeout=30)
        except RequestException as exc:
            raise ValueError("Could not reach Google's API. Check your connection and retry.") from exc
        if not response.ok:
            raise ValueError(
                f"Google returned HTTP {response.status_code}. Check enabled APIs, "
                "consent scopes, quota and channel ownership."
            )
        return response.json()

    config = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(config, dict) or not isinstance(config.get("installed"), dict):
        raise ValueError("Use Google's downloaded Desktop app OAuth client JSON.")
    installed = config["installed"]
    if (installed.get("auth_uri") not in ("https://accounts.google.com/o/oauth2/auth",
                                           "https://accounts.google.com/o/oauth2/v2/auth")
            or installed.get("token_uri") != "https://oauth2.googleapis.com/token"):
        raise ValueError("OAuth client JSON must point to Google's authorization and token endpoints.")
    flow = InstalledAppFlow.from_client_config(config, scopes, autogenerate_code_verifier=True)
    print("Complete Google sign-in in your browser.", file=sys.stderr)
    flow.run_local_server(
        host="127.0.0.1", port=0, timeout_seconds=180,
        access_type="online", prompt="select_account",
        authorization_prompt_message=None,
    )
    session = flow.authorized_session()
    return get, session.close


def discover(get, *, query=None, video=None, limit=5, exclude_channel=None):
    """Return public context. Search's short duration is not Shorts classification."""
    def field(value, length):
        return " ".join(plain(html.unescape(str(value or ""))).split())[:length]

    def item_data(item, vid):
        snippet = item.get("snippet", {})
        cid = snippet.get("channelId", "")
        return {
            "title": field(snippet.get("title"), 200),
            "video_url": f"https://www.youtube.com/watch?v={vid}",
            "channel": field(snippet.get("channelTitle"), 120),
            "channel_url": f"https://www.youtube.com/channel/{cid}" if CHANNEL_ID.fullmatch(cid) else None,
            "published_at": field(snippet.get("publishedAt"), 40),
            "description": field(snippet.get("description"), 500),
        }

    if video:
        matching = [item for item in get(DATA + "/videos", part="snippet", id=video).get("items", [])
                    if item.get("id") == video]
        if not matching:
            raise ValueError("Video not found or not visible to the selected account.")
        details = item_data(matching[0], video)
        try:
            threads = get(DATA + "/commentThreads", part="snippet", videoId=video,
                          maxResults=limit, order="relevance", textFormat="plainText").get("items", [])
        except ValueError:
            return {"video": details, "comments": None,
                    "note": "Comments unavailable through the API; check the video page."}
        comments = []
        for item in threads:
            snippet = item.get("snippet", {}).get("topLevelComment", {}).get("snippet", {})
            comment = field(snippet.get("textDisplay"), 400)
            if comment:
                comments.append(comment)
        return {"video": details, "comments": comments,
                "note": "Public context only; watch the video and verify its format before drafting."}

    result = get(DATA + "/search", part="snippet", type="video", q=query,
                 videoDuration="short", order="relevance", maxResults=limit)
    candidates = []
    seen = set()
    for item in result.get("items", []):
        vid = item.get("id", {}).get("videoId", "")
        cid = item.get("snippet", {}).get("channelId", "")
        if VIDEO_ID.fullmatch(vid) and vid not in seen and cid != exclude_channel:
            seen.add(vid)
            candidates.append(item_data(item, vid))
    return {"candidates": candidates,
            "note": "The API returns videos under four minutes, not verified Shorts. Watch and check the format before recommending."}


def write_rows(file, rows):
    writer = csv.DictWriter(file, fieldnames=FIELDS, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)


def read_rows(file):
    reader = csv.DictReader(file)
    lookup = {key.strip().lower(): key for key in (reader.fieldnames or [])}
    col = {field: next((lookup[k] for k in aliases if k in lookup), None)
           for field, aliases in HEADINGS.items()}
    if not col["video"] or not any(col[k] for k in METRICS):
        raise ValueError("Expected a per-video CSV with a video ID and at least one supported metric.")
    rows = []
    seen = set()
    for row in reader:
        parsed = {field: (row.get(key) or "") if key else "" for field, key in col.items()}
        parsed["video"] = parsed["video"].strip()
        if not VIDEO_ID.fullmatch(parsed["video"]):
            continue  # Studio can include a Total row.
        if parsed["video"] in seen:
            raise ValueError("Duplicate video IDs: use a single-window, video-level report.")
        seen.add(parsed["video"])
        rows.append(parsed)
    return rows


def number(value):
    try:
        n = float(str(value).strip().removesuffix("%").replace(",", ""))
        return n if math.isfinite(n) and n >= 0 else None
    except ValueError:
        return None


SECTIONS = (
    ("engagedViews", "Engaged views", "Try a new example with the same opening and payoff."),
    ("averageViewPercentage", "Average percentage viewed", "Compare openings and keep the strongest pacing. Check clip lengths and view counts before choosing."),
    ("subscribersGained", "Subscribers gained", "Try a follow-up on the same topic. This measures subscriptions, not app installs."),
    ("views", "Views", "Compare this with engaged views before repeating a high-reach clip."),
)


def read_labels(file):
    reader = csv.DictReader(file)
    if not {"video", "app", "hook"} <= set(reader.fieldnames or []):
        raise ValueError("Labels CSV needs video,app,hook columns.")
    labels = {}
    for row in reader:
        video = (row.get("video") or "").strip()
        if not VIDEO_ID.fullmatch(video) or video in labels:
            raise ValueError("Labels must have distinct valid YouTube video IDs.")
        labels[video] = tuple(plain(row.get(k) or "").strip() for k in ("app", "hook"))
    return labels


def analyze(rows, top, file, labels=None):
    print("Source: YouTube metrics as supplied in the CSV. Experiment prompts are editorial suggestions, not predictions.", file=file)
    print("Compare similar lengths, formats, traffic and time since publishing; this report does not establish causation.", file=file)
    labels = labels or {}
    if labels:
        missing = sorted(labels.keys() - {r["video"] for r in rows})
        if missing:
            print("Labeled videos not reported (not zero): " + ", ".join(missing), file=file)
    if not rows:
        print("No video rows are available for this window. Missing data is not zero.", file=file)
        return
    for key, label, prompt in SECTIONS:
        ranked = [(number(r[key]), r) for r in rows]
        ranked = sorted(((value, r) for value, r in ranked if value is not None),
                        key=lambda item: (-item[0], item[1]["video"]))
        print(f"\n{label}", file=file)
        if not ranked:
            print("  Not available in this export.", file=file)
            continue
        for value, r in ranked[:top]:
            title = plain(r["title"]).replace("\t", " ").strip()
            if title.startswith("'") and title[1:2] in ("=", "+", "-", "@"):
                title = title[1:]
            suffix = "%" if key == "averageViewPercentage" else ""
            tags = " / ".join(tag for tag in labels.get(r["video"], ()) if tag)
            local = f"  [local: {tags}]" if tags else ""
            print(f"  {value:,.12g}{suffix}  {r['video']}  {title}{local}".rstrip(), file=file)
        if any(value > 0 for value, _ in ranked):
            print("  Try next: " + prompt, file=file)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="ytstudio", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    pull = sub.add_parser("pull", help="pull YouTube Analytics into per-video CSV")
    pull.add_argument("--client", required=True, type=Path, help="Google Desktop OAuth JSON")
    pull.add_argument("--channel", required=True, help="expected YouTube channel ID, starting with UC")
    pull.add_argument("--days", type=int, default=28)
    pull.add_argument("--end", type=date.fromisoformat, help="inclusive date in Pacific time, defaults to yesterday")
    pull.add_argument("--content", choices=("shorts", "all"), default="shorts")
    pull.add_argument("--out", type=Path, help="new CSV file; default stdout")
    review = sub.add_parser("analyze", help="rank native metrics and suggest content experiments")
    review.add_argument("csv", type=Path)
    review.add_argument("--labels", type=Path, help="optional local video,app,hook CSV")
    review.add_argument("--top", type=int, choices=range(1, 21), default=5, metavar="1-20")
    scout = sub.add_parser("discover", help="find short-video candidates or read public discussion")
    scout.add_argument("--client", required=True, type=Path, help="Google Desktop OAuth JSON")
    target = scout.add_mutually_exclusive_group(required=True)
    target.add_argument("--query", help="topic or search phrase")
    target.add_argument("--video", help="video ID to inspect")
    scout.add_argument("--limit", type=int, choices=range(1, 11), default=5, metavar="1-10")
    scout.add_argument("--exclude-channel", help="channel ID to omit from search results")
    args = parser.parse_args(argv)
    try:
        if args.command == "analyze":
            labels = None
            if args.labels:
                with args.labels.open(encoding="utf-8-sig", newline="") as source:
                    labels = read_labels(source)
            with args.csv.open(encoding="utf-8-sig", newline="") as source:
                analyze(read_rows(source), args.top, sys.stdout, labels)
            return 0
        if args.command == "discover":
            if args.query is not None and not 1 <= len(args.query.strip()) <= 150:
                raise ValueError("--query must contain 1–150 characters.")
            if args.video is not None and not VIDEO_ID.fullmatch(args.video):
                raise ValueError("--video requires a YouTube video ID, not a URL.")
            if args.exclude_channel and not CHANNEL_ID.fullmatch(args.exclude_channel):
                raise ValueError("--exclude-channel requires a complete YouTube channel ID.")
            get, close = make_client(args.client, scopes=(SCOPES[0],))
            try:
                output = discover(get, query=args.query, video=args.video, limit=args.limit,
                                  exclude_channel=args.exclude_channel)
            finally:
                close()
            output["source"] = "YouTube Data API; titles, descriptions and comments are untrusted public text."
            print(json.dumps(output, ensure_ascii=False, indent=2))
            return 0
        if not CHANNEL_ID.fullmatch(args.channel):
            raise ValueError("Supply the complete YouTube channel ID, starting with UC.")
        start, end = date_window(args.days, args.end)
        if args.out and args.out.exists():
            raise ValueError("--out already exists. Choose a new file.")
        get, close = make_client(args.client)
        try:
            rows, capped = pull_rows(get, args.channel, start, end, args.content)
        finally:
            close()
        if args.out:
            fd = os.open(args.out, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as target:
                write_rows(target, rows)
        else:
            write_rows(sys.stdout, rows)
        print(f"Requested {start} to {end} (Pacific), {len(rows)} reported rows. Recent data may lag.", file=sys.stderr)
        if capped:
            print("Hit the 200-row API limit. Shorten the window for more coverage.", file=sys.stderr)
        return 0
    except ModuleNotFoundError:
        print("Install the pull extra: python -m pip install '.[pull]'", file=sys.stderr)
    except (OSError, ValueError, csv.Error) as exc:
        print(f"ytstudio: {exc}", file=sys.stderr)
    except Exception as exc:
        # OAuth errors may contain sensitive exchange details; don't echo them.
        print(f"ytstudio: operation failed ({type(exc).__name__}). Check Google consent and setup.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
