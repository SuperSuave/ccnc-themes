#!/usr/bin/env python3
"""Builds a ccNC theme pack into a NEMESIS package and a USB-stick zip. Windows, macOS and Linux; Python 3.8 or newer.

    python tools/mktheme.py packs/<id>

Same result as mktheme.sh. Text files always go in with LF line endings: the head unit's shell can't run CRLF scripts.
Output: dist/ccnc.theme.<id>-<version>-nemesis-package.zip (Package Store) and ...-nemesis.zip (unzip onto a USB stick).
"""
import json, os, subprocess, sys, zipfile

TOOLS = os.path.dirname(os.path.abspath(__file__))
TEXT = ('.sh', '.in', '.json', '.txt', '.md', 'NEMESIS.data')


def read(path):
    with open(path, 'rb') as f:
        b = f.read()
    return b.replace(b'\r\n', b'\n') if path.endswith(TEXT) else b


def write_zip(path, files):
    """files: {name in the zip: bytes}. Fixed dates and Unix modes, so the same theme gives the same zip everywhere."""
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as z:
        for name in sorted(files):
            i = zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0))
            i.create_system = 3
            i.external_attr = (0o100755 if name.endswith('.sh') else 0o100644) << 16
            i.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(i, files[name])


def main():
    if len(sys.argv) != 2:
        sys.exit('usage: python tools/mktheme.py packs/<id>')
    pack = os.path.abspath(sys.argv[1].rstrip('/\\"'))
    if not os.path.isfile(os.path.join(pack, 'theme.json')):
        sys.exit('no theme.json in ' + pack)
    if subprocess.call([sys.executable, '-I', '-X', 'utf8', os.path.join(TOOLS, 'validate.py'), pack]):
        sys.exit(1)
    with open(os.path.join(pack, 'theme.json'), encoding='utf-8') as f:
        t = json.load(f)
    field = lambda k: str(t.get(k) or '').replace('"', '').replace('\n', ' ')
    tid, ver, name, author = field('id'), field('version'), field('name'), field('author')
    desc = field('description') or '%s, a ccNC theme by %s' % (name, author)

    data = read(os.path.join(TOOLS, 'nemesis', 'NEMESIS.data.in')).decode('utf-8')
    for k, v in (('@ID@', tid), ('@VERSION@', ver), ('@NAME@', name), ('@AUTHOR@', author), ('@DESC@', desc)):
        data = data.replace(k, v)
    out = {'NEMESIS.data': data.encode('utf-8'), 'files/PACK_ID': tid.encode('ascii')}
    scripts = os.path.join(TOOLS, 'nemesis', 'scripts')
    for f in os.listdir(scripts):
        if f.endswith('.sh'):
            out['scripts/' + f] = read(os.path.join(scripts, f))

    # Only what theme.json references goes in.
    def add(rel):
        out['files/theme/' + rel.replace('\\', '/')] = read(os.path.join(pack, *rel.replace('\\', '/').split('/')))
    add('theme.json')
    for k in ('wallpaper', 'boot_video', 'shutdown_video'):
        if t.get(k):
            add(t[k])
    icons = t.get('icons')
    if icons and os.path.isdir(os.path.join(pack, icons)):
        for f in os.listdir(os.path.join(pack, icons)):
            if f.endswith('.png'):
                add(icons.rstrip('/') + '/' + f)
    for k, v in (t.get('font') or {}).items():
        if k != 'name' and isinstance(v, str) and v.startswith('fonts/'):
            add(v)

    dist = os.path.join(os.path.dirname(TOOLS), 'dist')
    os.makedirs(dist, exist_ok=True)
    base = os.path.join(dist, 'ccnc.theme.%s-%s-nemesis' % (tid, ver))
    write_zip(base + '-package.zip', out)
    with open(base + '-package.zip', 'rb') as f:
        inner = f.read()
    stick = '[nemesis]\nversion=1.0\ntype=install\npath=packages/ccnc.theme.%s.zip\n' % tid
    write_zip(base + '.zip', {'NEMESIS.data': stick.encode('ascii'), 'packages/ccnc.theme.%s.zip' % tid: inner})
    print(base + '-package.zip')
    print(base + '.zip')

    mkpreview = os.path.join(TOOLS, 'mkpreview.py')
    if os.path.isfile(mkpreview):
        if subprocess.call([sys.executable, '-I', '-X', 'utf8', mkpreview, pack]):
            print('Note: preview.png could not be generated on this system.', file=sys.stderr)


if __name__ == '__main__':
    main()