import argparse
import json
import os
from pathlib import Path
import sys

from .layout import Layout
from .registry import ingest
from .source import read_stable


def cli_path(value):
    return Path(os.path.abspath(value))


def load(path):
    return json.loads(read_stable(path.parent, path))


def main():
    parser = argparse.ArgumentParser(prog='fintwi')
    parser.add_argument('command', choices=['import'])
    parser.add_argument('--offline', action='store_true', required=True)
    parser.add_argument('--manifest', type=cli_path, required=True)
    parser.add_argument('--locations', type=cli_path)
    parser.add_argument('--shared', '--input', type=cli_path, required=True)
    parser.add_argument('--layout', type=cli_path)
    parser.add_argument('--out', type=cli_path, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        shared = args.shared
        if not shared.is_dir() or shared.resolve(strict=True) != shared:
            raise ValueError('invalid_input')
        out = args.out
        if out.resolve() != out or out.is_relative_to(shared) or shared.is_relative_to(out):
            raise ValueError('unsafe_output')
        locations = load(args.locations) if args.locations else None
        if args.locations and not isinstance(locations, dict):
            raise ValueError('invalid_locations')
        layout = Layout(load(args.layout) if args.layout else {})
        code, rows = ingest(shared, out, load(args.manifest), locations, layout)
    except (OSError, ValueError, RecursionError):
        print('无法读取批次或目录配置无效，请检查清单、路径及权限。', file=sys.stderr)
        return 1
    print(json.dumps(rows, indent=2))
    return code


if __name__ == '__main__':
    sys.exit(main())
