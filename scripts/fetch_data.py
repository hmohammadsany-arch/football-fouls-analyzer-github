#!/usr/bin/env python3
"""Hybrid Football Expected Fouls (xF) & Yellow Cards (xYC) Engine v3.1.
- Completed matches, real foul/card stats, auto-calibration & Walk-Forward backtest:
  https://www.football-data.co.uk/ (8 European leagues)
- Upcoming matches (strictly today + next 7 days, zero past matches):
  Combines future rows from football-data.co.uk/fixtures.csv with live daily
  fixtures from ESPN public scoreboard API mapped to real football-data team profiles.
Uses Python 3 standard library only (zero pip dependencies).
"""

import csv
import datetime
import io
import json
import math
import re
import unicodedata
import urllib.request
from collections import defaultdict
from pathlib import Path

LEAGUES = {
    "E0": {"name": "لیگ برتر انگلیس", "espn": "eng.1", "default_avg": 21.5, "ou_line": 22.5, "yc_line": 3.5, "default_cpf": 0.185},
    "SP1": {"name": "لالیگا اسپانیا", "espn": "esp.1", "default_avg": 24.6, "ou_line": 24.5, "yc_line": 4.5, "default_cpf": 0.205},
    "D1": {"name": "بوندس‌لیگا آلمان", "espn": "ger.1", "default_avg": 21.9, "ou_line": 22.5, "yc_line": 3.5, "default_cpf": 0.175},
    "I1": {"name": "سری آ ایتالیا", "espn": "ita.1", "default_avg": 23.8, "ou_line": 24.5, "yc_line": 4.5, "default_cpf": 0.190},
    "F1": {"name": "لیگ ۱ فرانسه", "espn": "fra.1", "default_avg": 23.2, "ou_line": 22.5, "yc_line": 3.5, "default_cpf": 0.170},
    "N1": {"name": "اردیویژه هلند", "espn": "ned.1", "default_avg": 22.0, "ou_line": 22.5, "yc_line": 3.5, "default_cpf": 0.160},
    "P1": {"name": "لیگ برتر پرتغال", "espn": "por.1", "default_avg": 26.5, "ou_line": 26.5, "yc_line": 4.5, "default_cpf": 0.200},
    "T1": {"name": "سوپرلیگ ترکیه", "espn": "tur.1", "default_avg": 25.5, "ou_line": 24.5, "yc_line": 4.5, "default_cpf": 0.195},
}

TEAM_ALIASES = {
    "manchester united": "Man United",
    "manchester city": "Man City",
    "nottingham forest": "Nott'm Forest",
    "wolverhampton wanderers": "Wolves",
    "wolverhampton": "Wolves",
    "tottenham hotspur": "Tottenham",
    "newcastle united": "Newcastle",
    "west ham united": "West Ham",
    "brighton hove albion": "Brighton",
    "brighton and hove albion": "Brighton",
    "leicester city": "Leicester",
    "ipswich town": "Ipswich",
    "leeds united": "Leeds",
    "atletico madrid": "Ath Madrid",
    "athletic club": "Ath Bilbao",
    "athletic bilbao": "Ath Bilbao",
    "real betis": "Betis",
    "real sociedad": "Sociedad",
    "celta vigo": "Celta",
    "rayo vallecano": "Vallecano",
    "espanyol": "Espanol",
    "borussia dortmund": "Dortmund",
    "borussia monchengladbach": "M'gladbach",
    "bayer leverkusen": "Leverkusen",
    "eintracht frankfurt": "Ein Frankfurt",
    "fc koln": "FC Koln",
    "1 fc koln": "FC Koln",
    "fsv mainz 05": "Mainz",
    "mainz 05": "Mainz",
    "vfb stuttgart": "Stuttgart",
    "vfl wolfsburg": "Wolfsburg",
    "sc freiburg": "Freiburg",
    "tsg hoffenheim": "Hoffenheim",
    "fc augsburg": "Augsburg",
    "st pauli": "St Pauli",
    "ac milan": "Milan",
    "internazionale": "Inter",
    "inter milan": "Inter",
    "as roma": "Roma",
    "hellas verona": "Verona",
    "paris saint germain": "Paris SG",
    "psg": "Paris SG",
    "olympique de marseille": "Marseille",
    "olympique marseille": "Marseille",
    "olympique lyonnais": "Lyon",
    "as monaco": "Monaco",
    "saint etienne": "St Etienne",
    "sporting cp": "Sp Lisbon",
    "sporting lisbon": "Sp Lisbon",
    "fc porto": "Porto",
    "sl benfica": "Benfica",
    "sc braga": "Sp Braga",
    "fenerbahce": "Fenerbahce",
    "besiktas": "Besiktas",
    "galatasaray": "Galatasaray",
    "trabzonspor": "Trabzonspor",
}

DEFAULT_PARAMS = {
    "gamma": 0.70,
    "w_ref": 0.78,
    "ewma_alpha": 0.40,
    "k_team": 3.0,
    "tight_boost": 1.04,
    "scale_bias": 1.00,
}

