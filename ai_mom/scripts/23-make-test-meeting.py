#!/usr/bin/env python3
"""Synthesise a short multi-speaker BM/English meeting with voice_chat's
Malaysian TTS, for smoke-testing the pipeline without real recordings.

    python scripts/23-make-test-meeting.py out/test-meeting.wav

Needs the speech service on SPEECH_URL (default http://127.0.0.1:8081).
Stdlib only, so any python3 on ptgpu2 can run it.
"""

from __future__ import annotations

import io
import json
import os
import sys
import urllib.request
import wave

SPEECH_URL = os.getenv("SPEECH_URL", "http://127.0.0.1:8081")

# (speaker voice, line). Mixed BM/English on purpose, with one decision and
# two actions with owners and dates for the minutes to pick up.
SCRIPT = [
    ("idayu", "Selamat pagi semua. Terima kasih kerana hadir ke mesyuarat jawatankuasa projek aplikasi myPTPTN hari ini."),
    ("idayu", "Agenda pertama, status pembangunan sistem. Encik Husein, sila beri update."),
    ("husein", "Terima kasih Puan Pengerusi. Modul semakan baki pinjaman sudah siap lapan puluh peratus. Kita jangka user acceptance test boleh mula pada lima belas November."),
    ("husein", "Tapi ada satu isu, server untuk staging masih belum diluluskan."),
    ("idayu", "Baik. Saya cadangkan Bahagian Teknologi Maklumat percepatkan kelulusan server staging sebelum tiga puluh satu Oktober. Setuju semua?"),
    ("haqkiem", "Setuju, puan. Saya akan follow up dengan pihak perolehan minggu ini."),
    ("idayu", "Agenda kedua, kempen hebahan kepada peminjam. Encik Haqkiem?"),
    ("haqkiem", "Kami cadang buat hebahan melalui media sosial dan e-mel kepada semua peminjam bermula Disember. Bajet anggaran dua puluh ribu ringgit."),
    ("idayu", "Mesyuarat bersetuju dengan cadangan ini. Unit Komunikasi Korporat sediakan kertas cadangan lengkap dalam masa dua minggu."),
    ("idayu", "Ada apa-apa hal lain? Tiada. Mesyuarat ditangguhkan. Terima kasih semua."),
]
GAP_SECONDS = 0.7


def synthesize(text: str, speaker: str) -> tuple[bytes, int, int, int]:
    body = json.dumps({"text": text, "speaker": speaker, "format": "wav"}).encode()
    req = urllib.request.Request(f"{SPEECH_URL}/tts", data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as r, wave.open(io.BytesIO(r.read())) as w:
        return w.readframes(w.getnframes()), w.getframerate(), w.getsampwidth(), w.getnchannels()


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    frames, params = [], None
    for i, (speaker, line) in enumerate(SCRIPT, 1):
        pcm, rate, width, channels = synthesize(line, speaker)
        if params is None:
            params = (rate, width, channels)
        elif params != (rate, width, channels):
            raise SystemExit(f"TTS changed format mid-script: {params} vs {(rate, width, channels)}")
        frames.append(pcm)
        frames.append(b"\0" * int(GAP_SECONDS * rate) * width * channels)
        print(f"{i}/{len(SCRIPT)} {speaker}: {len(pcm) / (rate * width * channels):.1f}s")

    rate, width, channels = params
    with wave.open(sys.argv[1], "wb") as out:
        out.setnchannels(channels)
        out.setsampwidth(width)
        out.setframerate(rate)
        out.writeframes(b"".join(frames))
    print(f"wrote {sys.argv[1]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
