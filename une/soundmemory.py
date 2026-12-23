"""Do the sound banks fit in the memory of the sound chip? From the code of the games.

The first bank is at 0x5020 (the driver uses what is before) and each one that is loaded goes after the last one, with 16
bytes between them. Nothing checks the end: with too much audio the last banks go over the echo, or start again from zero.
What is loaded together is in the code of each game: Ultimate Ninja 5 in ccSoundBankCtl, Ultimate Ninja 1 at 0x27CFE0
(fight) and 0x27DE40 (music)."""
from . import soundbanks

START, GAP = 0x5020, 16


class Layout:
    """fights: [(name, banks that are always there)], and two characters. fighters: their banks. others: [(name, banks)]."""
    def __init__(self, limit, fighters, fights, others):
        self.limit, self.fighters, self.fights, self.others = limit, fighters, fights, others


# The echo is off, its two areas have only a few bytes at the end of the memory (spuInit).
_UN5 = Layout(0x1FFF70, range(5, 73), [('fight', (0, 1))], [('other screens', (0, k)) for k in (2, 3, 4)])
# The echo of a hall is on: 0xADE0 bytes that end at 0x1DFFFF for the first half of the chip (0x27CA00).
_UN1 = Layout(0x1D5220, range(7, 21),
              [('fight, stage %d' % (k + 1), (0, item, 23, song)) for k, (item, song) in enumerate(zip((2, 3, 4, 5, 6, 5), (27, 30, 29, 32, 31, 33)))] +
              [('fight with the music of a character', (0, item, 23, song)) for item in range(2, 7) for song in range(34, 46)],
              [('menus', (0, 1, song)) for song in (21, 22, 24, 25, 26)])
LAYOUTS = {'SLES_556.05': (_UN5, 73), 'SLPS_258.37': (_UN5, 73), 'SLUS_213.58': (_UN1, 46)}


class Use:
    """The worst case of something: banks (numbers), used and limit (addresses, so they have the start too)."""
    def __init__(self, name, banks, used, limit):
        self.name, self.banks, self.used, self.limit = name, banks, used, limit

    @property
    def free(self):
        return self.limit - self.used


class Memory:
    def __init__(self, code, banks, unused=()):
        self.layout, count = LAYOUTS.get(code, (None, 0))
        if count != len(banks):
            self.layout = None
        self.size = [b.size + GAP for b in banks]
        self.unused = set(unused)
        if self.layout:
            self.fighters = [k for k in self.layout.fighters if k not in self.unused]

    def _use(self, name, banks):
        return Use(name, banks, START - GAP + sum(self.size[k] for k in banks), self.layout.limit)

    def worst(self, bank=None):
        """Use with less free memory, of all or of the ones that have a bank. None: not known, or it is never loaded."""
        if self.layout is None or bank in self.unused:
            return None
        big = max(self.fighters, key=lambda k: self.size[k])
        pair = (bank, big) if bank in self.fighters else (big, big)
        cases = [self._use(name, fixed + pair) for name, fixed in self.layout.fights if bank is None or bank in fixed + pair]
        cases += [self._use(name, fixed) for name, fixed in self.layout.others if bank is None or bank in fixed]
        return min(cases, key=lambda u: u.free) if cases else None

    def rivals(self, bank):
        """Characters that do not fit in a fight with this one."""
        if self.layout is None or bank not in self.fighters:
            return []
        return [k for k in self.fighters if any(self._use(n, fixed + (bank, k)).free < 0 for n, fixed in self.layout.fights)]


def unused(elf, banks):
    """Numbers of the banks that are not in the table of the executable: the game never loads them."""
    return [i for i, b in enumerate(banks) if not soundbanks._rows(elf, b.row())]