PARAM_GRID = {
    "gamma": [0.35, 0.50, 0.65, 0.70, 0.80, 0.95],
    "w_ref": [0.25, 0.45, 0.65, 0.78, 0.95, 1.10],
    "ewma_alpha": [0.15, 0.25, 0.40, 0.55, 0.65],
    "k_team": [1.5, 3.0, 5.0, 8.0],
    "tight_boost": [0.98, 1.00, 1.04, 1.08],
    "scale_bias": [0.94, 0.97, 1.00, 1.03, 1.06],
}

PARAM_SCALES = {
    "gamma": 0.30,
    "w_ref": 0.35,
    "ewma_alpha": 0.25,
    "k_team": 3.0,
    "tight_boost": 0.06,
    "scale_bias": 0.05,
}

DERBY_PAIRS = [
    ("Arsenal", "Tottenham"), ("Arsenal", "Chelsea"), ("Liverpool", "Everton"),
    ("Liverpool", "Man United"), ("Man City", "Man United"),
    ("Real Madrid", "Barcelona"), ("Real Madrid", "Ath Madrid"), ("Sevilla", "Betis"),
    ("Milan", "Inter"), ("Roma", "Lazio"), ("Juventus", "Inter"), ("Juventus", "Torino"),
    ("Bayern Munich", "Dortmund"), ("Paris SG", "Marseille"), ("Lyon", "St Etienne"),
    ("Ajax", "Feyenoord"), ("Benfica", "Porto"), ("Galatasaray", "Fenerbahce"),
]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; FootballFoulsAnalyzer/3.1; +https://github.com/)"
}


def norm_name(name: str) -> str:
    s = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode("ascii")
    s = re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()
    return s


def resolve_team_name(raw_name: str, known_teams: dict) -> str:
    """Map ESPN or external team name to the exact football-data.co.uk team key."""
    if raw_name in known_teams:
        return raw_name
    n = norm_name(raw_name)
    alias = TEAM_ALIASES.get(n)
    if alias and alias in known_teams:
        return alias
    for k in known_teams:
        if norm_name(k) == n:
            return k
    n_tokens = {t for t in n.split() if len(t) > 2 and t not in {"fc", "sc", "cf", "afc", "real", "club", "sporting"}}
    best_k, best_score = raw_name, 0
    for k in known_teams:
        kn = norm_name(k)
        if n and kn and (n in kn or kn in n):
            return k
        k_tokens = {t for t in kn.split() if len(t) > 2}
        score = len(n_tokens & k_tokens)
        if score > best_score:
            best_score = score
            best_k = k
    return best_k if best_score > 0 else (alias or raw_name)


def parse_fd_date(date_str: str):
    """Parse DD/MM/YYYY or DD/MM/YY from football-data.co.uk."""
    s = (date_str or "").strip()
    for fmt in ("%d/%m/%Y", "%d/%m/%y", "%Y-%m-%d"):
        try:
            return datetime.datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def current_season_codes() -> list:
    now = datetime.datetime.now(datetime.timezone.utc)
    start_year = now.year if now.month >= 7 else now.year - 1
    cur = f"{start_year % 100:02d}{(start_year + 1) % 100:02d}"
    prev = f"{(start_year - 1) % 100:02d}{start_year % 100:02d}"
    return [cur, prev]


def fetch_csv_rows(url: str) -> list:
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=20) as resp:
        raw = resp.read().decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(raw))
    return [row for row in reader if row and any(row.values())]


def fetch_json(url: str) -> dict:
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def safe_float(val, default=None):
    try:
        if val is None or str(val).strip() == "":
            return default
        return float(val)
    except (ValueError, TypeError):
        return default


def safe_int(val, default=None):
    f = safe_float(val, None)
    return int(round(f)) if f is not None else default


def is_derby(home: str, away: str) -> bool:
    h, a = home.lower(), away.lower()
    for t1, t2 in DERBY_PAIRS:
        if (t1.lower() in h and t2.lower() in a) or (t2.lower() in h and t1.lower() in a):
            return True
    return False


def nb_pmf(k: int, mu: float, r: float) -> float:
    mu = max(0.2, mu)
    r = max(2.0, r)
    p = r / (r + mu)
    log_c = math.lgamma(k + r) - math.lgamma(r) - math.lgamma(k + 1)
    return math.exp(log_c + r * math.log(p) + k * math.log(1.0 - p))


def nb_over_lines(mu: float, r: float, lines: list, max_k: int = 65) -> tuple:
    cdf = 0.0
    low80, high80 = 0, 0
    under_acc = {ln: 0.0 for ln in lines}
    for k in range(0, max_k):
        pk = nb_pmf(k, mu, r)
        cdf += pk
        if low80 == 0 and cdf >= 0.10:
            low80 = k
        if high80 == 0 and cdf >= 0.90:
            high80 = k
        for ln in lines:
            if k < ln:
                under_acc[ln] += pk
    over_lines = {}
    for ln in lines:
        p_over = max(0.01, min(0.99, 1.0 - under_acc[ln]))
        over_lines[str(ln)] = {
            "prob": round(p_over * 100.0, 1),
            "fair_odds": round(1.0 / p_over, 2),
        }
    return [low80, high80], over_lines


