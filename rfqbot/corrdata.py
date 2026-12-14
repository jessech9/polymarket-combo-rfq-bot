"""Historical data for estimating same-game leg correlations.

    python3 -m rfqbot.corrdata --days 35      -> data/hist/events.jsonl.gz, data/hist/pregame.csv

For every resolved game market (NBA, NHL, NFL, soccer, esports) that closed in the last --days days:
- the Gamma market record (family, outcomes, resolution), saved raw;
- its pre-game price: the last CLOB price-history point (5-minute fidelity) between 6 h and 2 min before the
  scheduled start (gameStartTime). Only information available before the game is used.
Output rows: game, market id, family, pre-game YES price, outcome (1/0), and the parsed leg features.
Exact-score and exact-margin markets are skipped (their dependence is handled exactly, not estimated), player props are
capped at 20 and all markets at 45 per game, halftime-result and first-to-score markets are skipped, to bound the
number of API calls. Most recent games are priced first; the CSV is rewritten every 2,000 markets.
"""
import argparse, csv, datetime as dt, gzip, hashlib, json, pathlib, time
from concurrent.futures import ThreadPoolExecutor
import requests
from rfqbot.legs import parse_market, DATE_SLUG, PROP_STATS

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "hist"
S = requests.Session()


def get(url, params, tries=6):
    for i in range(tries):
        try:
            r = S.get(url, params=params, timeout=30)
            if r.status_code == 429 or r.status_code >= 500:
                time.sleep(2 ** i); continue
            r.raise_for_status()
            return r.json()
        except requests.RequestException:
            time.sleep(2 ** i)
    return None


def events(tag, start, end):
    off, out = 0, []
    while True:
        d = get("https://gamma-api.polymarket.com/events", {"tag_slug": tag, "closed": "true", "limit": 100,
                "offset": off, "end_date_min": start, "end_date_max": end, "order": "endDate", "ascending": "true"})
        if not d:
            break
        out += [e for e in d if DATE_SLUG.match(e.get("slug") or "")]
        if len(d) < 100:
            break
        off += 100
    return out


def ts(s):
    s = s.replace(" ", "T")
    if s.endswith("+00"):
        s += ":00"
    return int(dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())


def pregame(m):
    try:
        tok = json.loads(m["clobTokenIds"])[0]
        T = ts(m.get("gameStartTime") or "")
    except Exception:
        return None
    h = get("https://clob.polymarket.com/prices-history", {"market": tok, "startTs": T - 6 * 3600, "endTs": T - 120,
                                                            "fidelity": 5})
    pts = [x for x in (h or {}).get("history", []) if x["t"] <= T - 120]
    if not pts or pts[-1]["t"] < T - 3 * 3600:
        return None
    return pts[-1]["p"], T - pts[-1]["t"]


