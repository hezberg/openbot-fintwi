"""Search projections only. Preserve raw OCR and avoid promoting estimates."""
import re
from decimal import Decimal

NUMBER = r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
PERCENT = re.compile(NUMBER + "%")


def normalize(text):
    text = re.sub(r"\$\s*(" + NUMBER + r")\s*\\?[%％]\s*\$", r"\1%", text)
    text = re.sub(r"(?<=[\u3400-\u9fff])[ \t]+(?=[+-]?\d+(?:\.\d+)?%)", "", text)
    return re.sub(r"(?<=\d)[ \t]*\\?[%％]", "%", text).casefold()


def rows(text):
    header = None
    n = 0
    for line in text.splitlines():
        if not line.strip().startswith("|"):
            header = None
            continue
        cells = [x.strip() for x in re.split(r"(?<!\\)\|", line.strip()[1:].removesuffix("|"))]
        if header is None:
            header = cells
        elif not all(re.fullmatch(r":?-+:?", x) for x in cells):
            n += 1
            if len(cells) == len(header):
                yield n, header, cells


def projected(value, heading):
    raw = value.strip("* ")
    if re.fullmatch(NUMBER, raw) and re.fullmatch(
        r"percent|percentage|%|百分比|.+\s*[(（][%％][)）]", heading.strip("* "), re.I
    ):
        return raw + "%"
    return normalize(value)


def searchable(text, parts):
    fields = [text.casefold(), normalize(text)]
    for _, raw, table in parts:
        if table:
            for _, header, cells in rows(raw):
                for value, heading in zip(cells, header):
                    key = projected(value, heading)
                    if key != normalize(value):
                        fields.append(key)
    return "\n".join(dict.fromkeys(fields))


def locate(parts, terms):
    hits = []
    for block, raw, table in parts:
        norm = normalize(raw)
        for term in dict.fromkeys(terms):
            if term not in norm and not (table and "%" in term):
                continue
            exact = PERCENT.fullmatch(term)
            def match(value):
                if exact:
                    return re.search(r"(?<![\d.,+-])" + re.escape(term), value)
                return term in value
            found = False
            if table:
                for n, header, cells in rows(raw):
                    for col, (heading, value) in enumerate(zip(header, cells), 1):
                        if match(projected(value, heading)):
                            hits.append(dict(block=block, term=term, row=n, column=col,
                                             label=cells[0], heading=heading, raw=value))
                            found = True
            if not found and match(norm):
                pos = norm.find(term)
                hits.append(dict(block=block, term=term,
                                 excerpt=norm[max(0, pos-55):pos+len(term)+75]))
    return hits


def discrepancies(text):
    """Flag possible non-additivity only for complete, same-unit component rows."""
    for n, header, cells in rows(text):
        if len(header) < 4 or not re.search(r"\btotal\b", header[-1], re.I):
            continue
        units = [re.search(r"\(([^()]+)\)$", h) for h in header[1:]]
        if not all(units) or len({u[1] for u in units}) != 1:
            continue
        if not all(re.fullmatch(NUMBER, v) for v in cells[1:]):
            continue
        values = [Decimal(v.replace(",", "")) for v in cells[1:]]
        total = sum(values[:-1])
        if total != values[-1]:
            yield dict(row=n, label=cells[0], components=str(total), reported=cells[-1])


def continuation(blocks):
    title = None
    for b in blocks:
        if b["type"] == "heading":
            title = re.fullmatch(r"(?:Figure\s+\d+\.\s+)?(.+?)\s*\((\d+) of (\d+)\)",
                                 b.get("md", "").strip("#* "), re.I)
        elif title and b["type"] == "table":
            first = next(rows(b.get("md", "")), None)
            if first and len(first[1]) > 1:
                return (title[1].casefold(), first[1], int(title[3])), int(title[2]), b["block"]
