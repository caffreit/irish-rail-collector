"""Every train on chosen days, from Irish Rail's public feed. Resumable: each reply is saved raw as it arrives.

The feed cannot list past trains, so a sweep asks for every number under a letter (E = DART, A = intercity,
D and P = commuter, down and up). Ordinary weekdays keep the same codes all year, so they ask only for codes a
sweep has found. Weekends and holidays change codes from week to week, so they ask for every number in the
hundreds DARTs use, and skip other trains.

python -m scripts.rail_days sweep 2026-12-01 E,A,D,P     every code from E000 to P999 on one day
python -m scripts.rail_days fetch 2026-09-01 2026-11-30 E,A,D,P [mon,tue,...]   known codes on each day
python -m scripts.rail_days plan 2026-01-01 2026-12-27 E,A,D,P [mon,tue,...]    how long that would take
"""
import datetime as D, re, sqlite3, sys, time, urllib.error, urllib.parse, urllib.request, zlib
from pathlib import Path

URL = "http://api.irishrail.ie/realtime/realtime.asmx/getTrainMovementsXML?"
DB = Path(__file__).resolve().parents[1] / "data/history/rail.sqlite"  # git-ignored folder
PAUSE = .3
LINE = {"MHIDE", "HWTHJ", "CNLLY", "TARA", "PERSE", "GCDK", "LDWNE", "DLERY", "BRAY"}  # stations on DART track
DAYS = "mon tue wed thu fri sat sun".split()


def db():
    DB.parent.mkdir(exist_ok=True); c = sqlite3.connect(DB, timeout=60); c.execute("pragma journal_mode=wal")
    c.execute("create table if not exists reply (day text, code text, stops int, xml blob, primary key (day, code)) without rowid"); return c


def parse(xml):
    return [{k: v.strip() for k, v in re.findall(r"<(\w+)>([^<]*)</\1>", b)} for b in re.findall(r"<objTrainMovements>(.*?)</objTrainMovements>", xml, re.S)]


def get(code, day):
    """Raw reply. Retries with a growing wait, then gives up loudly so a failure is never saved as 'no train'."""
    for wait in (5, 30, 120, 300, 0):
        try:
            x = urllib.request.urlopen(URL + urllib.parse.urlencode(dict(TrainId=code, TrainDate=day.strftime("%d %b %Y"))), timeout=30).read().decode()
            if "<ArrayOfObjTrainMovements" in x: return x
            err = x[:200]
        except (urllib.error.URLError, OSError) as e: err = e
        print(f"  {code} {day}: {err}; waiting {wait}s", flush=True); time.sleep(wait)
    raise SystemExit("feed not answering; run the same command again to resume")


def fetch(c, day, codes):
    assert day < D.date.today(), "that day is not finished"
    have = {r[0] for r in c.execute("select code from reply where day=?", (str(day),))}
    for code in codes:
        if code in have: continue
        x = get(code, day); c.execute("insert or ignore into reply values (?,?,?,?)", (str(day), code, x.count("<objTrainMovements>"), zlib.compress(x.encode(), 9))); c.commit(); time.sleep(PAUSE)
    n = c.execute("select sum(stops>0) from reply where day=?", (str(day),)).fetchone()[0]; print(day, day.strftime("%a"), n, "trains", flush=True); return n


def special(d):
    """Weekends, bank holidays and Christmas week, when codes are not the weekday ones."""
    y = d.year; g = y % 19; c = y // 100; h = (c - c // 4 - (8 * c + 13) // 25 + 19 * g + 15) % 30; i = h - h // 28 * (1 - 29 // (h + 1) * ((21 - g) // 11))
    j = (y + y // 4 + i + 2 - c + c // 4) % 7; easter = D.date(y, 3, 28) + D.timedelta(i - j)
    monday = d.weekday() == 0 and (d.day < 8 and d.month in (2, 5, 6, 8) or d.day > 24 and d.month == 10)
    return d.weekday() > 4 or monday or d == easter + D.timedelta(1) or (d.month, d.day) in ((1, 1), (3, 17)) or d.month == 12 and d.day > 23


def known(c, letters, year):
    """Codes seen on ordinary weekdays that year. Trains other than DARTs only count if they use DART track."""
    out = set()
    for day, code, xml in c.execute("select day, code, xml from reply where stops>0 and day like ?", (f"{year}-%",)):
        if code[0] in letters and code not in out and not special(D.date.fromisoformat(day)):
            if code[0] == "E" or LINE & {s.get("LocationCode") for s in parse(zlib.decompress(xml).decode())}: out.add(code)
    return sorted(out)


def blocks(c):
    """Every number in each hundred that any DART has used."""
    return [f"{b}{n:02d}" for b in sorted({r[0][:2] for r in c.execute("select distinct code from reply where stops>0 and code like 'E%'")}) for n in range(100)]


def span(a, b, only):
    return [a + D.timedelta(i) for i in range((b - a).days + 1) if DAYS[(a + D.timedelta(i)).weekday()] in only]


if __name__ == "__main__":
    c = db(); what, a = sys.argv[1], D.date.fromisoformat(sys.argv[2])
    if what == "sweep": fetch(c, a, [f"{l}{n:03d}" for l in sys.argv[3].split(",") for n in range(1000)])
    else:
        letters = sys.argv[4].split(","); days = span(a, D.date.fromisoformat(sys.argv[3]), sys.argv[5].split(",") if len(sys.argv) > 5 else DAYS)
        assert days[0].year == days[-1].year, "one year at a time: codes change between years"
        codes, every = known(c, letters, a.year), blocks(c); assert codes, "sweep one ordinary weekday that year first"
        if what == "plan":
            w = sum(not special(d) for d in days); n = w * len(codes) + (len(days) - w) * len(every)
            print(f"{w} weekdays x {len(codes)} codes + {len(days) - w} weekend or holiday days x {len(every)} = {n:,} requests, about {n * (PAUSE + .036) / 3600:.1f} hours")
        else:
            for day in days: fetch(c, day, every if special(day) else codes)
