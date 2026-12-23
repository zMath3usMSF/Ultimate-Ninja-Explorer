"""GZLIST.TXT and BINLIST.TXT: the lists with the sizes of the packed files, that the PS2 games read when they start.

    #       name            offset          size            gzip      Ultimate Ninja 1: the only index of DATA.BIN
    #       name            size            gzip                      Ultimate Ninja 5: sizes, to reserve the memory
    #       name            num                                       Ultimate Ninja 5: files of each folder

"gzip" is the size after the decompression. Only the numbers change, the text around them stays equal.
"""
import re

NAMES = 'GZLIST.TXT', 'BINLIST.TXT'
_ROW = re.compile(r'^(\s+)(\S+)(\s+)((?:0x[0-9a-fA-F]+|\d+)(?:\s+(?:0x[0-9a-fA-F]+|\d+))*)(\s*)$')


class Row:
    __slots__ = 'line', 'name', 'values', 'section', 'columns'

    def __init__(self, line, name, values, section, columns):
        self.line, self.name, self.values, self.section, self.columns = line, name, values, section, columns

    def get(self, column):
        return self.values[self.columns.index(column)] if column in self.columns else None


class FileList:
    def __init__(self, data):
        self.text = data.decode('cp932')
        self.lines = self.text.splitlines(keepends=True)
        self.rows, self.bins, columns, section = [], [], [], ''
        for i, line in enumerate(self.lines):
            words = line.split()
            if line.startswith('#'):
                columns = words[2:] if words[0] == '#' else words[1:]
                section = ''
            elif words and not line.startswith('\t\t') and len(words) == 2 and line[0] in '\t ':
                section = words[0].lower()  # "data.bin 0x0"
                self.bins.append(section)
            else:
                m = _ROW.match(line)
                if m and columns:
                    values = [int(v, 0) for v in m[4].split()]
                    if len(values) == len(columns):
                        self.rows.append(Row(i, m[2].replace('\\', '/').lower(), values, section, columns))
        self.files = {r.name: r for r in self.rows if 'gzip' in r.columns}
        self.folders = {r.name.strip('/'): r for r in self.rows if 'num' in r.columns}

    def data(self):
        return ''.join(self.lines).encode('cp932')

    def _write(self, row):
        m = _ROW.match(self.lines[row.line])
        old, values = m[4], iter(row.values)

        def number(v):
            n = next(values)
            return '0x%0*x' % (len(v[0]) - 2, n) if v[0].startswith('0x') else '%d' % n
        self.lines[row.line] = m[1] + m[2] + m[3] + re.sub(r'\S+', number, old) + m[5]

    def set(self, name, **values):
        """Change the numbers of a file. False if it is not in the list."""
        row = self.files.get(name.replace('\\', '/').lower())
        if row is None:
            return False
        for k, v in values.items():
            if k in row.columns:
                row.values[row.columns.index(k)] = v
        self._write(row)
        return True

    def _count(self, folder, change):
        row = self.folders.get(folder.lower() or 'root')
        if row:
            row.values[0] += change
            self._write(row)

    def add(self, name, size, gzip):
        """New file, next to the other ones of its folder."""
        name = name.replace('\\', '/').lower()
        folder = name.rpartition('/')[0]
        self._count(folder, 1)
        same = [r for r in self.files.values() if r.name.rpartition('/')[0] == folder]
        if not same or not name.endswith('.ccs'):
            return  # the list only has the .ccs files
        after = max((r for r in same if r.name < name), key=lambda r: r.name, default=None)
        model = after or same[0]
        old = self.lines[model.line]
        m = _ROW.match(old)
        text = name.replace('/', '\\')
        line = '%s%-*s\t%s%s' % (m[1], len(m[2] + m[3].rstrip('\t')), text, re.sub(r'\S+', lambda v: v[0], m[4]), m[5])
        self.lines.insert(model.line + (after is not None), line)
        self._again()
        self.set(name, size=size, gzip=gzip)

    def remove(self, name):
        name = name.replace('\\', '/').lower()
        self._count(name.rpartition('/')[0], -1)
        row = self.files.get(name)
        if row:
            del self.lines[row.line]
            self._again()

    def _again(self):
        self.__init__(self.data())
