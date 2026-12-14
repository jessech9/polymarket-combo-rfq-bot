"""Leg market-data recorder: point-in-time prices for every leg that appears in an RFQ.

    python3 -m rfqbot.marketdata            # run forever next to the listener

Why: an RFQ only carries leg position IDs. To price it in the backtest without lookahead we need each leg's market
price *as of the RFQ time*. This process records that while the RFQs happen.

How
- Opens its own connection to the RFQ gateway (same feed as the listener) only to learn which legs are active.
- Metadata: each new leg position ID is resolved once through Gamma /markets/keyset (50 IDs per call) to its market:
  question, event, sport, market type, game start, neg-risk group, CLOB token IDs, and the Gamma best bid/ask at that
  moment. Note: combo position IDs are NOT always CLOB token IDs, so this mapping is required.
  -> data/raw/markets-YYYYMMDD.jsonl.gz (raw Gamma records + fetch time)
- Prices: every --every seconds, the YES CLOB token of every market whose legs were requested in the last --window
  minutes is priced with CLOB POST /midpoints and /spreads (500 tokens per call) ("full" snapshot). Markets seen for
  the first time are priced as soon as their metadata arrives, within ~5-15 s ("new" snapshot), so a brand-new leg
  does not wait a full minute for its first price.
  -> data/raw/md-YYYYMMDD-HH.jsonl.gz, one line per snapshot: {"t_ms", "kind", "mid": {token: p}, "spread": {token: s}}
"""
import argparse, asyncio, gzip, json, os, time, pathlib, random
import requests, websockets

GATEWAY = "wss://combos-rfq-gateway-quoter.polymarket.com/ws/rfq"
GAMMA = "https://gamma-api.polymarket.com/markets/keyset"
CLOB = "https://clob.polymarket.com"
ROOT = pathlib.Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"

seen = {}            # leg position id -> last time (s) it appeared in an RFQ
pos_market = {}      # leg position id -> market id (or None if Gamma did not know it)
market_yes = {}      # market id -> YES CLOB token id
pending = set()      # position ids waiting for metadata
S = requests.Session()


def now_ms():
    return int(time.time() * 1000)


PART = time.strftime("p%Y%m%d%H%M%S", time.gmtime()) + f"-{os.getpid()}"


class GzLines:
    def __init__(self, prefix, fmt):
        self.prefix, self.fmt, self.key, self.f = prefix, fmt, None, None

    def write(self, obj):
        k = time.strftime(self.fmt, time.gmtime())
        if k != self.key:
            if self.f:
                self.f.close()
            self.f, self.key = gzip.open(RAW / f"{self.prefix}-{k}.{PART}.jsonl.gz", "at"), k
        self.f.write(json.dumps(obj, separators=(",", ":")) + "\n")
        self.f.flush()


MARKETS = GzLines("markets", "%Y%m%d")
MD = GzLines("md", "%Y%m%d-%H")


async def watch_feed():
    """Track legs seen in RFQ requests and trades. Reconnects with backoff."""
    backoff = 1
    while True:
        try:
            async with websockets.connect(GATEWAY, open_timeout=15, max_size=2 ** 22) as ws:
                backoff = 1
                while True:
                    m = json.loads(await asyncio.wait_for(ws.recv(), timeout=120))
                    if m.get("type") in ("RFQ_REQUEST", "RFQ_TRADE"):
                        t = time.time()
                        for p in m.get("leg_position_ids", []):
                            if p not in pos_market and p not in seen:
                                pending.add(p)
                            seen[p] = t
        except Exception as e:
            print(time.strftime("%H:%M:%S"), "feed dropped:", type(e).__name__, str(e)[:100], flush=True)
            await asyncio.sleep(backoff * (0.5 + random.random()))
            backoff = min(60, backoff * 2)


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


async def fetch_metadata():
    while True:
        batch = list(pending)[:2000]
        if batch:
            chunks = [batch[i:i + 50] for i in range(0, len(batch), 50)]
            for i in range(0, len(chunks), 4):
                results = await asyncio.gather(*[asyncio.to_thread(gamma_batch, c) for c in chunks[i:i + 4]])
                t = now_ms()
                for c, ms in zip(chunks[i:i + 4], results):
                    if ms is None:
                        continue                           # retry next round
                    for m in ms:
                        MARKETS.write({"t_ms": t, "market": m})
                        toks = json.loads(m.get("clobTokenIds") or "[]")
                        if toks:
                            market_yes[m["id"]] = toks[0]
                        for p in m.get("positionIds") or []:
                            pos_market[p] = m["id"]
                    for p in c:
                        pos_market.setdefault(p, None)     # unknown to Gamma: do not ask again
                        pending.discard(p)
                    # fast path: price newly mapped markets right away instead of waiting for the next snapshot
                    new_toks = sorted({market_yes[m["id"]] for m in ms if m["id"] in market_yes})
                    if new_toks:
                        await write_snapshot(new_toks, kind="new")
        await asyncio.sleep(5)


async def write_snapshot(toks, kind):
    mid, spr = {}, {}
    for i in range(0, len(toks), 500):
        ch = toks[i:i + 500]
        a, b = await asyncio.gather(asyncio.to_thread(clob_batch, "midpoints", ch), asyncio.to_thread(clob_batch, "spreads", ch))
        mid.update(a); spr.update(b)
    MD.write({"t_ms": now_ms(), "kind": kind, "asked": len(toks), "mid": mid, "spread": spr})
    return len(mid)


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


async def snapshot_prices(every, window):
    while True:
        t0 = time.time()
        cut = t0 - 60 * window
        mkts = {pos_market.get(p) for p, t in list(seen.items()) if t >= cut}
        toks = sorted({market_yes[m] for m in mkts if m in market_yes})
        if toks:
            got = await write_snapshot(toks, kind="full")
            print(time.strftime("%H:%M:%S"), f"snapshot {got}/{len(toks)} priced, legs known {len(pos_market)}, "
                  f"pending {len(pending)}", flush=True)
        await asyncio.sleep(max(1, every - (time.time() - t0)))


async def main(every, window):
    RAW.mkdir(parents=True, exist_ok=True)
    await asyncio.gather(watch_feed(), fetch_metadata(), snapshot_prices(every, window))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--every", type=float, default=60, help="seconds between price snapshots")
    ap.add_argument("--window", type=float, default=60, help="price legs requested in the last N minutes")
    a = ap.parse_args()
    asyncio.run(main(a.every, a.window))
