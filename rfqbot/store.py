"""Normalize raw messages into columnar tables (parquet). Re-runnable: raw files are the source of truth.

    python3 -m rfqbot.store            # normalize every completed hour not yet done (skips the current hour)
    python3 -m rfqbot.store --all      # also the current (partial) hour, overwriting its output

Tables (data/norm/<table>/<YYYYMMDD-HH>.parquet):
  requests  one row per RFQ_REQUEST: rfq_id, recv_ms, deadline_ms, requestor, condition_id, direction, side,
            size_unit, size, n_legs, legs (list of leg position IDs), conn, session, revision, rev_kind
            - session: same requestor + same combo + same direction, with no gap over 60 s. The requester's app
              re-sends the RFQ about once a second while the slip is open, so one session = one "draft".
            - revision: counts size changes inside a session (a draft quote revision); rev_kind = new | repeat | resize
  trades    one row per RFQ_TRADE (deduplicated by rfq_id: broadcasts can be replayed after reconnects)
  unmet     RFQ_UNMET_DEMAND_SUMMARY rows (reason, size bucket, count) per 30 s window
  errors    RFQ_ERROR and any unparsed frames
  md        leg price snapshots, long form: t_ms, token, mid, spread
  markets   latest Gamma record per market, with parsed leg features (rebuilt every run)
  conns     connection open/close/drop events (gaps = blind periods)
  counts    only for hours recorded by rfqbot/remote.py: exact RFQs received per minute
Expirations are derived, not sent: an RFQ whose submission deadline passed with no trade expired. Settlements come
from rfqbot/settle.py (market resolutions).
"""
import argparse, fcntl, glob, gzip, json, os, pathlib, time, hashlib, zlib
from collections import defaultdict
import pandas as pd

ROOT = pathlib.Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
NORM = ROOT / "data" / "norm"
STATE = NORM / "_session_state.json"
GAP_MS = 60_000


def read_gz(path):
    """Yield JSON lines from a (possibly still being written) gzip file; stops quietly at a truncated end."""
    try:
        with gzip.open(path, "rt") as f:
            for line in f:
                try:
                    yield json.loads(line)
                except ValueError:
                    continue
    except (EOFError, OSError, zlib.error):     # truncated tail of a killed writer: keep what was read
        return


def parts(pattern, prefix=""):
    """Group raw files by stem: 'md-20261208-20.p...-123.jsonl.gz' -> stem '20261208-20', sorted parts."""
    g = defaultdict(list)
    for p in sorted(glob.glob(str(RAW / pattern))):
        name = pathlib.Path(p).name
        stem = name[len(prefix):].split(".")[0]
        g[stem].append(p)
    return dict(sorted(g.items()))


def read_parts(paths):
    for p in paths:
        yield from read_gz(p)


