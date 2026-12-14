"""Live paper trading: the same bot as the backtest, on the live RFQ feed. Never sends a quote to Polymarket.

    python3 -m rfqbot.paper                 # runs until stopped; status line every minute
    python3 -m rfqbot.paper --minutes 30

- RFQ_REQUEST -> price, risk check, paper quote (bot.on_request), with the leg prices this process keeps current:
  legs are mapped through Gamma the first time they appear and priced right away, then every 60 s while active.
- RFQ_TRADE -> if our paper quote was at least as good as the executed price, it is a paper fill (bot.on_trade, with
  last look against the latest prices).
- Every 15 min: resolutions from Gamma settle paper positions; the book is saved to out/paper/book.pkl and reloaded
  on restart.
Logs (out/paper/): decisions-*.jsonl.gz (every executed / lost / declined quote and a 2% sample of the rest),
fills.jsonl, status.jsonl (one line per minute: equity, exposure, counts).
"""
import argparse, asyncio, gzip, json, os, pathlib, pickle, random, time
from collections import Counter
import pandas as pd, websockets
from rfqbot.marketdata import GATEWAY, gamma_batch, clob_batch
from rfqbot.state import MarketState
from rfqbot.corr import CorrTable
from rfqbot.bot import Bot, stable_frac
from rfqbot.risk import RiskBook

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "out" / "paper"


class Req:
    __slots__ = ("rfq_id", "legs", "direction", "side", "size", "size_unit", "session", "revision", "deadline_ms",
                 "condition_id")

    def __init__(self, m, session, revision):
        self.rfq_id, self.legs = m["rfq_id"], m["leg_position_ids"]
        self.direction, self.side = m["direction"], m["side"]
        self.size = int(m["requested_size"]["value_e6"]) / 1e6
        self.size_unit = m["requested_size"]["unit"]
        self.session, self.revision = session, revision
        self.deadline_ms, self.condition_id = m["submission_deadline"], m["condition_id"]


class Trade:
    __slots__ = ("rfq_id", "price", "shares", "direction")

    def __init__(self, m):
        self.rfq_id, self.direction = m["rfq_id"], m["direction"]
        self.price, self.shares = int(m["price_e6"]) / 1e6, int(m["size_e6"]) / 1e6


