#!/usr/bin/env python3
"""Finds and repairs armor meshes whose _0 (thin) and _1 (heavy) files do not match.

For an actor whose weight is between 0 and 100 the game blends the two files. Read from SkyrimSE.exe 1.6.1170
(RVA E256C0 and E24EF0): it pairs the pieces by position in the file and the vertices by number, and never checks that the
other piece is as large. A smaller piece on the other side is read past its end: wrong shapes, or a crash (SkyrimSE.exe+E2514D).
Extra pieces at the end of one file are ignored and do no harm. Only SE-format (stream 100) skinned meshes are looked at.

  python3 meshpairs.py check  <folder>
  python3 meshpairs.py repair <structure.nif> <shape.nif> <output.nif>

repair keeps everything of <structure.nif> (pieces, vertex count, triangles, bone weights, textures) and takes position,
normal and tangent of each vertex from the matching vertex of <shape.nif>: the one at the same texture point, nearest in space.
"""
import math
import os
import struct
import sys

SHAPES = ('BSTriShape', 'BSDynamicTriShape', 'BSSubIndexTriShape')


class Nif:
    def __init__(self, path):
        d = self.d = open(path, 'rb').read()
        o = d.index(b'\n') + 1 + 5
        _, count, self.stream = struct.unpack_from('<III', d, o); o += 12
        for _ in range(3):
            o += 1 + d[o]
        n, = struct.unpack_from('<H', d, o); o += 2
        types = []
        for _ in range(n):
            l, = struct.unpack_from('<I', d, o); types.append(d[o + 4:o + 4 + l].decode('latin1')); o += 4 + l
        self.types = [types[i & 0x7fff] for i in struct.unpack_from('<%dH' % count, d, o)]; o += 2 * count
        self.sizes = struct.unpack_from('<%dI' % count, d, o); o += 4 * count
        n, _ = struct.unpack_from('<II', d, o); o += 8
        self.strings = []
        for _ in range(n):
            l, = struct.unpack_from('<I', d, o); self.strings.append(d[o + 4:o + 4 + l].decode('latin1')); o += 4 + l
        o += 4 + 4 * struct.unpack_from('<I', d, o)[0]
        self.offsets = []
        for s in self.sizes:
            self.offsets.append(o); o += s
        self.shapes = self._shapes() if self.stream == 100 and count else []

    def _object(self, block):  # name, offset after the NiAVObject part
        o = self.offsets[block]
        name, extra = struct.unpack_from('<iI', self.d, o)
        return (self.strings[name] if 0 <= name < len(self.strings) else ''), o + 8 + 4 * extra + 4 + 4 + 12 + 36 + 4 + 4

    def _shapes(self):
        """the root's children in order; None for a child that is not a skinned shape"""
        if 'Node' not in self.types[0]:
            return []
        _, o = self._object(0)
        n, = struct.unpack_from('<I', self.d, o)
        out = []
        for child in struct.unpack_from('<%di' % n, self.d, o + 4):
            shape = None
            if child >= 0 and self.types[child] in SHAPES:
                name, q = self._object(child)
                skin, = struct.unpack_from('<i', self.d, q + 16)
                desc, = struct.unpack_from('<Q', self.d, q + 28)
                part = struct.unpack_from('<i', self.d, self.offsets[skin] + 4)[0] if skin >= 0 else -1
                if part >= 0:
                    parts, size, stride = struct.unpack_from('<III', self.d, self.offsets[part])
                    if stride:
                        shape = dict(name=name, desc=desc, data=self.offsets[part] + 20, size=size, stride=stride,
                                     count=size // stride, maps=self._maps(part, parts, size))
            out.append(shape)
        return out

    def _maps(self, block, parts, size):
        d, o, out = self.d, self.offsets[block] + 20 + size, []
        for _ in range(parts):
            nv, nt, nb, ns, nw = struct.unpack_from('<5H', d, o); o += 10 + 2 * nb
            has = d[o]; o += 1
            out.append(struct.unpack_from('<%dH' % nv, d, o) if has else ()); o += 2 * nv if has else 0
            o += 1 + (4 * nv * nw if d[o] else 0)
            strips = struct.unpack_from('<%dH' % ns, d, o); o += 2 * ns
            o += 1 + ((2 * sum(strips) if ns else 6 * nt) if d[o] else 0)
            o += 1 + (nv * nw if d[o] else 0)
            o += 2 + 8 + 6 * nt
        if o != self.offsets[block] + self.sizes[block]:
            raise ValueError('skin partition not understood')
        return out

    def vertices(self, s):
        return [(struct.unpack_from('<3f', self.d, s['data'] + i * s['stride']),
                 struct.unpack_from('<2e', self.d, s['data'] + i * s['stride'] + 16)) for i in range(s['count'])]


def problem(a, b):
    """the same walk as the game, a blended with b; None when nothing is read out of bounds"""
    for x, y in zip(a.shapes, b.shapes):
        if not x or not y:
            continue  # the game skips a pair when either side has no skin
        for p, q in zip(x['maps'], y['maps']):
            if len(q) < len(p) or any(i * x['stride'] + 16 > y['size'] for i in q[:len(p)]):
                return '"%s" (%d vertices) is paired with "%s" (%d vertices)' % (x['name'], x['count'], y['name'], y['count'])
    return None


def check(folder):
    pairs = bad = 0
    for dp, _, files in os.walk(folder):
        names = {f.lower(): f for f in files}
        for low, f in sorted(names.items()):
            other = names.get(low[:-5] + '1.nif') if low.endswith('_0.nif') else None
            if not other:
                continue
            try:
                a, b = Nif(os.path.join(dp, f)), Nif(os.path.join(dp, other))
                found = problem(a, b) or problem(b, a)
            except (ValueError, struct.error, IndexError) as e:
                print('SKIPPED', os.path.relpath(os.path.join(dp, f), folder), e)
                continue
            pairs += 1
            if found:
                bad += 1
                print('BAD', os.path.relpath(os.path.join(dp, f), folder), '-', found)
    print('%d pairs checked, %d bad' % (pairs, bad))
    return bad


def repair(structure, shape, output):
    a, b = Nif(structure), Nif(shape)
    d = bytearray(a.d)
    for s, t in zip(a.shapes, b.shapes):
        if not s and not t:
            continue
        if not s or not t or s['name'] != t['name'] or s['desc'] != t['desc']:
            raise SystemExit('The two files do not have the same pieces in the same order: nothing written')
        p, q = a.vertices(s), b.vertices(t)
        same = len(p) == len(q) and all(math.dist(x[1], y[1]) < 0.003 for x, y in zip(p, q))
        worst = 0.0
        for i, (pos, uv) in enumerate(p):
            j = i if same else min(range(len(q)), key=lambda k: 1000 * math.dist(uv, q[k][1]) + math.dist(pos, q[k][0]))
            worst = max(worst, math.dist(uv, q[j][1]))
            to, frm = s['data'] + i * s['stride'], t['data'] + j * t['stride']
            d[to:to + 16] = b.d[frm:frm + 16]             # position, bitangent x
            d[to + 20:to + 28] = b.d[frm + 20:frm + 28]   # normal, tangent
        if worst > 0.01:
            raise SystemExit('"%s" has no matching texture point for every vertex (off by %.3f): nothing written' % (s['name'], worst))
    with open(output, 'wb') as f:
        f.write(d)
    print('written', output)


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == 'check':
        sys.exit(1 if check(sys.argv[2]) else 0)
    elif len(sys.argv) == 5 and sys.argv[1] == 'repair':
        repair(*sys.argv[2:])
    else:
        print(__doc__)
