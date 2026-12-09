from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import boto3

from .audit import audit_document, write_audit
from .capture import capture_rendered_url, capture_url
from .compare import compare_documents, write_comparison
from .listening_comparison import write_listening_comparison
from .models import SpikeDocument
from .narration import NarrationPolicy
from .narration_comparison import write_narration_comparison
from .narration_review import build_narration_review
from .ocr import ocr_document_images
from .pdf_extract import blocks_from_docling, convert_pdf, write_pdf_summary
from .player import write_player
from .polly import DEFAULT_NEURAL_PRICE_PER_MILLION_USD, estimate_polly_cost, synthesize_polly_sample
from .polly_document import plan_cost_usd, plan_polly_document, synthesize_polly_document
from .prepare_document import DocumentPolicy, fetch_figures, prepare_document
from .report import write_document
from .sample import build_listening_sample
from .sapi import synthesize_sapi
from .section_tracks import build_section_tracks
from .serve import home_network_addresses, make_server
from .segment import segment_blocks
from .web_extract import blocks_from_xml, extract_variants, title_from_html


def ingest_html(url: str, slug: str, runs_dir: Path) -> Path:
    run_dir = runs_dir / slug
    source_path = run_dir / "source" / "source.html"
    metadata = capture_url(url, source_path)
    html_text = source_path.read_text(encoding="utf-8", errors="replace")
    selected_html = html_text
    variants = extract_variants(html_text, metadata.resolved_url, run_dir / "extraction-static")
    title, blocks, variant_name = select_best_variant(variants, metadata.resolved_url)
    warnings: list[str] = [f"selected static extraction variant: {variant_name}"]

    if extraction_is_weak(title, blocks):
        rendered_path = run_dir / "source" / "rendered.html"
        rendered_metadata = capture_rendered_url(url, rendered_path)
        rendered_html = rendered_path.read_text(encoding="utf-8", errors="replace")
        rendered_variants = extract_variants(
            rendered_html,
            rendered_metadata.resolved_url,
            run_dir / "extraction-rendered",
        )
        rendered_title, rendered_blocks, rendered_variant = select_best_variant(
            rendered_variants,
            rendered_metadata.resolved_url,
        )
        if extraction_score(rendered_title, rendered_blocks) > extraction_score(title, blocks):
            title = rendered_title
            blocks = rendered_blocks
            metadata = rendered_metadata
            selected_html = rendered_html
            warnings = [
                "static extraction failed quality heuristics; browser-rendered fallback used",
                f"selected rendered extraction variant: {rendered_variant}",
            ]

    if not title or title.strip().isdigit():
        fallback_title = title_from_html(selected_html)
        if fallback_title:
            warnings.append(f"extractor title replaced from page metadata: {title!r}")
            title = fallback_title
    document = SpikeDocument(
        slug=slug,
        source_url=url,
        resolved_url=metadata.resolved_url,
        title=title,
        blocks=blocks,
        narration_units=segment_blocks(blocks),
        warnings=warnings,
    )
    write_document(document, run_dir)
    return run_dir


def extract_html_capture(run_dir: Path, previous: SpikeDocument) -> SpikeDocument:
    """Re-extract a run from the capture it already holds (static, or the rendered
    fallback if that was used), keeping its identity and source addresses."""
    rendered = any("browser-rendered fallback used" in warning for warning in previous.warnings)
    capture = run_dir / "source" / ("rendered.html" if rendered else "source.html")
    html_text = capture.read_text(encoding="utf-8", errors="replace")
    folder = run_dir / ("extraction-rendered" if rendered else "extraction-static")
    title, blocks, variant_name = select_best_variant(extract_variants(html_text, previous.resolved_url, folder),
                                                      previous.resolved_url)
    if not title or title.strip().isdigit():
        title = title_from_html(html_text) or previous.title
    return SpikeDocument(
        slug=previous.slug,
        source_url=previous.source_url,
        resolved_url=previous.resolved_url,
        title=title,
        blocks=blocks,
        narration_units=segment_blocks(blocks),
        warnings=[f"re-extracted from the preserved {'rendered' if rendered else 'static'} capture; "
                  f"selected variant: {variant_name}"],
    )


