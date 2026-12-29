import re


def metrics(line, subject, period, n):
    area = re.search(r"\*\*([^*:\n]+):\*\*", line)
    if not (subject and period and area):
        return []
    found = []
    for key, pattern, unit, currency in [
        ("volume", r"export volume was ([\d,]+) units", "units", None),
        ("unit_price", r"unit price was USD ([\d,]+)", "USD/unit", "USD"),
    ]:
        m = re.search(pattern + r" \(([+-]?\d+)% yoy", line, re.IGNORECASE)
        if not m or not re.fullmatch(r"\d{1,3}(?:,\d{3})+|\d+", m[1]):
            continue
        for name, value, u in [
            (key, m[1].replace(",", ""), unit),
            (key + "_yoy", m[2], "%"),
        ]:
            found.append(
                {
                    "subject": subject,
                    "area": area[1],
                    "period": period,
                    "page": n,
                    "basis": "reported export",
                    "kind": "actual",
                    "metric": name,
                    "value": value,
                    "unit": u,
                    "currency": currency,
                    "evidence": line,
                }
            )
    return found
