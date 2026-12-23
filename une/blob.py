"""Pieces of the files to write.

A disc image has more than one gigabyte, so nothing is joined in memory: a Blob is a list of
(position, bytes or range of an open file) that is copied to disk at the end.
"""

CHUNK = 1 << 22


class Range:
    """Part of an open file. The source only needs slices (mmap, bytes, another Range...)."""

    def __init__(self, source, offset, size):
        self.source, self.offset, self.size = source, offset, size

    def __len__(self):
        return self.size

    def __getitem__(self, k):
        start, stop, _ = k.indices(self.size)
        return self.source[self.offset + start:self.offset + max(start, stop)]


class Blob:
    """Content built from pieces that do not overlap; the holes are zeros."""

    def __init__(self, size=0, pieces=()):
        self.size, self.pieces = size, list(pieces)

    @classmethod
    def of(cls, content):
        return content if isinstance(content, Blob) else cls(len(content), [(0, content)])

    def __len__(self):
        return self.size

    def add(self, at, content):
        if len(content):
            if isinstance(content, Blob):
                self.pieces += [(at + a, c) for a, c in content.pieces]
            else:
                self.pieces.append((at, content))
            self.size = max(self.size, at + len(content))

    def write(self, f, progress=lambda done, total: None):
        """Write everything to a file open for writing."""
        base, at = f.tell(), 0
        for start, content in sorted(self.pieces, key=lambda p: p[0]):
            if start < at:
                raise ValueError('two pieces share the byte 0x%X' % start)
            _zeros(f, start - at)
            for i in range(0, len(content), CHUNK):
                f.write(content[i:i + CHUNK])
                progress(start + i, self.size)
            at = start + len(content)
        _zeros(f, self.size - at)
        assert f.tell() - base == self.size

    def bytes(self):
        out = bytearray(self.size)
        for at, content in self.pieces:
            out[at:at + len(content)] = content[0:len(content)]
        return bytes(out)


def _zeros(f, n):
    while n > 0:
        k = min(n, CHUNK)
        f.write(bytes(k))
        n -= k


def up(n, align):
    return (n + align - 1) // align * align


def place(items, start, align):
    """New positions of consecutive files: [(old position, new size)] sorted by position -> [new position].

    A file only moves when the one before it grew over it, so a small change keeps the rest of the disc equal.
    """
    out, end = [], start
    for old, size in items:
        at = old if old >= end else up(end, align)
        out.append(at)
        end = max(end, at + max(size, 1))
    return out