def ingest_pdf(url: str, slug: str, runs_dir: Path) -> Path:
    run_dir = runs_dir / slug
    source_path = run_dir / "source" / "source.pdf"
    metadata = capture_url(url, source_path, timeout_seconds=120.0)
    docling_document = convert_pdf(source_path, run_dir / "extraction-docling")
    write_pdf_summary(docling_document, run_dir / "extraction-docling" / "summary.json")
    title, blocks = blocks_from_docling(
        docling_document,
        metadata.resolved_url,
        image_dir=run_dir / "images",
    )
    document = SpikeDocument(
        slug=slug,
        source_url=url,
        resolved_url=metadata.resolved_url,
        title=title,
        blocks=blocks,
        narration_units=segment_blocks(blocks),
        warnings=["PDF converted with Docling research adapter"],
    )
    write_document(document, run_dir)
    return run_dir


def extraction_score(title: str | None, blocks: list) -> int:
    text_size = sum(len(block.text) for block in blocks)
    structure_bonus = sum(100 for block in blocks if block.kind == "heading")
    image_bonus = sum(50 for block in blocks if block.kind == "image")
    title_penalty = 2_000 if title and title.strip().isdigit() else 0
    return text_size + structure_bonus + image_bonus - title_penalty


def select_best_variant(variants: dict[str, str], source_url: str) -> tuple[str | None, list, str]:
    candidates = []
    for name, xml in variants.items():
        title, blocks = blocks_from_xml(xml, source_url)
        candidates.append((extraction_score(title, blocks), title, blocks, name))
    _, title, blocks, name = max(candidates, key=lambda item: item[0])
    return title, blocks, name


def extraction_is_weak(title: str | None, blocks: list) -> bool:
    return (
        len(blocks) < 10
        or sum(len(block.text) for block in blocks) < 2_000
        or bool(title and title.strip().isdigit())
    )


