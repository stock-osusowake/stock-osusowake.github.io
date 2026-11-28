import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stats as S  # noqa: E402

JST = S.JST


def insights(**kw):
    return {"data": [{"name": k, "values": [{"value": v}]} for k, v in kw.items()]}


class FakeGet:
    """Graph API の偽物。get として注入する。"""

    def __init__(self, media=None, per_media=None, bad_metrics=(), media_status=200,
                 followers=100, account_reach=5000):
        self.media = media or []
        self.per_media = per_media or {}
        self.bad = set(bad_metrics)
        self.media_status = media_status
        self.followers = followers
        self.account_reach = account_reach
        self.calls = []

    def __call__(self, path, params=None):
        params = params or {}
        self.calls.append((path, dict(params)))
        if path.endswith("/media"):
            if self.media_status != 200:
                return self.media_status, {"error": {"code": 190, "message": "bad token"}}
            return 200, {"data": self.media}
        if path.endswith("/insights"):
            mid = path.split("/")[0]
            if mid == "U1":
                if self.account_reach is None:
                    return 400, {"error": {"code": 100, "message": "x"}}
                return 200, {"data": [{"name": "reach", "total_value": {"value": self.account_reach}}]}
            wanted = params["metric"].split(",")
            if any(m in self.bad for m in wanted):
                return 400, {"error": {"code": 100, "message": "metric not supported"}}
            vals = self.per_media.get(mid, {})
            return 200, insights(**{m: vals[m] for m in wanted if m in vals})
        if path == "U1":
            if self.followers is None:
                return 400, {"error": {"code": 100, "message": "x"}}
            return 200, {"followers_count": self.followers}
        return 404, {}


NOW = datetime(2026, 11, 28, 9, 30, tzinfo=JST)
M1 = {"id": "m1", "caption": "1行目のキャプションがとても長いので切り詰められるはず\n2行目",
      "timestamp": "2026-11-23T03:00:00+0000"}
M2 = {"id": "m2", "caption": "短い", "timestamp": "2026-11-21T15:30:00+0000"}  # JST 11/22 00:30
OLD = {"id": "m0", "caption": "古い", "timestamp": "2026-11-20T14:59:00+0000"}  # JST 11/20 23:59
TODAY_POST = {"id": "mt", "caption": "今日", "timestamp": "2026-11-27T15:00:00+0000"}  # JST 11/28 00:00


class WindowTest(unittest.TestCase):
    def test_saturday(self):
        self.assertEqual(S.compute_window(NOW), (date(2026, 11, 21), date(2026, 11, 27)))

    def test_jst_boundary_from_utc(self):
        # UTC では 11/27 15:30 だが、日本時間では 11/28 0:30
        utc = datetime(2026, 11, 27, 15, 30, tzinfo=timezone.utc)
        self.assertEqual(S.compute_window(utc), (date(2026, 11, 21), date(2026, 11, 27)))
        utc2 = datetime(2026, 11, 27, 14, 59, tzinfo=timezone.utc)  # 日本時間 11/27 23:59
        self.assertEqual(S.compute_window(utc2), (date(2026, 11, 20), date(2026, 11, 26)))

    def test_month_boundary(self):
        self.assertEqual(S.compute_window(datetime(2026, 12, 3, 9, 0, tzinfo=JST)),
                         (date(2026, 11, 26), date(2026, 12, 2)))

    def test_unix_range_is_seven_days(self):
        since, until = S.window_unix(date(2026, 11, 21), date(2026, 11, 27))
        self.assertEqual(until - since, 7 * 86400)
        self.assertEqual(datetime.fromtimestamp(since, JST).hour, 0)


class FilterTest(unittest.TestCase):
    def test_filter(self):
        got = S.filter_media([M1, M2, OLD, TODAY_POST, {"id": "x"}], date(2026, 11, 21), date(2026, 11, 27))
        self.assertEqual([m["id"] for m in got], ["m1", "m2"])


class InsightsTest(unittest.TestCase):
    ALL = {"views": 10, "reach": 8, "likes": 1, "comments": 0, "saved": 2, "shares": 3}

    def test_all_ok(self):
        g = FakeGet(per_media={"m1": self.ALL})
        r = S.fetch_media_insights(g, "m1")
        self.assertEqual(r["views"], 10)
        self.assertEqual(r["comments"], 0)
        self.assertEqual(len(g.calls), 1)

    def test_per_metric_fallback(self):
        g = FakeGet(per_media={"m1": self.ALL}, bad_metrics=["shares"])
        r = S.fetch_media_insights(g, "m1")
        self.assertIsNone(r["shares"])
        self.assertEqual(r["views"], 10)
        self.assertEqual(r["saved"], 2)
        self.assertEqual(len(g.calls), 1 + len(S.MEDIA_METRICS))


class TitleTest(unittest.TestCase):
    def test_queue_match(self):
        posts = [{"id": "P-1", "title": "冷凍庫の整理術", "media_id": "m1"}]
        self.assertEqual(S.match_title(M1, posts), "冷凍庫の整理術")

    def test_queue_id_when_no_title(self):
        self.assertEqual(S.match_title(M1, [{"id": "2026-11-23-a", "media_id": "m1"}]), "2026-11-23-a")

    def test_caption_fallback(self):
        t = S.match_title(M1, [{"id": "x", "media_id": "other"}])
        first = "1行目のキャプションがとても長いので切り詰められるはず"
        self.assertEqual(t, first[:20] + "…")
        self.assertEqual(S.match_title({"id": "q", "caption": None}, []), "（タイトルなし）")


