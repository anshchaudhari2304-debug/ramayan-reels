"""Hidden.HinduStories: posts the day's reel to Instagram (reel + story) and YouTube Shorts.
  python3 autopost/autopost.py check   test the keys, post nothing, switch on what works
  python3 autopost/autopost.py post    post today's approved reel at 7 PM IST (SLOT=noon: 12 noon, from 13 Jan 2027 5 PM)
"""
import csv, datetime as dt, json, os, subprocess, sys, time
import urllib.error, urllib.parse, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get("GITHUB_REPOSITORY", "anshchaudhari2304-debug/ramayan-reels")
RAW = f"https://raw.githubusercontent.com/{REPO}/main/"
GRAPH = "https://graph.facebook.com/v21.0"
YT = "https://www.googleapis.com/youtube/v3"
IG_USERNAME = "hidden.hindustoriess"      # the only allowed Instagram account
IG_USER_ID = "17841429429966540"          # its public account ID, not a secret
YT_KNOWN_VIDEO = "dF36xKD2Go4"            # public Short on the only allowed channel
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
env = lambda k: os.environ.get(k, "").strip()
# two daily slots: evening = Kurukshetra (default), noon = Dev Yatra (SLOT=noon in autopost-noon.yml)
POST_HOUR, SCHED_F, LOG_F, HOLD_F = ((12, "schedule_noon.csv", "posted_noon.txt", "hold_noon.txt") if env("SLOT") == "noon"
                                     else (19, "schedule.csv", "posted.txt", "hold.txt"))
NOON_MOVES_TO_17_FROM = "2027-01-13"     # user, 1 Jan 2027: from this date the noon-slot reels go out at 5 PM IST
STATUS, LOG, HOLD, SCHEDULE = (os.path.join(HERE, f) for f in ("status.json", LOG_F, HOLD_F, SCHED_F))


class ApiError(Exception):
    pass


def request(url, headers=None, data=None, method=None, timeout=300):
    """Returns (json, headers). Error text never holds a key: keys travel in headers or bodies."""
    if isinstance(data, dict):
        data = urllib.parse.urlencode(data).encode()
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read()
            return (json.loads(body) if body.strip() else {}), r.headers
    except urllib.error.HTTPError as e:
        raise ApiError(f"HTTP {e.code}: {e.read().decode(errors='replace')[:400]}") from None
    except (urllib.error.URLError, OSError) as e:
        raise ApiError(f"network: {e}") from None


def get(base, path, headers, **params):
    return request(f"{base}/{path}?{urllib.parse.urlencode(params)}", headers)[0]


# ---------- Instagram ----------
class Instagram:
    def __init__(self):
        if not env("IG_TOKEN"):
            raise ApiError("IG_TOKEN secret missing")
        self.h = {"Authorization": "Bearer " + env("IG_TOKEN")}
        self.id = IG_USER_ID
        name = get(GRAPH, self.id, self.h, fields="username").get("username")
        if name != IG_USERNAME:
            raise ApiError(f"wrong Instagram account: {name}")
        # this read needs the publishing permission, so it proves the token may post
        self.quota = get(GRAPH, f"{self.id}/content_publishing_limit", self.h, fields="quota_usage,config")

    def find(self, caption):
        first = caption.split("\n")[0].strip()
        for m in get(GRAPH, f"{self.id}/media", self.h, fields="caption,permalink", limit=25).get("data", []):
            if m.get("caption", "").split("\n")[0].strip() == first:
                return m.get("permalink", "found")

    def publish(self, **fields):
        cid = request(f"{GRAPH}/{self.id}/media", self.h, fields)[0]["id"]
        for _ in range(60):
            s = get(GRAPH, cid, self.h, fields="status_code,status")
            if s.get("status_code") == "FINISHED":
                return request(f"{GRAPH}/{self.id}/media_publish", self.h, {"creation_id": cid})[0]["id"]
            if s.get("status_code") in ("ERROR", "EXPIRED"):
                raise ApiError(f"Instagram could not process the video: {s}")
            time.sleep(10)
        raise ApiError("Instagram took too long to process the video")

    def reel(self, row):
        return self.find(row["caption"]) or self.publish(
            media_type="REELS", video_url=RAW + row["file"], caption=row["caption"], share_to_feed="true")

    def story(self, row):
        return self.publish(media_type="STORIES", video_url=RAW + (row.get("story") or row["file"]))  # stories: 60 s at most