def ewma_avg(values: list, fallback: float, alpha: float = 0.40) -> float:
    if not values:
        return fallback
    season_avg = sum(values) / len(values)
    recent = values[-5:]
    recent_avg = sum(recent) / len(recent)
    return (1.0 - alpha) * season_avg + alpha * recent_avg


def _parse_clean_rows(rows: list) -> list:
    cleaned = []
    for r in rows:
        home = (r.get("HomeTeam") or "").strip()
        away = (r.get("AwayTeam") or "").strip()
        hf = safe_int(r.get("HF"))
        af = safe_int(r.get("AF"))
        if not home or not away or hf is None or af is None:
            continue
        hy = safe_int(r.get("HY"), 0)
        ay = safe_int(r.get("AY"), 0)
        hs = safe_float(r.get("HS"), 11.0)
        as_ = safe_float(r.get("AS"), 10.0)
        hc = safe_float(r.get("HC"), 5.0)
        ac = safe_float(r.get("AC"), 4.5)
        h_act = hs + 1.5 * hc
        a_act = as_ + 1.5 * ac
        dom_h = min(0.70, max(0.30, h_act / max(1.0, h_act + a_act)))
        cleaned.append({
            "date": (r.get("Date") or "").strip(),
            "time": (r.get("Time") or "").strip(),
            "home": home,
            "away": away,
            "fthg": safe_int(r.get("FTHG"), 0),
            "ftag": safe_int(r.get("FTAG"), 0),
            "hf": hf,
            "af": af,
            "total": hf + af,
            "hy": hy,
            "ay": ay,
            "total_yc": hy + ay,
            "dom_h": dom_h,
            "ref": (r.get("Referee") or "").strip(),
            "derby": is_derby(home, away),
            "b365h": safe_float(r.get("B365H") or r.get("AvgH")),
            "b365d": safe_float(r.get("B365D") or r.get("AvgD")),
            "b365a": safe_float(r.get("B365A") or r.get("AvgA")),
        })
    return cleaned


def _fast_predict_total(
    league_avg: float, home_prof: dict, away_prof: dict,
    ref_shrunk: float, derby: bool, params: dict,
    b365h=None, b365d=None, b365a=None
) -> tuple:
    mu_t = league_avg / 2.0
    poss_h = home_prof["poss"]
    poss_a = away_prof["poss"]

    exp_poss_h = (poss_h / max(0.2, poss_h + poss_a)) + 0.02
    closeness_mult = 1.00
    if b365h and b365a and b365h > 1.0 and b365a > 1.0:
        p_h = 1.0 / b365h
        p_a = 1.0 / b365a
        p_sum = p_h + p_a + (1.0 / b365d if b365d and b365d > 1.0 else 0.25)
        imp_h, imp_a = p_h / p_sum, p_a / p_sum
        exp_poss_h = 0.70 * exp_poss_h + 0.30 * (0.50 + 0.28 * (imp_h - imp_a))
        if abs(imp_h - imp_a) < 0.14:
            closeness_mult = params["tight_boost"]

    exp_poss_h = min(0.72, max(0.28, exp_poss_h))
    exp_poss_a = 1.0 - exp_poss_h

    fc_norm_h = home_prof["fc"] * (0.50 / max(0.25, 1.0 - poss_h))
    fd_norm_a = away_prof["fd"] * (0.50 / max(0.25, poss_a))
    fc_norm_a = away_prof["fc"] * (0.50 / max(0.25, 1.0 - poss_a))
    fd_norm_h = home_prof["fd"] * (0.50 / max(0.25, poss_h))

    gamma = params["gamma"]
    base_h = ((fc_norm_h * fd_norm_a) / mu_t) * ((1.0 - exp_poss_h) / 0.50) ** gamma
    base_a = ((fc_norm_a * fd_norm_h) / mu_t) * ((1.0 - exp_poss_a) / 0.50) ** gamma

    m_ref = (ref_shrunk / league_avg) ** params["w_ref"]
    m_ctx = (1.12 if derby else 1.00) * closeness_mult * params["scale_bias"]

    lam_h = base_h * m_ref * 0.96 * m_ctx
    lam_a = base_a * m_ref * 1.04 * m_ctx
    return lam_h, lam_a, exp_poss_h, closeness_mult > 1.0


