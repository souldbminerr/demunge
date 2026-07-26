#!/usr/bin/env python3
import argparse, glob, os, struct, sys

BLOCK = 34 # atlas tile size (32 content + 1px border)
CELL = 32 # placed content size

def lz4_decompress(src, si, src_end, out_size):
    out = bytearray()
    while True:
        tok = src[si]; si += 1
        lit = tok >> 4
        if lit == 15:
            while True:
                b = src[si]; si += 1; lit += b
                if b != 0xff:
                    break
        out += src[si:si + lit]; si += lit
        if len(out) >= out_size:
            return bytes(out), si
        off = src[si] | (src[si + 1] << 8); si += 2
        m = tok & 0xf
        if m == 15:
            while True:
                b = src[si]; si += 1; m += b
                if b != 0xff:
                    break
        m += 4
        start = len(out) - off
        for k in range(m):
            out.append(out[start + k])
        if len(out) >= out_size:
            return bytes(out), si


def _u32(d, o):
    return struct.unpack_from('<I', d, o)[0], o + 4


def parse(path):
    d = open(path, 'rb').read()
    o = 0
    ver, o = _u32(d, o)
    if ver != 24:
        raise ValueError(f"{path}: bad version {ver} (expected 24)")
    flags = d[o:o + 10]; o += 10
    chash = d[o:o + 8]; o += 8
    _, o = _u32(d, o)
    itype = d[o]; o += 1
    nlen, o = _u32(d, o)
    name = d[o:o + nlen]; o += nlen
    common = [_u32(d, o + 4 * i)[0] for i in range(8)]; o += 32
    realW, realH = common[0], common[1]
    atlasW, atlasH = common[6], common[7]
    if itype not in (3, 6):
        raise ValueError(f"{path}: image type {itype} not supported "
                         "(only sparse block types 3/6)")

    base = o

    def try_layout(nf):
        p = base + 4 * nf
        cell_count, p = _u32(d, p)
        if not (0 < cell_count <= (1 << 20)):
            return None
        nb = (cell_count + 7) // 8
        bm = d[p:p + nb]; p += nb
        if p + 4 > len(d):
            return None
        nseg, p = _u32(d, p)
        if not (0 < nseg <= 64):
            return None
        segs = []
        for _ in range(nseg):
            if p + 4 > len(d):
                return None
            slen, p = _u32(d, p)
            if slen < 8 or p + slen > len(d):
                return None
            seg = d[p:p + slen]; p += slen
            orig, comp = struct.unpack_from('<II', seg, 0)
            if not (0 < orig <= (64 << 20) and 0 < comp <= slen):
                return None
            segs.append((seg, orig, comp))
        if p != len(d):
            return None
        return nf, cell_count, bm, segs

    layout = None
    for nf in range(0, 12):
        layout = try_layout(nf)
        if layout:
            break
    if not layout:
        raise ValueError(f"{path}: could not sync container layout")
    nfields, cell_count, bm, rawsegs = layout
    fields = [_u32(d, base + 4 * i)[0] for i in range(nfields)]

    segs = [lz4_decompress(seg, 8, 8 + comp, orig)[0] for seg, orig, comp in rawsegs]

    grid = None
    for i in range(len(fields) - 1):
        if fields[i] * fields[i + 1] == cell_count and fields[i] > 1:
            grid = (fields[i], fields[i + 1])
            break
    if grid is None:
        for c in range(int(cell_count ** 0.5), 0, -1):
            if cell_count % c == 0:
                grid = (c, cell_count // c); break

    return dict(path=path, name=bytes(name), itype=itype, flags=bytes(flags),
                hash=bytes(chash), realW=realW, realH=realH,
                atlasW=atlasW, atlasH=atlasH, cellCount=cell_count,
                bitmask=bm, fields=fields, segs=segs,
                gridCols=grid[0], gridRows=grid[1])


def _falsecolor_lut(atlas):
    import colorsys
    import numpy as np
    lut = np.zeros((256, 3), np.uint8)
    for j, v in enumerate(np.unique(atlas[..., 0])):
        lut[v] = tuple(int(x * 255) for x in
                       colorsys.hsv_to_rgb((j * 0.618) % 1, 0.62, 0.95))
    return lut


def decode(meta, palette=None):
    import numpy as np
    if isinstance(meta, str):
        meta = parse(meta)
    atlasW, atlasH = meta['atlasW'], meta['atlasH']
    atlas = np.frombuffer(meta['segs'][0], np.uint8).reshape(atlasH, atlasW, 4)
    atlas_cols = atlasW // BLOCK
    cols, rows = meta['gridCols'], meta['gridRows']
    bits = [(meta['bitmask'][i >> 3] >> (i & 7)) & 1 for i in range(meta['cellCount'])]
    lut = np.asarray(palette, np.uint8) if palette is not None else _falsecolor_lut(atlas)
    if len(lut) < 256:
        lut = np.vstack([lut, np.zeros((256 - len(lut), 3), np.uint8)])

    out = np.zeros((rows * CELL, cols * CELL, 4), np.uint8)
    bi = 0
    for cell in range(meta['cellCount']):
        if not bits[cell]:
            continue
        r, c = divmod(cell, cols)
        ar, ac = divmod(bi, atlas_cols); bi += 1
        blk = atlas[ar * BLOCK + 1: ar * BLOCK + 1 + CELL,
                    ac * BLOCK + 1: ac * BLOCK + 1 + CELL]
        R, G, B = blk[..., 0], blk[..., 1], blk[..., 2].astype(np.int32)
        alpha = np.clip(B * 2, 0, 255).astype(np.uint8)
        alpha[(R == 0) & (G == 255)] = 0
        out[r * CELL:r * CELL + CELL, c * CELL:c * CELL + CELL] = \
            np.dstack([lut[R], alpha])
    return out


def _iter_inputs(paths):
    for p in paths:
        if os.path.isdir(p):
            yield from sorted(glob.glob(os.path.join(p, '**', '*.munged'), recursive=True))
        elif any(ch in p for ch in '*?['):
            yield from sorted(glob.glob(p, recursive=True))
        else:
            yield p


def _load_palette(path):
    import numpy as np
    if path.endswith('.npy'):
        pal = np.load(path)
    else:
        raw = np.frombuffer(open(path, 'rb').read(), np.uint8)
        if raw.size % 4 == 0:
            pal = raw.reshape(-1, 4)[:, :3]
        else:
            pal = raw.reshape(-1, 3)
    return pal.astype(np.uint8)


def cmd_info(args):
    for p in _iter_inputs(args.input):
        try:
            m = parse(p)
        except Exception as e:
            print(f"{p}: ERROR {e}"); continue
        print(f"{os.path.basename(p)}")
        print(f"  name       {m['name'].decode('latin1')}")
        print(f"  type       {m['itype']}   hash {m['hash'].decode('latin1')}")
        print(f"  realSize   {m['realW']}x{m['realH']}   atlas {m['atlasW']}x{m['atlasH']}")
        print(f"  grid       {m['gridCols']}x{m['gridRows']}  ({m['cellCount']} cells, "
              f"{sum(bin(b).count('1') for b in m['bitmask'])} occupied)")
        print(f"  fields     {m['fields']}")
        print(f"  segments   {len(m['segs'])}  ({', '.join(str(len(s)) for s in m['segs'])} bytes)")


def cmd_decode(args):
    import numpy as np
    from PIL import Image
    palette = _load_palette(args.palette) if args.palette else None
    inputs = list(_iter_inputs(args.input))
    multi = len(inputs) > 1 or (args.output and os.path.isdir(args.output))
    for p in inputs:
        try:
            img = decode(parse(p), palette=palette)
        except Exception as e:
            print(f"{p}: ERROR {e}"); continue
        if args.scale != 1:
            img = np.repeat(np.repeat(img, args.scale, 0), args.scale, 1)
        if multi:
            outdir = args.output or os.path.dirname(p) or '.'
            os.makedirs(outdir, exist_ok=True)
            outp = os.path.join(outdir, os.path.splitext(os.path.basename(p))[0] + '.png')
        else:
            outp = args.output or (os.path.splitext(p)[0] + '.png')
        Image.fromarray(img, 'RGBA').save(outp)
        print(f"{os.path.basename(p)} -> {outp}  ({img.shape[1]}x{img.shape[0]}"
              f"{', true-color' if palette is not None else ', false-color'})")


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog='demunge',
        description='Decode .munged sprites.')
    sub = ap.add_subparsers(dest='cmd', required=True)

    pi = sub.add_parser('info', help='print container/metadata for input(s)')
    pi.add_argument('input', nargs='+', help='.munged file(s), glob, or directory')
    pi.set_defaults(func=cmd_info)

    pd = sub.add_parser('decode', help='decode to PNG')
    pd.add_argument('input', nargs='+', help='.munged file(s), glob, or directory')
    pd.add_argument('-o', '--output', help='output PNG (single) or directory (batch)')
    pd.add_argument('-p', '--palette', help='palette file (.npy or raw RGB/RGBA) for true color')
    pd.add_argument('-s', '--scale', type=int, default=1, help='integer upscale factor')
    pd.set_defaults(func=cmd_decode)

    args = ap.parse_args(argv)
    args.func(args)


if __name__ == '__main__':
    main()
