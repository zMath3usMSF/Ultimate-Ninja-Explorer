"""Names of the files. The archives only have numbers, but one table of the game lists its sounds."""
import struct

from .formats import u32s
from .props import OBJECTS

# identified by looking at the rendered models: these labels are ours, not the game's
CHARACTERS = {
    232: 'Cerberus (summon)',
    233: 'Cerberus (summon) 2',
    236: 'Gamabunta',
    237: 'Gamabunta 2',
    240: 'Eight-Tails',
    243: 'Killer Bee',
    244: 'Killer Bee (Tailed Beast cloak)',
    245: 'Killer Bee (Version 2)',
    246: 'Jiraiya',
    247: 'Jiraiya (Sage Mode)',
    248: 'Fourth Raikage A',
    249: 'Mei Terumi',
    250: 'Onoki',
    251: 'Suigetsu',
    252: 'Minato',
    253: 'Danzo',
    254: 'Naruto',
    255: 'Naruto 2',
    256: 'Naruto (Sage Mode)',
    257: 'Naruto (Four-Tails)',
    258: 'Naruto (Six-Tails)',
    259: 'Sakura',
    260: 'Kakashi',
    261: 'Gaara',
    262: 'Hinata',
    263: 'Rock Lee',
    264: 'Rock Lee 2',
    265: 'Might Guy',
    266: 'Shikamaru',
    267: 'Tobi',
    268: 'Itachi (Akatsuki)',
    269: 'Itachi',
    270: 'Itachi (Akatsuki) 2',
    271: 'Kisame',
    272: 'Kisame (fused with Samehada)',
    273: 'Sasori (puppet body)',
    274: 'Sasori',
    275: 'Deidara',
    276: 'Sasuke (white shirt)',
    277: 'Sasuke (sleeveless)',
    278: 'Sasuke',
    279: 'Sasuke (sleeveless) 2',
    280: 'Sasuke 2',
    281: 'Sasuke 3',
    282: 'Sasuke (Curse Mark 2)',
    283: 'Pain (Animal Path)',
    284: 'Pain (Deva Path) A',
    285: 'Pain (Asura Path)',
    286: 'Pain (Deva Path) B',
    287: 'Pain (Deva Path) C',
    288: 'Konan',
    289: 'Leaf ninja',
    290: 'Stone ninja',
    291: 'Straw hat ninja',
    292: 'Mist ninja',
    293: 'Cloud ninja',
    294: 'Anbu',
    295: 'Masked ninja',
    296: 'Leaf ninja (large)',
    297: 'Stone ninja (large)',
    298: 'Straw hat ninja (large)',
    299: 'Mist ninja (large)',
    300: 'Cloud ninja (large)',
    301: 'Anbu (large)',
    302: 'Red cloak puppet (cannon)',
    303: 'Red cloak puppet (sword)',
    304: 'Beast with blades',
    305: 'Beast with shell',
    306: 'Samurai',
    307: 'Clay spider',
    308: 'Clay bird',
    309: 'Giant bird',
    310: 'Crow',
    311: 'Hidan',
    312: 'Kakuzu',
    313: 'Kakuzu (masks)',
    314: 'Kakuzu (threads)',
    315: 'Orochimaru',
    316: 'Asuma',
    317: 'Iruka',
}

# the executable maps its sounds to archive entries: these are its tables
SONG_ENTRIES = [*range(1657, 1750), *range(454, 557)]
BANK_ENTRIES = [  # each bank is stored twice, in this entry and in the next one
    7, 9, 557, 559, 565, 567, 621, 623, 601, 587, 589, 597, 575, 577, 607, 609, 617, 613, 615, 639, 643, 645,
    647, 625, 627, 629, 631, 635, 569, 571, 585, 649, 655, 657, 673, 675, 677, 679, 681, 683, 685, 665, 238,
    234, 241, 579, 581, 230, 13, 573, 583, 611, 603, 561, 563, 15, 17, 19, 21, 23, 25, 27, 29, 31, 33, 619,
    599, 591, 11, 633, 641, 637, 651, 653, 659, 605, 687, 689, 661, 663, 667, 669, 671, 691, 693, 695, 697,
    593, 595,
]

class Game:
    """What is known about one game of the engine: none of it is written in the archives."""
    # name in the title bar, places of the files in the main archive
    title, characters, songs = '', {}, []
    banks = {}          # {bank of the list of sounds: entries that store it}
    bank_versions = '', ''
    objects = {}        # see props.py
    archives = {}       # {file name: label}
    variants = {}       # {character: mesh groups with other faces, hats or weapons, chosen by the game code}
    events = False      # each character is followed by an entry with its animations for the story


class Impact(Game):
    title = 'Ultimate Ninja Impact'
    characters, songs, objects = CHARACTERS, SONG_ENTRIES, OBJECTS
    banks = {i: (n, n + 1) for i, n in enumerate(BANK_ENTRIES)}
    bank_versions = '', 'copy'


def _colors(name, *entries):
    return {n: name + (' %d' % (i + 1) if i else '') for i, n in enumerate(entries)}


