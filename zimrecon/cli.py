"""Command line: python -m zimrecon.cli <command>"""
import argparse
import json
from datetime import date, datetime
from pathlib import Path

from .db import session_factory


def ingest_directory(sessions, directory: Path, until: str | None = None, engine: str | None = None,
                     timings: dict | None = None) -> list[dict]:
    """Ingest files in arrival order; `until` simulates files that have not arrived yet."""
    from .ingestion import ingest
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    results = []
    for item in manifest:
        received = datetime.fromisoformat(item["received_at"])
        if until and received.date() > date.fromisoformat(until):
            continue
        results.append(ingest(sessions, (directory / item["file"]).read_bytes(), item["file"], item["source"],
                              received_at=received, engine=engine, timings=timings))
    return results


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="zimrecon")
    sub = parser.add_subparsers(dest="command", required=True)
    gen = sub.add_parser("generate")
    gen.add_argument("--out", default="data/generated")
    for name, kind in (("events", int), ("seed", int), ("days", int), ("start-date", str)):
        gen.add_argument(f"--{name}", type=kind)
    gen.add_argument("--config", help="JSON file overriding any generator default")
    ing = sub.add_parser("ingest")
    ing.add_argument("directory", type=Path)
    ing.add_argument("--until", help="only files received on or before YYYY-MM-DD")
    ing.add_argument("--engine", choices=["python", "spark"])
    rec = sub.add_parser("reconcile")
    rec.add_argument("--as-of", type=date.fromisoformat, default=date.today())
    ev = sub.add_parser("evaluate")
    ev.add_argument("truth")
    rep = sub.add_parser("report")
    rep.add_argument("name")
    rep.add_argument("--out", type=Path)
    args = parser.parse_args(argv)

    if args.command == "generate":
        from .generator import generate
        overrides = json.loads(Path(args.config).read_text(encoding="utf-8")) if args.config else {}
        overrides.update({k: v for k, v in (("events", args.events), ("seed", args.seed), ("days", args.days),
                                            ("start_date", args.start_date)) if v is not None})
        print(json.dumps(generate(args.out, **overrides)))
        return
    sessions = session_factory()
    if args.command == "ingest":
        results = ingest_directory(sessions, args.directory, args.until, args.engine)
        print(json.dumps({"files": len(results), "failed": sum(r["status"] == "FAILED" for r in results),
                          "duplicates": sum(r["duplicate_file"] for r in results),
                          "accepted": sum(r["accepted_rows"] for r in results if not r["duplicate_file"]),
                          "rejected": sum(r["rejected_rows"] for r in results if not r["duplicate_file"])}))
    elif args.command == "reconcile":
        from .reconcile import run
        print(json.dumps(run(sessions, args.as_of), default=str, indent=1))
    elif args.command == "evaluate":
        from .evaluate import evaluate
        print(json.dumps(evaluate(sessions, args.truth), indent=1))
    else:
        from .reporting import report_csv
        with sessions() as session:
            content = report_csv(session, args.name)
        out = args.out or Path("data/reports") / f"{args.name}.csv"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(content, encoding="utf-8", newline="")
        print(out)


if __name__ == "__main__":
    main()
