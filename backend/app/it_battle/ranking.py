"""IT Battle-only leaderboard eligibility and response policy (no XP)."""
VERSION = "1"
COMPLETED = ("VICTORY", "DEFEAT")

def scope_for_game(game, available):
    if not available or not game:
        return None
    return "official" if game["status"] == "PUBLISHED" else "practice"

def mark_start(state, scope):
    return {**state, "rank_scope": scope, "rank_version": VERSION}

def current_scope(state):
    return "official" if state.get("rank_scope") == "official" and state.get("rank_version") == VERSION else "practice"

def preserve_scope(state, game_scope):
    # Never promote an old/DRAFT run. If publication changes during play,
    # the current question can still be graded, but no official entry is made.
    if current_scope(state) == "official" and game_scope != "official":
        return mark_start(state, "practice")
    return state

def ranked(run):
    return current_scope(run["state"]) == "official" and run["status"] in ("RUNNING", *COMPLETED)

def preview_eligible(status, scope):
    return scope in ("official", "practice") and status in COMPLETED

def safe_row(row, member_id):
    return {
        "rank": int(row["rank"]), "nickname": row["nickname"],
        "score": int(row["score"]), "cleared": int(row["cleared"]),
        "best_combo": int(row["best_combo"]), "is_me": row["member_id"] == member_id,
        "finished_at": row["finished_at"].isoformat() if hasattr(row["finished_at"], "isoformat") else row["finished_at"],
    }

def leaderboard_payload(rows, stats, member_id, mode, scope, limit):
    return {
        "available": scope is not None, "scope": scope, "difficulty": mode,
        "total_participants": int(rows[0]["total_participants"]) if rows else 0,
        "items": [safe_row(r, member_id) for r in rows if r["position"] <= limit],
        "me": next((safe_row(r, member_id) for r in rows if r["member_id"] == member_id), None),
        "stats": stats, "xp_enabled": False,
    }

def personal_stats(row):
    completed = int(row["completed"])
    wins = int(row["wins"])
    correct = int(row["correct"])
    wrong = int(row["wrong"])
    return {
        "played": int(row["played"]), "completed": completed,
        "wins": wins, "losses": completed - wins,
        "other_endings": int(row["played"]) - completed,
        "best_score": int(row["best_score"]) if row["best_score"] is not None else None,
        "best_combo": int(row["best_combo"]),
        "correct": correct, "wrong": wrong,
        "win_rate": round(100 * wins / completed, 2) if completed else None,
        "accuracy": round(100 * correct / (correct + wrong), 2) if correct + wrong else None,
    }
