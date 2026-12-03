#!/usr/bin/env python3
"""Builds a ccNC theme pack into a NEMESIS package and a USB-stick zip. Windows, macOS and Linux; Python 3.8 or newer.

    python tools/mktheme.py [--force-preview] packs/<id>

Same result as mktheme.sh. Text files always go in with LF line endings: the head unit's shell can't run CRLF scripts.
Output: dist/ccnc.theme.<id>-<version>-nemesis-package.zip (Package Store) and ...-nemesis.zip (unzip onto a USB stick).
"""
import argparse, base64, html, json, mimetypes, os, pathlib, shutil, subprocess, sys, tempfile, zipfile

TOOLS = os.path.dirname(os.path.abspath(__file__))
TEXT = ('.sh', '.in', '.json', '.txt', '.md', 'NEMESIS.data')

PREVIEW_CARDS = (
    ('Phone', 'phone.png'),
    ('Navigation', 'navi.png'),
    ('Media', 'media.png'),
    ('Climate', 'climate.png'),
    ('EV', 'ev.png'),
    ('Weather', 'weather.png'),
    ('Wi-Fi', 'set_wifi.png'),
    ('Setup', 'setup.png'),
)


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


def parse_argb(val, fallback=(255, 255, 255, 1.0)):
    """Parse #rrggbb or #aarrggbb (alpha-first) into an (r, g, b, a) tuple."""
    if not isinstance(val, str) or not val.startswith('#'):
        return fallback
    h = val.lstrip('#')
    if len(h) == 6:
        return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), 1.0)
    if len(h) == 8:
        return (int(h[2:4], 16), int(h[4:6], 16), int(h[6:8], 16), int(h[0:2], 16) / 255.0)
    return fallback


def rgba_css(rgba, alpha_override=None):
    r, g, b, a = rgba
    if alpha_override is not None:
        a = alpha_override
    return 'rgba(%d,%d,%d,%.3f)' % (r, g, b, a)


def contrast_text(rgba, light_fg='#ffffff', dark_fg='#090c18'):
    r, g, b, _ = rgba
    lum = (0.299 * r + 0.587 * g + 0.114 * b) / 255.0
    return dark_fg if lum > 0.6 else light_fg


def data_uri(path):
    if not os.path.isfile(path):
        return None
    mime = mimetypes.guess_type(path)[0] or 'application/octet-stream'
    with open(path, 'rb') as f:
        return 'data:%s;base64,%s' % (mime, base64.b64encode(f.read()).decode('ascii'))


def find_browser():
    """Locate Edge, Chrome, or Chromium across Windows, macOS, and Linux."""
    candidates = [
        'msedge', 'google-chrome', 'chromium', 'chromium-browser',
        r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',
        r'C:\Program Files\Microsoft\Edge\Application\msedge.exe',
        r'C:\Program Files\Google\Chrome\Application\chrome.exe',
        '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
        '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
    ]
    for c in candidates:
        found = shutil.which(c) or (c if os.path.isfile(c) else None)
        if found:
            return found
    return None


