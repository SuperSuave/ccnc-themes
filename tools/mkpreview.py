#!/usr/bin/env python3
"""Generates 1920x720 preview.png images for ccNC theme packs. Windows, macOS and Linux; Python 3.8 or newer.

    python tools/mkpreview.py packs/<id> [packs/<id2> ...]
    python tools/mkpreview.py --all [--skip-existing | -y]

Uses rsvg-convert or headless Edge/Chrome/Chromium. Leaves no temporary SVG/HTML files behind.
"""
import argparse, base64, html, json, mimetypes, os, pathlib, shutil, subprocess, sys, tempfile

TOOLS = os.path.dirname(os.path.abspath(__file__))
PACKS_DIR = os.path.join(os.path.dirname(TOOLS), 'packs')
DEFAULT_ICONS_DIR = os.path.join(TOOLS, 'default-icons')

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

FONT_FORMATS = {
    '.ttf': ('font/ttf', 'truetype'),
    '.otf': ('font/otf', 'opentype'),
}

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


def build_font_css(pack, t):
    """Build inline @font-face rules for .ttf/.otf files in theme.json using ccNC weight fallbacks."""
    font_cfg = t.get('font')
    fallback_stack = '"Segoe UI","Inter",Arial,sans-serif'
    if not isinstance(font_cfg, dict):
        return '', fallback_stack, False

    def load_font(key):
        val = font_cfg.get(key)
        if not isinstance(val, str):
            return None
        ext = os.path.splitext(val)[1].lower()
        if ext not in FONT_FORMATS:
            return None
        path = os.path.join(pack, *val.replace('\\', '/').split('/'))
        if not os.path.isfile(path):
            return None
        mime, fmt = FONT_FORMATS[ext]
        with open(path, 'rb') as f:
            b64 = base64.b64encode(f.read()).decode('ascii')
        return mime, fmt, b64

    reg = load_font('regular')
    semi = load_font('semibold')
    bold = load_font('bold')
    if not (reg or semi or bold):
        return '', fallback_stack, False

    # Mirror ccNC fallback order: semibold <-> bold -> regular
    resolved = (
        (400, reg or semi or bold),
        (600, semi or bold or reg),
        (700, bold or semi or reg),
    )

    rules = [
        '@font-face{font-family:"PackFont";font-weight:%d;font-style:normal;'
        'src:url("data:%s;base64,%s") format("%s");}'
        % (weight, mime, b64, fmt)
        for weight, (mime, fmt, b64) in resolved
    ]
    return ''.join(rules), '"PackFont",' + fallback_stack, True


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
    """Build the 1920x720 preview SVG markup in memory. Returns (svg_str, has_custom_font)."""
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

    font_css, font_stack, has_custom_font = build_font_css(pack, t)

    title = t.get('name') or t.get('id') or 'Theme'
    brands = t.get('brands') or t.get('brand') or []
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

    icons_dir = os.path.join(pack, t['icons']) if t.get('icons') else None
    cards = []
    for idx, (label, fname) in enumerate(PREVIEW_CARDS):
        x, y = 120 + idx * 208, 330
        icon_uri = data_uri(os.path.join(icons_dir, fname)) if icons_dir else None
        if not icon_uri:
            icon_uri = data_uri(os.path.join(DEFAULT_ICONS_DIR, fname))
        icon_el = (
            '<image href="%s" xlink:href="%s" x="%d" y="%d" width="118" height="118" '
            'style="image-rendering:high-quality" preserveAspectRatio="xMidYMid meet"/>'
            % (icon_uri, icon_uri, x + 36, y + 24)
            if icon_uri else
            '<circle cx="%d" cy="%d" r="36" fill="none" stroke="%s" stroke-width="3"/>'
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
        '<style>%stext{font-family:%s;}</style>'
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
        % (font_css, font_stack, defs_block, bg_el, text_fg, html.escape(title), subtext,
           html.escape(meta), accent, pill_fg, ''.join(cards), track_bg, accent, accent)
    )
    return svg.encode('ascii', 'xmlcharrefreplace').decode('ascii'), has_custom_font


