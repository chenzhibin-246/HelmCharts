"""Keep the two standalone manifests in sync with the executable SQL sources."""
import argparse
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def render(manifest, script):
    key = "scripts/guancedb/" + script.name
    start = f"  # BEGIN {key}\n  {script.name}: |\n"
    end = f"  # END {key}\n"
    if manifest.count(start) != 1 or manifest.count(end) != 1:
        raise ValueError(f"expected one block for {key}")
    left, body = manifest.split(start)
    _, right = body.split(end)
    source = script.read_text(encoding="utf-8")
    if not source.endswith("\n"):
        raise ValueError(f"{key} needs a trailing newline")
    return left + start + textwrap.indent(source, "    ") + end + right


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="update the YAML instead of checking it")
    args = parser.parse_args()
    stale = False
    for prefix, engine in (("0", "mysql"), ("2", "postgresql")):
        path = ROOT / "yaml" / f"{prefix}_{engine}-statefulset.yaml"
        original = path.read_text(encoding="utf-8")
        updated = render(original, Path(__file__).with_name(f"init-{engine}.sh"))
        if original != updated:
            if args.write:
                path.write_text(updated, encoding="utf-8")
            else:
                stale = True
                print(f"{path.name} is out of sync. Run python3 scripts/guancedb/sync-init.py --write")
    return int(stale)


if __name__ == "__main__":
    raise SystemExit(main())
