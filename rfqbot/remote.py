"""Compact always-on recorder for a small server (e.g. a PythonAnywhere always-on task).

    python3 -u remote.py --out ~/rfq-recorder/data/raw          # forever
    python3 -u remote.py --out /tmp/rfqtest --minutes 30        # test run

Standalone (needs only `requests` and `websockets`). It records the same feed as rfqbot/listener.py +
rfqbot/marketdata.py, in the same file formats, but keeps only what the backtest uses, so it fits in ~0.2-0.3 GB/day
instead of ~7 GB/day:
- RFQ_REQUEST: held in memory for 90 s. Kept if it traded in that time (its RFQ_TRADE arrives 8-16 s later) or if it
  is in the fixed hash sample (blake2b(rfq_id) < SAMPLE, the same rule as the backtest's --sample, so a backtest with
  --sample <= SAMPLE replays exactly the same RFQs as from a full recording). Everything else is dropped.
- RFQ_TRADE, RFQ_UNMET_DEMAND_SUMMARY and any other message: always kept.
- REMOTE_COUNTS (written once a minute): the exact number of RFQ_REQUEST messages received, so reported totals stay
  exact although most requests are not stored.
- Leg metadata (Gamma) and leg prices (CLOB midpoints + spreads, once a minute for every market requested in the last
  60 min, at once for new ones), like rfqbot/marketdata.py. To save space each price file lists a long token ID once
  ({"kind": "dict"}) and uses a short key for it afterwards; rfqbot/store.py reads both forms.
Lost compared with a full recording: draft-session and revision counts become approximate (most re-sends of an open
slip are dropped). Paper only: this never sends a quote.
"""
import argparse, asyncio, gzip, hashlib, json, os, pathlib, random, re, signal, time
from collections import OrderedDict
import requests, websockets

GATEWAY = "wss://combos-rfq-gateway-quoter.polymarket.com/ws/rfq"
GAMMA = "https://gamma-api.polymarket.com/markets/keyset"
CLOB = "https://clob.polymarket.com"
SAMPLE = 0.005            # keep this fraction of non-traded RFQs (the backtest default)
HOLD_S = 90               # how long a request waits for its trade
PART = time.strftime("p%Y%m%d%H%M%S", time.gmtime()) + f"-{os.getpid()}-remote"

RE_TYPE = re.compile(r'"type"\s*:\s*"([A-Z_]+)"')
RE_ID = re.compile(r'"rfq_id"\s*:\s*"([^"]+)"')
RE_LEGS = re.compile(r'"leg_position_ids"\s*:\s*\[([^\]]*)\]')
RE_NUM = re.compile(r'"(\d+)"')

S = requests.Session()
OUT = None
stats = {"requests": 0, "kept_traded": 0, "kept_sample": 0, "trades": 0, "other": 0, "snapshots": 0, "drops": 0}


def now_ms():
    return int(time.time() * 1000)


def stable_frac(s):
    return int(hashlib.blake2b(s.encode(), digest_size=8).hexdigest(), 16) / 2 ** 64


class HourFiles:
    """gzip JSONL files named <prefix><YYYYMMDD-HH or YYYYMMDD>.<PART>.jsonl.gz, chosen by the record's own time."""

    def __init__(self, prefix, fmt):
        self.prefix, self.fmt, self.files = prefix, fmt, {}

    def get(self, t_ms):
        k = time.strftime(self.fmt, time.gmtime(t_ms / 1000))
        f = self.files.get(k)
        if f is None:
            f = self.files[k] = gzip.open(OUT / f"{self.prefix}{k}.{PART}.jsonl.gz", "at", compresslevel=6)
            for old in sorted(self.files)[:-2]:            # keep at most two open (an hour boundary)
                self.files.pop(old).close()
        return k, f

    def flush(self):
        for f in self.files.values():
            f.flush()

    def close(self):
        for f in self.files.values():
            f.close()
        self.files = {}


RFQ = HourFiles("", "%Y%m%d-%H")
MARKETS = HourFiles("markets-", "%Y%m%d")
MD = HourFiles("md-", "%Y%m%d-%H")
md_keys = {}              # file key -> {token: short key} already declared in that file


def write_raw(t_ms, conn, frame):
    _, f = RFQ.get(t_ms)
    f.write('{"recv_ms":%d,"conn":"%s","msg":%s}\n' % (t_ms, conn, frame.strip()))


def conn_log(event, **kw):
    with open(OUT / "connections-remote.jsonl", "a") as f:
        f.write(json.dumps({"t_ms": now_ms(), "event": event, **kw}) + "\n")