# ---------- YouTube ----------
class YouTube:
    def __init__(self):
        if not all(env(k) for k in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN")):
            raise ApiError("YT_CLIENT_ID / YT_CLIENT_SECRET / YT_REFRESH_TOKEN secret missing")
        tok = request("https://oauth2.googleapis.com/token", data={
            "client_id": env("YT_CLIENT_ID"), "client_secret": env("YT_CLIENT_SECRET"),
            "refresh_token": env("YT_REFRESH_TOKEN"), "grant_type": "refresh_token"})[0]
        self.h = {"Authorization": "Bearer " + tok["access_token"]}
        mine = get(YT, "channels", self.h, part="snippet,contentDetails", mine="true").get("items", [])
        known = get(YT, "videos", self.h, part="snippet", id=YT_KNOWN_VIDEO).get("items", [])
        if not mine or not known or mine[0]["id"] != known[0]["snippet"]["channelId"]:
            raise ApiError(f"wrong YouTube channel: {mine[0]['snippet']['title'] if mine else 'none'}")
        self.uploads = mine[0]["contentDetails"]["relatedPlaylists"]["uploads"]

    def find(self, title):
        items = get(YT, "playlistItems", self.h, part="snippet", playlistId=self.uploads, maxResults=50)
        for i in items.get("items", []):
            if i["snippet"]["title"].strip() == title.strip():
                return "https://youtube.com/shorts/" + i["snippet"]["resourceId"]["videoId"]

    def short(self, row):
        found = self.find(row["title"])
        if found:
            return found
        with urllib.request.urlopen(RAW + row["file"], timeout=300) as r:
            video = r.read()
        tags = [w[1:] for w in row["caption"].split() if w.startswith("#")]
        meta = {"snippet": {"title": row["title"], "description": row["caption"], "tags": tags,
                            "categoryId": "22", "defaultLanguage": "hi", "defaultAudioLanguage": "hi"},
                "status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False}}
        _, h = request("https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status",
                       {**self.h, "Content-Type": "application/json; charset=UTF-8",
                        "X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(len(video))},
                       json.dumps(meta).encode(), "POST")
        v = request(h["Location"], {**self.h, "Content-Type": "video/mp4"}, video, "PUT", 900)[0]
        if v.get("status", {}).get("privacyStatus") != "public":
            print("WARNING: YouTube did not make it public:", v.get("status"))
        return "https://youtube.com/shorts/" + v["id"]


# ---------- commands ----------
def lines(path):
    return [l.strip() for l in open(path, encoding="utf-8")] if os.path.exists(path) else []


def load_status():
    return json.load(open(STATUS, encoding="utf-8")) if os.path.exists(STATUS) else {}


def check():
    status = {}
    for name, cls in (("instagram", Instagram), ("youtube", YouTube)):
        try:
            c = cls()
            status[name], status[name + "_note"] = "on", "OK " + json.dumps(getattr(c, "quota", ""))
        except ApiError as e:
            status[name], status[name + "_note"] = "off", str(e)
        print(f"{name}: {status[name].upper()} - {status[name + '_note']}")
    status["checked"] = dt.datetime.now(IST).strftime("%Y-%m-%d %H:%M IST")
    json.dump(status, open(STATUS, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return 0


def post():
    now = dt.datetime.now(IST)
    day = now.date().isoformat()
    hour = 17 if POST_HOUR == 12 and day >= NOON_MOVES_TO_17_FROM else POST_HOUR
    find_row = lambda: next((r for r in csv.DictReader(open(SCHEDULE, encoding="utf-8"))
                             if r["date"] == day and r["approved"].strip().lower() == "yes"), None)
    if not find_row():
        print("No reel today:", day)
        return 0
    wait = (now.replace(hour=hour, minute=0, second=0, microsecond=0) - now).total_seconds()
    if wait > 3600:
        print(f"Too early: this only posts from {hour - 1}:00 IST on.")
        return 0
    if wait > 0:
        print(f"Waiting {wait:.0f} s for {hour}:00 IST")
        time.sleep(wait)
        if env("GITHUB_ACTIONS"):       # a late "no" must still count
            subprocess.run(["git", "pull", "-q", "--rebase"], check=True)
    row = find_row()
    if not row or day in lines(HOLD):
        print("Held today:", day)
        return 0
    status, done, failed = load_status(), lines(LOG), False
    for name, cls, steps in (("instagram", Instagram, ("reel", "story")), ("youtube", YouTube, ("short",))):
        todo = [s for s in steps if not any(l.startswith(f"{day}|{name}-{s}|") for l in done)]
        if not todo:
            continue
        if status.get(name) != "on":
            print(f"{name}: not switched on yet")
            failed = True
            continue
        try:
            client = cls()
            for s in todo:
                result = getattr(client, s)(row)
                print(f"{name} {s}: {result}")
                with open(LOG, "a", encoding="utf-8") as f:
                    f.write(f"{day}|{name}-{s}|{row['file']}|{result}\n")
        except (ApiError, KeyError, OSError) as e:
            print(f"{name} FAILED: {type(e).__name__}: {e}")
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit({"check": check, "post": post}[sys.argv[1]]())
