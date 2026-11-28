#!/usr/bin/env python3
"""毎週の数字まとめ（Instagram インサイト → Slack 用メッセージ）。標準ライブラリのみ。

使い方:
  python publisher/stats.py --queue-dir queue-checkout --out-json slack.json

環境変数: IG_INSIGHTS_TOKEN（読み取り専用）, IG_USER_ID, SLACK_CHANNEL, RUN_URL
トークン類は絶対に出力しない。
"""
import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone

API_VERSION = os.environ.get("IG_API_VERSION", "v26.0")
API_HOST = os.environ.get("IG_API_HOST", "graph.facebook.com")
GRAPH = f"https://{API_HOST}/{API_VERSION}"
try:
    from zoneinfo import ZoneInfo
    JST = ZoneInfo("Asia/Tokyo")
except Exception:  # tzdata が無い環境（Windows 等）では固定オフセットで代用
    JST = timezone(timedelta(hours=9))

MEDIA_METRICS = ["views", "reach", "likes", "comments", "saved", "shares"]
TITLE_MAX = 20


class StatsError(Exception):
    pass


def log(msg):
    print(msg, flush=True)


# ---------- 期間 ----------

def compute_window(now):
    """now（タイムゾーン付き）の日本時間で、昨日までの7日間 (start, end) を返す。"""
    today = now.astimezone(JST).date()
    end = today - timedelta(days=1)
    return end - timedelta(days=6), end


def window_unix(start, end):
    """期間を [since, until) の unix 秒（日本時間の 0:00 〜 翌 0:00）で返す。"""
    since = datetime(start.year, start.month, start.day, tzinfo=JST)
    until = datetime(end.year, end.month, end.day, tzinfo=JST) + timedelta(days=1)
    return int(since.timestamp()), int(until.timestamp())


def parse_meta_timestamp(s):
    s = s.replace("Z", "+00:00")
    s = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", s)
    return datetime.fromisoformat(s)


def media_jst_date(m):
    try:
        return parse_meta_timestamp(m["timestamp"]).astimezone(JST).date()
    except (KeyError, ValueError, TypeError):
        return None


def filter_media(media, start, end):
    out = []
    for m in media:
        d = media_jst_date(m)
        if d is not None and start <= d <= end:
            out.append(m)
    return out


# ---------- HTTP（ここだけ差し替えれば、テストでネットワーク不要） ----------

def make_http_get(token):
    """get(path, params) -> (status, dict) を返す。トークンは Authorization ヘッダのみ。"""
    def get(path, params=None):
        url = f"{GRAPH}/{path}"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                status, raw = r.status, r.read()
        except urllib.error.HTTPError as e:
            status, raw = e.code, e.read()
        except urllib.error.URLError as e:
            raise StatsError(f"ネットワークエラー: {e.reason}")
        try:
            body = json.loads(raw) if raw else {}
        except ValueError:
            body = {}
        return status, body
    return get


def error_summary(status, body):
    err = (body or {}).get("error") or {}
    msg = str(err.get("message", ""))[:100]
    code = err.get("code", "")
    return f"HTTP {status} {code} {msg}".strip()


# ---------- インサイト ----------

def extract_metrics(body):
    """インサイト応答から {名前: 数値} を取り出す（values 形式と total_value 形式の両対応）。"""
    out = {}
    for item in (body or {}).get("data", []):
        name = item.get("name")
        value = None
        if isinstance(item.get("total_value"), dict):
            value = item["total_value"].get("value")
        elif item.get("values"):
            value = item["values"][0].get("value")
        if name and isinstance(value, (int, float)) and not isinstance(value, bool):
            out[name] = int(value)
    return out


def fetch_media_insights(get, media_id):
    """全指標をまとめて取得。エラーなら1つずつ取り直し、取れたものだけ返す（無いものは None）。"""
    status, body = get(f"{media_id}/insights", {"metric": ",".join(MEDIA_METRICS)})
    got = extract_metrics(body) if status == 200 else None
    if got is None:
        got = {}
        for metric in MEDIA_METRICS:
            st, bd = get(f"{media_id}/insights", {"metric": metric})
            if st == 200:
                got.update(extract_metrics(bd))
    return {m: got.get(m) for m in MEDIA_METRICS}


def fetch_account(get, user_id, start, end):
    followers = None
    reach = None
    try:
        st, body = get(user_id, {"fields": "followers_count"})
        if st == 200 and isinstance(body.get("followers_count"), int):
            followers = body["followers_count"]
    except StatsError:
        pass
    try:
        since, until = window_unix(start, end)
        st, body = get(f"{user_id}/insights", {
            "metric": "reach", "period": "day", "metric_type": "total_value",
            "since": since, "until": until})
        if st == 200:
            reach = extract_metrics(body).get("reach")
    except StatsError:
        pass
    return followers, reach


# ---------- タイトル ----------

def load_queue_posts(queue_dir):
    try:
        with open(os.path.join(queue_dir, "queue.json"), encoding="utf-8") as f:
            return json.load(f).get("posts", [])
    except (OSError, ValueError, AttributeError):
        return []


