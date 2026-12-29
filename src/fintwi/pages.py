"""Keep OCR blocks untouched. Alignment spans use offsets within raw page text."""

import re
from itertools import pairwise


def compact(s):
    return "".join(s.split())


def page(n, blocks, text):
    return {
        "number": n,
        "blocks": blocks,
        "raw": text,
        "text": text,
        "status": "review",
        "spans": [{"page": n, "start": 0, "end": len(text)}],
        "warnings": [],
    }


def miner(rows, count):
    buckets = [[] for _ in range(count)]
    previous = 0
    for i, b in enumerate(rows):
        j = b["page_idx"]
        if type(j) is not int or not previous <= j < count:
            raise ValueError("invalid_order")
        previous = j
        buckets[j].append(dict(b, block=i))
    if not all(buckets):
        raise ValueError("missing_page")
    return [
        page(
            n,
            group,
            "\n".join(b.get("text") or b.get("table_body") or "" for b in group),
        )
        for n, group in enumerate(buckets, 1)
    ]


def llama(items, markdown, count):
    for rows in (items, markdown):
        if len(rows) != count or any(
            r.get("success") is not True
            or type(r.get("page_number")) is not int
            or r["page_number"] != n
            for n, r in enumerate(rows, 1)
        ):
            raise ValueError("invalid_coverage")
    result = []
    for i, m in zip(items, markdown):
        blocks = [dict(b, block=k) for k, b in enumerate(i["items"])]
        p = page(i["page_number"], blocks, m["markdown"])
        p["dimensions"] = [i.get("page_width"), i.get("page_height")]
        p["status"] = "ordered" if p["text"].strip() and blocks else "review"
        result.append(p)
    return result


def align(pages, native):
    if len(native) != len(pages):
        raise ValueError("page_count")
    raw = "".join(p["raw"] for p in pages)
    offsets = [m.start() for m in re.finditer(r"\S", raw)]
    clean = compact(raw)
    bounds = [0]
    for p in pages:
        bounds.append(bounds[-1] + len(p["raw"]))
    cuts = bounds.copy()
    anchors = {}
    for i, t in enumerate(native):
        key = compact(t)
        start = clean.find(key)
        if len(key) >= 40 and start >= 0 and clean.find(key, start + 1) < 0:
            end = start + len(key)
            anchors[i] = (offsets[start], offsets[end - 1] + 1)
    if any(a[1] > b[0] for a, b in pairwise(anchors.values())):
        for p in pages:
            p["warnings"].append("overlapping_anchors")
            p["status"] = "review"
        return
    # Do not split ambiguous gaps or move text past an unrelated page.
    for i in range(1, len(pages)):
        left, right = anchors.get(i - 1), anchors.get(i)
        lower, upper = bounds[max(0, i - 2)], bounds[i + 1]
        if right and lower <= right[0] <= upper:
            cuts[i] = right[0]
        elif left and lower <= left[1] <= upper:
            cuts[i] = left[1]
    if sorted(cuts) != cuts:
        cuts = bounds
    for i, p in enumerate(pages):
        a, b = cuts[i : i + 2]
        p["text"] = raw[a:b]
        p["spans"] = [
            {"page": j + 1, "start": max(0, a - x), "end": min(y, b) - x}
            for j, (x, y) in enumerate(pairwise(bounds))
            if max(x, a) < min(y, b)
        ]
        if (a, b) != tuple(bounds[i : i + 2]):
            p["warnings"].append("boundary_changed")
        if i in anchors and compact(p["text"]) == compact(native[i]):
            p["status"] = "matched"
        else:
            p["warnings"].append("uncertain_boundary")
    if "".join(p["text"] for p in pages) != raw:
        raise ValueError("lost_text")