class AkatsukiRising(Game):
    title = 'Legends: Akatsuki Rising'
    events = True
    archives = {'0007.BIN': 'texts in English', '0008.BIN': 'texts in French'}
    characters = {
        8: 'Naruto', 12: 'Sakura', 16: 'Kakashi', 20: 'Gaara', 24: 'Temari', 30: 'Kankuro', 32: 'Crow (puppet)',
        34: 'Neji', 38: 'Rock Lee', 42: 'Tenten', 46: 'Might Guy', 50: 'Shikamaru', 54: 'Itachi', 58: 'Kisame',
        62: 'Sasori (Hiruko)', 66: 'Sasori (puppet body)', 68: 'Red cloak puppet', 72: 'Sasori',
        74: 'Third Kazekage (puppet)', 78: 'Deidara', 82: 'Clay spider', 84: 'Sai', 88: 'Ink lion', 90: 'Sasuke',
        209: 'Giant armor (boss)', 213: 'Giant squid (boss)', 215: 'Naruto 2',
        **_colors('Boss monkey', 96, 98, 101), 104: 'Monkey',
        **_colors('Masked ninja', 106, 108, 109, 110), **_colors('Straw hat ninja', 113, 115, 116, 117),
        **_colors('Kunoichi', 120, 122, 123, 124), **_colors('Large ninja', 127, 129, 130, 131),
        **_colors('Bandit (knife)', 136, 138, 139, 140), **_colors('Bandit (cap)', 143, 145, 146, 147),
        **_colors('Bandit (bald)', 150, 152, 153, 154), **_colors('Puppet (claws)', 157, 159, 160),
        **_colors('Puppet (cannons)', 163, 165, 166), **_colors('Puppet (bomb)', 169, 171, 172),
        175: 'Mantis', **_colors('Wasp', 179, 181), **_colors('Fish', 184, 186), **_colors('Crab', 189, 191),
        **_colors('Centipede', 194, 196), **_colors('Bird', 199, 201), **_colors('Boar', 204, 206),
    }
    songs = list(range(216, 293))
    variants = {
        8: range(12, 17), 12: range(6, 10), 16: (10, 11), 24: (8, 9), 38: (8,), 46: (8,), 62: (2,), 66: (8,),
        68: (3, 4, 6, 8, 9, 10), 74: (3, 4, 7, 8), 78: (8,), 96: (2, 3, 4), 98: (2, 3, 4), 101: (2, 3, 4),
        215: (*range(3, 11), *range(12, 17)),
    }
    # found by the number of sounds of each bank and by the sounds that the actions of its owner play
    banks = {0: (4,), 1: (5,), 82: (731, 770), **{42 + i: (693 + i, 732 + i) for i in range(38)}, **{
        g: (n, n + 1) for g, n in {
            2: 22, 3: 48, 4: 56, 5: 173, 6: 28, 7: 18, 8: 60, 9: 167, 10: 155, 11: 161, 12: 40, 13: 36, 14: 10,
            15: 14, 16: 52, 17: 92, 18: 141, 19: 148, 20: 134, 21: 102, 22: 26, 23: 44, 24: 86, 25: 771, 26: 64,
            27: 76, 28: 70, 29: 80, 30: 197, 31: 187, 32: 177, 33: 182, 34: 192, 35: 202, 36: 207, 37: 211,
            38: 111, 39: 118, 40: 132, 41: 125, 80: 94, 81: 99}.items()}}
    bank_versions = 'version 1', 'version 2'


def find_game(slots):
    """The game of an archive with that many entries, or None for the small ones."""
    return Impact if slots >= 1500 else AkatsukiRising if slots == 1024 else None


class SoundNames:
    """Table with the internal names of the effects, songs and voices."""

    def __init__(self, b):
        # u16 counts at 0x0C: effect slots and songs, then the number of voices
        _, songs, voices, slots, nsongs, nvoices = struct.unpack_from('<3I2HI', b)
        effects = 0x1C + 2 * slots  # string, 0, bank, volume, 0, 0
        first, = u32s(b, effects, 1)  # the strings follow the records
        self.effects = self._read(b, effects, 16, (first - effects) // 16, 0)
        self.effect_banks = [struct.unpack_from('<H', b, effects + 16 * i + 6)[0] for i in range(len(self.effects))]
        self.songs = self._read(b, songs, 12, nsongs, 0)
        self.voices = self._read(b, voices, 8, nvoices, 0)

    @staticmethod
    def _read(b, at, stride, count, field):
        at += field
        offsets = [u32s(b, at + stride * i, 1)[0] for i in range(count)]
        return [b[o:b.index(b'\0', o)].decode('latin1') for o in offsets]

    @classmethod
    def find(cls, top):
        """Look for the table in the entries with plain data."""
        folders = [f for f in (top.child('Data'), top.child('Missions and events'), top.child('Models')) if f]
        for n in (n for f in folders for n in f.children()):
            for c in n.children():
                if c.size > 0x10000 and b'BGM000\0' in (b := c.data()):
                    try:
                        return cls(b)
                    except (struct.error, ValueError):
                        pass
        return None

