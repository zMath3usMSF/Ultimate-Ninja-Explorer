"""CRI ROFS cipher used by the table of contents of .CVM volumes.

Checked against the library inside the games (rsu_GenerateFixedKeyByUsrkey 0x123630,
rsu_Encipher 0x123788 in SLES-55605).  It is an XOR stream, so the same function both
enciphers and deciphers.  The key stream only depends on the sector number and on the
password, which lets all the sectors be processed side by side with numpy.
"""
import numpy as np

SECTOR = 0x800


def _prime_table():
    sieve = np.ones(26700, bool)
    sieve[:2] = False
    for i in range(2, 164):
        if sieve[i]:
            sieve[i * i::i] = False
    primes = np.nonzero(sieve)[0]
    return primes[primes >= 16411][:1024].astype(np.uint32)


PRIMES = _prime_table()
_SEEDS = (18973, 21503, 24001)

# Eight steps per scramble: (operation, hash byte or None, key byte)
_SCRAMBLES = (
    "^03 ^.0 ^37 ^.4 ^.1 ^26 ^.2 ^15",
    "^12 ^.7 ^.5 ^23 ^00 ^.6 ^.4 ^31",
    "^.1 ^27 ^.6 ^12 ^35 ^.3 ^00 ^.4",
    "+23 +.6 +.0 +.2 +04 +11 +.7 +35",
    "+.7 +30 +02 +16 +.4 +.3 +.5 +21",
    "+.2 +23 +.6 +07 +.0 +11 +.4 +35",
    "+03 +.7 ^12 ^.6 ^.1 ^25 ^.0 +34",
    "+.7 ^34 ^.3 +21 +.0 +.2 +15 ^06",
    "+.3 ^10 ^.6 +04 ^32 ^.7 ^.1 +25",
)


def _chain(data, seed):
    """One 16-bit hash value for each row of data (n, length)."""
    value = np.full(len(data), seed, np.uint32)
    for column in range(data.shape[1]):
        signed = data[:, column].astype(np.int8).astype(np.int32) + 128
        value = PRIMES[(PRIMES[signed] * value) & 0x3FF]
    return value


def make_key(password):
    """The eight byte key of a password."""
    total = 0
    raw = password.encode("ascii")
    for i, c in enumerate(raw):
        total = (total + c) * c + sum(raw[i + 1:])
    tmp = ((0x100001 * total) & 0xFFFFFFFF).to_bytes(4, "big")
    key = bytearray(8)
    for i in range(4):
        key[i * 2] = tmp[i]
        key[i * 2 + 1] = tmp[3 - i]
    for i in range(0, 8, 2):
        pair = np.frombuffer(bytes(key[i:i + 2]), np.uint8)[None]
        key[i:i + 2] = int(_chain(pair, _SEEDS[0])[0]).to_bytes(2, "big")
    return bytes(key)


def cipher(data, first_sector, key):
    """Encipher or decipher whole sectors; first_sector is the number inside the ISO."""
    if len(data) % SECTOR:
        raise ValueError("the ROFS cipher works on whole sectors")
    out = np.frombuffer(data, np.uint8).reshape(-1, SECTOR).copy()
    count = len(out)
    sectors = np.arange(first_sector, first_sector + count, dtype=np.uint32)
    seed = np.full(count, key[5], np.uint32)
    source = np.frombuffer(key, np.uint8)
    tables = [[(s[0], None if s[1] == "." else int(s[1]), int(s[2])) for s in t.split()]
              for t in _SCRAMBLES]
    for offset in range(0, SECTOR, 8):
        packed = (np.uint32(0x100001) * (sectors * seed)).astype(">u4")
        rows = packed.view(np.uint8).reshape(-1, 4)
        index = _chain(rows, _SEEDS[0]) % 9
        digest = np.empty((count, 4), np.uint8)
        digest[:, :2] = _chain(rows, _SEEDS[1]).astype(">u2").view(np.uint8).reshape(-1, 2)
        digest[:, 2:] = _chain(rows, _SEEDS[2]).astype(">u2").view(np.uint8).reshape(-1, 2)
        local = np.empty((count, 8), np.uint8)
        for number, table in enumerate(tables):
            mask = index == number
            if not mask.any():
                continue
            part = digest[mask]
            for i, (op, h, k) in enumerate(table):
                if h is None:
                    local[mask, i] = source[k]
                elif op == "^":
                    local[mask, i] = part[:, h] ^ source[k]
                else:
                    local[mask, i] = part[:, h] + source[k]
        out[:, offset:offset + 8] ^= local
        seed = index + np.uint32(offset)
        for i in range(8):
            seed = seed * local[:, i].astype(np.uint32)
    return out.tobytes()
