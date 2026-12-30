#!/usr/bin/env python3
"""Word / character error rate of a MoM transcript against a hand-corrected
reference, for the ASR model comparison.

    python scripts/22-wer.py out/meeting.transcript.json refs/meeting.txt

The reference is plain text. Timestamps, speaker labels, punctuation and case
are stripped from both sides so only the words are compared.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import jiwer  # noqa: E402

from mom import transcript  # noqa: E402

_PREFIX = re.compile(r"^\[\d{2}:\d{2}:\d{2}\]\s*(?:[^:\n]{1,40}:\s)?", re.MULTILINE)


def normalise(text: str) -> str:
    text = _PREFIX.sub("", text).lower()
    text = re.sub(r"[^\w\s-]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__)
        return 2
    hyp = normalise(" ".join(s.text for s in transcript.load(sys.argv[1])))
    ref = normalise(Path(sys.argv[2]).read_text(encoding="utf-8"))
    print(f"WER {jiwer.wer(ref, hyp):.3f}  CER {jiwer.cer(ref, hyp):.3f}  "
          f"(ref {len(ref.split())} words, hyp {len(hyp.split())} words)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