def predict_match_xf_xyc(
    league_avg: float, r_disp: float,
    league_cpf: float, r_disp_yc: float,
    home_prof: dict, away_prof: dict,
    ref_shrunk: float, ref_cpf_shrunk: float,
    derby: bool, params: dict = None,
    b365h=None, b365d=None, b365a=None
) -> dict:
    p = params or DEFAULT_PARAMS
    lam_h, lam_a, exp_poss_h, is_tight = _fast_predict_total(
        league_avg, home_prof, away_prof, ref_shrunk, derby, p, b365h, b365d, b365a
    )
    total_xf = lam_h + lam_a
    r_eff = max(32.0, r_disp - 10.0) if derby else r_disp
    ci_80, over_lines = nb_over_lines(total_xf, r_eff, [20.5, 22.5, 24.5, 26.5], max_k=65)

    ref_cpf_mult = (ref_cpf_shrunk / max(0.05, league_cpf)) ** 0.75
    h_cpf_mult = (home_prof.get("cpf", league_cpf) / max(0.05, league_cpf)) ** 0.55
    a_cpf_mult = (away_prof.get("cpf", league_cpf) / max(0.05, league_cpf)) ** 0.55
    yc_ctx = (1.14 if derby else 1.00) * (1.05 if is_tight else 1.00)

    xyc_h = lam_h * league_cpf * ref_cpf_mult * h_cpf_mult * yc_ctx
    xyc_a = lam_a * league_cpf * ref_cpf_mult * a_cpf_mult * yc_ctx
    total_xyc = xyc_h + xyc_a
    r_yc_eff = max(5.0, r_disp_yc - 2.0) if derby else r_disp_yc
    yc_ci_80, yc_over_lines = nb_over_lines(total_xyc, r_yc_eff, [2.5, 3.5, 4.5, 5.5], max_k=22)

    return {
        "xf_total": round(total_xf, 1),
        "xf_home": round(lam_h, 1),
        "xf_away": round(lam_a, 1),
        "ci_80": ci_80,
        "expected_poss_home": round(exp_poss_h * 100),
        "ref_fpg": round(ref_shrunk, 1),
        "derby": derby,
        "tight_match": is_tight,
        "over_lines": over_lines,
        "xyc_total": round(total_xyc, 2),
        "xyc_home": round(xyc_h, 2),
        "xyc_away": round(xyc_a, 2),
        "yc_ci_80": yc_ci_80,
        "card_per_foul": round((total_xyc / max(1.0, total_xf)) * 100.0, 1),
        "yc_over_lines": yc_over_lines,
    }


def _snapshot_team(
    team: str, team_fc, team_fd, team_dom, team_yc,
    mu_t: float, league_cpf: float, alpha: float, k_team: float
) -> dict:
    n = len(team_fc[team])
    if n == 0:
        return {"matches": 0, "fc": mu_t, "fd": mu_t, "poss": 0.50, "cpf": league_cpf}
    raw_fc = ewma_avg(team_fc[team], mu_t, alpha)
    raw_fd = ewma_avg(team_fd[team], mu_t, alpha)
    shrunk_fc = (n * raw_fc + k_team * mu_t) / (n + k_team)
    shrunk_fd = (n * raw_fd + k_team * mu_t) / (n + k_team)
    poss = ewma_avg(team_dom[team], 0.50, alpha)
    tot_f = sum(team_fc[team])
    tot_y = sum(team_yc[team])
    raw_cpf = (tot_y / tot_f) if tot_f > 0 else league_cpf
    shrunk_cpf = (n * raw_cpf + 6.0 * league_cpf) / (n + 6.0)
    return {
        "matches": n,
        "fc": round(shrunk_fc, 2),
        "fd": round(shrunk_fd, 2),
        "poss": round(poss, 3),
        "cpf": round(shrunk_cpf, 4),
    }


def _eval_walk_forward_mae(cleaned_rows: list, params: dict, burn_in: int = 15) -> float:
    totals = []
    team_fc, team_fd, team_dom, team_yc = defaultdict(list), defaultdict(list), defaultdict(list), defaultdict(list)
    ref_totals = defaultdict(list)
    err_sum, n_eval = 0.0, 0
    alpha, k_team = params["ewma_alpha"], params["k_team"]

    for m in cleaned_rows:
        if len(totals) >= burn_in:
            cur_avg = sum(totals) / len(totals)
            mu_t = cur_avg / 2.0
            h_prof = _snapshot_team(m["home"], team_fc, team_fd, team_dom, team_yc, mu_t, 0.18, alpha, k_team)
            a_prof = _snapshot_team(m["away"], team_fc, team_fd, team_dom, team_yc, mu_t, 0.18, alpha, k_team)
            rf = m["ref"]
            if rf and ref_totals[rf]:
                rn = len(ref_totals[rf])
                r_shrunk = (rn * (sum(ref_totals[rf]) / rn) + 10.0 * cur_avg) / (rn + 10.0)
            else:
                r_shrunk = cur_avg
            lam_h, lam_a, _, _ = _fast_predict_total(
                cur_avg, h_prof, a_prof, r_shrunk, m["derby"], params,
                m["b365h"], m["b365d"], m["b365a"]
            )
            err_sum += abs((lam_h + lam_a) - m["total"])
            n_eval += 1

        totals.append(m["total"])
        team_fc[m["home"]].append(m["hf"])
        team_fd[m["home"]].append(m["af"])
        team_fc[m["away"]].append(m["af"])
        team_fd[m["away"]].append(m["hf"])
        team_dom[m["home"]].append(m["dom_h"])
        team_dom[m["away"]].append(1.0 - m["dom_h"])
        team_yc[m["home"]].append(m["hy"])
        team_yc[m["away"]].append(m["ay"])
        if m["ref"]:
            ref_totals[m["ref"]].append(m["total"])

    return (err_sum / n_eval) if n_eval > 0 else 99.0


