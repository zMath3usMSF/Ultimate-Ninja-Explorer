"""Decrypt the executables of the PSP discs (~PSP files) that the games of this program use.

Each header is hidden behind two layers of the KIRK chip: command 7 with the key of the game generation,
then command 1, whose header has the AES key of the program. The method and the keys are the ones published
by the emulators (PPSSPP, libkirk). The hashes of the header are verified, so a wrong key cannot pass.
"""
import hashlib
import struct
import zlib

import numpy as np

KIRK1 = bytes.fromhex('98C940975C1D10E87FE60EA3FD03A8BA')
KIRK7 = {0x5D: bytes.fromhex('115A5D20D53A8DD39CC5AF410F0F186F')}  # keys of command 7
OLD = {0xC0CB167C: (0x5D, struct.pack(  # tag of the program -> key number and mask
    '<36I', 0xDA8E36FA, 0x5DD97447, 0x76C19874, 0x97E57EAF, 0x1CAB09BD, 0x9835BAC6, 0x03D39281, 0x03B205CF,
    0x2882E734, 0xE714F663, 0xB96E2775, 0xBD8AAFC7, 0x1DD3EC29, 0xECA4A16C, 0x5F69EC87, 0x85981E92,
    0x7CFCAE21, 0xBAE9DD16, 0xE6A97804, 0x2EEE02FC, 0x61DF8A3D, 0xDD310564, 0x9697E149, 0xC2453F3B,
    0xF91D8456, 0x39DA6BC8, 0xB3E5FEF5, 0x89C593A3, 0xFB5C8ABC, 0x6C0B7212, 0xE10DD3CB, 0x98D0B2A8,
    0x5FD61847, 0xF0DC2357, 0x7701166A, 0x0F5C3B68))}
NEW = {0xD91613F0: (0x5D, bytes.fromhex('EBFF40D8B41AE166913B8F64B6FCB712')),  # the mask comes from a seed
       0xD9160BF0: (0x5D, bytes.fromhex('8383F13753D0BEFC8DA73252460AC2C2'))}


# ---------------------------------------------------------------- AES-128

def _tables():
    exp, x = [0] * 512, 1
    log = [0] * 256
    for i in range(255):
        exp[i] = exp[i + 255] = x
        log[x] = i
        x ^= x << 1 ^ (0x11B if x & 0x80 else 0)
        x &= 0xFF
    sbox = [0x63] * 256
    for v in range(1, 256):
        s = r = exp[255 - log[v]]
        for _ in range(4):
            s = (s << 1 | s >> 7) & 255
            r ^= s
        sbox[v] = r ^ 0x63
    return sbox, lambda a, b: exp[log[a] + log[b]] if a and b else 0


_SBOX, _mul = _tables()
_INVERSE = np.zeros(256, np.uint8)
_INVERSE[_SBOX] = np.arange(256)
# column of the inverse mix for each byte, already through the inverse box
_BACK = [np.array([int.from_bytes(bytes(_mul(int(_INVERSE[v]), (14, 9, 13, 11)[(r - k) % 4]) for r in range(4)), 'little')
                   for v in range(256)], np.uint32) for k in range(4)]


def _expand(key):
    w = [key[i:i + 4] for i in range(0, 16, 4)]
    c = 1
    for i in range(4, 44):
        t = w[-1]
        if i % 4 == 0:
            t = bytes(_SBOX[b] for b in t[1:] + t[:1])
            t = bytes([t[0] ^ c]) + t[1:]
            c = _mul(c, 2)
        w.append(bytes(a ^ b for a, b in zip(w[-4], t)))
    return [b''.join(w[i:i + 4]) for i in range(0, 44, 4)]


def _unmix(k):
    b = np.frombuffer(k, np.uint8).reshape(4, 4)
    box = np.array(_SBOX)
    return sum(_BACK[i][box[b[:, i]]] if i == 0 else 0 for i in range(1)) ^ _BACK[1][box[b[:, 1]]] \
        ^ _BACK[2][box[b[:, 2]]] ^ _BACK[3][box[b[:, 3]]]


def cbc_decrypt(key, data):
    """All the blocks at once: in CBC each one only needs the one before."""
    keys = _expand(key)
    source = np.frombuffer(data, np.uint8).reshape(-1, 16)
    s = source.view('<u4') ^ np.frombuffer(keys[10], '<u4')
    for i in range(9, -1, -1):
        b = s.astype('<u4').view(np.uint8).reshape(-1, 4, 4)
        rows = [np.roll(b[:, :, k], k, 1) for k in range(4)]
        if i:
            s = _BACK[0][rows[0]] ^ _BACK[1][rows[1]] ^ _BACK[2][rows[2]] ^ _BACK[3][rows[3]] ^ _unmix(keys[i])
        else:
            s = _INVERSE[np.stack(rows, 2)].reshape(-1, 16) ^ np.frombuffer(keys[0], np.uint8)
    out = s.copy()
    out[1:] ^= source[:-1]
    return out.tobytes()


