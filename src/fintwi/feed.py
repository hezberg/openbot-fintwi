"""Read-only replay of ledger rows. Never advances the live cursor."""


def preview(rows, known, verified):
    seen = set()
    states = []
    for row in rows:
        key = row["file_id"]
        digest = row.get("sha256")
        if key in seen:
            state = "duplicate"
        elif key in known:
            state = "known"
        elif not digest:
            state = "unverified"
        elif digest not in verified:
            state = "needs_cache"
        elif verified[digest]["size"] != row["byte_size"]:
            state = "conflict"
        else:
            state = "ready"
        seen.add(key)
        states.append(state)
    return states