def calibrate_league_params(train_rows: list) -> dict:
    if len(train_rows) < 35:
        return dict(DEFAULT_PARAMS)
    reg_lambda = 0.035

    def objective(p: dict) -> float:
        mae = _eval_walk_forward_mae(train_rows, p, burn_in=15)
        penalty = sum(((p[k] - DEFAULT_PARAMS[k]) / PARAM_SCALES[k]) ** 2 for k in DEFAULT_PARAMS)
        return mae + reg_lambda * penalty

    best = dict(DEFAULT_PARAMS)
    best_loss = objective(best)
    for _ in range(2):
        improved = False
        for key, candidates in PARAM_GRID.items():
            for val in candidates:
                if val == best[key]:
                    continue
                cand = dict(best)
                cand[key] = val
                loss = objective(cand)
                if loss + 1e-4 < best_loss:
                    best_loss = loss
                    best = cand
                    improved = True
        if not improved:
            break
    return best


def summarize_backtest(records: list) -> dict:
    n = len(records)
    if n == 0:
        return {
            "n_matches": 0, "mae": 0.0, "bias": 0.0, "ci80_coverage": 0.0,
            "ou_hit_rate": 0.0, "high_conf_hit_rate": 0.0, "high_conf_n": 0, "brier_score": 0.0,
            "yc_mae": 0.0, "yc_ou_hit_rate": 0.0,
        }
    mae = sum(x["abs_error"] for x in records) / n
    bias = sum(x["bias"] for x in records) / n
    ci_cov = sum(1 for x in records if x["in_ci80"]) / n
    ou_hit = sum(1 for x in records if x["ou_hit"]) / n
    brier = sum(x["brier"] for x in records) / n
    hi = [x for x in records if x["ou_conf"] >= 60.0]
    hi_hit = (sum(1 for x in hi if x["ou_hit"]) / len(hi)) if hi else 0.0
    yc_mae = sum(x["yc_abs_error"] for x in records) / n
    yc_ou_hit = sum(1 for x in records if x["yc_ou_hit"]) / n
    return {
        "n_matches": n,
        "mae": round(mae, 2),
        "bias": round(bias, 2),
        "ci80_coverage": round(ci_cov * 100.0, 1),
        "ou_hit_rate": round(ou_hit * 100.0, 1),
        "high_conf_hit_rate": round(hi_hit * 100.0, 1),
        "high_conf_n": len(hi),
        "brier_score": round(brier, 3),
        "yc_mae": round(yc_mae, 2),
        "yc_ou_hit_rate": round(yc_ou_hit * 100.0, 1),
    }


