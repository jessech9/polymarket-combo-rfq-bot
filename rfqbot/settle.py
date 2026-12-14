"""Settlement fetcher: resolution of every leg market seen in the RFQ feed.

    python3 -m rfqbot.settle            # check all known markets not yet resolved
    python3 -m rfqbot.settle --loop 30  # repeat every 30 minutes

Gamma returns closed markets from /markets/keyset only with closed=true; each record has outcomePrices
(["1","0"] = outcome 0 won, ["0","1"] = outcome 1 won, ["0.5","0.5"] = void/split) and closedTime.
Raw records -> data/raw/settle-YYYYMMDD.<part>.jsonl.gz; table -> data/norm/settle/latest.parquet with
market, y0 (payout of outcome 0: 1, 0 or 0.5), resolved_ms (closedTime). The backtest applies a settlement only at
resolved_ms, so results never leak into earlier decisions.
"""
import argparse, glob, gzip, json, os, pathlib, time
from concurrent.futures import ThreadPoolExecutor
import pandas as pd, requests
from rfqbot.store import read_gz, NORM, RAW

S = requests.Session()
PART = time.strftime("p%Y%m%d%H%M%S", time.gmtime()) + f"-{os.getpid()}"


def ts_ms(s):
    if not s:
        return None
    s = s.replace(" ", "T")
    s = s[:26] + s[26:].replace("+00", "+00:00") if "+00" in s and "+00:" not in s else s
    try:
        return int(pd.Timestamp(s).timestamp() * 1000)
    except Exception:
        return None


def fetch(ids):
    for i in range(5):
        try:
            r = S.get("https://gamma-api.polymarket.com/markets/keyset",
                      params=[("position_ids", x) for x in ids] + [("closed", "true"), ("limit", "100")], timeout=30)
            if r.status_code == 429:
                time.sleep(2 ** i); continue
            r.raise_for_status()
            return r.json().get("markets", [])
        except requests.RequestException:
            time.sleep(2 ** i)
    return []


def load_table():
    p = NORM / "settle" / "latest.parquet"
    return pd.read_parquet(p) if p.exists() else pd.DataFrame(columns=["market", "y0", "resolved_ms", "status"])


def run_once():
    mk = pd.read_parquet(NORM / "markets" / "latest.parquet")
    have = load_table()
    done = set(have.market)
    todo = mk[(mk.side == 0) & ~mk.market.isin(done)]
    # only markets whose scheduled end/start has passed can be resolved
    now = pd.Timestamp.utcnow()
    t_end = pd.to_datetime(todo.end, utc=True, errors="coerce")
    t_start = pd.to_datetime(todo.start, utc=True, errors="coerce")
    due = todo[(t_end <= now) | (t_start <= now - pd.Timedelta(hours=2))]
    ids = list(due.pos)
    chunks = [ids[i:i + 50] for i in range(0, len(ids), 50)]
    rows = []
    with gzip.open(RAW / f"settle-{time.strftime('%Y%m%d', time.gmtime())}.{PART}.jsonl.gz", "at") as f, \
            ThreadPoolExecutor(6) as ex:
        for res in ex.map(fetch, chunks):
            for m in res:
                f.write(json.dumps({"t_ms": int(time.time() * 1000), "market": m}) + "\n")
                try:
                    op = [float(x) for x in json.loads(m.get("outcomePrices") or "[]")]
                except ValueError:
                    continue
                if not m.get("closed") or len(op) != 2 or op[0] + op[1] < 0.99 or op[0] not in (0.0, 0.5, 1.0):
                    continue
                rows.append({"market": str(m["id"]), "y0": op[0], "resolved_ms": ts_ms(m.get("closedTime")),
                             "status": m.get("umaResolutionStatus")})
    new = pd.DataFrame(rows)
    out = (pd.concat([have, new]) if len(have) else new).drop_duplicates("market", keep="last") if len(new) else have
    (NORM / "settle").mkdir(parents=True, exist_ok=True)
    tmp = NORM / "settle" / ".latest.parquet.tmp"
    out.to_parquet(tmp, index=False)
    os.replace(tmp, NORM / "settle" / "latest.parquet")    # atomic, so a concurrent backtest never reads half a file
    print(time.strftime("%H:%M:%S"), f"checked {len(ids)} due markets, {len(new)} newly resolved, "
          f"{len(out)} resolved in total", flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--loop", type=float, default=0, help="minutes between runs (0 = once)")
    a = ap.parse_args()
    while True:
        try:
            run_once()
        except Exception as e:
            print("settle run failed:", type(e).__name__, e, flush=True)
        if not a.loop:
            break
        time.sleep(60 * a.loop)
