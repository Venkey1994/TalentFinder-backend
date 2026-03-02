"""Generate a phoneme-accurate viseme timeline from plain text.

Uses simple letter-pattern rules (no external deps) to convert text to
an approximate phoneme sequence, then maps phonemes to the 15 Oculus
viseme blend shapes supported by TalkingHead-compatible avatars.

Timeline entries: {"time_ms": int, "viseme": str}
All times are relative to speech start (t = 0 ms).
"""

import re
from typing import Dict, List

# ── Phoneme → Oculus viseme mapping ──────────────────────────────────────────
PHONEME_TO_VISEME: Dict[str, str] = {
    # Silence / rest
    "SIL": "viseme_sil",
    # Bilabials — lips pressed together: p, b, m
    "P": "viseme_PP", "B": "viseme_PP", "M": "viseme_PP",
    # Labiodentals — upper teeth on lower lip: f, v
    "F": "viseme_FF", "V": "viseme_FF",
    # Interdentals — tongue between teeth: th, dh
    "TH": "viseme_TH", "DH": "viseme_TH",
    # Alveolars — tongue tip to alveolar ridge: t, d
    "T": "viseme_DD", "D": "viseme_DD",
    # Velars — back of tongue to soft palate: k, g
    "K": "viseme_kk", "G": "viseme_kk",
    # Postalveolars — sh, ch, j, zh
    "CH": "viseme_CH", "SH": "viseme_CH", "JH": "viseme_CH", "ZH": "viseme_CH",
    # Sibilants: s, z
    "S": "viseme_SS", "Z": "viseme_SS",
    # Nasals: n, ng
    "N": "viseme_nn", "NG": "viseme_nn",
    # Resonants / liquids: r, l
    "R": "viseme_RR", "L": "viseme_RR",
    # Glides
    "W": "viseme_U",   # rounded lips
    "Y": "viseme_I",   # spread lips
    # Glottal — near silence
    "HH": "viseme_sil",
    # Vowels
    "AA": "viseme_aa", "AE": "viseme_aa", "AH": "viseme_aa",
    "AW": "viseme_O",  "AY": "viseme_aa",
    "EH": "viseme_E",  "ER": "viseme_E",  "EY": "viseme_E",
    "IH": "viseme_I",  "IY": "viseme_I",
    "OW": "viseme_O",  "OY": "viseme_O",
    "UH": "viseme_U",  "UW": "viseme_U",
}

# ── Multi-letter patterns → phoneme list ─────────────────────────────────────
_DIGRAPH: Dict[str, List[str]] = {
    "tch": ["CH"],
    "th":  ["TH"],
    "sh":  ["SH"],
    "zh":  ["ZH"],
    "ch":  ["CH"],
    "ng":  ["NG"],
    "ph":  ["F"],
    "ck":  ["K"],
    "qu":  ["K", "W"],
    "wh":  ["W"],
    "gh":  [],          # often silent (though, right, through)
    "kn":  ["N"],
    "wr":  ["R"],
    "gn":  ["N"],
    "mb":  ["M"],
    "dg":  ["JH"],
}

_CONSONANT: Dict[str, str] = {
    "b": "B",  "c": "K",  "d": "D",  "f": "F",  "g": "G",
    "h": "HH", "j": "JH", "k": "K",  "l": "L",  "m": "M",
    "n": "N",  "p": "P",  "q": "K",  "r": "R",  "s": "S",
    "t": "T",  "v": "V",  "w": "W",  "x": "K",  "y": "Y",
    "z": "Z",
}


def _word_to_phonemes(word: str) -> List[str]:
    """Convert a single word to an approximate phoneme list."""
    w = word.lower()
    phonemes: List[str] = []
    i = 0
    while i < len(w):
        # Try multi-letter patterns first (longest match)
        matched = False
        for length in (3, 2):
            chunk = w[i:i + length]
            if chunk in _DIGRAPH:
                phonemes.extend(_DIGRAPH[chunk])
                i += length
                matched = True
                break
        if matched:
            continue

        c = w[i]
        nxt = w[i + 1] if i + 1 < len(w) else ""

        if c == "a":
            if nxt in ("e", "i", "y"):     phonemes.append("AY"); i += 2
            elif nxt == "r":               phonemes.append("AE"); i += 1
            elif nxt in ("u", "w"):        phonemes.append("AW"); i += 2
            else:                          phonemes.append("AH"); i += 1
        elif c == "e":
            if nxt == "e":                 phonemes.append("IY"); i += 2
            elif nxt == "a":               phonemes.append("EH"); i += 2
            elif nxt == "y":               phonemes.append("EY"); i += 2
            elif not nxt:                  i += 1   # silent final-e
            else:                          phonemes.append("EH"); i += 1
        elif c == "i":
            if nxt == "e":                 phonemes.append("IY"); i += 2
            elif nxt == "o":               phonemes.append("AY"); i += 2
            else:                          phonemes.append("IH"); i += 1
        elif c == "o":
            if nxt == "o":                 phonemes.append("UW"); i += 2
            elif nxt == "e":               phonemes.append("OW"); i += 2
            elif nxt == "u":               phonemes.append("AW"); i += 2
            elif nxt in ("i", "y"):        phonemes.append("OY"); i += 2
            elif nxt == "w":               phonemes.append("OW"); i += 2
            else:                          phonemes.append("AH"); i += 1
        elif c == "u":
            if nxt in ("e", "i"):          phonemes.append("UW"); i += 2
            elif nxt == "a":               phonemes.append("AW"); i += 2
            else:                          phonemes.append("AH"); i += 1
        elif c in _CONSONANT:
            phonemes.append(_CONSONANT[c])
            i += 1
        else:
            i += 1  # skip apostrophes / punctuation within word

    return phonemes or ["SIL"]


def generate_viseme_timeline(text: str) -> List[Dict]:
    """Convert plain text to a viseme timeline relative to speech start.

    Timing is estimated at ~150 wpm (70 ms per phoneme, 50 ms inter-word gap).
    This is close enough for smooth, plausible lip animation and requires
    no external API calls or dependencies.

    Returns:
        List of {"time_ms": int, "viseme": str} dicts ordered by time.
    """
    PHONEME_MS = 70    # ms per phoneme
    WORD_GAP_MS = 50   # silent pause between words

    words = re.findall(r"[a-zA-Z']+", text)
    if not words:
        return []

    timeline: List[Dict] = []
    t = 0

    for word in words:
        phonemes = _word_to_phonemes(word)
        for ph in phonemes:
            viseme = PHONEME_TO_VISEME.get(ph, "viseme_sil")
            timeline.append({"time_ms": t, "viseme": viseme})
            t += PHONEME_MS
        # Brief silence between words
        timeline.append({"time_ms": t, "viseme": "viseme_sil"})
        t += WORD_GAP_MS

    return timeline