def load_corpus(path: Path) -> list[dict[str, str]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    return list(payload["sources"])


def load_run_document(run_dir: Path) -> SpikeDocument:
    payload = json.loads((run_dir / "document.spike.json").read_text(encoding="utf-8"))
    return SpikeDocument.from_dict(payload)


def page_relative_dir(directory: Path, page: Path) -> str:
    """Return ``directory`` as a URL path relative to the folder that will contain ``page``."""
    return Path(os.path.relpath(directory.resolve(), page.resolve().parent)).as_posix()


def load_run_ocr(run_dir: Path) -> dict[str, list[dict]]:
    results: dict[str, list[dict]] = {}
    for path in sorted((run_dir / "ocr").glob("block-*.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        results[payload["block_id"]] = list(payload["lines"])
    return results


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="dense-reader")
    subparsers = parser.add_subparsers(dest="command", required=True)

    html_parser = subparsers.add_parser("ingest-html", help="Capture and extract one HTML source")
    html_parser.add_argument("--url", required=True)
    html_parser.add_argument("--slug", required=True)
    html_parser.add_argument("--runs-dir", type=Path, default=Path("runs"))

    pdf_parser = subparsers.add_parser("ingest-pdf", help="Capture and extract one PDF source")
    pdf_parser.add_argument("--url", required=True)
    pdf_parser.add_argument("--slug", required=True)
    pdf_parser.add_argument("--runs-dir", type=Path, default=Path("runs"))

    corpus_parser = subparsers.add_parser("ingest-web-corpus", help="Run all HTML corpus entries")
    corpus_parser.add_argument("--corpus", type=Path, default=Path("corpus/sources.json"))
    corpus_parser.add_argument("--runs-dir", type=Path, default=Path("runs"))

    ocr_parser = subparsers.add_parser("ocr-images", help="OCR image blocks in an existing run")
    ocr_parser.add_argument("--run-dir", type=Path, required=True)

    speech_parser = subparsers.add_parser(
        "synthesize-sapi", help="Generate free sentence-level WAV files with Windows SAPI"
    )
    speech_parser.add_argument("--run-dir", type=Path, required=True)
    speech_parser.add_argument("--voice")
    speech_parser.add_argument("--rate", type=int, default=0)
    speech_parser.add_argument("--limit", type=int)
    speech_parser.add_argument("--force", action="store_true")

    prepare_parser = subparsers.add_parser(
        "prepare-document",
        help="Apply narration preparation and a reviewed document policy to a whole run",
    )
    prepare_parser.add_argument("--run-dir", type=Path, required=True)
    prepare_parser.add_argument("--output-dir", type=Path, required=True)
    prepare_parser.add_argument("--policy", type=Path, help="Reviewed document policy JSON (corpus/narration/)")
    prepare_parser.add_argument(
        "--fetch-figures", action="store_true", help="Copy remote figure images into the output run"
    )

    polly_run_parser = subparsers.add_parser(
        "synthesize-polly-run",
        help="Plan or execute Polly speech for every unit of a prepared run, within the spend allowance",
    )
    polly_run_parser.add_argument("--run-dir", type=Path, required=True)
    polly_run_parser.add_argument("--profile", default="dense-reader-builder")
    polly_run_parser.add_argument("--region", default="us-west-2")
    polly_run_parser.add_argument("--voice", default="Joanna")
    polly_run_parser.add_argument("--max-cost-usd", type=float, required=True, help="Cap for this run")
    polly_run_parser.add_argument("--execute", action="store_true")

    ledger_parser = subparsers.add_parser(
        "ledger", help="Show the spend ledger in the state table, copy the old file into it, or set the allowance"
    )
    ledger_parser.add_argument("action", choices=["show", "import", "allowance"])
    ledger_parser.add_argument("--allowance-usd", type=float,
                               help="The owner-authorized total across the ledger (import: default 10; "
                                    "allowance: required)")
    ledger_parser.add_argument("--file", type=Path, default=Path("runs/polly-spend-ledger.jsonl"),
                               help="The ledger file to import, kept afterwards as a record")
    ledger_parser.add_argument("--profile", default="dense-reader-builder")

    hosting_deploy_parser = subparsers.add_parser(
        "hosting-deploy",
        help="Create or update the dense-reader-dev stack and API code with the builder role",
    )
    hosting_deploy_parser.add_argument("--profile", default="dense-reader-builder")
    hosting_deploy_parser.add_argument(
        "--allow-uncopied-state", action="store_true",
        help="Deploy even if the owner's positions or notes have not been copied to the per-reader layout",
    )

    site_parser = subparsers.add_parser("publish-site", help="Build and publish the hosted reader's code")
    site_parser.add_argument("--profile", default="dense-reader-builder")
    site_parser.add_argument("--build-dir", type=Path, default=Path("runs/site"))

    publish_parser = subparsers.add_parser(
        "publish-document", help="Publish a synthesized run to the private library as an immutable bundle"
    )
    publish_parser.add_argument("--run-dir", type=Path, required=True)
    publish_parser.add_argument("--document-id", required=True)
    publish_parser.add_argument("--profile", default="dense-reader-builder")

    export_parser = subparsers.add_parser(
        "export-notes", help="Export notes on a published document as Markdown, labelled by reader"
    )
    export_parser.add_argument("--document-id", required=True)
    export_parser.add_argument("--kind", choices=["feedback", "research", "all"], default="feedback")
    export_parser.add_argument("--reader", help="Only this reader's notes, by label (\"owner\", or one from Readers "
                               "in the hosting settings). Default: feedback from everyone; other kinds, the owner's")
    export_parser.add_argument("--output", type=Path, help="Defaults to runs/notes/<document>-<kind>[-<reader>].md")
    export_parser.add_argument("--profile", default="dense-reader-builder")

    queue_parser = subparsers.add_parser(
        "process-queue", help="Prepare, voice, and publish sources queued from the reader"
    )
    queue_parser.add_argument("--list", action="store_true", help="Show the queue and change nothing")
    queue_parser.add_argument("--approve", metavar="ITEM_ID",
                              help="Approve one source waiting for approval (any reader's), then stop")
    queue_parser.add_argument("--once", action="store_true", help="Process at most one source")
    queue_parser.add_argument("--max-document-usd", type=float, default=2.0,
                              help="The owner's Polly cap per document; above it a source waits for approval")
    queue_parser.add_argument("--reader-max-document-usd", type=float, default=2.0,
                              help="An invited reader's Polly limit per document")
    queue_parser.add_argument("--reader-allowance-usd", type=float, default=5.0,
                              help="An invited reader's Polly total, counted from their published sources")
    queue_parser.add_argument("--claude-model", default="sonnet", help="Model that writes narration policies")
    queue_parser.add_argument("--runs-dir", type=Path, default=Path("runs/queue"))
    queue_parser.add_argument("--profile", default="dense-reader-builder")

    player_parser = subparsers.add_parser(
        "build-player",
        help="Rebuild section tracks and player.html from a run's existing audio",
    )
    player_parser.add_argument("--run-dir", type=Path, required=True)

    serve_parser = subparsers.add_parser(
        "serve",
        help="Serve a run's player to devices on the home network for phone testing",
    )
    serve_parser.add_argument("--run-dir", type=Path, required=True)
    serve_parser.add_argument("--host", default="0.0.0.0")
    serve_parser.add_argument("--port", type=int, default=8765)

    compare_parser = subparsers.add_parser(
        "compare-runs", help="Compare the extracted structure of two existing runs"
    )
    compare_parser.add_argument("--reference-run", type=Path, required=True)
    compare_parser.add_argument("--candidate-run", type=Path, required=True)
    compare_parser.add_argument("--output-dir", type=Path, required=True)

    audit_parser = subparsers.add_parser(
        "audit-run", help="Audit provenance, lossless segmentation, and suspicious narration units"
    )
    audit_parser.add_argument("--run-dir", type=Path, required=True)

    resegment_parser = subparsers.add_parser(
        "resegment-run", help="Regenerate narration units from preserved blocks without refetching"
    )
    resegment_parser.add_argument("--run-dir", type=Path, required=True)

    reprocess_html_parser = subparsers.add_parser(
        "reprocess-html-run", help="Re-extract a preserved HTML capture without refetching it"
    )
    reprocess_html_parser.add_argument("--run-dir", type=Path, required=True)

    reprocess_pdf_parser = subparsers.add_parser(
        "reprocess-pdf-run", help="Reprocess a preserved PDF source without refetching it"
    )
    reprocess_pdf_parser.add_argument("--run-dir", type=Path, required=True)

    sample_parser = subparsers.add_parser(
        "build-listening-sample", help="Build a provider-neutral speech comparison sample"
    )
    sample_parser.add_argument(
        "--config", type=Path, default=Path("corpus/listening-sample.json")
    )
    sample_parser.add_argument("--runs-dir", type=Path, default=Path("runs"))
    sample_parser.add_argument(
        "--output-dir", type=Path, default=Path("runs/listening-sample")
    )

    polly_parser = subparsers.add_parser(
        "synthesize-polly-sample",
        help="Plan or execute the budget-capped Amazon Polly listening sample",
    )
    polly_parser.add_argument(
        "--sample", type=Path, default=Path("runs/listening-sample/sample.json")
    )
    polly_parser.add_argument(
        "--output-dir", type=Path, default=Path("runs/listening-sample/polly-joanna")
    )
    polly_parser.add_argument(
        "--profile",
        default="dense-reader-polly",
        help="AWS profile for the least-privilege Polly role (see docs/cloud-test-auth.md)",
    )
    polly_parser.add_argument("--region", default="us-west-2")
    polly_parser.add_argument("--voice", default="Joanna")
    polly_parser.add_argument("--include-speech-marks", action="store_true")
    polly_parser.add_argument("--max-cost-usd", type=float, required=True)
    polly_parser.add_argument(
        "--price-per-million-usd",
        type=float,
        default=DEFAULT_NEURAL_PRICE_PER_MILLION_USD,
    )
    polly_parser.add_argument("--execute", action="store_true")

    comparison_parser = subparsers.add_parser(
        "build-listening-comparison",
        help="Build a side-by-side local and Polly listening page",
    )
    comparison_parser.add_argument(
        "--sample", type=Path, default=Path("runs/listening-sample/sample.json")
    )
    comparison_parser.add_argument(
        "--polly-manifest",
        type=Path,
        default=Path("runs/listening-sample/polly-joanna/manifest.json"),
    )
    comparison_parser.add_argument(
        "--output", type=Path, default=Path("runs/listening-sample/comparison.html")
    )

    preparation_parser = subparsers.add_parser(
        "prepare-narration-sample",
        help="Build a provider-neutral narration preparation review without generating audio",
    )
    preparation_parser.add_argument(
        "--sample", type=Path, default=Path("runs/listening-sample/sample.json")
    )
    preparation_parser.add_argument("--runs-dir", type=Path, default=Path("runs"))
    preparation_parser.add_argument(
        "--output-dir", type=Path, default=Path("runs/narration-preparation")
    )
    preparation_parser.add_argument(
        "--citation-mode", choices=["inline", "announce", "defer"], default="defer"
    )
    preparation_parser.add_argument(
        "--quote-mode", choices=["semantic", "explicit"], default="semantic"
    )

    narration_comparison_parser = subparsers.add_parser(
        "build-narration-comparison",
        help="Build an original-versus-prepared Polly listening page",
    )
    narration_comparison_parser.add_argument(
        "--sample", type=Path, default=Path("runs/narration-preparation/changed-sample.json")
    )
    narration_comparison_parser.add_argument(
        "--original-manifest",
        type=Path,
        default=Path("runs/listening-sample/polly-joanna/manifest.json"),
    )
    narration_comparison_parser.add_argument(
        "--revised-manifest",
        type=Path,
        default=Path("runs/narration-preparation/polly-joanna/manifest.json"),
    )
    narration_comparison_parser.add_argument(
        "--output", type=Path, default=Path("runs/narration-preparation/comparison.html")
    )
    return parser


def main() -> None:
    args = build_parser().parse_args()
    if args.command == "ingest-html":
        output = ingest_html(args.url, args.slug, args.runs_dir)
        print(output)
        return

    if args.command == "ingest-web-corpus":
        for source in load_corpus(args.corpus):
            if source["kind"] not in {"html", "html_reference"}:
                continue
            output = ingest_html(source["url"], source["slug"], args.runs_dir)
            print(output)
        return

    if args.command == "ingest-pdf":
        output = ingest_pdf(args.url, args.slug, args.runs_dir)
        print(output)
        return

    if args.command == "ocr-images":
        document = load_run_document(args.run_dir)
        results = ocr_document_images(document, args.run_dir)
        print(f"{len(results)} images processed")
        return

    if args.command == "synthesize-sapi":
        document = load_run_document(args.run_dir)
        manifest = synthesize_sapi(
            document,
            args.run_dir,
            voice=args.voice,
            rate=args.rate,
            limit=args.limit,
            force=args.force,
        )
        print(
            f"{manifest['unit_count']} files, "
            f"{manifest['total_duration_seconds']:.1f} seconds, "
            f"voice={manifest['engine']['voice_name']}"
        )
        return

    if args.command == "prepare-document":
        source = load_run_document(args.run_dir)
        policy = DocumentPolicy.load(args.policy) if args.policy else None
        prepared, report = prepare_document(source, document_policy=policy)
        args.output_dir.mkdir(parents=True, exist_ok=True)
        if args.fetch_figures:
            report["figures_copied"] = fetch_figures(prepared, args.output_dir)
        write_document(prepared, args.output_dir)
        (args.output_dir / "preparation.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        print(
            f"{report['units_after']} of {report['units_before']} units narrated; "
            f"{report['transformations']} transformations; {report['ai_readings_used']} AI readings; "
            f"{report['spoken_characters']} spoken characters"
        )
        return

    if args.command == "synthesize-polly-run":
        from .hosting.notes_export import state_table
        from .spend_ledger import SpendLedger

        document = load_run_document(args.run_dir)
        plan = plan_polly_document(document, args.run_dir, region=args.region, voice=args.voice)
        characters, cost = plan_cost_usd(plan)
        session = boto3.Session(profile_name=args.profile, region_name=args.region)
        ledger = SpendLedger(state_table(session))
        spent, allowance = ledger.balance()
        summary = (
            f"{len(plan)} units, {sum(not item['cached'] for item in plan)} to request; "
            f"{characters} characters, about ${cost:.4f}; ledger ${spent:.4f} of ${allowance:.2f}"
        )
        if not args.execute:
            print(f"dry run: {summary}; add --execute to call Polly")
            return
        manifest = synthesize_polly_document(
            document,
            args.run_dir,
            client=session.client("polly"),
            region=args.region,
            voice=args.voice,
            max_cost_usd=args.max_cost_usd,
            ledger=ledger,
        )
        print(
            f"{manifest['unit_count']} units, {manifest['total_duration_seconds']:.0f} seconds; "
            f"this run ${manifest['estimated_cost_this_run_usd']:.4f}; "
            f"ledger ${manifest['ledger_total_usd']:.4f} of ${manifest['allowance_usd']:.2f}"
        )
        return

    if args.command == "ledger":
        from .hosting.notes_export import state_table
        from .spend_ledger import SpendLedger

        ledger = SpendLedger(state_table(boto3.Session(profile_name=args.profile, region_name="us-west-2")))
        try:
            if args.action == "import":
                count, total = ledger.import_file(args.file, allowance_usd=args.allowance_usd or 10.0)
                print(f"Copied {count} entries from {args.file}; ledger ${float(total['spent_usd']):.4f} "
                      f"of ${float(total['allowance_usd']):.2f}")
                return
            if args.action == "allowance":
                if args.allowance_usd is None:
                    raise SystemExit("ledger allowance needs --allowance-usd")
                ledger.set_allowance(args.allowance_usd)
            spent, allowance = ledger.balance()
        except RuntimeError as error:  # no ledger yet, or one already imported
            raise SystemExit(str(error)) from None
        print(f"Ledger ${spent:.4f} of ${allowance:.2f}; ${max(allowance - spent, 0):.4f} left")
        return

    if args.command == "process-queue":
        from .hosting.api import submitter
        from .hosting.deploy import load_settings, reader_labels
        from .hosting.notes_export import state_table
        from .processing_queue import Pipeline, QueueSettings, approve_item, process_queue, queue_items

        hosting = load_settings()
        labels = reader_labels(hosting)
        session = boto3.Session(profile_name=args.profile, region_name="us-west-2")
        table = state_table(session)
        if args.list:
            items = queue_items(table)
            for item in items:
                reader = labels.get(submitter(item, hosting["OwnerSub"]), "unknown reader")
                print(f"{item['status']:<15} {item['submitted_at'][:16]}  {reader:<8} {item['id']}  {item['url']}  "
                      f"{item.get('message', '')}")
            print(f"{len(items)} sources in the queue")
            return
        if args.approve:
            item = approve_item(table, args.approve)
            print(f"Approved up to ${float(item.get('approved_usd') or 0):.2f}: {item['url']}")
            return
        settings = QueueSettings(
            runs_dir=args.runs_dir,
            max_document_usd=args.max_document_usd,
            model=args.claude_model,
            owner_sub=hosting["OwnerSub"],
            reader_max_document_usd=args.reader_max_document_usd,
            reader_allowance_usd=args.reader_allowance_usd,
        )
        from .spend_ledger import SpendLedger

        count = process_queue(table, Pipeline(session, settings, SpendLedger(table)), settings,
                              worker=f"computer-{os.getpid()}", once=args.once)
        print(f"{count} source{'s' if count != 1 else ''} processed")
        return

    if args.command == "export-notes":
        from .hosting.deploy import load_settings, reader_labels, stack_outputs
        from .hosting.notes_export import fetch_notes, readers_to_export, render_markdown, state_table

        chosen = readers_to_export(reader_labels(load_settings()), args.kind, args.reader)
        session = boto3.Session(profile_name=args.profile, region_name="us-west-2")
        outputs = stack_outputs(session.client("cloudformation"))
        catalog = json.loads(
            session.client("s3").get_object(Bucket=outputs["ContentBucket"], Key="library/catalog.json")["Body"].read()
        )
        titles = {entry["id"]: entry["title"] for entry in catalog["documents"]}
        table = state_table(session)
        notes = [{**note, "reader": label} for sub, label in chosen.items()
                 for note in fetch_notes(table, sub, args.document_id)]
        suffix = f"-{args.reader}" if args.reader else ""
        output = args.output or Path("runs/notes") / f"{args.document_id}-{args.kind}{suffix}.md"
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(
            render_markdown(titles.get(args.document_id, args.document_id), args.document_id, args.kind, notes),
            encoding="utf-8",
            newline="\n",
        )
        count = sum(args.kind == "all" or note["kind"] == args.kind for note in notes)
        print(f"{count} {args.kind} notes written to {output}")
        return

    if args.command in {"hosting-deploy", "publish-site", "publish-document"}:
        from .hosting.bundle import build_bundle, publish_bundle
        from .hosting.deploy import (
            check_reading_state_copied,
            deploy,
            load_settings,
            stack_outputs,
        )
        from .hosting.site import build_site, publish_site, site_config

        settings = load_settings()
        session = boto3.Session(profile_name=args.profile, region_name="us-west-2")
        if args.command == "hosting-deploy":
            if not args.allow_uncopied_state:
                check_reading_state_copied(session, settings)
            outputs = deploy(session, settings, log=lambda line: print(line, flush=True))
            print(json.dumps(outputs, indent=2))
            return
        outputs = stack_outputs(session.client("cloudformation"))
        if args.command == "publish-site":
            files = build_site(args.build_dir, site_config(settings, outputs))
            publish_site(session, outputs["SiteBucket"], files, settings["DistributionId"])
            print(f"Published {len(files)} files to https://{settings['DistributionDomainName']}/")
            return
        bundle, files = build_bundle(args.run_dir, args.document_id)
        result = publish_bundle(session.client("s3"), outputs["ContentBucket"], bundle, files)
        print(
            f"{bundle['title']}: version {result['version']}; {result['uploaded']} uploaded, "
            f"{result['already_present']} already present; {len(bundle['objects'])} objects"
        )
        return

    if args.command == "build-player":
        document = load_run_document(args.run_dir)
        manifest = json.loads((args.run_dir / "audio" / "manifest.json").read_text(encoding="utf-8"))
        tracks = build_section_tracks(manifest, args.run_dir)
        write_player(document, manifest, args.run_dir, section_tracks=tracks)
        print(f"{len(tracks['sections'])} section tracks; {args.run_dir / 'player.html'}")
        return

    if args.command == "serve":
        server = make_server(args.run_dir, args.host, args.port)
        print(f"Serving {args.run_dir} to the home network. Open on the phone (most likely first):", flush=True)
        for address in home_network_addresses() or ["<this computer's Wi-Fi address>"]:
            print(f"  http://{address}:{args.port}/player.html", flush=True)
        print("Press Ctrl+C to stop.", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
        return

    if args.command == "compare-runs":
        comparison = compare_documents(
            load_run_document(args.reference_run),
            load_run_document(args.candidate_run),
        )
        write_comparison(comparison, args.output_dir)
        print(args.output_dir)
        return

    if args.command == "audit-run":
        audit = audit_document(load_run_document(args.run_dir))
        write_audit(audit, args.run_dir / "audit")
        print(f"{sum(audit['issue_counts'].values())} review items")
        return

    if args.command == "resegment-run":
        document = load_run_document(args.run_dir)
        document.narration_units = segment_blocks(
            document.blocks,
            image_ocr=load_run_ocr(args.run_dir),
        )
        write_document(document, args.run_dir)
        print(f"{len(document.narration_units)} narration units")
        return

    if args.command == "reprocess-html-run":
        previous = load_run_document(args.run_dir)
        document = extract_html_capture(args.run_dir, previous)
        write_document(document, args.run_dir)
        print(f"{len(document.blocks)} blocks; {sum(block.kind == 'image' for block in document.blocks)} figures; "
              f"{len(document.narration_units)} units")
        return

    if args.command == "reprocess-pdf-run":
        previous = load_run_document(args.run_dir)
        docling_document = convert_pdf(
            args.run_dir / "source" / "source.pdf",
            args.run_dir / "extraction-docling",
        )
        write_pdf_summary(
            docling_document,
            args.run_dir / "extraction-docling" / "summary.json",
        )
        title, blocks = blocks_from_docling(
            docling_document,
            previous.resolved_url,
            image_dir=args.run_dir / "images",
        )
        document = SpikeDocument(
            slug=previous.slug,
            source_url=previous.source_url,
            resolved_url=previous.resolved_url,
            title=title,
            blocks=blocks,
            narration_units=segment_blocks(blocks),
            warnings=["PDF converted with Docling research adapter"],
        )
        write_document(document, args.run_dir)
        print(f"{len(blocks)} blocks; {sum(block.kind == 'image' for block in blocks)} figures")
        return

    if args.command == "build-listening-sample":
        sample = build_listening_sample(args.config, args.runs_dir, args.output_dir)
        print(
            f"{sample['item_count']} units; "
            f"{sample['billed_character_count_per_synthesis_pass']} characters; "
            f"{sample['local_duration_seconds']:.1f} local seconds"
        )
        return

    if args.command == "synthesize-polly-sample":
        sample = json.loads(args.sample.read_text(encoding="utf-8"))
        estimated_cost = estimate_polly_cost(
            sample["billed_character_count_per_synthesis_pass"],
            include_speech_marks=args.include_speech_marks,
            price_per_million_usd=args.price_per_million_usd,
        )
        if estimated_cost > args.max_cost_usd:
            raise SystemExit(
                f"Refusing plan: ${estimated_cost:.6f} exceeds ${args.max_cost_usd:.6f} cap"
            )
        if not args.execute:
            print(
                f"dry run: {sample['item_count']} units; "
                f"{sample['billed_character_count_per_synthesis_pass']} characters/pass; "
                f"worst-case ${estimated_cost:.6f}; add --execute to call Polly"
            )
            return
        session = boto3.Session(profile_name=args.profile, region_name=args.region)
        manifest = synthesize_polly_sample(
            sample,
            args.output_dir,
            client=session.client("polly"),
            region=args.region,
            voice=args.voice,
            include_speech_marks=args.include_speech_marks,
            max_cost_usd=args.max_cost_usd,
            price_per_million_usd=args.price_per_million_usd,
        )
        print(
            f"{manifest['item_count']} units; "
            f"{manifest['requested_passes_this_run']} requests; "
            f"estimated this run ${manifest['estimated_cost_this_run_usd']:.6f}"
        )
        return

    if args.command == "build-listening-comparison":
        sample = json.loads(args.sample.read_text(encoding="utf-8"))
        polly_manifest = json.loads(args.polly_manifest.read_text(encoding="utf-8"))
        write_listening_comparison(
            sample,
            polly_manifest,
            args.output,
            local_audio_prefix=page_relative_dir(args.sample.parent, args.output),
            polly_audio_prefix=page_relative_dir(args.polly_manifest.parent, args.output),
        )
        print(args.output)
        return

    if args.command == "prepare-narration-sample":
        prepared = build_narration_review(
            args.sample,
            args.runs_dir,
            args.output_dir,
            policy=NarrationPolicy(
                citation_mode=args.citation_mode,
                quote_mode=args.quote_mode,
            ),
        )
        changed = sum(
            item["input_spoken_text"] != item["spoken_text"] for item in prepared["items"]
        )
        print(
            f"{prepared['item_count']} items; {changed} changed; "
            f"{prepared['billed_character_count_per_synthesis_pass']} characters/pass; no audio generated"
        )
        return

    if args.command == "build-narration-comparison":
        write_narration_comparison(
            json.loads(args.sample.read_text(encoding="utf-8")),
            json.loads(args.original_manifest.read_text(encoding="utf-8")),
            json.loads(args.revised_manifest.read_text(encoding="utf-8")),
            args.output,
            original_audio_prefix=page_relative_dir(args.original_manifest.parent, args.output),
            revised_audio_prefix=page_relative_dir(args.revised_manifest.parent, args.output),
        )
        print(args.output)
        return

    raise AssertionError(f"Unhandled command: {args.command}")


if __name__ == "__main__":
    main()
