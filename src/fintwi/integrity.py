"""Detect accidental damage before reusing or publishing a private revision."""
import hashlib
import json
import re

from .source import read_stable
from .registry import encode, locked_directory, publish

FILES = ("pages.jsonl", "card.md", "report.json")


def checksum(folder, name):
    return hashlib.sha256(read_stable(folder, folder / name)).hexdigest()


def seal(folder, revision):
    manifest = {name: checksum(folder, name) for name in FILES}
    manifest["revision"] = revision
    (folder / "manifest.json").write_bytes(encode(manifest))


def validated(folder, revision, document):
    manifest = json.loads(read_stable(folder, folder / "manifest.json"))
    if manifest["revision"] != revision:
        raise ValueError("wrong_revision")
    report = None
    for name in FILES:
        data = read_stable(folder, folder / name)
        if hashlib.sha256(data).hexdigest() != manifest[name]:
            raise ValueError("damaged_revision")
        if name == "report.json":
            report = json.loads(data)
    if not report or report["document"] != document:
        raise ValueError("wrong_document")
    checked = set()
    for item in report["figures"]:
        name = item["path"]
        if name != "images/" + item["sha256"] + ".png":
            raise ValueError("wrong_image")
        if name not in checked and checksum(folder, name) != item["sha256"]:
            raise ValueError("damaged_image")
        checked.add(name)
    return report


def activate(root, document, revision):
    """Restore a known sealed revision. Rebuild affected indexes separately."""
    if not all(re.fullmatch("[a-f0-9]{64}", key) for key in (document, revision)):
        raise ValueError("invalid_revision")
    parent = root / "documents" / document
    if parent.resolve() != parent.absolute() or not parent.is_dir():
        raise ValueError("invalid_document")
    with locked_directory(parent):
        validated(parent / revision, revision, document)
        publish(parent / "current", revision.encode())
