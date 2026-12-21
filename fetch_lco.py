"""2026年度 Live Campus One 公開シラバス → 空き教室用の更新候補。"""
import argparse
import html
import json
import re
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from http.cookiejar import CookieJar
from pathlib import Path

from dataset import convert, make_report, normalize, occupancy_keys

BASE = "https://tgulc.u-gakugei.ac.jp/lco-web/SC_06001B00_21/"
ROOT = Path(__file__).resolve().parent
TITLES = dict(zip(range(2413, 2417), ["教育学部", "特別専攻科", "教職大学院", "修士課程"]))
FIELDS = "講義名 担当教員 クラス タイトル 科目コード 学年 開講学期 曜日・時限".split()


def plain(s):
    return " ".join(normalize(html.unescape(re.sub("<[^>]*>", " ", s))).split())


def token(s):
    m = re.search(r'name="_csrf"\s+value="([^"]+)"', s)
    if not m:
        raise ValueError("セッションまたはフォームを確認できません")
    return m[1]


def listing(s, title):
    m = re.search(r"取得件数は([\d,]+)件", s)
    if m and "表示最大件数" in s:
        return int(m[1].replace(",", "")), {}
    rows = {}
    for idx, body in re.findall(r'<tr\b[^>]*_index="(\d+)"[^>]*>(.*?)</tr>', s, re.S):
        cells = {k: plain(v) for k, v in re.findall(r'<td[^>]*data-label="([^"]+)"[^>]*>(.*?)</td>', body, re.S)}
        if not all(k in cells for k in FIELDS) or idx in rows:
            raise ValueError("一覧の列または行番号が不正")
        row = {k: cells[k] for k in FIELDS}
        if not row["科目コード"] or not row["講義名"] or "2026年度" not in row["タイトル"] or TITLES[title] not in row["タイトル"]:
            raise ValueError("年度・課程・科目コード・講義名を確認してください")
        rows[idx] = row
    if not rows and ("検索結果" not in s or 'id="weekPeriodName"' not in s or re.search(r'<tr[^>]*_index=|data-label="講義名"', s) or "<p>講義名</p></th>" not in s):
        raise ValueError("検索結果の表を確認できません")
    return len(rows), rows


def detail(s, row):
    data = {}
    for k, v in re.findall(r'<tr\b[^>]*>\s*<th[^>]*>(.*?)</th>\s*<td[^>]*>(.*?)</td>', s, re.S):
        data.setdefault(plain(k), plain(v))
    for k in ("科目コード", "クラス", "講義名", "開講学期", "曜日・時限"):
        if data.get(k) != row[k]:
            raise ValueError(f"{row['科目コード']} 一覧と詳細の{k}が一致しません")
    if "講義室" not in data:
        raise ValueError("講義室欄なし")
    return data["講義室"]


class Client:
    def __init__(self, delay):
        self.delay = delay
        self.last = 0
        self.current = None

    def request(self, path, fields=None):
        time.sleep(max(0, self.last + self.delay - time.monotonic()))
        body = urllib.parse.urlencode(fields).encode() if fields else None
        try:
            with self.http.open(BASE + path, body, timeout=45) as response:
                return response.read().decode("utf-8")
        finally:
            self.last = time.monotonic()

    def search(self, query):
        title, week, semester, period = query
        if self.current is None:
            self.http = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
            self.csrf = token(self.request("init"))
        fields = dict.fromkeys("category jikanwariSubjectName staffName practitionerFlag subjectCode numbering subjectName subjectType freeword".split(), "")
        fields.update(title=title, week=week, semester=semester, period=period, _csrf=self.csrf)
        page = self.request("search", fields)
        self.csrf = token(page)
        n, self.rows = listing(page, title)
        self.current = query
        self.indices = ",".join(self.rows)
        return n, self.rows

    def room(self, query, row):
        if self.current != query:
            self.search(query)
        hits = [i for i, r in self.rows.items() if r == row]
        if len(hits) != 1:
            raise ValueError("一覧が変化しました。別の --run で再取得してください")
        page = self.request("linkselect", dict(rowIndex=hits[0], viewRowIndexArray=self.indices, _csrf=self.csrf))
        return detail(page, row)

    def retry(self, fn, *args):
        for i in range(3):
            try:
                return fn(*args)
            except (OSError, ValueError) as e:
                if i == 2 or getattr(e, "code", 0) in (403, 429):
                    raise
                self.current = None
                print("再接続", str(e)[:100], flush=True)
                time.sleep(5 * (i + 1))


def key(row):
    return tuple(row[k] for k in FIELDS)


def inventory(client, query, checks):
    n, rows = client.retry(client.search, query)
    print("検索", query, n, flush=True)
    found = {}
    if n > 1000:
        for pos, choices in [(1, range(1, 10)), (2, (1, 2)), (3, range(1, 8))]:
            if not query[pos]:
                for value in choices:
                    child = list(query)
                    child[pos] = value
                    found.update(inventory(client, child, checks))
                break
        else:
            raise ValueError("分割後も1000件超")
    else:
        found = {key(r): (query, r) for r in rows.values()}
    checks.append(dict(query=query, expected=n, unique=len(found)))
    return found


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2)


def save(path, obj):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(encode(obj), encoding="utf-8")
    tmp.replace(path)


def course(r, room):
    name, term = r["講義名"], r["開講学期"]
    prefix = re.match(r"^【([1-4])T】\s*", name)
    if prefix:
        term = "第" + prefix[1] + "ターム"
        name = name[prefix.end():]
    hours = re.split(r"[,、/・\s]+", r["曜日・時限"])
    places = re.split(r"[,、/・\s]+", re.sub(r"\b([CNSW])\s+(?=\d{3}\b)", r"\1", room)) if room else []
    return dict(course_code=r["科目コード"], course_name=name, class_name=r["クラス"],
                grade=r["学年"].removesuffix("年"), teacher=r["担当教員"], term=term,
                class_hours=hours, places=places)