def save(rows):
    tmp = OUT / "pregame.csv.tmp"
    with open(tmp, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader(); w.writerows(rows)
    tmp.replace(OUT / "pregame.csv")


SOCCER_FT = {"moneyline", "totals", "spreads", "soccer_team_totals", "both_teams_to_score"}


def topup_soccer(first_day, last_day, games_per_day=60, threads=8):
    """Gamma's /events stops paging after ~2,000 results, so the first pull only reached the oldest days of soccer.
    This pulls soccer one day at a time, keeps the full-time markets a goals model can describe, the largest
    `games_per_day` games of each day (by number of markets, a popularity proxy), and appends to pregame.csv."""
    import pandas as pd
    have = pd.read_csv(OUT / "pregame.csv", low_memory=False)
    seen = set(have.market.astype(str))
    day = dt.date.fromisoformat(first_day)
    jobs = []
    while day <= dt.date.fromisoformat(last_day):
        evs = events("soccer", f"{day}T00:00:00Z", f"{day}T23:59:59Z")
        by_game = {}
        for e in evs:
            for m in e.get("markets") or []:
                m.setdefault("events", [{k: e.get(k) for k in ("id", "slug", "title")}])
                try:
                    op = json.loads(m.get("outcomePrices") or "[]")
                except ValueError:
                    continue
                if not m.get("closed") or op not in (["1", "0"], ["0", "1"]) or not m.get("gameStartTime"):
                    continue
                mk = parse_market(m)
                if mk.family not in SOCCER_FT or mk.id in seen:
                    continue
                by_game.setdefault(mk.game, []).append((m, mk, 1 if op == ["1", "0"] else 0))
        top = sorted(by_game.values(), key=len, reverse=True)[:games_per_day]
        jobs += [j for g in top for j in g]
        print(day, len(evs), "events,", len(by_game), "games, kept", len(top), "->", len(jobs), "markets", flush=True)
        day += dt.timedelta(days=1)
    rows = []
    with ThreadPoolExecutor(threads) as ex:
        for i, (res, (m, mk, y)) in enumerate(zip(ex.map(lambda j: pregame(j[0]), jobs), jobs)):
            if res:
                rows.append({"game": mk.game, "league": mk.league, "market": mk.id, "family": mk.family,
                             "team": mk.team, "is_draw": mk.is_draw, "over": mk.over, "player": mk.player,
                             "stat": mk.stat, "line": mk.line, "negrisk": mk.negrisk, "p": res[0], "age_s": res[1],
                             "y": y, "start": m.get("gameStartTime"), "question": mk.question})
            if i % 2000 == 0:
                print(f"{i}/{len(jobs)} priced, kept {len(rows)}", flush=True)
    new = pd.DataFrame(rows)
    out = pd.concat([have, new], ignore_index=True).drop_duplicates("market", keep="first")
    tmp = OUT / "pregame.csv.tmp"
    out.to_csv(tmp, index=False)
    tmp.replace(OUT / "pregame.csv")
    print("added", len(new), "soccer markets; total", len(out), flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=35)
    ap.add_argument("--topup-soccer", nargs=2, metavar=("FIRST_DAY", "LAST_DAY"),
                    help="append soccer games day by day (YYYY-MM-DD YYYY-MM-DD)")
    a = ap.parse_args()
    if a.topup_soccer:
        topup_soccer(*a.topup_soccer)
        return
    OUT.mkdir(parents=True, exist_ok=True)
    now = dt.datetime.now(dt.timezone.utc)
    start = (now - dt.timedelta(days=a.days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    end = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    evs = {}
    for tag in ("nba", "nhl", "nfl", "soccer", "esports", "cbb", "tennis"):
        got = events(tag, start, end)
        for e in got:
            evs[e["id"]] = e
        print(tag, len(got), "events", flush=True)
    with gzip.open(OUT / "events.jsonl.gz", "wt") as f:
        for e in evs.values():
            f.write(json.dumps(e) + "\n")
    jobs, per_game_props, per_game = [], {}, {}
    for e in evs.values():
        for m in e.get("markets") or []:
            m.setdefault("events", [{k: e.get(k) for k in ("id", "slug", "title")}])
            try:
                op = json.loads(m.get("outcomePrices") or "[]")
            except ValueError:
                continue
            if not m.get("closed") or op not in (["1", "0"], ["0", "1"]) or not m.get("gameStartTime"):
                continue
            mk = parse_market(m)
            if mk.family in ("soccer_exact_score",) or "exact-margin" in (m.get("slug") or ""):
                continue
            if mk.family in ("soccer_halftime_result", "soccer_first_to_score") or mk.family == "other" and not mk.player:
                continue
            if mk.family in PROP_STATS or mk.player:
                k = per_game_props.get(mk.game, 0)
                if k >= 20:
                    continue
                per_game_props[mk.game] = k + 1
            if per_game.get(mk.game, 0) >= 45:
                continue
            per_game[mk.game] = per_game.get(mk.game, 0) + 1
            jobs.append((m, mk, 1 if op == ["1", "0"] else 0))
    print("markets to price:", len(jobs), flush=True)
    rows = []
    jobs.sort(key=lambda j: j[1].game, reverse=True)          # most recent games first
    with ThreadPoolExecutor(24) as ex:
        for i, (res, (m, mk, y)) in enumerate(zip(ex.map(lambda j: pregame(j[0]), jobs), jobs)):
            if res:
                rows.append({"game": mk.game, "league": mk.league, "market": mk.id, "family": mk.family,
                             "team": mk.team, "is_draw": mk.is_draw, "over": mk.over, "player": mk.player,
                             "stat": mk.stat, "line": mk.line, "negrisk": mk.negrisk, "p": res[0], "age_s": res[1],
                             "y": y, "start": m.get("gameStartTime"), "question": mk.question})
            if i % 2000 == 0 and rows:
                print(f"{i}/{len(jobs)} priced, kept {len(rows)}", flush=True)
                save(rows)
    save(rows)
    print("saved", len(rows), "rows to", OUT / "pregame.csv", flush=True)


if __name__ == "__main__":
    main()
