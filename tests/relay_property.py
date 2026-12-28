"""Inject a single change between complete word copies; check exact refusal point."""
from pathlib import Path
import sys

from firstlight_rv32 import SRAM, check
from relay_rv32 import FIRST, LAST, SECOND, SOURCE, WORDS, Inputs, exercise


def verify(inputs, done, word, bit):
    check(0 <= done <= WORDS and 0 <= word < WORDS and 0 <= bit < 32, "bad copy coordinates")
    point = FIRST+2*done
    expected = (3, SECOND+2*(word+1)) if word < done else (4, LAST)
    changed = exercise(inputs, (point, SOURCE+4*word, 1 << bit))
    check((changed.result, changed.index) == expected and changed.writes == WORDS, "source timing")
    # A changed destination that was already written must fail comparison,
    # never be silently treated as a source CRC failure.
    if done:
        copied = word % done
        changed = exercise(inputs, (point, SRAM+4*copied, 1 << bit))
        check((changed.result, changed.index, changed.writes) ==
              (3, SECOND+2*(copied+1), WORDS), "destination timing")


if __name__ == "__main__":
    verify(Inputs(Path(sys.argv[1]), Path(sys.argv[2])), *map(int, sys.argv[3:]))
