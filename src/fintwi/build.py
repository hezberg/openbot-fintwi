"""Build immutable private artifacts from verified inputs, one document at a time."""

import argparse
import hashlib
import io
import json
import os
import tempfile
import zipfile
from pathlib import Path

import pymupdf

from .__main__ import cli_path, load
from .cards import render
from .integrity import seal, validated
from .layout import Layout
from .pages import align, llama, miner
from .registry import encode, ingest, locked_directory, publish
from .source import read_stable, verify


def digest(data):
    return hashlib.sha256(data).hexdigest()


def parse(root, layout, pin, pdf):
    def checked(key):
        raw = read_stable(root, root / layout.file(pin["provider"], key, pin["index"]))
        if digest(raw) != pin["cache"][key]:
            raise ValueError("changed")
        return raw

    if len(pdf) != pin["pages"]:
        raise ValueError("page_count")
    if pin["provider"] == "mineru":
        with zipfile.ZipFile(io.BytesIO(checked("zip"))) as z:
            (name,) = [n for n in z.namelist() if n.endswith("_content_list.json")]
            pages = miner(json.loads(z.read(name)), len(pdf))
        align(pages, [p.get_text() for p in pdf])
    else:
        pages = llama(
            *(json.loads(checked(k))["pages"] for k in ("items", "markdown")), len(pdf)
        )
    for p, physical in zip(pages, pdf):
        p.update(
            rotation=physical.rotation,
            printed=physical.get_label() or None,
            size=list(physical.rect)[2:],
            crop=list(physical.cropbox),
        )
        if physical.rotation:
            p["status"] = "review"
            p["warnings"].append("rotation")
    return pages


def build(root, out, pin, layout, review):
    source = verify(root, pin, layout)
    key = pin["sha256"]
    rev = digest(
        encode(
            {
                "parser": 2,
                "card": 3,
                "review": review,
                "source": {k: v for k, v in pin.items() if k != "index"},
            }
        )
    )
    parent = out / "documents" / key
    if parent.resolve() != parent:
        raise ValueError("unsafe_output")
    with locked_directory(parent):
        target = parent / rev
        pointer = parent / "current"
        if target.exists():
            if target.is_symlink() or not all(
                (target / name).is_file()
                for name in ("pages.jsonl", "card.md", "report.json")
            ):
                raise ValueError("invalid_version")
            validated(target, rev, key)
            if not pointer.exists() or pointer.read_text() != rev:
                publish(pointer, rev.encode())
            return "exists"
        data = read_stable(root, root / source["path"])
        if digest(data) != key:
            raise ValueError("changed")
        with tempfile.TemporaryDirectory(dir=parent) as folder:
            tmp = Path(folder)
            with pymupdf.open(stream=data, filetype="pdf") as pdf:
                pages = parse(root, layout, pin, pdf)
                with (tmp / "pages.jsonl").open("w", encoding="utf8") as stream:
                    for p in pages:
                        stream.write(json.dumps(p, ensure_ascii=False) + "\n")
                render(tmp, pages, pdf, pin, review)
            seal(tmp, rev)
            validated(tmp, rev, key)
            tmp.rename(target)
        publish(pointer, rev.encode())
        return "created"


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    for name in ("input", "manifest", "out", "layout", "locations"):
        parser.add_argument(
            "--" + name, type=cli_path, required=name not in ("layout", "locations")
        )
    parser.add_argument("--review", type=cli_path)
    args = parser.parse_args()
    root, out = args.input, args.out
    if (
        not root.is_dir()
        or root.resolve() != root
        or out.resolve() != out
        or root.is_relative_to(out)
        or out.is_relative_to(root)
    ):
        parser.error("unsafe roots")
    layout = Layout(load(args.layout) if args.layout else {})
    reviews = load(args.review) if args.review else {}
    pins = load(args.manifest)
    locations = load(args.locations) if args.locations else None
    code, rows = ingest(root, out / "sources", pins, locations, layout)
    for pin, row in zip(pins, rows):
        if "reason" not in row:
            try:
                row["build"] = build(
                    root, out, pin, layout, reviews.get(pin["sha256"], {})
                )
            except (
                OSError,
                ValueError,
                LookupError,
                TypeError,
                RuntimeError,
                zipfile.BadZipFile,
            ) as exc:
                row["build"] = "failed"
                row["error"] = type(exc).__name__
                code = 1
        print(json.dumps(row), flush=True)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
