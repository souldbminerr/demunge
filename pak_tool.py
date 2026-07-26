#!/usr/bin/env python3
import argparse, fnmatch, os, struct, sys

ENTRY = 256
NAMELEN = 248


def read_dir(path):
    with open(path, 'rb') as f:
        magic, diroff, dirsize, _pad = struct.unpack('<4sIII', f.read(16))
        if magic != b'PACK':
            raise ValueError(f"{path}: not a PACK file (magic={magic!r})")
        f.seek(diroff)
        blob = f.read(dirsize)
    n = dirsize // ENTRY
    for i in range(n):
        e = blob[i * ENTRY:(i + 1) * ENTRY]
        name = e[:NAMELEN].split(b'\x00', 1)[0].decode('latin1')
        off, size = struct.unpack('<II', e[NAMELEN:ENTRY])
        yield name, off, size


def read_file(pak, offset, size):
    with open(pak, 'rb') as f:
        f.seek(offset)
        return f.read(size)


def _iter_paks(paths):
    for p in paths:
        if os.path.isdir(p):
            yield from sorted(glob_pak(p))
        else:
            yield p


def glob_pak(d):
    import glob
    return glob.glob(os.path.join(d, '*.pak'))


def cmd_list(args):
    total = 0
    for pak in _iter_paks(args.pak):
        ents = list(read_dir(pak))
        if args.filter:
            ents = [e for e in ents if fnmatch.fnmatch(e[0], args.filter)
                    or args.filter.lower() in e[0].lower()]
        if not ents:
            continue
        print(f"# {os.path.basename(pak)}  ({len(ents)} match)")
        for name, off, size in ents:
            print(f"  {size:10d}  {name}")
            total += 1
    print(f"# {total} entries")


def cmd_extract(args):
    outdir = args.output or 'extracted'
    n = 0
    for pak in _iter_paks(args.pak):
        for name, off, size in read_dir(pak):
            if args.filter and not (fnmatch.fnmatch(name, args.filter)
                                    or args.filter.lower() in name.lower()):
                continue
            data = read_file(pak, off, size)
            if args.flat:
                rel = name.replace('/', '~').replace('\\', '~')
            else:
                rel = name.replace('\\', '/')
            dst = os.path.join(outdir, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(dst, 'wb') as f:
                f.write(data)
            n += 1
            if args.verbose:
                print(f"  {size:10d}  {dst}")
    print(f"# extracted {n} file(s) to {outdir}")


def cmd_search(args):
    for pak in _iter_paks(args.pak):
        try:
            ents = read_dir(pak)
        except ValueError:
            continue
        for name, off, size in ents:
            if all(t.lower() in name.lower() for t in args.terms):
                print(f"{os.path.basename(pak):28s} {size:10d}  {name}")


def main(argv=None):
    ap = argparse.ArgumentParser(prog='pak_tool',
                                 description='List/extract .pak archives.')
    sub = ap.add_subparsers(dest='cmd', required=True)

    pl = sub.add_parser('list', help='list entries')
    pl.add_argument('pak', nargs='+', help='.pak file(s) or a directory of paks')
    pl.add_argument('-f', '--filter', help='glob or substring on entry name')
    pl.set_defaults(func=cmd_list)

    pe = sub.add_parser('extract', help='extract files')
    pe.add_argument('pak', nargs='+', help='.pak file(s) or a directory of paks')
    pe.add_argument('-f', '--filter', help='glob or substring on entry name')
    pe.add_argument('-o', '--output', help='output directory (default: ./extracted)')
    pe.add_argument('--flat', action='store_true', help='flatten paths (~-separated)')
    pe.add_argument('-v', '--verbose', action='store_true')
    pe.set_defaults(func=cmd_extract)

    ps = sub.add_parser('search', help='search names across paks (AND of terms)')
    ps.add_argument('pak', nargs='+', help='.pak file(s) or a directory of paks')
    ps.add_argument('-t', '--terms', nargs='+', required=True, help='substring terms (all must match)')
    ps.set_defaults(func=cmd_search)

    args = ap.parse_args(argv)
    args.func(args)


if __name__ == '__main__':
    main()
