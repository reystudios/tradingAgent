"""Trivial strategy stand-in for scheduler tests: prints its args and exits 0."""
import argparse

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--message", default="")
    args = parser.parse_args()
    print(f"echo_strategy received: {args.message}")
