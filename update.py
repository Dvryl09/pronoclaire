"""Récupère les matchs, calcule les pronostics et écrit data.json (la base de données)."""
import json, math, os, sys, time, urllib.request
from datetime import datetime, timedelta, timezone

LEAGUES = {
    "PL": "Premier League",
    "FL1": "Ligue 1",
    "PD": "La Liga",
    "SA": "Serie A",
    "BL1": "Bundesliga",
    "DED": "Eredivisie",
    "PPL": "Liga Portugal",
    "CL": "Ligue des champions"
}
DAYS_AHEAD = 10
DB = "data.json"

def fetch(code, token):
    req = urllib.request.Request(
        f"https://api.football-data.org/v4/competitions/{code}/matches",
        headers={"X-Auth-Token": token}
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)["matches"]

def score(m):
    s = m["score"]
    t = s.get("regularTime") or s["fullTime"]
    return t["home"], t["away"]

def poisson(lam, k):
    return math.exp(-lam) * lam ** k / math.factorial(k)

def predict(matches, home, away):
    done = [m for m in matches if m["status"] == "FINISHED" and score(m)[0] is not None]
    if not done:
        return None
    avg_h = max(sum(score(m)[0] for m in done) / len(done), 0.2)
    avg_a = max(sum(score(m)[1] for m in done) / len(done), 0.2)

    def strength(team):
        scored = conceded = n = 0
        for m in done:
            h, a = score(m)
            if m["homeTeam"]["id"] == team:
                scored += h / avg_h; conceded += a / avg_a; n += 1
            elif m["awayTeam"]["id"] == team:
                scored += a / avg_a; conceded += h / avg_h; n += 1
        if n < 3:
            return None
        return (scored + 4) / (n + 4), (conceded + 4) / (n + 4)

    sh, sa = strength(home), strength(away)
    if not sh or not sa:
        return None
    lh, la = avg_h * sh[0] * sa[1], avg_a * sa[0] * sh[1]
    grid = {(i, j): poisson(lh, i) * poisson(la, j) for i in range(11) for j in range(11)}
    total = sum(grid.values())
    p = lambda cond: sum(v for (i, j), v in grid.items() if cond(i, j)) / total
    markets = {
        "1": p(lambda i, j: i > j),
        "N": p(lambda i, j: i == j),
        "2": p(lambda i, j: i < j),
        "1N": p(lambda i, j: i >= j),
        "N2": p(lambda i, j: i <= j),
        "+1.5": p(lambda i, j: i + j > 1),
        "+2.5": p(lambda i, j: i + j > 2),
        "-2.5": p(lambda i, j: i + j < 3),
        "BTTS": p(lambda i, j: i > 0 and j > 0),
    }
    pick = max((k for k in markets if markets[k] <= 0.80), key=markets.get)
    return {
        "pick": pick,
        "prob": round(markets[pick], 3),
        "xg": [round(lh, 2), round(la, 2)],
        "p1n2": [round(markets[k], 3) for k in ("1", "N", "2")]
    }

def won(pick, h, a):
    return {
        "1": h > a,
        "N": h == a,
        "2": h < a,
        "1N": h >= a,
        "N2": h <= a,
        "+1.5": h + a > 1,
        "+2.5": h + a > 2,
        "-2.5": h + a < 3,
        "BTTS": h > 0 and a > 0
    }[pick]

def update(db, data, now):
    for code, matches in data.items():
        for m in matches:
            key = str(m["id"])
            date = datetime.fromisoformat(m["utcDate"].replace("Z", "+00:00"))
            old = db.get(key)
            if m["status"] == "FINISHED":
                if old and "won" not in old and score(m)[0] is not None:
                    old["score"] = list(score(m))
                    old["won"] = won(old["pick"], *score(m))
            elif m["status"] in ("SCHEDULED", "TIMED") and now < date <= now + timedelta(days=DAYS_AHEAD):
                pred = predict(matches, m["homeTeam"]["id"], m["awayTeam"]["id"])
                if pred:
                    db[key] = {
                        "date": m["utcDate"],
                        "league": LEAGUES[code],
                        "home": m["homeTeam"]["shortName"],
                        "away": m["awayTeam"]["shortName"],
                        **pred
                    }
    limit = (now - timedelta(days=14)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {k: v for k, v in db.items() if "won" in v or v["date"] > limit}

def main():
    token = os.environ.get("FOOTBALL_TOKEN")
    if not token:
        sys.exit("Secret FOOTBALL_TOKEN manquant")
    db = {}
    if os.path.exists(DB):
        with open(DB, encoding="utf-8") as f:
            db = json.load(f).get("matches", {})
    data = {}
    for code in LEAGUES:
        try:
            data[code] = fetch(code, token)
        except Exception as e:
            print(f"{code} : {e}")
        time.sleep(7)
    if not data:
        sys.exit("Aucune donnée reçue")
    now = datetime.now(timezone.utc)
    db = update(db, data, now)
    with open(DB, "w", encoding="utf-8") as f:
        json.dump({"updated": now.isoformat(timespec="seconds"), "matches": db}, f, ensure_ascii=False, indent=1)

if __name__ == "__main__":
    main()