def render_preview(pack, rsvg, browser):
    """Render packs/<id>/preview.png using rsvg-convert or headless Edge/Chrome/Chromium."""
    theme_json = os.path.join(pack, 'theme.json')
    if not os.path.isfile(theme_json):
        print('skip (no theme.json): ' + pack, file=sys.stderr)
        return None
    with open(theme_json, encoding='utf-8') as f:
        t = json.load(f)

    png_path = os.path.join(pack, 'preview.png')
    svg, has_custom_font = build_preview_svg(pack, t)

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_png = os.path.join(tmp_dir, 'preview.png')

        def run_rsvg():
            if not rsvg:
                return False
            svg_path = os.path.join(tmp_dir, 'preview.svg')
            with open(svg_path, 'w', encoding='utf-8', newline='\n') as f:
                f.write(svg)
            subprocess.run(
                [rsvg, '-w', '1920', '-h', '720', svg_path, '-o', tmp_png],
                check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            return os.path.isfile(tmp_png) and os.path.getsize(tmp_png) > 0

        def run_browser():
            if not browser:
                return False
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
            return os.path.isfile(tmp_png) and os.path.getsize(tmp_png) > 0

        if has_custom_font:
            if not browser and rsvg:
                print('Note: rendering without Chrome/Edge; bundled font may fall back to system font.', file=sys.stderr)
            backends = (run_browser, run_rsvg)
        else:
            backends = (run_rsvg, run_browser)

        for render_fn in backends:
            if render_fn():
                shutil.copyfile(tmp_png, png_path)
                return png_path

    return None


def main():
    parser = argparse.ArgumentParser(description='Generate 1920x720 preview.png files for ccNC theme packs.')
    parser.add_argument('packs', nargs='*', help='Theme pack directories (e.g. packs/bricks-ev6)')
    parser.add_argument('--all', action='store_true', help='Generate previews for all packs under packs/')
    parser.add_argument('--skip-existing', action='store_true', help='Skip packs that already have a preview.png')
    parser.add_argument('-y', '--yes', action='store_true', help='Overwrite existing preview.png without prompting')
    args = parser.parse_args()

    targets = [os.path.abspath(p.rstrip('/\\"')) for p in args.packs]
    if args.all:
        if not os.path.isdir(PACKS_DIR):
            sys.exit('packs directory not found: ' + PACKS_DIR)
        for entry in sorted(os.listdir(PACKS_DIR)):
            full = os.path.join(PACKS_DIR, entry)
            if os.path.isfile(os.path.join(full, 'theme.json')) and full not in targets:
                targets.append(full)

    if not targets:
        parser.error('pass one or more pack directories, or use --all')

    rsvg = shutil.which('rsvg-convert')
    browser = find_browser()
    if not rsvg and not browser:
        sys.exit('preview.png could not be generated on this system (requires rsvg-convert or Chrome/Edge).')

    failed = 0
    for pack in targets:
        png_path = os.path.join(pack, 'preview.png')
        if os.path.isfile(png_path):
            if args.skip_existing:
                continue
            if not args.yes:
                label = os.path.basename(pack) + '/preview.png'
                try:
                    print('%s already exists. Overwrite? [y/N]: ' % label, end='', flush=True)
                    ans = input().strip().lower()
                except EOFError:
                    print('skipping %s (non-interactive; pass -y to overwrite)' % label, file=sys.stderr)
                    continue
                if ans not in ('y', 'yes'):
                    continue

        out = render_preview(pack, rsvg, browser)
        if out:
            print(out)
        else:
            print('failed to generate preview: ' + pack, file=sys.stderr)
            failed += 1

    if failed:
        sys.exit(1)


if __name__ == '__main__':
    main()