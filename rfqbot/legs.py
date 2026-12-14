"""Leg parsing: turn a Gamma market record + the leg's side into the features the pricer needs.

A combo leg is a position ID. Each market has two positions: positionIds[0] is outcome[0] ("Yes", "Over", or the first
team), positionIds[1] is outcome[1]. A leg on positionIds[1] is the NO side of the market's outcome-0 event.

Features (all derived from Gamma metadata only, never from results):
- game:    a key shared by every market about the same match ("nba-sas-mem-2026-12-08"). Polymarket splits one match
           into several Gamma events ("... - More Markets", "... - Exact Score"), so the key comes from the market slug.
- family:  sportsMarketType (moneyline, spreads, totals, points, ...) or "other".
- team:    for side markets (moneyline, spread, map winner, team total): which of the two teams outcome-0 refers to,
           as +1 (first team in the match title) or -1 (second). None if it cannot be told.
- player/stat for player props; line for line markets; negrisk group for mutually exclusive market groups.
- score:   (goals team1, goals team2) for soccer exact-score markets.
"""
import json, re
from dataclasses import dataclass, field

DATE_SLUG = re.compile(r"^(.+?-\d{4}-\d{2}-\d{2})")
PROP_STATS = {"points", "rebounds", "assists", "threes", "steals", "blocks", "pra", "points_rebounds_assists",
              "shots_on_goal", "goals", "anytime_goalscorer", "passing_yards", "rushing_yards", "receiving_yards",
              "receptions", "passing_touchdowns", "strikeouts", "hits", "total_bases"}
SIDE_FAMILIES = {"moneyline", "spreads", "child_moneyline"}
DET_FAMILIES = {"moneyline", "totals", "both_teams_to_score", "spreads", "soccer_team_totals", "soccer_exact_score"}
SOCCER_LEAGUES = {"epl", "ucl", "uel", "uecl", "lal", "bun", "sea", "fl1", "elc", "mls", "ere", "por", "tur", "spl",
                  "bra", "arg", "mex", "efa", "efl", "cdr", "dfb", "itc", "fifwc", "ucol", "sco", "bel", "aus", "jap"}
SOCCER_GAMES = set()        # games with soccer evidence from any of their markets
TOTAL_FAMILIES = {"totals", "first_half_totals", "second_half_totals", "soccer_team_totals", "team_totals",
                  "total_corners", "soccer_first_half_team_totals", "soccer_team_total_corners"}


def norm(s):
    s = (s or "").lower()
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


@dataclass
class Market:
    id: str
    question: str
    family: str
    game: str
    league: str
    teams: tuple            # (team1, team2) normalized names from the match title, or ()
    team: int | None        # +1/-1: which team outcome-0 is about (side markets, team totals)
    is_draw: bool
    over: bool              # outcome-0 is "Over"/"Yes" of a count (totals, props, team totals)
    player: str | None
    stat: str | None
    line: float | None
    negrisk: str | None
    score: tuple | None     # exact score (team1 goals, team2 goals)
    sport_det: bool         # family can be settled from a final soccer score (if the game is soccer)
    tags: tuple = field(default_factory=tuple)
    positions: tuple = field(default_factory=tuple)
    clob_yes: str | None = None
    end: str | None = None
    start: str | None = None


def match_title(m):
    ev = (m.get("events") or [{}])[0]
    t = ev.get("title") or ""
    t = re.split(r"\s+-\s+", t)[0]                         # drop " - More Markets", " - Exact Score", ...
    t = re.sub(r"^[A-Za-z0-9\- ]+:\s+", "", t) if ":" in t and " vs" in t.split(":", 1)[1] else t
    t = re.sub(r"\s*\(BO\d\)\s*$", "", t, flags=re.I)
    parts = re.split(r"\s+vs\.?\s+", t, flags=re.I)
    return tuple(norm(p) for p in parts) if len(parts) == 2 else ()


def which_team(name, teams):
    n = norm(name)
    if not n or not teams:
        return None
    for i, t in enumerate(teams):
        if n == t:
            return 1 if i == 0 else -1
    hits = [i for i, t in enumerate(teams) if n in t or t in n]
    if len(hits) == 1:
        return 1 if hits[0] == 0 else -1
    return None