def _encrypt(keys, b):
    s = [x ^ y for x, y in zip(b, keys[0])]
    for i in range(1, 11):
        s = [_SBOX[s[(k + 4 * (k % 4)) % 16]] for k in range(16)]
        if i < 10:
            m = []
            for c in range(0, 16, 4):
                a = s[c:c + 4]
                m += [_mul(a[k], 2) ^ _mul(a[(k + 1) % 4], 3) ^ a[(k + 2) % 4] ^ a[(k + 3) % 4] for k in range(4)]
            s = m
        s = [x ^ y for x, y in zip(s, keys[i])]
    return bytes(s)


def cmac(key, data):
    """AES-CMAC of whole blocks."""
    keys = _expand(key)
    n = int.from_bytes(_encrypt(keys, bytes(16)), 'big') << 1
    if n >> 128:
        n = (n ^ 0x87) & (1 << 128) - 1
    x = 0
    for i in range(0, len(data), 16):
        x ^= int.from_bytes(data[i:i + 16], 'big')
        if i + 16 >= len(data):
            x ^= n
        x = int.from_bytes(_encrypt(keys, x.to_bytes(16, 'big')), 'big')
    return x.to_bytes(16, 'big')


# ---------------------------------------------------------------- ~PSP

def _xor(a, b):
    return bytes(x ^ y for x, y in zip(a, b))


def tag(b):
    """Key number of an encrypted executable, or None."""
    return struct.unpack_from('<I', b, 0xD0)[0] if b[:4] == b'~PSP' and len(b) > 0x150 else None


def _old_header(b):
    code, mask = OLD[tag(b)]
    s = b[0xD4:0x150] + b[0x80:0xD0]  # hash, unused, header of command 1
    for mixed in (False, True):  # some programs have one more layer
        if mixed:
            s = s[:12] + cbc_decrypt(KIRK7[code], s[12:0xAC]) + s[0xAC:]
        if hashlib.sha1(mask[:20] + s[20:] + b[:0x80]).digest() == s[:20]:
            break
    else:
        raise ValueError('the header of the executable is damaged')
    head = s[0x3C:]
    return _xor(cbc_decrypt(KIRK7[code], _xor(head[:0x70], mask[0x14:0x84])), mask[0x20:0x90]) + head[0x70:]


def _new_header(b):
    code, seed = NEW[tag(b)]
    mask = cbc_decrypt(KIRK7[code], b''.join(bytes([i]) + seed[1:] for i in range(9)))
    s = b[0x140:0x150] + b[0x12C:0x140] + b[0x80:0xB0] + b[0xC0:0xD0]
    s = cbc_decrypt(KIRK7[code], s[:0x60]) + s[0x60:]
    ident, sha1, head = s[:0x10], s[0x10:0x24], s[0x24:0x64]
    if hashlib.sha1(b[0xD0:0xD4] + mask[:16] + bytes(0x58) + ident + head + b[0xB0:0xC0] + b[:0x80]).digest() != sha1:
        raise ValueError('the header of the executable is damaged')
    return _xor(cbc_decrypt(KIRK7[code], _xor(head, mask[0x10:0x50])), mask[0x50:0x90]) \
        + bytes(32) + struct.pack('<QQ', 1, 0) + b[0xB0:0xC0] + bytes(16)


def decrypt(b):
    """Program (ELF) inside a ~PSP file."""
    number = tag(b)
    if number is None:
        raise ValueError('not an encrypted PSP executable')
    if number not in OLD and number not in NEW:
        raise ValueError('no key for this executable (tag %08X)' % number)
    h = (_old_header if number in OLD else _new_header)(b)
    keys = cbc_decrypt(KIRK1, h[:32])
    size, offset = struct.unpack_from('<II', h, 0x70)
    if cmac(keys[16:], h[0x60:0x90]) != h[32:48]:
        raise ValueError('the key does not open this executable')
    start = 0xD0 + offset
    out = cbc_decrypt(keys[:16], b[start:start + (size + 15 & ~15)])[:size]
    if struct.unpack_from('<H', b, 6)[0] & 1:
        out = zlib.decompressobj(31).decompress(out)
    return out