class Paper:
    def __init__(self):
        OUT.mkdir(parents=True, exist_ok=True)
        tp = ROOT / "data" / "corr_table.json"
        self.state = MarketState(pd.DataFrame(columns=["pos"]))
        book = OUT / "book.pkl"
        risk = pickle.loads(book.read_bytes()) if book.exists() else RiskBook()
        self.bot = Bot(self.state, CorrTable(json.loads(tp.read_text()) if tp.exists() else {}), risk=risk)
        self.seen, self.pending, self.market_yes = {}, set(), {}
        self.sessions = {}
        self.counts = Counter()
        self.lat = []                                          # decision latency, ms
        self.dec = None
        self.dec_hour = None

    def log_decision(self, rec):
        h = time.strftime("%Y%m%d-%H", time.gmtime())
        if h != self.dec_hour:
            if self.dec:
                self.dec.close()
            self.dec = gzip.open(OUT / f"decisions-{h}.p{os.getpid()}.jsonl.gz", "at")
            self.dec_hour = h
        self.dec.write(json.dumps({k: getattr(rec, k) for k in rec.__slots__}, default=str) + "\n")

    def on_message(self, m):
        t = int(time.time() * 1000)
        kind = m.get("type")
        if kind == "RFQ_REQUEST":
            for p in m["leg_position_ids"]:
                if p not in self.state.pos and p not in self.seen:
                    self.pending.add(p)
                self.seen[p] = t / 1000
            key = (m["requestor_public_id"], m["condition_id"], m["direction"])
            size = m["requested_size"]["value_e6"]
            s = self.sessions.get(key)
            if s is None or t - s[0] > 60_000:
                s = [t, f"{hash(key) & 0xffffffff:x}-{t}", 0, size]
            elif size != s[3]:
                s[2] += 1; s[3] = size
            s[0] = t
            self.sessions[key] = s
            t0 = time.perf_counter()
            rec = self.bot.on_request(Req(m, s[1], s[2]), t)
            self.lat.append(1000 * (time.perf_counter() - t0))
            if m["submission_deadline"] < int(time.time() * 1000):
                self.counts["late_vs_deadline"] += 1           # decision finished after the 400 ms window
            self.counts["rfq"] += 1
            self.counts[rec.status] += 1
            if stable_frac(rec.rfq_id) < 0.02:
                rec.sampled = True
                self.log_decision(rec)
        elif kind == "RFQ_TRADE":
            self.counts["trade"] += 1
            pos = self.bot.on_trade(Trade(m), t)
            x = self.bot.quotes.get(m["rfq_id"])
            if x is not None:
                rec = x[0]
                self.counts[rec.status] += 1
                self.log_decision(rec)
            if pos is not None:
                with open(OUT / "fills.jsonl", "a") as f:
                    f.write(json.dumps({k: getattr(pos, k) for k in ("rfq_id", "t_ms", "direction", "shares", "price",
                                                                     "fair", "n_legs", "max_loss")} | pos.tag) + "\n")

    async def feed(self, stop_at):
        backoff = 1
        while stop_at is None or time.time() < stop_at:
            try:
                async with websockets.connect(GATEWAY, open_timeout=15, max_size=2 ** 22) as ws:
                    backoff = 1
                    while stop_at is None or time.time() < stop_at:
                        self.on_message(json.loads(await asyncio.wait_for(ws.recv(), timeout=120)))
                        if len(self.bot.quotes) > 200_000:            # keep memory bounded: drop finished RFQs
                            cut = int(time.time() * 1000) - 120_000
                            self.bot.quotes = {k: v for k, v in self.bot.quotes.items() if v[0].t_ms >= cut}
            except Exception as e:
                print(time.strftime("%H:%M:%S"), "feed dropped:", type(e).__name__, str(e)[:100], flush=True)
                await asyncio.sleep(backoff * (0.5 + random.random()))
                backoff = min(60, backoff * 2)

    async def metadata(self):
        while True:
            batch = list(self.pending)[:2000]
            for i in range(0, len(batch), 50):
                c = batch[i:i + 50]
                ms = await asyncio.to_thread(gamma_batch, c)
                if ms is None:
                    continue
                t = int(time.time() * 1000)
                new = []
                for m in ms:
                    k = self.state.add_gamma(m, t)
                    if k.clob_yes:
                        self.market_yes[k.id] = k.clob_yes
                        new.append(k.clob_yes)
                for p in c:
                    self.pending.discard(p)
                if new:
                    await self.price(new)
            await asyncio.sleep(3)

    async def price(self, toks):
        for i in range(0, len(toks), 500):
            ch = toks[i:i + 500]
            a, b = await asyncio.gather(asyncio.to_thread(clob_batch, "midpoints", ch),
                                        asyncio.to_thread(clob_batch, "spreads", ch))
            t = int(time.time() * 1000)
            ks = list(a)
            self.state.apply_snapshot(t, ks, [float(a[k]) for k in ks],
                                      [float(b[k]) if k in b else float("nan") for k in ks])

    async def snapshots(self):
        while True:
            t0 = time.time()
            cut = t0 - 3600
            toks = {self.state.pos[p][2] for p, ts in list(self.seen.items()) if ts >= cut and p in self.state.pos}
            await self.price(sorted(x for x in toks if x))
            await asyncio.sleep(max(1, 60 - (time.time() - t0)))

    async def status(self):
        while True:
            await asyncio.sleep(60)
            rb = self.bot.risk
            lat = sorted(self.lat[-50_000:]); self.lat = []
            pct = (lambda q: round(lat[int(q * (len(lat) - 1))], 3)) if lat else (lambda q: None)
            line = {"t": time.strftime("%Y-%m-%d %H:%M:%S"), "equity": round(rb.equity(), 2),
                    "latency_ms_p50": pct(0.5), "latency_ms_p99": pct(0.99),
                    "realized": round(rb.cash_pnl, 2), "open": len(rb.positions), "collateral": round(rb.collateral, 2),
                    "max_game": round(max(rb.game_ml.values(), default=0), 2), **self.counts}
            with open(OUT / "status.jsonl", "a") as f:
                f.write(json.dumps(line) + "\n")
            print(line, flush=True)

    async def settle_loop(self):
        from rfqbot.backtest import settle_info
        import requests
        while True:
            await asyncio.sleep(900)
            mids = {m for pos in self.bot.risk.positions.values() for (_, m, _, _, _) in pos.legs}
            pos_ids = [pid for pos in self.bot.risk.positions.values() for (pid, m, side, _, _) in pos.legs]
            S = {}
            for i in range(0, len(pos_ids), 50):
                def f(ids=pos_ids[i:i + 50]):
                    r = requests.get("https://gamma-api.polymarket.com/markets/keyset",
                                     params=[("position_ids", x) for x in ids] + [("closed", "true")], timeout=30)
                    return r.json().get("markets", []) if r.ok else []
                for m in await asyncio.to_thread(f):
                    try:
                        op = [float(x) for x in json.loads(m["outcomePrices"])]
                    except Exception:
                        continue
                    if m.get("closed") and op[0] in (0.0, 0.5, 1.0):
                        S[str(m["id"])] = (op[0], 0)
            for k, pos in list(self.bot.risk.positions.items()):
                s = settle_info(pos.legs, S)
                if s is not None:
                    pnl = self.bot.risk.settle(k, s[1])
                    with open(OUT / "settlements.jsonl", "a") as f:
                        f.write(json.dumps({"rfq_id": k, "outcome": s[1], "pnl": pnl, "t": time.time()}) + "\n")
            (OUT / "book.pkl").write_bytes(pickle.dumps(self.bot.risk))

    async def run(self, minutes):
        stop_at = time.time() + 60 * minutes if minutes else None
        tasks = [asyncio.create_task(x) for x in (self.metadata(), self.snapshots(), self.status(), self.settle_loop())]
        await self.feed(stop_at)
        for t in tasks:
            t.cancel()
        (OUT / "book.pkl").write_bytes(pickle.dumps(self.bot.risk))
        print("stopped; book saved", dict(self.counts), flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=None)
    a = ap.parse_args()
    asyncio.run(Paper().run(a.minutes))