def caption_title(caption):
    first = ((caption or "").strip().splitlines() or [""])[0].strip()
    if len(first) > TITLE_MAX:
        first = first[:TITLE_MAX] + "…"
    return first or "（タイトルなし）"


def match_title(media, posts):
    mid = str(media.get("id", ""))
    for p in posts:
        if mid and str(p.get("media_id", "")) == mid:
            return str(p.get("title") or p.get("id") or caption_title(media.get("caption")))
    return caption_title(media.get("caption"))


# ---------- 記録・文面 ----------

def build_record(start, end, followers, account_reach, posts, prev_followers):
    return {
        "window": {"start": start.isoformat(), "end": end.isoformat()},
        "followers": followers,
        "followers_delta": (followers - prev_followers
                            if followers is not None and prev_followers is not None else None),
        "account_reach": account_reach,
        "posts": posts,
    }


def load_prev_followers(queue_dir, end):
    path = os.path.join(queue_dir, "stats", f"{(end - timedelta(days=7)).isoformat()}.json")
    try:
        with open(path, encoding="utf-8") as f:
            v = json.load(f).get("followers")
        return v if isinstance(v, int) else None
    except (OSError, ValueError, AttributeError):
        return None


def num(v):
    return "—" if v is None else f"{v:,}"


def md(d):
    return f"{d.month}/{d.day}"


def sort_posts(posts):
    return sorted(posts, key=lambda p: (p["metrics"].get("views") is None,
                                        -(p["metrics"].get("views") or 0)))


def format_message(record):
    start = date.fromisoformat(record["window"]["start"])
    end = date.fromisoformat(record["window"]["end"])
    head = f"📊 今週の数字（{md(start)}〜{md(end)}）"
    f = record.get("followers")
    foll = "—" if f is None else f"{f:,}人"
    delta = record.get("followers_delta")
    if delta is not None:
        foll += f"（先週比 {delta:+d}）"
    lines = [head, f"フォロワー {foll}・リーチ {num(record.get('account_reach'))}"]
    posts = sort_posts(record.get("posts", []))
    if not posts:
        lines.append("この期間の投稿はありませんでした")
    else:
        lines.append("投稿ごと（再生数の多い順）")
        for p in posts:
            m = p["metrics"]
            d = date.fromisoformat(p["date"])
            lines.append(
                f"• {p['title']}（{md(d)}）再生 {num(m.get('views'))}・リーチ {num(m.get('reach'))}"
                f"・いいね {num(m.get('likes'))}・保存 {num(m.get('saved'))}"
                f"・シェア {num(m.get('shares'))}・コメント {num(m.get('comments'))}")
    return "\n".join(lines)


def failure_message(reason, run_url):
    return f"❌ 今週の数字の取得に失敗しました（{reason}）ログ：{run_url}"


# ---------- 本体 ----------

def collect(get, user_id, queue_dir, now):
    start, end = compute_window(now)
    status, body = get(f"{user_id}/media", {
        "fields": "id,caption,media_product_type,timestamp,permalink", "limit": 50})
    if status != 200:
        raise StatsError(f"投稿一覧を取得できません: {error_summary(status, body)}")
    media = filter_media(body.get("data", []), start, end)
    queue_posts = load_queue_posts(queue_dir)
    posts = []
    for m in media:
        posts.append({
            "media_id": m["id"],
            "title": match_title(m, queue_posts),
            "date": media_jst_date(m).isoformat(),
            "metrics": fetch_media_insights(get, m["id"]),
        })
    followers, account_reach = fetch_account(get, user_id, start, end)
    return build_record(start, end, followers, account_reach, posts,
                        load_prev_followers(queue_dir, end))


def write_json(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")


def main(argv=None, env=None, get=None, now=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--queue-dir", required=True)
    ap.add_argument("--out-json", required=True)
    args = ap.parse_args(argv)
    env = os.environ if env is None else env
    channel = env.get("SLACK_CHANNEL", "")
    run_url = env.get("RUN_URL", "")
    now = now or datetime.now(JST)
    try:
        if get is None:
            token = env.get("IG_INSIGHTS_TOKEN", "")
            if not token or not env.get("IG_USER_ID"):
                raise StatsError("IG_INSIGHTS_TOKEN / IG_USER_ID が未設定です")
            get = make_http_get(token)
        record = collect(get, env.get("IG_USER_ID", ""), args.queue_dir, now)
    except StatsError as e:
        write_json(args.out_json, {"channel": channel, "text": failure_message(str(e)[:150], run_url)})
        log(f"ERROR: {e}")
        return 1
    out_dir = os.path.join(args.queue_dir, "stats")
    os.makedirs(out_dir, exist_ok=True)
    write_json(os.path.join(out_dir, record["window"]["end"] + ".json"), record)
    text = format_message(record)
    write_json(args.out_json, {"channel": channel, "text": text})
    log(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