def build_league_profiles_and_backtest(
    cur_rows_raw: list, prev_rows_raw: list, default_avg: float, ou_line: float,
    yc_line: float = 3.5, default_cpf: float = 0.185
) -> dict:
    cur_clean = _parse_clean_rows(cur_rows_raw)
    prev_clean = _parse_clean_rows(prev_rows_raw)

    if len(prev_clean) >= 35:
        cal_params = calibrate_league_params(prev_clean)
        cal_source = "prev_season"
    elif len(cur_clean) >= 60:
        cal_params = calibrate_league_params(cur_clean[:int(len(cur_clean) * 0.45)])
        cal_source = "early_season_split"
    else:
        cal_params = dict(DEFAULT_PARAMS)
        cal_source = "prior_defaults"

    baseline_mae = round(_eval_walk_forward_mae(cur_clean, DEFAULT_PARAMS, burn_in=15), 2) if len(cur_clean) > 15 else 0.0

    totals, totals_yc = [], []
    team_fc, team_fd, team_dom, team_yc = defaultdict(list), defaultdict(list), defaultdict(list), defaultdict(list)
    ref_totals, ref_yc_totals = defaultdict(list), defaultdict(list)
    completed, bt_records = [], []
    burn_in = 15
    alpha, k_team = cal_params["ewma_alpha"], cal_params["k_team"]

    for m in cur_clean:
        pred_info = None
        if len(totals) >= burn_in:
            cur_avg = sum(totals) / len(totals)
            var = sum((x - cur_avg) ** 2 for x in totals) / (len(totals) - 1)
            cur_r = max(28.0, min(75.0, (cur_avg ** 2) / max(1.5, var - cur_avg) if var > cur_avg + 1.0 else 54.0))

            cur_yc_avg = sum(totals_yc) / len(totals_yc)
            cur_cpf = max(0.08, min(0.32, sum(totals_yc) / max(1.0, sum(totals))))
            var_yc = sum((x - cur_yc_avg) ** 2 for x in totals_yc) / (len(totals_yc) - 1)
            cur_r_yc = max(5.0, min(25.0, (cur_yc_avg ** 2) / max(0.4, var_yc - cur_yc_avg) if var_yc > cur_yc_avg + 0.3 else 11.0))

            mu_t = cur_avg / 2.0
            h_prof = _snapshot_team(m["home"], team_fc, team_fd, team_dom, team_yc, mu_t, cur_cpf, alpha, k_team)
            a_prof = _snapshot_team(m["away"], team_fc, team_fd, team_dom, team_yc, mu_t, cur_cpf, alpha, k_team)
            rf = m["ref"]
            if rf and ref_totals[rf]:
                rn = len(ref_totals[rf])
                r_shrunk = (rn * (sum(ref_totals[rf]) / rn) + 10.0 * cur_avg) / (rn + 10.0)
                r_raw_cpf = sum(ref_yc_totals[rf]) / max(1.0, sum(ref_totals[rf]))
                r_cpf_shrunk = (rn * r_raw_cpf + 12.0 * cur_cpf) / (rn + 12.0)
            else:
                r_shrunk, r_cpf_shrunk = cur_avg, cur_cpf

            pred = predict_match_xf_xyc(
                cur_avg, cur_r, cur_cpf, cur_r_yc,
                h_prof, a_prof, r_shrunk, r_cpf_shrunk,
                m["derby"], params=cal_params,
                b365h=m["b365h"], b365d=m["b365d"], b365a=m["b365a"]
            )
            p_over = pred["over_lines"][str(ou_line)]["prob"] / 100.0
            pick = "Over" if p_over >= 0.50 else "Under"
            conf = p_over if pick == "Over" else (1.0 - p_over)
            actual_over = 1 if m["total"] > ou_line else 0
            hit = (pick == "Over" and actual_over == 1) or (pick == "Under" and actual_over == 0)

            p_yc_over = pred["yc_over_lines"][str(yc_line)]["prob"] / 100.0
            yc_pick = "Over" if p_yc_over >= 0.50 else "Under"
            yc_actual_over = 1 if m["total_yc"] > yc_line else 0
            yc_hit = (yc_pick == "Over" and yc_actual_over == 1) or (yc_pick == "Under" and yc_actual_over == 0)

            pred_info = {
                "predicted_xf": pred["xf_total"],
                "abs_error": round(abs(pred["xf_total"] - m["total"]), 1),
                "bias": round(pred["xf_total"] - m["total"], 1),
                "ci_80": pred["ci_80"],
                "in_ci80": pred["ci_80"][0] <= m["total"] <= pred["ci_80"][1],
                "ou_line": ou_line, "ou_pick": pick, "ou_conf": round(conf * 100.0, 1), "ou_hit": hit,
                "brier": (p_over - actual_over) ** 2,
                "predicted_xyc": pred["xyc_total"],
                "yc_abs_error": round(abs(pred["xyc_total"] - m["total_yc"]), 2),
                "yc_ou_line": yc_line, "yc_ou_pick": yc_pick, "yc_ou_hit": yc_hit,
            }
            bt_records.append(pred_info)

        totals.append(m["total"])
        totals_yc.append(m["total_yc"])
        team_fc[m["home"]].append(m["hf"])
        team_fd[m["home"]].append(m["af"])
        team_fc[m["away"]].append(m["af"])
        team_fd[m["away"]].append(m["hf"])
        team_dom[m["home"]].append(m["dom_h"])
        team_dom[m["away"]].append(1.0 - m["dom_h"])
        team_yc[m["home"]].append(m["hy"])
        team_yc[m["away"]].append(m["ay"])
        if m["ref"]:
            ref_totals[m["ref"]].append(m["total"])
            ref_yc_totals[m["ref"]].append(m["total_yc"])

        item = {
            "date": m["date"], "time": m["time"],
            "home_team": m["home"], "away_team": m["away"],
            "fthg": m["fthg"], "ftag": m["ftag"],
            "hf": m["hf"], "af": m["af"], "total_fouls": m["total"],
            "hy": m["hy"], "ay": m["ay"], "total_yc": m["total_yc"],
            "referee": m["ref"],
        }
        if pred_info:
            item["backtest"] = {
                "predicted_xf": pred_info["predicted_xf"], "abs_error": pred_info["abs_error"],
                "ou_line": pred_info["ou_line"], "ou_pick": pred_info["ou_pick"],
                "ou_conf": pred_info["ou_conf"], "ou_hit": pred_info["ou_hit"], "in_ci80": pred_info["in_ci80"],
                "predicted_xyc": pred_info["predicted_xyc"], "yc_abs_error": pred_info["yc_abs_error"],
                "yc_ou_line": pred_info["yc_ou_line"], "yc_ou_pick": pred_info["yc_ou_pick"], "yc_ou_hit": pred_info["yc_ou_hit"],
            }
        completed.append(item)

    league_avg = (sum(totals) / len(totals)) if totals else default_avg
    league_cpf = max(0.08, min(0.32, sum(totals_yc) / sum(totals))) if totals and sum(totals) > 0 else default_cpf
    if len(totals) >= 15:
        var = sum((x - league_avg) ** 2 for x in totals) / (len(totals) - 1)
        r_disp = max(28.0, min(75.0, (league_avg ** 2) / max(1.5, var - league_avg) if var > league_avg + 1.0 else 54.0))
        yc_avg = sum(totals_yc) / len(totals_yc)
        var_yc = sum((x - yc_avg) ** 2 for x in totals_yc) / (len(totals_yc) - 1)
        r_disp_yc = max(5.0, min(25.0, (yc_avg ** 2) / max(0.4, var_yc - yc_avg) if var_yc > yc_avg + 0.3 else 11.0))
    else:
        r_disp, r_disp_yc = 52.0, 11.0

    mu_t = league_avg / 2.0
    teams = {
        t: _snapshot_team(t, team_fc, team_fd, team_dom, team_yc, mu_t, league_cpf, alpha, k_team)
        for t in set(list(team_fc.keys()) + list(team_fd.keys()))
    }
    refs = {}
    for rf, vals in ref_totals.items():
        n = len(vals)
        avg = sum(vals) / n
        shrunk = (n * avg + 10.0 * league_avg) / (n + 10.0)
        raw_cpf = sum(ref_yc_totals[rf]) / max(1.0, sum(vals))
        cpf_shrunk = (n * raw_cpf + 12.0 * league_cpf) / (n + 12.0)
        refs[rf] = {"matches": n, "avg": round(avg, 2), "shrunk": round(shrunk, 2), "cpf_shrunk": round(cpf_shrunk, 4)}

    bt_summary = summarize_backtest(bt_records)
    bt_summary["baseline_mae"] = baseline_mae
    bt_summary["mae_delta"] = round(bt_summary["mae"] - baseline_mae, 2) if baseline_mae else 0.0
    bt_summary["calibrated_params"] = cal_params
    bt_summary["calibration_source"] = cal_source
    bt_summary["league_cpf_pct"] = round(league_cpf * 100.0, 1)

    return {
        "league_avg": round(league_avg, 2),
        "r_disp": round(r_disp, 1),
        "league_cpf": round(league_cpf, 4),
        "r_disp_yc": round(r_disp_yc, 1),
        "params": cal_params,
        "teams": teams,
        "referees": refs,
        "completed": completed[-25:][::-1],
        "bt_records": bt_records,
        "bt_summary": bt_summary,
    }