class FormatTest(unittest.TestCase):
    def record(self):
        return S.build_record(date(2026, 11, 21), date(2026, 11, 27), 123, 4560, [
            {"media_id": "a", "title": "少なめ", "date": "2026-11-22",
             "metrics": {"views": 50, "reach": None, "likes": 1, "comments": 0, "saved": None, "shares": 0}},
            {"media_id": "b", "title": "多め", "date": "2026-11-23",
             "metrics": {"views": 1234, "reach": 900, "likes": 12, "comments": 0, "saved": 3, "shares": 1}},
            {"media_id": "c", "title": "不明", "date": "2026-11-24",
             "metrics": {k: None for k in S.MEDIA_METRICS}},
        ], 119)

    def test_message(self):
        lines = S.format_message(self.record()).split("\n")
        self.assertEqual(lines[0], "📊 今週の数字（11/21〜11/27）")
        self.assertEqual(lines[1], "フォロワー 123人（先週比 +4）・リーチ 4,560")
        self.assertEqual(lines[3],
                         "• 多め（11/23）再生 1,234・リーチ 900・いいね 12・保存 3・シェア 1・コメント 0")
        self.assertEqual(lines[4],
                         "• 少なめ（11/22）再生 50・リーチ —・いいね 1・保存 —・シェア 0・コメント 0")
        self.assertTrue(lines[5].startswith("• 不明（11/24）再生 —"))  # 再生数なしは最後

    def test_missing_account_numbers(self):
        r = S.build_record(date(2026, 11, 21), date(2026, 11, 27), None, None, [], None)
        text = S.format_message(r)
        self.assertIn("フォロワー —・リーチ —", text)
        self.assertIn("この期間の投稿はありませんでした", text)

    def test_negative_delta_and_no_prev(self):
        r = S.build_record(date(2026, 11, 21), date(2026, 11, 27), 100, 1, [], 105)
        self.assertIn("（先週比 -5）", S.format_message(r))
        r = S.build_record(date(2026, 11, 21), date(2026, 11, 27), 100, 1, [], None)
        self.assertNotIn("先週比", S.format_message(r))

    def test_failure_message(self):
        self.assertEqual(S.failure_message("理由", "http://r"),
                         "❌ 今週の数字の取得に失敗しました（理由）ログ：http://r")


class MainTest(unittest.TestCase):
    def run_main(self, get, queue=None, prev=None):
        tmp = tempfile.mkdtemp()
        if queue is not None:
            with open(os.path.join(tmp, "queue.json"), "w", encoding="utf-8") as f:
                json.dump(queue, f)
        if prev is not None:
            os.makedirs(os.path.join(tmp, "stats"))
            with open(os.path.join(tmp, "stats", "2026-11-20.json"), "w", encoding="utf-8") as f:
                json.dump({"followers": prev}, f)
        out = os.path.join(tmp, "slack.json")
        rc = S.main(["--queue-dir", tmp, "--out-json", out],
                    env={"SLACK_CHANNEL": "C1", "RUN_URL": "http://run", "IG_USER_ID": "U1"},
                    get=get, now=NOW)
        with open(out, encoding="utf-8") as f:
            return rc, json.load(f), tmp

    def test_success(self):
        g = FakeGet(media=[M1, OLD], per_media={"m1": {"views": 9, "reach": 7, "likes": 1,
                                                       "comments": 0, "saved": 0, "shares": 0}})
        queue = {"posts": [{"id": "P-1", "title": "整理術", "media_id": "m1"}]}
        rc, slack, tmp = self.run_main(g, queue, prev=98)
        self.assertEqual(rc, 0)
        self.assertEqual(slack["channel"], "C1")
        self.assertIn("整理術（11/23）再生 9", slack["text"])
        self.assertIn("先週比 +2", slack["text"])
        with open(os.path.join(tmp, "stats", "2026-11-27.json"), encoding="utf-8") as f:
            rec = json.load(f)
        self.assertEqual(rec["followers"], 100)
        self.assertEqual(rec["followers_delta"], 2)
        self.assertEqual(len(rec["posts"]), 1)

    def test_account_failures_do_not_abort(self):
        rc, slack, _ = self.run_main(FakeGet(media=[], followers=None, account_reach=None))
        self.assertEqual(rc, 0)
        self.assertIn("フォロワー —・リーチ —", slack["text"])

    def test_media_list_failure(self):
        rc, slack, tmp = self.run_main(FakeGet(media_status=400))
        self.assertEqual(rc, 1)
        self.assertTrue(slack["text"].startswith("❌ 今週の数字の取得に失敗しました（"))
        self.assertTrue(slack["text"].endswith("ログ：http://run"))
        self.assertFalse(os.path.exists(os.path.join(tmp, "stats")))


if __name__ == "__main__":
    unittest.main()
