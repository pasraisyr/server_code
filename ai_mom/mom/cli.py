"""Command line: python -m mom {run,transcribe,minutes,docx} ...

  run         media → transcript → minutes → .docx (the whole pipeline)
  transcribe  media → <stem>.transcript.json / .txt
  minutes     transcript.json → <stem>.minutes.json + .docx (re-run the LLM
              only, e.g. to compare models)
  docx        minutes.json → .docx (after hand-editing the JSON)
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import Any

from . import config, transcript
from .meeting import Meeting, read_lines

log = logging.getLogger("mom")


def _stem(path: str | Path) -> str:
    name = Path(path).name
    for suffix in (".transcript.json", ".minutes.json"):
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return Path(path).stem


# --- steps ---------------------------------------------------------------------
def do_transcribe(args: argparse.Namespace) -> Path:
    from .pipeline import transcribe

    segments, meta = transcribe(
        args.media,
        diarize=not args.no_diarize,
        num_speakers=args.speakers,
        min_speakers=args.min_speakers,
        max_speakers=args.max_speakers,
    )
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stem = _stem(args.media)
    json_path = out / f"{stem}.transcript.json"
    transcript.save(segments, json_path, **meta)
    (out / f"{stem}.transcript.txt").write_text(transcript.render(segments) + "\n", encoding="utf-8")
    return json_path


def _meeting(args: argparse.Namespace) -> Meeting:
    return Meeting(
        title=args.title,
        date=args.date,
        time=args.time,
        place=args.place,
        number=args.number,
        chair=args.chair,
        secretary=args.secretary,
        present=read_lines(args.present),
        guests=read_lines(args.guests),
        absent=read_lines(args.absent),
    )


def do_minutes(args: argparse.Namespace, transcript_path: Path) -> Path:
    from . import minutes
    from .export_docx import render_docx
    from .pipeline import write_minutes

    speaker_names = json.loads(Path(args.speaker_map).read_text(encoding="utf-8")) if args.speaker_map else None
    client = minutes.LLMClient(base_url=args.llm_url, model=args.llm_model)
    record: dict[str, Any] = write_minutes(
        transcript.load(transcript_path),
        _meeting(args),
        lang=args.lang,
        agenda=read_lines(args.agenda),
        speaker_names=speaker_names,
        client=client,
    )
    record["transcript"] = str(transcript_path)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stem = _stem(transcript_path)
    json_path = out / f"{stem}.minutes.json"
    json_path.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
    docx_path = out / f"{stem}.docx"
    render_docx(record, docx_path, logo=args.logo)
    log.info("minutes written: %s, %s (%.1fs, model %s)",
             json_path, docx_path, record["elapsed_seconds"], client.model)

    flagged = record["semakan"]["perkataan_indonesia"]
    if flagged:
        words = ", ".join(f"{h['word']}→{h['suggestion']}" for h in flagged)
        log.warning("Indonesian words remain after retry — review before issuing: %s", words)
    if translated := record["semakan"].get("istilah_diterjemah"):
        words = ", ".join(f"{h['word']}→{h['suggestion']}" for h in translated)
        log.warning("translated English terms remain after retry — review before issuing: %s", words)
    return docx_path


def do_docx(args: argparse.Namespace) -> Path:
    from .export_docx import render_docx

    record = json.loads(Path(args.minutes_json).read_text(encoding="utf-8"))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{_stem(args.minutes_json)}.docx"
    render_docx(record, path, logo=args.logo)
    log.info("wrote %s", path)
    return path


# --- arguments -------------------------------------------------------------------
def _add_transcribe_opts(p: argparse.ArgumentParser) -> None:
    g = p.add_argument_group("transcription")
    g.add_argument("--no-diarize", action="store_true", help="skip speaker diarization")
    g.add_argument("--speakers", type=int, help="exact number of speakers, if known")
    g.add_argument("--min-speakers", type=int)
    g.add_argument("--max-speakers", type=int)


def _add_minutes_opts(p: argparse.ArgumentParser) -> None:
    g = p.add_argument_group("meeting")
    g.add_argument("--title", required=True, help="meeting title (tajuk)")
    g.add_argument("--date", default="", help="e.g. 28 Oktober 2026")
    g.add_argument("--time", default="", help="e.g. 10.00 pagi – 12.00 tengah hari")
    g.add_argument("--place", default="Microsoft Teams")
    g.add_argument("--number", default="", help="e.g. Bil. 3/2026")
    g.add_argument("--chair", default="", help="chairperson (pengerusi)")
    g.add_argument("--secretary", default="", help="prepared by (urus setia)")
    g.add_argument("--present", help="file: attendees, one per line")
    g.add_argument("--guests", help="file: in attendance (turut hadir), one per line")
    g.add_argument("--absent", help="file: absent with apologies, one per line")
    g.add_argument("--agenda", help="file: official agenda items, one per line")
    g.add_argument("--speaker-map", help='JSON file, e.g. {"Penutur 1": "Pengerusi"}')

    g = p.add_argument_group("generation")
    g.add_argument("--lang", choices=["ms", "en"], default="ms", help="language of the minutes")
    g.add_argument("--llm-url", default=config.LLM_URL)
    g.add_argument("--llm-model", default=config.LLM_MODEL)
    g.add_argument("--logo", help="image for the document header")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mom", description="Teams meeting audio → minit mesyuarat")
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("run", help="media → transcript → minutes → .docx")
    p.add_argument("media")
    p.add_argument("--out", default="out")
    _add_transcribe_opts(p)
    _add_minutes_opts(p)

    p = sub.add_parser("transcribe", help="media → transcript")
    p.add_argument("media")
    p.add_argument("--out", default="out")
    _add_transcribe_opts(p)

    p = sub.add_parser("minutes", help="transcript.json → minutes + .docx")
    p.add_argument("transcript_json")
    p.add_argument("--out", default="out")
    _add_minutes_opts(p)

    p = sub.add_parser("docx", help="minutes.json → .docx")
    p.add_argument("minutes_json")
    p.add_argument("--out", default="out")
    p.add_argument("--logo")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        if args.cmd == "run":
            do_minutes(args, do_transcribe(args))
        elif args.cmd == "transcribe":
            do_transcribe(args)
        elif args.cmd == "minutes":
            do_minutes(args, Path(args.transcript_json))
        elif args.cmd == "docx":
            do_docx(args)
    except Exception as exc:  # noqa: BLE001 — one clean line for operators
        if args.verbose:
            raise
        log.error("%s: %s", type(exc).__name__, exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