# ---------------- feed ----------------
held = OrderedDict()      # rfq_id -> (recv_ms, conn, frame)
seen = {}                 # leg position id -> last time (s) requested
pos_market, market_yes, pending = {}, {}, set()
minute = {"start": now_ms() // 60000 * 60000, "n": 0}


def on_frame(conn, frame, t):
    m = RE_TYPE.search(frame[:200]) or RE_TYPE.search(frame)
    kind = m.group(1) if m else "UNPARSED"
    if kind == "RFQ_REQUEST":
        stats["requests"] += 1
        minute["n"] += 1
        rid = RE_ID.search(frame)
        if rid:
            held[rid.group(1)] = (t, conn, frame)
        lg = RE_LEGS.search(frame)
        if lg:
            ts = t / 1000
            for p in RE_NUM.findall(lg.group(1)):
                if p not in seen and p not in pos_market:
                    pending.add(p)
                seen[p] = ts
    elif kind == "RFQ_TRADE":
        stats["trades"] += 1
        rid = RE_ID.search(frame)
        if rid and rid.group(1) in held:
            rt, rc, rf = held.pop(rid.group(1))
            write_raw(rt, rc, rf)
            stats["kept_traded"] += 1
        write_raw(t, conn, frame)
    else:
        stats["other"] += 1
        write_raw(t, conn, frame if frame.lstrip().startswith("{") else json.dumps(frame))


def release_held(t):
    cut = t - HOLD_S * 1000
    while held:
        rid, (rt, rc, rf) = next(iter(held.items()))
        if rt > cut:
            break
        held.popitem(last=False)
        if stable_frac(rid) < SAMPLE:
            write_raw(rt, rc, rf)
            stats["kept_sample"] += 1


def roll_minute(t, conn):
    m0 = t // 60000 * 60000
    if m0 > minute["start"]:
        write_raw(t, conn or "-", json.dumps({"type": "REMOTE_COUNTS", "minute_ms": minute["start"],
                                               "rfq_requests": minute["n"], "sample": SAMPLE}))
        minute["start"], minute["n"] = m0, 0


async def feed(stop_at, idle=120):
    backoff = 1.0
    while stop_at is None or time.time() < stop_at:
        conn = "r" + os.urandom(4).hex()[:7]          # "r" marks the compact recorder (store.py counts)
        t_open = time.time()
        try:
            async with websockets.connect(GATEWAY, open_timeout=15, ping_interval=None, max_size=2 ** 22) as ws:
                conn_log("open", conn=conn)
                while stop_at is None or time.time() < stop_at:
                    frame = await asyncio.wait_for(ws.recv(), timeout=idle)
                    t = now_ms()
                    if isinstance(frame, bytes):
                        frame = frame.decode("utf-8", "replace")
                    on_frame(conn, frame, t)
                    release_held(t)
                    roll_minute(t, conn)
                    if time.time() - t_open > 60:
                        backoff = 1.0
            conn_log("close", conn=conn, reason="stop")
        except asyncio.CancelledError:
            conn_log("close", conn=conn, reason="cancelled"); raise
        except Exception as e:
            stats["drops"] += 1
            conn_log("drop", conn=conn, reason=f"{type(e).__name__}: {str(e)[:200]}", up_s=round(time.time() - t_open, 1))
            print(time.strftime("%H:%M:%S"), f"feed dropped ({type(e).__name__}: {str(e)[:100]}), retry in {backoff:.0f}s",
                  flush=True)
            await asyncio.sleep(backoff * (0.5 + random.random()))
            backoff = min(60.0, backoff * 2)


# ---------------- metadata and prices ----------------
def gamma_batch(ids):
    for i in range(5):
        try:
            r = S.get(GAMMA, params=[("position_ids", x) for x in ids] + [("limit", "100")], timeout=30)
            if r.status_code == 429:
                time.sleep(2 ** i); continue
            r.raise_for_status()
            return r.json().get("markets", [])
        except requests.RequestException:
            time.sleep(2 ** i)
    return None


def clob_batch(ep, toks):
    for i in range(4):
        try:
            r = S.post(f"{CLOB}/{ep}", json=[{"token_id": x} for x in toks], timeout=30)
            if r.status_code == 429:
                time.sleep(2 ** i); continue
            r.raise_for_status()
            return r.json()
        except requests.RequestException:
            time.sleep(2 ** i)
    return {}


async def write_snapshot(toks, kind):
    mid, spr = {}, {}
    for i in range(0, len(toks), 500):
        ch = toks[i:i + 500]
        a, b = await asyncio.gather(asyncio.to_thread(clob_batch, "midpoints", ch),
                                    asyncio.to_thread(clob_batch, "spreads", ch))
        mid.update(a); spr.update(b)
    t = now_ms()
    k, f = MD.get(t)
    keys = md_keys.setdefault(k, {})
    new = {}
    for tok in set(mid) | set(spr):
        if tok not in keys:
            keys[tok] = new[tok] = format(len(keys), "x")
    if new:
        f.write(json.dumps({"t_ms": t, "kind": "dict", "ids": {v: tok for tok, v in new.items()}},
                           separators=(",", ":")) + "\n")
    f.write(json.dumps({"t_ms": t, "kind": kind, "asked": len(toks), "mid": {keys[x]: v for x, v in mid.items()},
                        "spread": {keys[x]: v for x, v in spr.items()}}, separators=(",", ":")) + "\n")
    for old in [x for x in md_keys if x not in MD.files]:
        md_keys.pop(old)
    stats["snapshots"] += 1
    return len(mid)


async def metadata():
    while True:
        batch = list(pending)[:2000]
        if batch:
            chunks = [batch[i:i + 50] for i in range(0, len(batch), 50)]
            for i in range(0, len(chunks), 4):
                results = await asyncio.gather(*[asyncio.to_thread(gamma_batch, c) for c in chunks[i:i + 4]])
                t = now_ms()
                _, f = MARKETS.get(t)
                for c, ms in zip(chunks[i:i + 4], results):
                    if ms is None:
                        continue
                    for m in ms:
                        f.write(json.dumps({"t_ms": t, "market": m}, separators=(",", ":")) + "\n")
                        toks = json.loads(m.get("clobTokenIds") or "[]")
                        if toks:
                            market_yes[m["id"]] = toks[0]
                        for p in m.get("positionIds") or []:
                            pos_market[p] = m["id"]
                    for p in c:
                        pos_market.setdefault(p, None)
                        pending.discard(p)
                    new_toks = sorted({market_yes[m["id"]] for m in ms if m["id"] in market_yes})
                    if new_toks:
                        await write_snapshot(new_toks, "new")
        await asyncio.sleep(5)


async def prices(every=60, window_min=60):
    while True:
        t0 = time.time()
        cut = t0 - 60 * window_min
        for p in [p for p, ts in seen.items() if ts < cut - 3600]:
            seen.pop(p)                                         # forget legs idle for 2 h (bounded memory)
        mk = {pos_market.get(p) for p, ts in list(seen.items()) if ts >= cut}
        toks = sorted({market_yes[m] for m in mk if m in market_yes})
        if toks:
            await write_snapshot(toks, "full")
        await asyncio.sleep(max(1, every - (time.time() - t0)))


async def housekeeping(stop_at):
    last = time.time()
    while stop_at is None or time.time() < stop_at:
        await asyncio.sleep(5)
        RFQ.flush(); MARKETS.flush(); MD.flush()
        if time.time() - last >= 600:
            mb = sum(p.stat().st_size for p in OUT.glob("*.gz")) / 1e6
            print(time.strftime("%Y-%m-%d %H:%M:%S"), stats, f"held {len(held)}, legs {len(seen)}, "
                  f"data {mb:,.0f} MB", flush=True)
            last = time.time()


async def run(stop_at):
    tasks = [asyncio.create_task(x) for x in (feed(stop_at), metadata(), prices(), housekeeping(stop_at))]
    try:
        await tasks[0]
    finally:
        for x in tasks[1:]:
            x.cancel()
        release_held(now_ms() + HOLD_S * 1000)               # write the sampled requests still held
        roll_minute(now_ms() + 60000, "r-stop")              # and the count of the last (partial) minute
        RFQ.close(); MARKETS.close(); MD.close()
        print("final", stats, flush=True)


def main():
    global OUT
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(pathlib.Path.home() / "rfq-recorder" / "data" / "raw"))
    ap.add_argument("--minutes", type=float, default=None)
    a = ap.parse_args()
    OUT = pathlib.Path(os.path.expanduser(a.out))
    OUT.mkdir(parents=True, exist_ok=True)
    stop_at = time.time() + 60 * a.minutes if a.minutes else None
    print(time.strftime("%Y-%m-%d %H:%M:%S"), "recording to", OUT, "sample", SAMPLE, flush=True)
    loop = asyncio.new_event_loop()
    task = loop.create_task(run(stop_at))
    for s in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(s, task.cancel)
    try:
        loop.run_until_complete(task)
    except asyncio.CancelledError:
        print("stopped", flush=True)


if __name__ == "__main__":
    main()