def norm_hour(paths, state):
    raw_req, trades, unmet, errors = [], {}, [], []
    seen = set()                         # overlapping processes/reconnects can deliver the same RFQ twice
    # compact server recorder (rfqbot/remote.py, conn ids start with "r") stores only traded + sampled requests and
    # writes exact per-minute REMOTE_COUNTS; full recorders store every request. received per minute = max of both.
    has_remote = any("-remote." in pathlib.Path(x).name for x in paths)
    full_ids, full_min, remote_min = set(), defaultdict(int), defaultdict(int)
    # Stream the files once, keeping only compact tuples (a whole hour of parsed JSON dicts does not fit in RAM),
    # then sort requests by receive time: parts from different processes interleave in time.
    for r in read_parts(paths):
        m, t = r["msg"], r["recv_ms"]
        kind = m.get("type") if isinstance(m, dict) else "UNPARSED"
        if kind == "RFQ_REQUEST":
            if has_remote and not r["conn"].startswith("r") and m["rfq_id"] not in full_ids:
                full_ids.add(m["rfq_id"]); full_min[t // 60000 * 60000] += 1
            if m["rfq_id"] in seen:
                continue
            seen.add(m["rfq_id"])
            raw_req.append((t, m["rfq_id"], m["submission_deadline"], m["requestor_public_id"], m["condition_id"],
                            m["direction"], m["side"], m["requested_size"]["unit"],
                            int(m["requested_size"]["value_e6"]) / 1e6, tuple(m["leg_position_ids"]), r["conn"]))
        elif kind == "RFQ_TRADE":
            trades.setdefault(m["rfq_id"], (m["rfq_id"], t, m["executed_at"], m["requester_id"], m["condition_id"],
                                            m["direction"], m["side"], int(m["price_e6"]) / 1e6,
                                            int(m["size_e6"]) / 1e6, len(m["leg_position_ids"]),
                                            m["leg_position_ids"]))
        elif kind == "RFQ_UNMET_DEMAND_SUMMARY":
            for x in m.get("rfqs", []):
                b = x.get("requested_size_bucket", {})
                unmet.append((t, m.get("window_ms"), m.get("total_unfilled"), x.get("reason"), x.get("direction"),
                              x.get("condition_id"), len(x.get("leg_position_ids", [])), b.get("unit"),
                              int(b.get("min_value_e6", 0)) / 1e6, int(b.get("max_value_e6", 0)) / 1e6, x.get("count")))
        elif kind == "REMOTE_COUNTS":
            remote_min[m["minute_ms"]] = max(remote_min[m["minute_ms"]], m["rfq_requests"])
        else:
            errors.append((t, kind, json.dumps(m)[:2000]))
    del seen, full_ids
    raw_req.sort(key=lambda x: x[0])
    req = []
    for (t, rid, dl, who, cond, dirn, side, unit, size, legs, conn) in raw_req:
        # session = one draft slip: same requester + combo + direction, no gap over 60 s
        key = hashlib.blake2b(f"{who}|{cond}|{dirn}".encode(), digest_size=8).hexdigest()
        st = state.get(key)
        if st is None or t - st[0] > GAP_MS:
            st = [t, f"{key}-{t}", 0, size]; rk = "new"
        elif size != st[3]:
            st[2] += 1; st[3] = size; rk = "resize"
        else:
            rk = "repeat"
        st[0] = t
        state[key] = st
        req.append((rid, t, dl, who, cond, dirn, side, unit, size, len(legs), list(legs), conn, st[1], st[2], rk))
    del raw_req
    out = {
        "requests": pd.DataFrame(req, columns=["rfq_id", "recv_ms", "deadline_ms", "requestor", "condition_id",
                                               "direction", "side", "size_unit", "size", "n_legs", "legs", "conn",
                                               "session", "revision", "rev_kind"]),
        "trades": pd.DataFrame(list(trades.values()), columns=["rfq_id", "recv_ms", "executed_ms", "requester",
                                                               "condition_id", "direction", "side", "price", "shares",
                                                               "n_legs", "legs"]),
        "unmet": pd.DataFrame(unmet, columns=["recv_ms", "window_ms", "total_unfilled", "reason", "direction",
                                              "condition_id", "n_legs", "size_unit", "size_min", "size_max", "count"]),
        "errors": pd.DataFrame(errors, columns=["recv_ms", "type", "body"]),
    }
    if has_remote:
        mins = sorted(set(full_min) | set(remote_min))
        out["counts"] = pd.DataFrame({"minute_ms": mins, "n_full": [full_min.get(x, 0) for x in mins],
                                      "n_remote": [remote_min.get(x, 0) for x in mins]})
        out["counts"]["received"] = out["counts"][["n_full", "n_remote"]].max(axis=1)
    return out


def norm_md(paths):
    rows = []
    for path in paths:
        ids = {}                          # compact files (rfqbot/remote.py) declare short keys in "dict" lines
        for r in read_gz(path):
            t = r["t_ms"]
            if r.get("kind") == "dict":
                ids.update(r["ids"]); continue
            spr = r.get("spread", {})
            for tok, p in r.get("mid", {}).items():
                s = spr.get(tok)
                rows.append((t, ids.get(tok, tok), float(p), float(s) if s is not None else float("nan")))
    return pd.DataFrame(rows, columns=["t_ms", "token", "mid", "spread"])


def build_markets():
    from rfqbot.legs import parse_market
    latest = {}
    for p in sorted(glob.glob(str(RAW / "markets-*.jsonl.gz")), key=lambda x: pathlib.Path(x).name.split(".")[1:2]):
        for r in read_gz(p):
            latest[r["market"]["id"]] = (r["t_ms"], r["market"])
    rows = []
    for mid, (t, m) in latest.items():
        k = parse_market(m)
        for i, pos in enumerate(k.positions):
            rows.append({"pos": pos, "side": i, "market": k.id, "fetched_ms": t, "family": k.family, "game": k.game,
                         "league": k.league, "team": k.team, "is_draw": k.is_draw, "over": k.over, "player": k.player,
                         "stat": k.stat, "line": k.line, "negrisk": k.negrisk, "score": json.dumps(k.score),
                         "clob_yes": k.clob_yes, "question": k.question, "end": k.end, "start": k.start,
                         "gamma_bid": m.get("bestBid"), "gamma_ask": m.get("bestAsk")})
    return pd.DataFrame(rows), {mid: m for mid, (t, m) in latest.items()}


def write(df, table, stem):
    d = NORM / table
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / f".{stem}.parquet.tmp"
    df.to_parquet(tmp, index=False)
    os.replace(tmp, d / f"{stem}.parquet")     # atomic: readers never see a half-written file


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true", help="include the current partial hour")
    a = ap.parse_args()
    NORM.mkdir(parents=True, exist_ok=True)
    # one normalizer at a time (the maintenance loop and run_all.sh may overlap); a second one waits
    lock = open(NORM / "_store.lock", "w")
    fcntl.flock(lock, fcntl.LOCK_EX)
    cur = time.strftime("%Y%m%d-%H", time.gmtime())
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    for stem, p in parts("2*.jsonl.gz").items():
        if stem == cur and not a.all:
            continue
        if (NORM / "requests" / f"{stem}.parquet").exists():
            continue
        t0 = time.time()
        partial = stem == cur
        out = norm_hour(p, json.loads(json.dumps(state)) if partial else state)
        for k, df in out.items():
            write(df, k, stem + ("_partial" if partial else ""))
            if not partial:
                (NORM / k / f"{stem}_partial.parquet").unlink(missing_ok=True)
        if not partial:
            # keep only sessions that can still continue into the next hour
            last = out["requests"].recv_ms.max() if len(out["requests"]) else 0
            state = {k: v for k, v in state.items() if last - v[0] <= GAP_MS}
            STATE.write_text(json.dumps(state))
        print(f"{stem}: {len(out['requests']):,} requests, {len(out['trades'])} trades, {len(out['unmet'])} unmet rows "
              f"({time.time() - t0:.0f}s)", flush=True)
    for stem, p in parts("md-*.jsonl.gz", "md-").items():
        if (NORM / "md" / f"{stem}.parquet").exists() or (stem == cur and not a.all):
            continue
        write(norm_md(p), "md", stem + ("_partial" if stem == cur else ""))
        if stem != cur:
            (NORM / "md" / f"{stem}_partial.parquet").unlink(missing_ok=True)
    mk, _ = build_markets()
    write(mk, "markets", "latest")
    conns = [json.loads(l) for f in sorted(RAW.glob("connections*.jsonl")) for l in open(f)]
    write(pd.DataFrame(conns), "conns", "all")
    print("markets:", len(mk), "positions", flush=True)


if __name__ == "__main__":
    main()
