"""tools/phonemize_uk.py — текст poem.txt -> фонеми HolosTTS.

Єдине джерело правди для наголосу: '+' у poem.txt означає «наголос на наступний
голосний праворуч». HolosTTS приймає IPA, тому:
    '+' -> U+0301 (combining acute) після першого голосного праворуч
        -> ipa_uk.ipa(..., check_accent=True) -> 'ˈ' перед складом.

Слова з >1 голосним без '+' — помилка (для holos ненаголошене слово = зіпсована
вимова). Односкладові слова ipa_uk акцентує сам (check_accent=True).

CLI:
    python tools/phonemize_uk.py --print
"""
from __future__ import annotations

import re

from ipa_uk import ACUTE, ipa

VOWELS = "аеєиіїоуюя"


class PhonemizeError(ValueError):
    """Текст неможливо перетворити у фонеми без втрати наголосу."""


def plus_to_acute(text: str) -> str:
    """'Їжач+ок' -> 'Їжачо́к' (наголос на перший голосний після '+')."""
    parts = re.split(r"(\s+|-+)", text)
    out: list[str] = []
    for part in parts:
        if not part or part.isspace() or set(part) <= {"-"}:
            out.append(part)
            continue
        word = part
        while "+" in word:
            plus = word.index("+")
            vowel = plus + 1
            while vowel < len(word) and word[vowel] not in VOWELS:
                vowel += 1
            if vowel >= len(word):
                raise PhonemizeError(f"немає голосного після '+' у {word!r}")
            word = word[:plus] + word[plus + 1:vowel + 1] + ACUTE + word[vowel + 1:]
        out.append(word)
    return "".join(out)


def esc(text: str) -> str:
    """ASCII-escape для консолі Windows (cp866/cp1251 не має символів IPA)."""
    return text.encode("unicode_escape").decode("ascii")


def to_phonemes(text: str) -> str:
    """Текст з '+' -> IPA-рядок для HolosTTS."""
    accented = plus_to_acute(text)
    try:
        return ipa(accented, check_accent=True)
    except Exception as exc:
        raise PhonemizeError(f"IPA не зміг обробити {text!r}: {esc(str(exc))}") from exc


def assert_vocab_coverage(phonemes: str, vocab, context: str = "") -> None:
    """HolosTTS.Tokenizer тихо викидає невідомі символи — це має бути помилка."""
    missing = sorted(set(phonemes) - set(vocab))
    if missing:
        shown = ", ".join(esc(ch) + " U+" + format(ord(ch), "04X") for ch in missing)
        raise PhonemizeError(f"{context}: фонеми поза словником HolosTTS: {shown}")


def main() -> None:
    import argparse
    from pathlib import Path

    parser = argparse.ArgumentParser(description="Перевірка фонемізації poem.txt для HolosTTS")
    parser.add_argument("--print", action="store_true", help="надрукувати IPA для кожного рядка")
    args = parser.parse_args()

    root = Path(__file__).resolve().parent.parent
    lines = [ln.strip() for ln in (root / "poem.txt").read_text(encoding="utf-8-sig").splitlines() if ln.strip()]
    for idx, line in enumerate(lines):
        accented = plus_to_acute(line)
        phonemes = to_phonemes(line)
        print(f"[{idx}] {esc(accented)}")
        if args.print:
            print(f"    {esc(phonemes)}")


if __name__ == "__main__":
    main()