def build(folder, records, checks, partial, baseline):
    raw = []
    review = []
    for row, room in records:
        c = course(row, room)
        raw.append(c)
        if not room or c["term"] not in ("春学期","秋学期","通年","第1ターム","第2ターム","第3ターム","第4ターム"):
            review.append(c)
        elif re.search(r"[CNSW]\s*\d{3}", room, re.I) and any(
                re.search(r"[CNSW]\s*\d{3}", p, re.I) and not re.fullmatch(r"[CNSW]\d{3}", p, re.I) for p in c["places"]):
            review.append(c)
    metadata = dict(year=2026, source=BASE+"init", retrievedAt=datetime.now(timezone.utc).isoformat())
    schedule, rooms, issues = convert(dict(metadata=metadata, courses=raw))
    for c in schedule["courses"]:
        c["source"] = "Live Campus One 公開シラバス"
    def old(name):
        return json.loads((baseline / (name+"-2026.json")).read_text(encoding="utf-8"))
    report = dict(new=schedule["metadata"], parseIssues=issues, parseIssueCount=len(issues),
                  checks=checks, review=review, partial=partial, compared=bool(baseline))
    if baseline:
        before = old("room-schedule")
        report.update(make_report(before, old("rooms"), schedule, rooms, issues))
        report.update(added=sorted(occupancy_keys(schedule)-occupancy_keys(before)),
                      removed=sorted(occupancy_keys(before)-occupancy_keys(schedule)))
    if partial and baseline:
        for k in ("removed", "roomsRemoved", "occupiedSlotsRemoved", "occupancyRecordsRemoved"):
            report.pop(k)
    dest = folder / ("sample" if partial else "candidate")
    dest.mkdir(exist_ok=True)
    save(dest/"audit.json", [dict(row, 講義室=room) for row, room in records])
    save(dest/"report.json", report)
    save(dest/"room-schedule-2026.json", schedule)
    save(dest/"rooms-2026.json", rooms)
    print(dest, len(schedule["courses"]), "科目", len(rooms["rooms"]), "教室", len(issues)+len(review), "要確認")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run", help="取得単位の名前。同名は再開")
    p.add_argument("--mode", choices=["plan", "sample", "full"], default="plan")
    p.add_argument("--limit", type=int, help="今回の詳細取得上限")
    p.add_argument("--delay", type=float, default=2)
    p.add_argument("--baseline", type=Path, help="比較する旧JSON 2点のフォルダー（任意）")
    args = p.parse_args()
    if args.run is None:
        args.run = input("取得名（例 20261221、再開は同じ名前）> ").strip()
    if not re.fullmatch("[a-zA-Z0-9_-]+", args.run) or not 1 <= args.delay <= 300 or (args.limit is not None and args.limit < 1):
        p.error("run は半角英数字・ハイフン・下線、delay は1〜300秒、limit は正の整数")
    sample = args.mode == "sample"
    folder = ROOT/"lco-runs"/args.run
    folder.mkdir(parents=True, exist_ok=True)
    client = Client(args.delay)
    manifest = folder/"inventory.json"
    if not manifest.exists():
        checks, found = [], {}
        queries = [(2413,3,2,3)] if sample else [(t,"","","") for t in TITLES]
        for q in queries:
            found.update(inventory(client, q, checks))
        save(manifest, dict(sample=sample, checks=checks, rows=list(found.values())))
    plan = json.loads(manifest.read_text(encoding="utf-8"))
    if plan["sample"] != sample:
        p.error("サンプルと全件は別の --run 名を使用してください")
    jobs = [(tuple(q), r) for q, r in plan["rows"] if r["曜日・時限"] not in ("集中講義", "時間割外", "")]
    print("一覧", len(plan["rows"]), "通常時間割の詳細対象", len(jobs))
    if any(c["expected"] != c["unique"] for c in plan["checks"]) or not jobs:
        raise ValueError("件数不一致。inventory.json の checks を確認してください")
    if args.mode == "plan":
        return
    db = sqlite3.connect(folder/"progress.sqlite")
    db.execute("CREATE TABLE IF NOT EXISTS details (id TEXT PRIMARY KEY, room TEXT NOT NULL)")
    done = dict(db.execute("SELECT id, room FROM details"))
    print("取得済み", len(done), "残り", len(jobs)-len(done), flush=True)
    count = 0
    for q, row in jobs:
        uid = encode(key(row))
        if uid in done:
            continue
        if count >= (args.limit or (3 if sample else len(jobs))):
            break
        try:
            room = client.retry(client.room, q, row)
        except (ValueError, OSError) as exc:
            save(folder/"error.json", dict(query=q, row=row, reason=str(exc)[:140]))
            raise SystemExit("取得停止。error.json を確認してください。取得済みの詳細は保持しています。") from exc
        with db:
            db.execute("INSERT INTO details VALUES (?,?)", (uid, room))
        done[uid] = room
        count += 1
        print(f"{len(done)}/{len(jobs)}", row["科目コード"], room, flush=True)
    db.close()
    records = [(r, done[encode(key(r))]) for _, r in jobs if encode(key(r)) in done]
    if sample or len(records) == len(jobs):
        build(folder, records, plan["checks"], sample, args.baseline)
    else:
        print("保存済み。同じ --run で再開できます")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("中断。取得済みの詳細は保存されています")
        raise SystemExit(130)
