"""Names said right: the owner's pronunciation list (sections/voice/lexicons/names_en.csv) and each script's own
'spoken' respellings ("meh-FIS-toh", capitals = the stressed syllable).

Kokoro reads capitals as letters ("FIS" -> "F-I-S"), so a respelling is never spoken as text. The TTS copy carries a
marker ⟦Name|respelling⟧; for Kokoro the marker becomes exact phonemes (each syllable phonemized on its own, stress
on the capitalised one), every other engine simply says the name. Captions and fact-checked text never change."""
from __future__ import annotations

import csv
import re
from functools import lru_cache
from pathlib import Path

LIST = Path(__file__).resolve().parents[2] / 'sections' / 'voice' / 'lexicons' / 'names_en.csv'
MARK = re.compile(r'⟦([^|⟧]+)\|([^⟧]+)⟧')
STRESS = 'ˈˌ'
VOWELS = set('aeiouæɑɐɒɔəɚɛɜɪʊʌʏøœɯɤɘɵɞɨʉy')


def mark(name: str, respelling: str) -> str:
    return f'⟦{name}|{respelling}⟧'


def is_respelling(value: str) -> bool:
    """'lat-VEER-ee-uh' / 'DOOM' style (a stress capital or syllable hyphens), not an ordinary replacement word."""
    return bool(re.fullmatch(r"[A-Za-z' -]+", value)) and ('-' in value or any(w.isupper() for w in value.split()))


@lru_cache(maxsize=1)
def owner_list() -> dict[str, str]:
    """name -> respelling. 'A / B' rows give both names when the respellings pair up; very short names (K, M, Q) are
    skipped because they would match ordinary letters."""
    out: dict[str, str] = {}
    if not LIST.exists():
        return out
    with LIST.open(encoding='utf-8-sig') as fh:
        for row in csv.DictReader(fh):
            names = [n.strip() for n in row.get('name', '').split(' / ')]
            says = [p.strip() for p in row.get('pronunciation', '').split(' / ')]
            pairs = zip(names, says) if len(names) == len(says) else [(names[0], says[0])]
            for name, say in pairs:
                if len(name) >= 3 and say and is_respelling(say):
                    out.setdefault(name, say)
    return out


def found(text: str) -> dict[str, str]:
    """The owner-list names that occur in this text (whole words, exact case)."""
    return {n: s for n, s in owner_list().items() if n in text and re.search(r'(?<!\w)' + re.escape(n) + r'(?!\w)', text)}


def to_phonemes(respelling: str, phonemize) -> str:
    words = []
    for word in respelling.split():
        out = ''
        for syl in filter(None, word.split('-')):
            low = syl.lower()
            ipa = {'uh': 'ə', 'thuh': 'ðə'}.get(low) or phonemize(low).strip().strip('.,')
            ipa = ''.join(c for c in ipa if c not in STRESS and not c.isspace())
            if low.startswith('th') and low not in ('thuh', 'the', 'thee', 'thuhr'):   # respelling th = thin, not than
                ipa = ipa.replace('ð', 'θ', 1)
            if not syl.isupper():                    # unstressed vowels relax: guh -> ɡə, ter -> tɚ
                ipa = ipa.replace('ʌ', 'ə').replace('ɜːɹ', 'ɚ').replace('ɜː', 'ɚ')
            if syl.isupper():                        # the engine's convention: the mark sits before the vowel
                v = next((i for i, c in enumerate(ipa) if c in VOWELS), 0)
                ipa = ipa[:v] + 'ˈ' + ipa[v:]
            out += ipa
        words.append(out)
    return ' '.join(words)


def phonemes(text: str, phonemize) -> str:
    """A marked TTS line as Kokoro phonemes: plain parts through the normal phonemizer, names exactly."""
    parts, pos = [], 0
    for m in MARK.finditer(text):
        if m.start() > pos:
            parts.append(phonemize(text[pos:m.start()]).strip())
        parts.append(to_phonemes(m[2], phonemize))
        pos = m.end()
    if pos < len(text):
        parts.append(phonemize(text[pos:]).strip())
    return re.sub(r' +([,.;:!?])', r'\1', ' '.join(p for p in parts if p))


def plain(text: str) -> str:
    """For engines that read text: the name as written."""
    return MARK.sub(lambda m: m[1], text)
