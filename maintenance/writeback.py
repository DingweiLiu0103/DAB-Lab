"""Provision a new, empty SQLite destination under the operator's control."""

import argparse
from pathlib import Path

from dataforge.ingestion import writeback


def main():
    parser = argparse.ArgumentParser(description='初始化空的 SQLite 交付库')
    parser.add_argument('path', type=Path)
    parser.add_argument('--key', required=True)
    parser.add_argument('--columns', nargs='+', required=True)
    args = parser.parse_args()
    print(writeback.create(args.path, args.columns, args.key))


if __name__ == '__main__':
    main()
