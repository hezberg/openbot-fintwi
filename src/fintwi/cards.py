"""Offline reading cards. Untrusted text is inert, reviewed regions are optional."""

import hashlib
import re
from datetime import datetime

import pymupdf

from .registry import encode
from .metrics import metrics
from .evidence import continuation, discrepancies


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
    if len(parts) == 3 and parts[1] == "Global Markets Research":
        try:
            date = datetime.strptime(parts[2], "%d %B %Y").date().isoformat()
            institution, stamp = parts[0].title(), parts[2]
        except ValueError:
            pass
        for i, b in enumerate(blocks[:-1]):
            name = re.fullmatch(r"\*\*([^*\n]+) - [A-Z]+\*\*", b.get("md", ""))
            if name and "@" in blocks[i+1].get("md", ""):
                authors.append(name[1])
    if parts[-1] == "Citi Research":
        institution = "Citi"
        for b in blocks[:5]:
            stamp_text = b.get("md", "").split("|")[0].strip()
            m = re.fullmatch(r"(\d{1,2} [A-Za-z]{3} 20\d\d) \d\d:\d\d:\d\d [A-Z]+", stamp_text)
            if m:
                try:
                    date = datetime.strptime(m[1], "%d %b %Y").date().isoformat()
                    stamp = stamp_text
                except ValueError:
                    pass
        for b in blocks:
            text = b.get("md", "")
            if b["type"] == "text" and "@" in text:
                name = re.sub(r"<sup>.*?</sup>", "", text.splitlines()[0])
                if re.fullmatch(r"[A-Z][\w.'-]+(?: [A-Z][\w.'-]+){1,4}", name):
                    authors.append(name)
    for b in blocks:
        m = re.match(r"\*\*([^*\n]+)\*\*\s*\+?[\d() -]+", b.get("md", ""))
        if m and "@" in b["md"]:
            authors.append(m[1])
    return {
        "title": title,
        "institution": institution,
        "published": date,
        "original_time": stamp,
        "authors": list(dict.fromkeys(authors)),
        "metadata_page": 1,
    }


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
        missing={k: "未从原文可靠识别" for k, value in meta.items() if not value},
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
        if pages[n - 1]["status"] == "review":
            md.append("此摘要的原文页界待核，不可直接引用。")
        md.append(f"**人工摘要 · 第 {n} 页**　" + safe(item["text"]))
    if not report["summary"]:
        md.append("摘要待补")
    period = re.search(r"\b([A-Z][a-z]+ 20\d\d)\b", meta["title"] or "")
    prior = None
    for p, physical in zip(pages, pdf):
        n = p["number"]
        body = []
        parts = []
        checks = []
        links = []
        visible = list(selected(p, review))
        current = continuation(visible)
        if (prior and current and prior[0] == current[0]
                and prior[1] + 1 == current[1] <= current[0][2]):
            links.append(dict(page=n-1, block=prior[2], current_block=current[2]))
            report["pages"][-1]["links"].append(
                dict(page=n, block=current[2], current_block=prior[2]))
        prior = current
        tables = []
        md.append(
            f"## PDF 第 {n} 页" + (" · 页界待核" if p["status"] == "review" else "")
        )
        if not en:
            body.append(p["text"])
            for span in p.get("spans", []):
                source = pages[span["page"]-1]
                offset = 0
                for item in source["blocks"]:
                    value = item.get("text") or item.get("table_body") or ""
                    lo = max(span["start"], offset)
                    hi = min(span["end"], offset + len(value))
                    if hi > lo:
                        parts.append([item["block"], value[lo-offset:hi-offset], item["type"] == "table"])
                    offset += len(value)+1
            md.append(safe(p["text"]))
        subject = ""
        for b in visible:
            t = b.get("md", "")
            caption = body[-1] if body else ""
            if en and b["type"] == "table" and t:
                tables.append(b["block"])
                parts.append([b["block"], t, True])
                checks.extend(dict(block=b["block"], **x) for x in discrepancies(t))
                body.append(t)
            if b["type"] in ("table", "image", "figure", "chart", "picture"):
                fig = asset(tmp, physical, p, b, review)
                fig["caption"] = caption
                report["figures"].append(fig)
                md.append(
                    f"![第 {n} 页图表]({fig['path']})\n\n"
                    + safe(fig["description"])
                    + "（图表数值未核实）"
                )
                body.append(fig["description"])
                if fig["description"]:
                    parts.append([b["block"], fig["description"], False])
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
            parts.append([b["block"], t, False])
            md.append(("### " if b["type"] == "heading" else "") + safe(t.lstrip("# ")))
        text = "\n".join(body).strip()
        if not text:
            md.append("本页无保留正文，详见原件。")
        if checks:
            md.append("分项之和与总数不符，请核查原图及统计口径。")
        report["pages"].append({
            "parts": parts, "checks": checks, "links": links,
            "number": n, "text": text, "status": p["status"],
            "table_blocks": tables, "warnings": p["warnings"],
        })
    for m in report["metrics"]:
        if m["evidence"] not in report["pages"][m["page"] - 1]["text"]:
            raise ValueError("missing_metric_evidence")
    (tmp / "report.json").write_bytes(encode(report))
    (tmp / "card.md").write_text("\n\n".join(md) + "\n", encoding="utf8")
