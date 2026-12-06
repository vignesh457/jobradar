"""Bring sources that discovery found in an OLD copy of the project into this one, without undoing newer fixes.

    python scripts\\merge_companies.py "C:\\path\\to\\old\\project\\config\\companies.yaml"

For every company that has no source here but has one in the old file, the old source is copied over.
Sources that exist here (including all hand-checked ones) are never changed.
"""
import os, sys, shutil
import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from connectors import REGISTRY  # noqa: E402

NEW = os.path.join(HERE, "..", "config", "companies.yaml")


def main():
    if len(sys.argv) < 2 or not os.path.exists(sys.argv[1]):
        print(__doc__)
        sys.exit(1)
    old = {c["name"]: c for c in yaml.safe_load(open(sys.argv[1], encoding="utf-8")) or []}
    new = yaml.safe_load(open(NEW, encoding="utf-8"))
    added = []
    for c in new:
        if c.get("source"):
            continue
        o = old.get(c["name"]) or {}
        src = o.get("source")
        if not src or src.get("type") not in REGISTRY:
            continue
        c["source"] = src
        for k in ("status", "checked", "careers_url"):
            if o.get(k):
                c[k] = o[k]
        added.append(f"{c['name']} ({src['type']})")
    if not added:
        print("Nothing to bring over: every source in the old file is already here.")
        return
    shutil.copyfile(NEW, NEW + ".bak")
    with open(NEW, "w", encoding="utf-8") as f:
        yaml.safe_dump(new, f, sort_keys=False, allow_unicode=True, width=220)
    print(f"Brought over {len(added)} sources found by your earlier discovery run:")
    for a in added:
        print("  +", a)
    print(f"(The previous list was saved as config\\companies.yaml.bak)")


if __name__ == "__main__":
    main()