def fetch_espn_upcoming(div: str, espn_code: str, prof: dict, today_utc: datetime.date) -> list:
    """Fetch upcoming matches for today through next 7 days from ESPN scoreboard API."""
    end_date = today_utc + datetime.timedelta(days=7)
    date_range = f"{today_utc.strftime('%Y%m%d')}-{end_date.strftime('%Y%m%d')}"
    url = f"https://site.api.espn.com/apis/site/v2/sports/soccer/{espn_code}/scoreboard?dates={date_range}"
    data = fetch_json(url)
    results = []
    for ev in data.get("events", []):
        status_state = ev.get("status", {}).get("type", {}).get("state", "pre")
        if status_state == "post":
            continue
        comps = ev.get("competitions", [])
        if not comps:
            continue
        competitors = comps[0].get("competitors", [])
        home_c = next((c for c in competitors if c.get("homeAway") == "home"), None)
        away_c = next((c for c in competitors if c.get("homeAway") == "away"), None)
        if not home_c or not away_c:
            continue

        dt_raw = ev.get("date", "")
        try:
            dt = datetime.datetime.fromisoformat(dt_raw.replace("Z", "+00:00"))
        except ValueError:
            continue
        if dt.date() < today_utc:
            continue

        raw_h = home_c.get("team", {}).get("displayName") or home_c.get("team", {}).get("shortDisplayName", "")
        raw_a = away_c.get("team", {}).get("displayName") or away_c.get("team", {}).get("shortDisplayName", "")
        home_name = resolve_team_name(raw_h, prof["teams"])
        away_name = resolve_team_name(raw_a, prof["teams"])

        results.append({
            "div": div,
            "sort_key": dt.isoformat(),
            "date": dt.strftime("%d/%m/%Y"),
            "time": dt.strftime("%H:%M"),
            "home_team": home_name,
            "away_team": away_name,
            "referee": "",
            "b365h": None, "b365d": None, "b365a": None,
        })
    return results


def build_upcoming_entry(idx: int, fx: dict, prof: dict) -> dict:
    div = fx["div"]
    lg_avg, lg_cpf = prof["league_avg"], prof["league_cpf"]
    mu_t = lg_avg / 2.0
    default_team = {"matches": 0, "fc": mu_t, "fd": mu_t, "poss": 0.50, "cpf": lg_cpf}
    h_prof = prof["teams"].get(fx["home_team"], default_team)
    a_prof = prof["teams"].get(fx["away_team"], default_team)

    ref_name = fx.get("referee", "")
    ref_info = prof["referees"].get(ref_name, {})
    ref_shrunk = ref_info.get("shrunk", lg_avg)
    ref_cpf_shrunk = ref_info.get("cpf_shrunk", lg_cpf)
    derby_flag = is_derby(fx["home_team"], fx["away_team"])

    pred = predict_match_xf_xyc(
        league_avg=lg_avg, r_disp=prof["r_disp"],
        league_cpf=lg_cpf, r_disp_yc=prof["r_disp_yc"],
        home_prof=h_prof, away_prof=a_prof,
        ref_shrunk=ref_shrunk, ref_cpf_shrunk=ref_cpf_shrunk,
        derby=derby_flag, params=prof["params"],
        b365h=fx.get("b365h"), b365d=fx.get("b365d"), b365a=fx.get("b365a"),
    )

    return {
        "id": f"{div}-{idx}",
        "league_code": div,
        "league_name": LEAGUES[div]["name"],
        "date": fx["date"],
        "time": fx["time"],
        "home_team": fx["home_team"],
        "away_team": fx["away_team"],
        "referee": ref_name,
        "inputs": {
            "league_avg": lg_avg,
            "cpf_pct": round(ref_cpf_shrunk * 100.0, 1),
            "fc_h": h_prof["fc"], "fd_h": h_prof["fd"], "poss_h": round(h_prof["poss"] * 100), "ppda_h": 11.2,
            "fc_a": a_prof["fc"], "fd_a": a_prof["fd"], "poss_a": round(a_prof["poss"] * 100), "ppda_a": 11.2,
            "ref_fpg": ref_shrunk, "derby": derby_flag,
        },
        "prediction": pred,
    }


