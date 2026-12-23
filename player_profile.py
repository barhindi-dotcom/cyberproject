"""Fields shown in a player profile and a bounded response from the local cache."""

STAT_GROUPS = (
    ("הופעות ודירוג", (("appearances", "הופעות"), ("matchesStarted", "פתיחות בהרכב"),
                       ("minutesPlayed", "דקות משחק"), ("rating", "ציון ממוצע"),
                       ("kilometersCovered", "מרחק ריצה בק״מ"), ("topSpeed", "מהירות מרבית בקמ״ש"),
                       ("numberOfSprints", "ספרינטים"))),
    ("התקפה", (("goals", "שערים"), ("assists", "בישולים"), ("totalShots", "בעיטות"),
               ("shotsOnTarget", "בעיטות למסגרת"), ("bigChancesCreated", "מצבים גדולים שיצר"),
               ("totalContest", "ניסיונות דריבל"), ("successfulDribbles", "דריבלים מוצלחים"),
               ("successfulDribblesPercentage", "הצלחת דריבלים"), ("goalConversionPercentage", "המרת בעיטות לשערים"))),
    ("מסירות", (("totalPasses", "מסירות"), ("accuratePasses", "מסירות מדויקות"),
                ("accuratePassesPercentage", "דיוק במסירה"), ("keyPasses", "מסירות מפתח"))),
    ("הגנה ומשמעת", (("tackles", "תיקולים"), ("interceptions", "חטיפות"),
                     ("outfielderBlocks", "חסימות"), ("clearances", "הרחקות כדור"),
                     ("totalDuelsWon", "מאבקים שנוצחו"), ("duelLost", "מאבקים שהופסדו"),
                     ("totalDuelsWonPercentage", "הצלחה במאבקים"), ("dribbledPast", "עברו אותו בדריבל"), ("fouls", "עבירות"),
                     ("wasFouled", "עבירות שסחט"), ("yellowCards", "כרטיסים צהובים"),
                     ("redCards", "כרטיסים אדומים"), ("ownGoals", "שערים עצמיים"))),
    ("פנדלים", (("penaltiesTaken", "פנדלים שנבעטו"), ("penaltyGoals", "שערים מפנדל"),
                ("penaltyMisses", "פנדלים שהוחמצו"), ("penaltyWon", "פנדלים שסחט"), ("penaltyConceded", "פנדלים שגרם להם"))),
    ("שוערות", (("saves", "הצלות"), ("goalsConceded", "שערים שספג"),
                ("penaltySave", "פנדלים שעצר"), ("cleanSheet", "משחקים ללא ספיגה"))),
)
SEASON_FIELDS = {key for _, fields in STAT_GROUPS for key, _ in fields}
MATCH_TO_SEASON = {
    "minutesPlayed": "minutesPlayed", "goals": "goals", "goalAssist": "assists",
    "totalShots": "totalShots", "onTargetScoringAttempt": "shotsOnTarget",
    "bigChanceCreated": "bigChancesCreated", "totalContest": "totalContest",
    "wonContest": "successfulDribbles", "totalPass": "totalPasses", "accuratePass": "accuratePasses",
    "keyPass": "keyPasses", "totalTackle": "tackles", "interceptionWon": "interceptions",
    "outfielderBlock": "outfielderBlocks", "totalClearance": "clearances", "duelWon": "totalDuelsWon",
    "duelLost": "duelLost",
    "fouls": "fouls", "wasFouled": "wasFouled", "ownGoals": "ownGoals", "penaltyWon": "penaltyWon",
    "penaltyConceded": "penaltyConceded", "saves": "saves", "goalsConceded": "goalsConceded",
    "penaltySave": "penaltySave",
}


def numeric_stats(stats, fields):
    return {key: value for key in fields if type(value := stats.get(key)) in (int, float)
            and -1_000_000_000 <= value <= 1_000_000_000}


def summarize_matches(matches):
    rows = [numeric_stats(match["statistics"], (*MATCH_TO_SEASON, "rating")) for match in matches]
    stats = {target: sum(row[key] for row in rows) for key, target in MATCH_TO_SEASON.items()
             if all(key in row for row in rows)}
    ratings = [row["rating"] for row in rows if "rating" in row]
    if ratings:
        stats["rating"] = sum(ratings) / len(ratings)
    if stats.get("totalPasses") and "accuratePasses" in stats:
        stats["accuratePassesPercentage"] = stats["accuratePasses"] / stats["totalPasses"] * 100
    if stats.get("totalContest") and "successfulDribbles" in stats:
        stats["successfulDribblesPercentage"] = stats["successfulDribbles"] / stats["totalContest"] * 100
    if "totalDuelsWon" in stats and "duelLost" in stats and stats["totalDuelsWon"] + stats["duelLost"]:
        stats["totalDuelsWonPercentage"] = stats["totalDuelsWon"] / (stats["totalDuelsWon"] + stats["duelLost"]) * 100
    return {"appearances": len(matches), **stats}


def read_player_profile(database, season, season_id, goal_player_id, sports_player_id, position):
    profile = {"player_id": goal_player_id, "season": season, "status": "unmapped", "statistics": {},
               "updated_at": None, "matches": [], "synced_matches": 0,
               "coverage": database.statistics_season_coverage(season_id, season)}
    if sports_player_id is None:
        return profile
    snapshot = database.get_player_season_statistics(season_id, sports_player_id)
    history = database.get_player_match_statistics(season_id, sports_player_id)
    fields = SEASON_FIELDS if position == "GK" else SEASON_FIELDS - {key for key, _ in STAT_GROUPS[-1][1]}
    stats = numeric_stats(snapshot["statistics"], fields) if snapshot else {}
    if "penaltiesTaken" in stats and "penaltyGoals" in stats:
        stats["penaltyMisses"] = max(0, stats["penaltiesTaken"] - stats["penaltyGoals"])
    coverage = profile["coverage"]
    complete_history = coverage["finished_matches"] > 0 and coverage["received_matches"] == coverage["finished_matches"]
    if stats and not (complete_history and history and len(history) > stats.get("appearances", len(history))):
        profile.update(status="season", statistics=stats, updated_at=snapshot["refreshed_at"])
    elif history:
        profile.update(status="history" if complete_history else "partial", statistics=numeric_stats(summarize_matches(history), fields),
                       updated_at=max(row["refreshed_at"] for row in history))
    else:
        profile["status"] = "pending"
    profile["synced_matches"] = len(history)
    profile["matches"] = [
        {"match_id": row["match_id"], "round": row["round_number"], "kickoff": row["kickoff"],
         **numeric_stats(row["statistics"], ("minutesPlayed", "rating", "goals", "goalAssist"))}
        for row in reversed(history[-5:])
    ]
    return profile
