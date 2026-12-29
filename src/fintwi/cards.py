"""Offline reading cards. Untrusted text is inert, reviewed regions are optional."""

import hashlib
import re
from datetime import datetime

import pymupdf

from .registry import encode


def safe(text):
    return text.translate(str.maketrans("[]<>!:`|#*_~\\", "［］＜＞！：｀｜＃＊＿～＼"))


def metadata(blocks):
    title = next((b.get("value") for b in blocks if b["type"] == "heading"), None)
    head = next((b.get("md", "") for b in blocks if b["type"] == "header"), "")
    parts = [x.strip() for x in head.split("|")]
    date = stamp = institution = None
    if len(parts) == 4:
        try:
            date = datetime.strptime(parts[2], "%d %B %Y").date().isoformat()
            institution = parts[0].removesuffix(" Research")
            stamp = " ".join(parts[2:])
        except ValueError:
            pass
    authors = []
    for b in blocks:
        m = re.match(r"\*\*([^*\n]+)\*\*\s*\+?[\d() -]+", b.get("md", ""))
        if m and "@" in b["md"]:
            authors.append(m[1])
    return {
        "title": title,
        "institution": institution,
        "published": date,
        "original_time": stamp,
        "authors": authors,
        "metadata_page": 1,
    }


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
                    "metric": name,
                    "value": value,
                    "unit": u,
                    "currency": currency,
                    "evidence": line,
                }
            )
    return found


def selected(p, review):
    excluded = set(review.get("exclude", {}).get(str(p["number"]), []))
    for b in p["blocks"]:
        if b["block"] in excluded or b["type"] == "header":
            continue
        if (
            b["type"] == "text"
            and "@" in b.get("md", "")
            and re.search(r"\+\d[\d() -]{7,}", b["md"])
        ):
            continue
        yield b


def region(page, p, box, approved):
    if (
        not box
        or not approved
        or page.rotation
        or page.cropbox != page.mediabox
        or p.get("dimensions") != list(page.rect)[2:]
    ):
        return None
    r = pymupdf.Rect(approved)
    x, y = box["x"], box["y"]
    inner = pymupdf.Rect(x, y, x + box["w"], y + box["h"])
    if not inner.is_empty and page.rect.contains(r) and r.contains(inner):
        return r


def asset(tmp, page, p, b, review):
    boxes = b.get("bbox") or []
    box = next(
        (v for v in boxes if isinstance(v, dict) and v.get("label") == "chart"), None
    )
    key = f"{p['number']}-{b['block']}"
    note = review.get("figures", {}).get(key, {})
    clip = region(page, p, box, note.get("rect"))
    data = page.get_pixmap(matrix=pymupdf.Matrix(2, 2), clip=clip).tobytes("png")
    sha = hashlib.sha256(data).hexdigest()
    name = "images/" + sha + ".png"
    if not (tmp / name).exists():
        (tmp / name).parent.mkdir(exist_ok=True)
        (tmp / name).write_bytes(data)
    return {
        "page": p["number"],
        "block": b["block"],
        "path": name,
        "sha256": sha,
        "mode": "crop" if clip else "page",
        "description": note.get("description", ""),
        "warnings": [v.get("type") for v in b.get("parse_concerns") or []],
        "box": box,
        "values": "unverified",
    }


def render(tmp, pages, pdf, pin, review):
    en = pin["provider"] == "llamaparse"
    meta = metadata(pages[0]["blocks"] if en else [])
    label = meta["title"] or review.get("label") or "未题名材料"
    report = dict(
        meta,
        document=pin["sha256"],
        label=label,
        provider=pin["provider"],
        figures=[],
        metrics=[],
        pages=[],
        summary=review.get("summary", []),
        excluded=review.get("exclude", {}),
    )
    md = [
        "# " + safe(label),
        " · ".join(
            safe(v)
            for v in [meta["institution"], meta["original_time"], *meta["authors"]]
            if v
        )
        or "原文未确认机构、作者和发布时间",
    ]
    for item in report["summary"]:
        n = item["page"]
        if (
            not 1 <= n <= len(pages)
            or not item["quote"]
            or item["quote"] not in pages[n - 1]["text"]
        ):
            raise ValueError("unsupported_summary")
        md.append(f"**人工摘要 · 第 {n} 页**　" + safe(item["text"]))
    if not report["summary"]:
        md.append("摘要待补")
    period = re.search(r"\b([A-Z][a-z]+ 20\d\d)\b", meta["title"] or "")
    for p, physical in zip(pages, pdf):
        n = p["number"]
        body = []
        md.append(
            f"## PDF 第 {n} 页" + (" · 页界待核" if p["status"] == "review" else "")
        )
        if not en:
            body.append(p["text"])
            md.append(safe(p["text"]))
        subject = ""
        for b in selected(p, review):
            t = b.get("md", "")
            if b["type"] in ("table", "image", "figure", "chart", "picture"):
                fig = asset(tmp, physical, p, b, review)
                fig["caption"] = body[-1] if body else ""
                report["figures"].append(fig)
                md.append(
                    f"![第 {n} 页图表]({fig['path']})\n\n"
                    + safe(fig["description"])
                    + "（图表数值未核实）"
                )
                body.append(fig["description"])
                continue
            if not en or not t:
                continue
            if b["type"] == "heading":
                subject = b.get("value", "")
            if b["type"] == "list" and p["status"] != "review":
                for line in t.splitlines():
                    report["metrics"].extend(
                        metrics(line, subject, period[1] if period else None, n)
                    )
            body.append(t)
            md.append(("### " if b["type"] == "heading" else "") + safe(t.lstrip("# ")))
        text = "\n".join(body).strip()
        if not text:
            md.append("本页无保留正文，详见原件。")
        report["pages"].append({"number": n, "text": text, "status": p["status"]})
    for m in report["metrics"]:
        if m["evidence"] not in report["pages"][m["page"] - 1]["text"]:
            raise ValueError("missing_metric_evidence")
    (tmp / "report.json").write_bytes(encode(report))
    (tmp / "card.md").write_text("\n\n".join(md) + "\n", encoding="utf8")