def main() -> None:
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    today_utc = now_utc.date()
    cur_season, prev_season = current_season_codes()
    league_data = {}
    completed_matches = []
    all_bt_records = []
    by_league_bt = []

    for div, meta in LEAGUES.items():
        cur_rows, prev_rows = [], []
        used_season = cur_season
        try:
            prev_rows = fetch_csv_rows(f"https://www.football-data.co.uk/mmz4281/{prev_season}/{div}.csv")
        except Exception as exc:
            print(f"Note: prev season {prev_season}/{div} unavailable ({exc})")

        try:
            fetched = fetch_csv_rows(f"https://www.football-data.co.uk/mmz4281/{cur_season}/{div}.csv")
            if len(fetched) >= 5:
                cur_rows = fetched
            else:
                cur_rows, prev_rows, used_season = prev_rows, [], prev_season
        except Exception as exc:
            print(f"Note: cur season {cur_season}/{div} unavailable ({exc}); falling back to {prev_season}")
            cur_rows, prev_rows, used_season = prev_rows, [], prev_season

        prof = build_league_profiles_and_backtest(
            cur_rows, prev_rows, meta["default_avg"], meta["ou_line"],
            yc_line=meta["yc_line"], default_cpf=meta["default_cpf"]
        )
        league_data[div] = prof
        all_bt_records.extend(prof["bt_records"])
        if prof["bt_summary"]["n_matches"] > 0:
            by_league_bt.append({
                "league_code": div, "league_name": meta["name"],
                "ou_line": meta["ou_line"], "yc_line": meta["yc_line"],
                **prof["bt_summary"],
            })
        for cm in prof["completed"]:
            completed_matches.append({
                "league_code": div, "league_name": meta["name"], "season": used_season, **cm,
            })

    # 1) Read ONLY future rows (>= today_utc) from football-data.co.uk/fixtures.csv
    merged_fixtures = {}
    try:
        fix_rows = fetch_csv_rows("https://www.football-data.co.uk/fixtures.csv")
        for r in fix_rows:
            div = (r.get("Div") or "").strip()
            if div not in LEAGUES:
                continue
            d_obj = parse_fd_date(r.get("Date"))
            if d_obj is None or d_obj < today_utc:
                continue
            home = (r.get("HomeTeam") or "").strip()
            away = (r.get("AwayTeam") or "").strip()
            if not home or not away:
                continue
            t_str = (r.get("Time") or "15:00").strip()
            key = (div, norm_name(home), norm_name(away))
            merged_fixtures[key] = {
                "div": div,
                "sort_key": f"{d_obj.isoformat()}T{t_str}",
                "date": d_obj.strftime("%d/%m/%Y"),
                "time": t_str,
                "home_team": home,
                "away_team": away,
                "referee": (r.get("Referee") or "").strip(),
                "b365h": safe_float(r.get("B365H") or r.get("AvgH")),
                "b365d": safe_float(r.get("B365D") or r.get("AvgD")),
                "b365a": safe_float(r.get("B365A") or r.get("AvgA")),
            }
    except Exception as exc:
        print(f"Warning: failed fetching fixtures.csv: {exc}")

    # 2) Supplement with live daily ESPN upcoming fixtures (today .. +7 days)
    for div, meta in LEAGUES.items():
        try:
            espn_fx = fetch_espn_upcoming(div, meta["espn"], league_data[div], today_utc)
            for fx in espn_fx:
                key = (div, norm_name(fx["home_team"]), norm_name(fx["away_team"]))
                if key not in merged_fixtures:
                    merged_fixtures[key] = fx
        except Exception as exc:
            print(f"Note: ESPN upcoming {meta['espn']} unavailable ({exc})")

    sorted_fx = sorted(merged_fixtures.values(), key=lambda x: x["sort_key"])
    upcoming_matches = [
        build_upcoming_entry(idx, fx, league_data[fx["div"]])
        for idx, fx in enumerate(sorted_fx)
    ]

    out_path = Path(__file__).resolve().parent.parent / "www" / "data" / "matches.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "updated_at_utc": now_utc.isoformat(),
        "source": "football-data.co.uk + ESPN Live Fixtures",
        "model": "Unified Hierarchical xF -> xYC Negative Binomial v3.1",
        "backtest": {
            "overall": summarize_backtest(all_bt_records),
            "by_league": by_league_bt,
        },
        "upcoming_matches": upcoming_matches,
        "completed_matches": completed_matches[:120],
    }
    if upcoming_matches or completed_matches or not out_path.exists():
        out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Saved {len(upcoming_matches)} upcoming (future-only), {len(completed_matches[:120])} completed, backtest n={len(all_bt_records)}.")


if __name__ == "__main__":
    main()