def parse_market(m):
    fam = m.get("sportsMarketType") or "other"
    slug = m.get("slug") or ""
    g = DATE_SLUG.match(slug)
    ev = (m.get("events") or [{}])[0]
    game = g.group(1) if g else (ev.get("slug") or slug)
    league = slug.split("-")[0] if g else "other"
    teams = match_title(m)
    outs = m.get("outcomes")
    outs = json.loads(outs) if isinstance(outs, str) else (outs or [])
    git = m.get("groupItemTitle") or ""
    q = m.get("question") or ""
    meta = m.get("marketMetadata") or {}
    line = m.get("line")
    team, is_draw, over, player, stat, score = None, False, False, None, None, None

    if fam == "moneyline" and outs[:1] == ["Yes"]:           # 3-way soccer style: "Will AEK win on ...?"
        if "draw" in q.lower() or "draw" in git.lower():
            is_draw = True
        else:
            team = which_team(git or re.sub(r"^Will (.*) win.*$", r"\1", q), teams)
    elif outs and outs[0] not in ("Yes", "No", "Over", "Under"):   # two named sides: moneyline, spreads, map winner
        team = which_team(outs[0], teams)
    if fam in TOTAL_FAMILIES:
        over = (outs[:1] in (["Over"], ["Yes"]))
        if fam in ("soccer_team_totals", "team_totals", "soccer_first_half_team_totals", "soccer_team_total_corners"):
            team = which_team(re.sub(r"\s+O/U.*$", "", git), teams)
    if fam == "both_teams_to_score" or fam == "both_teams_to_score_first_half":
        over = outs[:1] == ["Yes"]
    if fam in PROP_STATS or fam == "other":
        mm = re.match(r"^(.*?):\s*(.+?)\s+O/U", q)
        if mm:
            player, stat = norm(mm.group(1)), norm(mm.group(2))
            over = outs[:1] in (["Yes"], ["Over"])
            if fam == "other":
                fam = stat.replace(" ", "_")
    if fam == "soccer_exact_score":
        mm = re.match(r"^(.*) (\d+) - (\d+) (.*)$", git)
        if mm:
            a, b = int(mm.group(2)), int(mm.group(3))
            s1 = which_team(mm.group(1), teams)
            score = (a, b) if s1 != -1 else (b, a)
    soccer = (bool(meta.get("opticOddsFixtureId")) or fam.startswith("soccer_") or league in SOCCER_LEAGUES
              or (fam == "moneyline" and outs[:1] == ["Yes"]))
    if soccer:
        SOCCER_GAMES.add(game)
    det = fam in DET_FAMILIES
    toks = m.get("clobTokenIds")
    toks = json.loads(toks) if isinstance(toks, str) else (toks or [])
    return Market(id=str(m["id"]), question=q, family=fam, game=game, league=league, teams=teams, team=team,
                  is_draw=is_draw, over=over, player=player, stat=stat, line=float(line) if line is not None else None,
                  negrisk=m.get("negRiskMarketID") if m.get("negRisk") else None, score=score, sport_det=det,
                  tags=tuple((ev.get("tags") and [t.get("slug") for t in ev["tags"] if isinstance(t, dict)]) or []),
                  positions=tuple(m.get("positionIds") or []), clob_yes=toks[0] if toks else None,
                  end=m.get("endDate"), start=m.get("gameStartTime") or m.get("startDate"))


def settles_from_score(mk: Market, side: int, g1: int, g2: int):
    """True/False if this leg (market mk, side 0/1) is decided by a final soccer score g1-g2; None if not."""
    if not mk.sport_det or mk.game not in SOCCER_GAMES:
        return None
    out0 = None
    if mk.family == "soccer_exact_score" and mk.score:
        out0 = (g1, g2) == mk.score
    elif mk.family == "moneyline":
        if mk.is_draw:
            out0 = g1 == g2
        elif mk.team is not None:
            out0 = (g1 > g2) if mk.team == 1 else (g2 > g1)
    elif mk.family == "totals" and mk.line is not None:
        out0 = (g1 + g2 > mk.line) == mk.over
    elif mk.family == "both_teams_to_score":
        out0 = (g1 > 0 and g2 > 0) == mk.over
    elif mk.family == "spreads" and mk.line is not None and mk.team is not None:
        d = (g1 - g2) if mk.team == 1 else (g2 - g1)
        out0 = d + mk.line > 0
    elif mk.family == "soccer_team_totals" and mk.line is not None and mk.team is not None:
        goals = g1 if mk.team == 1 else g2
        out0 = (goals > mk.line) == mk.over
    if out0 is None:
        return None
    return out0 if side == 0 else (not out0)
