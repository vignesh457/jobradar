"""Health report: which companies look broken, ready to paste to Claude for a re-check.

    python scripts\\health_report.py            # uses docs/data/health.json from your fetch runs
    python scripts\\health_report.py --days 5   # flag only after 5 days instead of 3

Writes docs/data/health_report.md and prints a summary.
"""
import argparse, json, os, sys
import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import health  # noqa: E402

DATA = os.path.join(ROOT, "docs", "data")


def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def src_text(src):
    s = {k: v for k, v in (src or {}).items() if k not in ("manual", "found_on", "checked")}
    return json.dumps(s, ensure_ascii=False) if s else "none"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=float, default=health.DAYS, help="days before a company with no jobs is flagged")
    args = ap.parse_args()
    health.DAYS = args.days

    hl = load(os.path.join(DATA, "health.json"), {})
    if not hl.get("companies"):
        print("No health data yet: run python scripts\\fetch_jobs.py first (health builds up over a few runs).")
        return
    now = hl.get("generated_at")
    cos = yaml.safe_load(open(os.path.join(ROOT, "config", "companies.yaml"), encoding="utf-8")) or []
    by = {c["name"]: c for c in cos}
    for name, rec in hl["companies"].items():
        rec["verdict"] = health.quiet_verdict(health.classify(rec, now), by.get(name))   # re-judge with --days

    groups = {k: [] for k in health.LABELS}
    for name, rec in sorted(hl["companies"].items()):
        if name in by and (by[name].get("source") or {}).get("type"):
            groups[rec["verdict"]].append((name, rec))
    runs = hl.get("runs") or []
    span = health._days(runs[0]["at"], runs[-1]["at"]) if runs else 0
    total = sum(len(v) for v in groups.values())
    look = sum(len(groups[k]) for k in health.NEEDS_LOOK)
    broken = sum(len(groups[k]) for k in health.BROKEN)

    L = [f"# Job Radar health report ({(now or '')[:16].replace('T', ' ')} UTC)", "",
         f"Data from {len(runs)} fetch runs over {span:.1f} days. Companies are flagged after {args.days:g} days.", "",
         f"**{total} companies tracked: {len(groups['healthy'])} healthy, {broken} look broken, "
         f"{look - broken} list nothing for you (often fine), {len(groups['quiet'])} checked and quiet, "
         f"{len(groups['watch'])} still being watched.**", "",
         "Sections 1-3 are most likely fetching problems. Sections 4-5 list jobs, just none for you: "
         "the example titles show whether that is real (sales/ops openings only) or a wrong job board.", ""]
    if runs:
        L += ["Recent runs (companies OK / read, jobs listed, matches):"]
        L += [f"- {r['at'][:16].replace('T', ' ')}: {r['ok']}/{r['companies']} OK, {r['listed']} listed, {r['matched']} matches"
              for r in runs[-6:]]
        L.append("")

    def line(name, rec, extra):
        c = by.get(name, {})
        return (f"- **{name}**{' (Hyderabad)' if c.get('hyderabad_office') else ''}: {extra}\n"
                f"  - source: `{src_text(c.get('source'))}`\n"
                f"  - careers page: {c.get('careers_url') or '-'}")

    for key in health.NEEDS_LOOK:
        items = groups[key]
        if not items:
            continue
        L += [f"## {health.LABELS[key]}: {len(items)}", ""]
        for name, rec in items:
            age = health._days(rec.get("since"), now)
            if key == "failing":
                extra = f"{rec.get('consec_err')} errors in a row; last error: {rec.get('last_error') or '?'}"
            elif key == "never_listed":
                extra = f"{rec.get('ok_runs')} successful runs over {age:.1f} days, 0 jobs listed every time"
            elif key == "went_silent":
                extra = (f"listed up to {rec.get('max_listed')} jobs, 0 since "
                         f"{(rec.get('zero_since') or '')[:10]} ({health._days(rec.get('zero_since'), now):.1f} days)")
            elif key == "no_india":
                extra = f"lists {rec.get('last_listed')} jobs (max {rec.get('max_listed')}), none in India in {age:.1f} days"
            else:
                extra = (f"lists {rec.get('last_listed')} jobs, {rec.get('last_india', '?')} in India, "
                         f"none for your roles in {age:.1f} days")
            if rec.get("sample") and key in ("no_india", "no_matches"):
                extra += f"; e.g. {' | '.join(rec['sample'][:4])}"
            L.append(line(name, rec, extra))
        L.append("")
    if groups["quiet"]:
        L += [f"## {health.LABELS['quiet']}: {len(groups['quiet'])}", "",
              "; ".join(f"{n} ({(by.get(n) or {}).get('quiet')})" for n, _ in groups["quiet"]), ""]
    if look:
        L += ["---", "Claude: please re-check the sources above (the careers page may have moved to a new system)."]
    else:
        L += ["Nothing needs a look right now."]

    out = os.path.join(DATA, "health_report.md")
    os.makedirs(DATA, exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")
    print(f"{total} companies tracked: {len(groups['healthy'])} healthy, {broken} look broken, "
          f"{look - broken} list nothing for you, {len(groups['quiet'])} quiet, {len(groups['watch'])} watching.")
    for key in health.NEEDS_LOOK:
        if groups[key]:
            print(f"  {health.LABELS[key]}: {', '.join(n for n, _ in groups[key])}")
    print(f"\nFull report (send this file to Claude): {out}")


if __name__ == "__main__":
    main()