def build_preview_svg(pack, t):
    """Build the 1920x720 preview SVG markup in memory."""
    is_light = bool(t.get('light'))
    colors = t.get('colors') or {}

    accent_rgba = parse_argb(colors.get('accent'), (72, 209, 232, 1.0))
    subtext_rgba = parse_argb(colors.get('subtext'), (40, 50, 65, 0.85) if is_light else (196, 203, 224, 0.92))
    card_rgba = parse_argb(colors.get('card'), (255, 255, 255, 0.72) if is_light else (22, 29, 54, 0.55))

    accent = rgba_css(accent_rgba)
    pill_fg = contrast_text(accent_rgba)
    text_fg = '#111827' if is_light else '#ffffff'
    subtext = rgba_css(subtext_rgba)
    card_fill = rgba_css(card_rgba)
    card_border = rgba_css(subtext_rgba, 0.22)
    track_bg = rgba_css(subtext_rgba, 0.80)

    title = t.get('name') or t.get('id') or 'Theme'
    brands = t.get('brands') or []
    brands_str = ' + '.join(brands) if isinstance(brands, list) else str(brands)
    mode = 'light' if is_light else 'dark'
    meta = ' - '.join(p for p in (mode, brands_str, t.get('description')) if p)

    defs = []
    bg_uri = data_uri(os.path.join(pack, t['wallpaper'])) if t.get('wallpaper') else None
    if bg_uri:
        bg_el = (
            '<image href="%s" xlink:href="%s" width="1920" height="720" preserveAspectRatio="xMidYMid slice"/>'
            % (bg_uri, bg_uri)
        )
    else:
        bg_stops = colors.get('background') or ['#090C18', '#1B2242']
        step = 100.0 / max(1, len(bg_stops) - 1)
        stops_svg = ''.join(
            '<stop offset="%.1f%%" stop-color="%s"/>' % (i * step, rgba_css(parse_argb(c)))
            for i, c in enumerate(bg_stops)
        )
        defs.append('<linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">%s</linearGradient>' % stops_svg)
        bg_el = '<rect width="1920" height="720" fill="url(#bg)"/>'
        for idx, (gk, cx, cy) in enumerate((('glow1', '25%', '20%'), ('glow2', '78%', '75%')), 1):
            if colors.get(gk):
                gc = parse_argb(colors[gk])
                defs.append(
                    '<radialGradient id="g%d" cx="%s" cy="%s" r="45%%">'
                    '<stop offset="0%%" stop-color="%s"/>'
                    '<stop offset="100%%" stop-color="%s"/>'
                    '</radialGradient>' % (idx, cx, cy, rgba_css(gc), rgba_css(gc, 0.0))
                )
                bg_el += '<rect width="1920" height="720" fill="url(#g%d)"/>' % idx

    icons_dir = os.path.join(pack, t.get('icons') or 'icons')
    cards = []
    for idx, (label, fname) in enumerate(PREVIEW_CARDS):
        x, y = 120 + idx * 208, 330
        icon_uri = data_uri(os.path.join(icons_dir, fname))
        icon_el = (
            '<image href="%s" xlink:href="%s" x="%d" y="%d" width="118" height="118" preserveAspectRatio="xMidYMid meet"/>'
            % (icon_uri, icon_uri, x + 36, y + 24)
            if icon_uri else
            '<circle cx="%d" cy="%d" r="30" fill="none" stroke="%s" stroke-width="3"/>'
            % (x + 95, y + 83, accent)
        )
        cards.append(
            '<rect x="%d" y="%d" width="190" height="210" rx="22" fill="%s" stroke="%s" stroke-width="2"/>'
            '%s'
            '<text x="%d" y="%d" dy="0.35em" text-anchor="middle" '
            'font-size="23" font-weight="700" fill="%s">%s</text>'
            % (x, y, card_fill, card_border, icon_el, x + 95, y + 176, text_fg, html.escape(label))
        )

    defs_block = '<defs>%s</defs>' % ''.join(defs) if defs else ''
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
        'width="1920" height="720" viewBox="0 0 1920 720">'
        '<style>text{font-family:"Segoe UI","Inter",Arial,sans-serif;}</style>'
        '%s%s'
        '<text x="120" y="192" font-size="64" font-weight="600" fill="%s">%s</text>'
        '<text x="120" y="238" font-size="24" font-weight="700" fill="%s">%s</text>'
        '<rect x="1560" y="118" width="240" height="60" rx="30" fill="%s"/>'
        '<text x="1680" y="148" dy="0.35em" text-anchor="middle" '
        'font-size="24" font-weight="700" fill="%s">Accent</text>'
        '%s'
        '<rect x="120" y="597" width="1600" height="14" rx="7" fill="%s"/>'
        '<rect x="120" y="597" width="976" height="14" rx="7" fill="%s"/>'
        '<circle cx="1096" cy="604" r="15" fill="%s"/>'
        '</svg>'
        % (defs_block, bg_el, text_fg, html.escape(title), subtext, html.escape(meta),
           accent, pill_fg, ''.join(cards), track_bg, accent, accent)
    )
    return svg.encode('ascii', 'xmlcharrefreplace').decode('ascii')


def generate_preview(pack, t):
    """Render preview.png via rsvg-convert or headless Chromium/Edge/Chrome, leaving no SVG behind."""
    png_path = os.path.join(pack, 'preview.png')
    svg = build_preview_svg(pack, t)

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_png = os.path.join(tmp_dir, 'preview.png')

        # 1. Try rsvg-convert
        rsvg = shutil.which('rsvg-convert')
        if rsvg:
            svg_path = os.path.join(tmp_dir, 'preview.svg')
            with open(svg_path, 'w', encoding='utf-8', newline='\n') as f:
                f.write(svg)
            subprocess.run(
                [rsvg, '-w', '1920', '-h', '720', svg_path, '-o', tmp_png],
                check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            if os.path.isfile(tmp_png) and os.path.getsize(tmp_png) > 0:
                shutil.copyfile(tmp_png, png_path)
                return png_path

        # 2. Fall back to headless Edge / Chrome / Chromium
        browser = find_browser()
        if browser:
            html_path = os.path.join(tmp_dir, 'preview.html')
            with open(html_path, 'w', encoding='utf-8', newline='\n') as f:
                f.write('<!doctype html><meta charset="utf-8"><body style="margin:0;overflow:hidden">%s</body>' % svg)
            subprocess.run(
                [
                    browser, '--headless', '--disable-gpu', '--hide-scrollbars',
                    '--window-size=1920,720', '--force-device-scale-factor=1',
                    '--screenshot=' + tmp_png, pathlib.Path(html_path).as_uri(),
                ],
                check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            if os.path.isfile(tmp_png) and os.path.getsize(tmp_png) > 0:
                shutil.copyfile(tmp_png, png_path)
                return png_path

    return None


def main():
    parser = argparse.ArgumentParser(
        description='Build a ccNC theme pack into a NEMESIS package and USB-stick zip.'
    )
    parser.add_argument('pack', help='Path to theme pack directory (e.g. packs/<id>)')
    parser.add_argument(
        '--force-preview',
        action='store_true',
        help='Regenerate preview.png even if one already exists',
    )
    args = parser.parse_args()

    pack = os.path.abspath(args.pack.rstrip('/\\"'))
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

    preview_path = os.path.join(pack, 'preview.png')
    should_build_preview = True
    if os.path.isfile(preview_path):
        if sys.stdin.isatty():
            ans = input('preview.png already exists. Overwrite? [y/N]: ').strip().lower()
            should_build_preview = ans in ('y', 'yes')
        else:
            should_build_preview = False

    if should_build_preview:
        preview = generate_preview(pack, t)
        if preview:
            print(preview)
        else:
            print('Note: preview.png could not be generated on this system (requires rsvg-convert or Chrome/Edge).', file=sys.stderr)


if __name__ == '__main__':
    main()