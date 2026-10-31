import argparse
from collections.abc import Sequence
from importlib.metadata import version


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="valjaat", description="A minimal coding agent harness")
    parser.add_argument("--version", action="version", version=f"valjaat {version('valjaat')}")
    return parser.parse_args(argv)


def main() -> None:
    parse_args()
