"""RFQ listener: connects to the Polymarket combo RFQ quoter gateway, stores every raw message, reconnects safely.

    python3 -m rfqbot.listener                 # listen forever, raw JSONL under data/raw/
    python3 -m rfqbot.listener --minutes 5     # listen for a fixed time (smoke test)

Design
- Raw first: every frame is written, untouched, with our receive time (recv_ms) and a connection id, to an hourly
  gzip JSONL file (data/raw/YYYYMMDD-HH.<part>.jsonl.gz; one part per process start). Normalization happens later (rfqbot/store.py), so a parser bug can never
  lose data: rebuild the database from raw at any time.
- Reconnect: exponential backoff with jitter (1s -> 60s cap), reset after a connection has stayed up for 60s.
  A watchdog closes the socket if nothing arrives for --idle seconds (a silent dead connection looks "open").
- Dedup across reconnects happens in normalization (RFQ_TRADE broadcasts can be replayed after reconnects; the
  docs say to dedupe by rfq_id). Gaps between connections are logged to data/raw/connections.jsonl so the backtest
  knows when we were blind.
- Auth (optional): if POLY_API_KEY / POLY_API_SECRET / POLY_API_PASSPHRASE / POLY_SIGNER / POLY_MAKER are set, the
  auth message is sent first (needed to receive selected-quote messages; RFQ_REQUEST broadcasts arrive without it).
  This bot never submits quotes: it is paper trading only.
"""
import argparse, asyncio, gzip, json, os, random, time, uuid, pathlib, signal
import websockets

URL = "wss://combos-rfq-gateway-quoter.polymarket.com/ws/rfq"
ROOT = pathlib.Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"


def now_ms():
    return int(time.time() * 1000)


PART = time.strftime("p%Y%m%d%H%M%S", time.gmtime()) + f"-{os.getpid()}"


class RawSink:
    """Append-only hourly gzip JSONL writer. One line per frame: {"recv_ms", "conn", "msg"} (msg = parsed JSON or raw
    str). The feed runs at ~400 RFQs/s (~21 MB/min uncompressed, ~4.6 MB/min gzipped), so files are gzipped and
    flushed every few seconds; appending to an existing hour adds a new gzip member, which readers handle."""

    def __init__(self, root=RAW):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        self.hour, self.f = None, None
        self.counts = {}
        self.last_flush = time.time()

    def close(self):
        if self.f:
            self.f.close(); self.f = None

    def write(self, conn, frame):
        t = now_ms()
        h = time.strftime("%Y%m%d-%H", time.gmtime(t / 1000))
        if h != self.hour:
            self.close()
            # one file per (hour, process start): never append after a member a killed process may have truncated
            self.f, self.hour = gzip.open(self.root / f"{h}.{PART}.jsonl.gz", "at", compresslevel=6), h
        if time.time() - self.last_flush > 5:
            self.f.flush(); self.last_flush = time.time()
        try:
            msg = json.loads(frame)
            kind = msg.get("type", "?") if isinstance(msg, dict) else "?"
        except (ValueError, TypeError):
            msg, kind = frame if isinstance(frame, str) else repr(frame), "UNPARSED"
        self.f.write(json.dumps({"recv_ms": t, "conn": conn, "msg": msg}, separators=(",", ":")) + "\n")
        self.counts[kind] = self.counts.get(kind, 0) + 1


def conn_log(event, **kw):
    RAW.mkdir(parents=True, exist_ok=True)
    with open(RAW / "connections.jsonl", "a") as f:
        f.write(json.dumps({"t_ms": now_ms(), "event": event, **kw}) + "\n")


def auth_message():
    k = {n: os.environ.get(n) for n in ("POLY_API_KEY", "POLY_API_SECRET", "POLY_API_PASSPHRASE", "POLY_SIGNER", "POLY_MAKER")}
    if not all(k.values()):
        return None
    return {"type": "auth",
            "auth": {"apiKey": k["POLY_API_KEY"], "secret": k["POLY_API_SECRET"], "passphrase": k["POLY_API_PASSPHRASE"]},
            "identity": {"signer_address": k["POLY_SIGNER"], "maker_address": k["POLY_MAKER"],
                         "signature_type": os.environ.get("POLY_SIGNATURE_TYPE", "EOA")}}


async def run(stop_at=None, idle=120):
    sink = RawSink()
    backoff = 1.0
    last_report = time.time()
    while stop_at is None or time.time() < stop_at:
        conn = uuid.uuid4().hex[:8]
        t_open = time.time()
        try:
            # The server sends protocol pings every 30s; the websockets library answers them automatically.
            async with websockets.connect(URL, open_timeout=15, ping_interval=None, max_size=2 ** 22) as ws:
                conn_log("open", conn=conn)
                am = auth_message()
                if am:
                    await ws.send(json.dumps(am))
                while stop_at is None or time.time() < stop_at:
                    timeout = idle if stop_at is None else max(0.1, min(idle, stop_at - time.time()))
                    try:
                        frame = await asyncio.wait_for(ws.recv(), timeout=timeout)
                    except asyncio.TimeoutError:
                        if stop_at is not None and time.time() >= stop_at:
                            break
                        raise ConnectionError(f"no message for {idle}s (watchdog)")
                    sink.write(conn, frame)
                    if time.time() - t_open > 60:
                        backoff = 1.0                       # a healthy connection resets the backoff
                    if time.time() - last_report > 600:
                        print(time.strftime("%H:%M:%S"), "counts so far:", sink.counts, flush=True)
                        last_report = time.time()
                conn_log("close", conn=conn, reason="stop")
        except asyncio.CancelledError:
            conn_log("close", conn=conn, reason="cancelled"); sink.close(); raise
        except Exception as e:                              # network errors, server close, watchdog
            conn_log("drop", conn=conn, reason=f"{type(e).__name__}: {str(e)[:200]}", up_s=round(time.time() - t_open, 1))
            print(time.strftime("%H:%M:%S"), f"connection {conn} dropped: {type(e).__name__}: {str(e)[:120]}; "
                  f"retry in {backoff:.0f}s", flush=True)
            await asyncio.sleep(backoff * (0.5 + random.random()))
            backoff = min(60.0, backoff * 2)
    sink.close()
    print("final counts:", sink.counts, flush=True)
    return sink.counts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=None, help="stop after this many minutes (default: forever)")
    ap.add_argument("--idle", type=float, default=120, help="watchdog: reconnect if silent this many seconds")
    a = ap.parse_args()
    stop_at = time.time() + 60 * a.minutes if a.minutes else None
    loop = asyncio.new_event_loop()
    task = loop.create_task(run(stop_at, a.idle))
    for s in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(s, task.cancel)
    try:
        loop.run_until_complete(task)
    except asyncio.CancelledError:
        print("stopped", flush=True)


if __name__ == "__main__":
    main()
