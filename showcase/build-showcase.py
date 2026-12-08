#!/usr/bin/env python3
"""Build the AI Solution Showcase: one offline folder that presents the kit first, then the tax and
weather use cases, with a landing page in the style of a product portal, and three ways to carry it:

    python3 showcase/build-showcase.py --kit . --weather ../weather-ai --vendor ../vendor --out dist

writes dist/<name>/ (open index.html, or serve the folder), dist/<name>.zip, dist/<name>.sh (a
self-extracting shell script for Linux and macOS: `sh -x dist/<name>.sh`) and dist/<name>.exe (a
Windows launcher that extracts beside the user's profile and opens Chrome).

Nothing in the folder needs a network: fonts are local, the two CDN scripts the source pages used
(reveal.js for the kit's slide show, marked for the weather gallery) are vendored, and the gallery's
two fetch() calls are replaced by embedded copies so the page works from a file:// URL. Links that
only exist online (shared pages on claude.ai, the GitHub repositories) are listed as such.

The landing page is rendered from showcase/showcase.json. Edit the JSON, not the HTML.
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import shutil
import stat
import struct
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

E = html.escape
HERE = Path(__file__).resolve().parent

FONT_LINK_RE = re.compile(r'<link[^>]*href="https://fonts\.googleapis\.com/[^"]*"[^>]*>\s*')
PRECONNECT_RE = re.compile(r'<link[^>]*rel="preconnect"[^>]*href="https://fonts\.(?:googleapis|gstatic)\.com"[^>]*>\s*')
RESOURCE_RE = re.compile(r'<(?:script|link|img|iframe|source|video|audio)\b[^>]*?(?:src|href)="(https?://[^"]+)"', re.I)


# --------------------------------------------------------------------------- helpers

def run(cmd: list[str], cwd: Path | None = None) -> None:
    print('  $', ' '.join(str(c) for c in cmd))
    subprocess.run([str(c) for c in cmd], cwd=cwd, check=True)


def copy_tree(src: Path, dst: Path, ignore_names: tuple[str, ...] = ('.git', 'node_modules', '__pycache__', '.DS_Store')) -> None:
    shutil.copytree(src, dst, dirs_exist_ok=True, ignore=shutil.ignore_patterns(*ignore_names))


def gem_bin(name: str) -> str:
    """asciidoctor from the PATH, else from the user gem dir."""
    found = shutil.which(name)
    if found:
        return found
    try:
        user_dir = subprocess.run(['ruby', '-e', 'puts Gem.user_dir'], capture_output=True, text=True, check=True).stdout.strip()
        cand = Path(user_dir) / 'bin' / name
        if cand.exists():
            return str(cand)
    except Exception:
        pass
    raise SystemExit(f'{name} not found; install it with: gem install --user-install {name}')


def rel_fonts(html_path: Path, root: Path) -> str:
    depth = len(html_path.relative_to(root).parts) - 1
    return '../' * depth + 'fonts/fonts.css'


IMPORT_RE = re.compile(r'@import\s+(?:url\()?["\']?https://fonts\.googleapis\.com/[^"\')\s;]*["\']?\)?\s*;\s*')


def localise_fonts(root: Path) -> int:
    """Point every page at the bundled fonts instead of Google Fonts: the <link> the kit's pages carry, and the
    @import the Marp export and asciidoctor's default stylesheet carry inside <style>."""
    n = 0
    for p in root.rglob('*.html'):
        s = p.read_text(encoding='utf-8', errors='surrogateescape')
        if 'fonts.googleapis.com' not in s:
            continue
        local = f'<link rel="stylesheet" href="{rel_fonts(p, root)}">'
        s2 = PRECONNECT_RE.sub('', s)
        s2 = FONT_LINK_RE.sub(local + '\n', s2)
        s2, imports = IMPORT_RE.subn('', s2)
        if imports and local not in s2:
            m = re.search(r'<head[^>]*>', s2)
            s2 = s2[:m.end()] + '\n' + local + s2[m.end():] if m else local + '\n' + s2
        if 'name="generator" content="Asciidoctor' in s2 and 'showcase-fonts' not in s2:
            # asciidoctor's default stylesheet asks for Noto Serif and Open Sans; the bundle carries the Red Hat faces,
            # so the override goes after that stylesheet, at the end of <head>
            s2 = s2.replace('</head>', '<style id="showcase-fonts">body,p,li,td,th,dd,dt{font-family:"Red Hat Text",system-ui,sans-serif}'
                            'h1,h2,h3,h4,h5,h6,#toctitle,.sidebarblock>.content>.title{font-family:"Red Hat Display","Red Hat Text",sans-serif}'
                            'code,pre,kbd{font-family:"Red Hat Mono",ui-monospace,monospace}</style>\n</head>', 1)
        if s2 != s:
            p.write_text(s2, encoding='utf-8', errors='surrogateescape')
            n += 1
    return n


# --------------------------------------------------------------------------- staging

def stage_fonts(weather: Path, out: Path) -> None:
    src = weather / 'demo' / 'fonts'
    dst = out / 'fonts'
    dst.mkdir(parents=True, exist_ok=True)
    for f in src.iterdir():
        if f.suffix in ('.woff2', '.css', '.txt'):
            shutil.copy2(f, dst / f.name)


def stage_kit(kit: Path, vendor: Path, out: Path) -> dict:
    """The same files the kit's Pages workflow publishes, plus the labs so they can be run from the folder."""
    k = out / 'kit'
    k.mkdir(parents=True, exist_ok=True)
    asciidoctor = gem_bin('asciidoctor')
    (k / 'docs').mkdir(exist_ok=True)
    run([asciidoctor, '--failure-level', 'WARN', '-a', 'attribute-missing=warn', '-D', k / 'docs', '-o', 'index.html', kit / 'docs' / 'index.adoc'])
    copy_tree(kit / 'docs' / 'images', k / 'docs' / 'images')
    slides = kit / 'slides'
    shutil.copy2(slides / 'deck.html', k / 'index.html')
    for name in ('deck.html', 'presenter-notes.html', 'adventure.html', 'how-it-was-built.html', 'how-it-was-built-talk.html', 'how-it-was-built-essay.html'):
        shutil.copy2(slides / name, k / name)
    if (slides / 'assets').exists():
        copy_tree(slides / 'assets', k / 'assets')
    if (slides / 'exports').exists():
        copy_tree(slides / 'exports', k / 'exports')
    # the reveal.js slide show against a local reveal.js, without the icon font and the highlighter the CDN served
    revealjs = gem_bin('asciidoctor-revealjs')
    run([revealjs, '-a', 'revealjsdir=reveal.js', '-a', 'icons!', '-a', 'source-highlighter!', '-D', k, '-o', 'slides.html', slides / 'slides.adoc'])
    rv = vendor / 'reveal'
    if not rv.exists():
        raise SystemExit(f'vendor/reveal missing (npm pack reveal.js@4.6.1 and unpack it to {rv})')
    copy_tree(rv / 'dist', k / 'reveal.js' / 'dist')
    plug = k / 'reveal.js' / 'dist' / 'plugin'
    plug.mkdir(exist_ok=True)
    for name in ('zoom', 'notes'):
        shutil.copy2(rv / 'plugin' / name / f'{name}.js', plug / f'{name}.js')
    # the printable book: asciidoctor-pdf when it is installed, else the catalogue's two PDF links go to the published site
    pdf_name = 'redhat-ai-tax-administration.pdf'
    try:
        run([gem_bin('asciidoctor-pdf'), '-D', k, '-o', pdf_name, kit / 'docs' / 'index.adoc'])
    except SystemExit:
        adv = k / 'adventure.html'
        t = adv.read_text(encoding='utf-8')
        t, n = re.subn(r'href="\./' + re.escape(pdf_name) + '"', 'href="https://nommsweymx.github.io/redhat-ai-tax-labs/' + pdf_name + '" target="_blank" rel="noopener"', t)
        adv.write_text(t, encoding='utf-8')
        print(f'  (no asciidoctor-pdf: {n} catalogue links to the PDF now point at the published site)')
    # the labs, their shared runtime and the readme, so `bash kit/labs/labNN-*/run.sh` works from the folder
    copy_tree(kit / 'labs', k / 'labs')
    (k / 'bin').mkdir(exist_ok=True)
    for name in ('lib.sh', 'run-all-labs.sh'):
        if (kit / 'bin' / name).exists():
            shutil.copy2(kit / 'bin' / name, k / 'bin' / name)
    for name in ('README.adoc', 'LICENSE'):
        if (kit / name).exists():
            shutil.copy2(kit / name, k / name)
    run([asciidoctor, '-a', 'toc=macro', '-a', 'icons!', '-D', k, '-o', 'readme.html', kit / 'README.adoc'])
    return {'docs': 'kit/docs/index.html', 'deck': 'kit/index.html'}


def stage_weather(weather: Path, vendor: Path, out: Path) -> None:
    w = out / 'weather'
    w.mkdir(parents=True, exist_ok=True)
    for name in ('index.html', 'landing.html', 'showcase.html', 'README.md', 'requirements.txt', 'Containerfile'):
        if (weather / name).exists():
            shutil.copy2(weather / name, w / name)
    skip = ('.git', 'node_modules', '__pycache__', '.DS_Store', 'wind.png', 'demo-scorecard.png')  # the two images nothing in the bundle shows
    for d in ('presentation', 'demo', 'docs', 'labs', 'tools', 'pipeline', 'deploy', 'notebooks'):
        if (weather / d).exists():
            copy_tree(weather / d, w / d, skip)
    # the gallery: vendored marked, and its two fetch() calls replaced by embedded copies
    gal = w / 'index.html'
    s = gal.read_text(encoding='utf-8')
    (w / 'vendor').mkdir(exist_ok=True)
    marked = vendor / 'marked' / 'marked.min.js'
    if not marked.exists():
        raise SystemExit(f'vendor/marked/marked.min.js missing (npm pack marked@12.0.2 and unpack it under {vendor})')
    shutil.copy2(marked, w / 'vendor' / 'marked.min.js')
    s, n1 = re.subn(r'<script src="https://cdnjs\.cloudflare\.com/ajax/libs/marked/[^"]+"', '<script src="vendor/marked.min.js"', s)
    deck_md = (weather / 'presentation' / 'deck.md').read_text(encoding='utf-8')
    session = (weather / 'presentation' / 'assets' / 'laptop-session.json').read_text(encoding='utf-8')
    embed = ('<script type="text/plain" id="embedded-deck-md">' + deck_md.replace('</script', '<\\/script') + '</script>\n'
             '<script type="application/json" id="embedded-laptop-session">' + session.replace('</script', '<\\/script') + '</script>\n')
    old_deck = "try{const r=await fetch('presentation/deck.md');if(!r.ok)throw new Error(r.status);let md=await r.text();"
    new_deck = "try{let md=document.getElementById('embedded-deck-md').textContent;"
    old_sess = "try{const r=await fetch('presentation/assets/laptop-session.json');const d=await r.json();mountTerm(root,d,{});}"
    new_sess = "try{const d=JSON.parse(document.getElementById('embedded-laptop-session').textContent);mountTerm(root,d,{});}"
    n2 = s.count(old_deck)
    n3 = s.count(old_sess)
    if n1 != 1 or n2 != 1 or n3 != 1:
        raise SystemExit(f'the gallery page changed shape (marked {n1}, deck fetch {n2}, session fetch {n3}); update stage_weather')
    s = s.replace(old_deck, new_deck).replace(old_sess, new_sess)
    s = s.replace('</body>', embed + '</body>', 1) if '</body>' in s else s + embed
    gal.write_text(s, encoding='utf-8')


# --------------------------------------------------------------------------- the landing page

ICONS = {
    'deck': '<rect x="3" y="5" width="18" height="12" rx="2"/><path d="M8 21h8M12 17v4"/>',
    'console': '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M7 9l3 3-3 3M12 15h5"/>',
    'book': '<path d="M4 4h7a3 3 0 0 1 3 3v13a2 2 0 0 0-2-2H4zM20 4h-7a3 3 0 0 0-3 3v13a2 2 0 0 1 2-2h8z"/>',
    'compass': '<circle cx="12" cy="12" r="9"/><path d="M15.5 8.5l-2 5-5 2 2-5z"/>',
    'lab': '<path d="M9 3h6M10 3v6l-5 9a2 2 0 0 0 2 3h10a2 2 0 0 0 2-3l-5-9V3"/><path d="M7.5 15h9"/>',
    'talk': '<path d="M4 5h16v10H9l-5 4z"/><path d="M8 9h8M8 12h5"/>',
    'note': '<path d="M6 3h9l5 5v13H6z"/><path d="M15 3v5h5M9 13h6M9 17h6"/>',
    'cards': '<rect x="3" y="4" width="8" height="7" rx="1.5"/><rect x="13" y="4" width="8" height="7" rx="1.5"/><rect x="3" y="13" width="8" height="7" rx="1.5"/><rect x="13" y="13" width="8" height="7" rx="1.5"/>',
    'demo': '<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M10 8l5 2-5 2zM3 20h18"/>',
    'video': '<rect x="3" y="6" width="13" height="12" rx="2"/><path d="M16 10l5-3v10l-5-3z"/>',
    'code': '<path d="M8 8l-4 4 4 4M16 8l4 4-4 4M14 5l-4 14"/>',
    'data': '<ellipse cx="12" cy="6" rx="8" ry="3"/><path d="M4 6v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/>',
    'pdf': '<path d="M6 3h9l5 5v13H6z"/><path d="M15 3v5h5M9 17h2a2 2 0 0 0 0-4H9v6"/>',
    'map': '<path d="M3 6l6-2 6 2 6-2v14l-6 2-6-2-6 2z"/><path d="M9 4v14M15 6v14"/>',
    'chart': '<path d="M4 20V4M4 20h16"/><path d="M8 16v-5M12 16V8M16 16v-3"/>',
    'gear': '<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M5 5l2 2M17 17l2 2M5 19l2-2M17 7l2-2"/>',
    'shield': '<path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z"/><path d="M9 12l2 2 4-4"/>',
    'globe': '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18"/>',
    'archive': '<rect x="3" y="4" width="18" height="5" rx="1"/><path d="M5 9v10a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V9M10 13h4"/>',
    'ladder': '<path d="M7 3v18M17 3v18M7 7h10M7 12h10M7 17h10"/>',
    'storm': '<path d="M7 16a4 4 0 0 1-.5-8 6 6 0 0 1 11.3 1.5A3.5 3.5 0 0 1 17 16z"/><path d="M12 16l-2 4h4l-2 4"/>',
}


def icon(name: str) -> str:
    d = ICONS.get(name) or ICONS['note']
    return f'<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{d}</svg>'


BADGE_COLOURS = {'IRS': ('#1F5F3F', '#E3F2EA'), 'NOAA': ('#1F4E79', '#E4EFF5'), 'FIN': ('#8A5A00', '#FAF1DC'), 'LE': ('#1B3A5C', '#E4EBF3'),
                 'JUS': ('#5B2E91', '#EEE7F7'), 'CIV': ('#286C88', '#E4EFF5'), 'NAPS': ('#CC0000', '#FBEAE8'), 'KIT': ('#CC0000', '#FBEAE8')}


def badge(code: str, name: str, size: int = 64) -> str:
    """A typographic agency mark: a placeholder for the approved logo, never the official seal."""
    fg, bg = BADGE_COLOURS.get(code, ('#3F4B59', '#EAEEF3'))
    fs = 22 if len(code) <= 3 else 16
    return (f'<svg class="badge" viewBox="0 0 64 64" width="{size}" height="{size}" role="img" aria-label="{E(name)} (placeholder mark)">'
            f'<rect x="2" y="2" width="60" height="60" rx="14" fill="{bg}" stroke="{fg}" stroke-width="2"/>'
            f'<text x="32" y="38" text-anchor="middle" font-family="Red Hat Display, Red Hat Text, sans-serif" font-weight="900" font-size="{fs}" fill="{fg}" letter-spacing="-0.5">{E(code)}</text></svg>')


def tile(t: dict) -> str:
    online = t.get('online', False)
    cls = 'tile online' if online else 'tile'
    target = ' target="_blank" rel="noopener"' if online else ''
    meta = ' · '.join(x for x in [t.get('kind', ''), t.get('meta', '')] if x)
    on = '<span class="onl">needs internet</span>' if online else ''
    rung = f'<span class="rung r-{E(t["rung"])}">{E(t["rung"])}</span>' if t.get('rung') else ''
    return (f'<a class="{cls}" href="{E(t["href"])}"{target} data-text="{E((t["title"] + " " + t.get("blurb", "") + " " + meta).lower())}">'
            f'<span class="tile-top">{icon(t.get("icon", "note"))}<span class="kind">{E(t.get("kind", ""))}</span>{on}</span>'
            f'<h3>{E(t["title"])}</h3><p>{E(t.get("blurb", ""))}</p>'
            f'<span class="meta">{E(t.get("meta", ""))}{rung}</span></a>')


def section(sec: dict) -> str:
    head = ''
    if sec.get('badge'):
        head += badge(sec['badge'], sec.get('badge_name', sec['badge']))
    body = ''
    if sec.get('lead'):
        body += f'<p class="lead">{E(sec["lead"])}</p>'
    for note in sec.get('notes', []):
        body += f'<p class="note">{E(note)}</p>'
    tiles = ''.join(tile(t) for t in sec.get('tiles', []))
    subs = ''
    for sub in sec.get('subsections', []):
        subs += (f'<div class="sub"><h3 class="sub-h">{E(sub["title"])}</h3>' + (f'<p class="note">{E(sub["lead"])}</p>' if sub.get('lead') else '')
                 + f'<div class="tiles">{"".join(tile(t) for t in sub.get("tiles", []))}</div></div>')
    return (f'<section class="band" id="{E(sec["id"])}"><div class="wrap"><div class="sec-head">{head}<div>'
            f'<span class="eyebrow">{E(sec.get("eyebrow", ""))}</span><h2>{E(sec["title"])}</h2></div></div>{body}'
            f'<div class="tiles">{tiles}</div>{subs}</div></section>')


def accounts_html(cfg: dict) -> str:
    acc = cfg.get('accounts', {})
    cards = ''
    for a in acc.get('rows', []):
        cards += (f'<article class="acct">{badge(a["badge"], a["name"], 48)}<div><h3>{E(a["name"])}</h3>'
                  f'<p><b>Steering current.</b> {E(a["steering"])}</p><p><b>Tornado.</b> {E(a["tornado"])}</p><p><b>Who decides.</b> {E(a["decides"])}</p></div></article>')
    return (f'<section class="band alt" id="accounts"><div class="wrap"><div class="sec-head">{badge("NAPS", "North America Public Sector")}<div>'
            f'<span class="eyebrow">{E(acc.get("eyebrow", ""))}</span><h2>{E(acc.get("title", ""))}</h2></div></div>'
            f'<p class="lead">{E(acc.get("lead", ""))}</p><div class="accts">{cards}</div>'
            + ''.join(f'<p class="note">{E(n)}</p>' for n in acc.get('notes', [])) + '</div></section>')


def run_html(cfg: dict) -> str:
    r = cfg.get('run', {})
    steps = ''.join(f'<li><b>{E(s["title"])}</b> {E(s["text"])}' + (f' <code>{E(s["code"])}</code>' if s.get('code') else '') + '</li>' for s in r.get('steps', []))
    rules = ''.join(f'<li>{E(x)}</li>' for x in cfg.get('rules', []))
    return (f'<section class="band" id="run"><div class="wrap"><div class="sec-head">{icon("archive")}<div><span class="eyebrow">{E(r.get("eyebrow", ""))}</span><h2>{E(r.get("title", ""))}</h2></div></div>'
            f'<div class="two"><div><p class="lead">{E(r.get("lead", ""))}</p><ol class="steps">{steps}</ol>'
            + ''.join(f'<p class="note">{E(n)}</p>' for n in r.get('notes', []))
            + f'</div><aside class="rules"><span class="eyebrow">{E(cfg.get("rules_heading", "The rules every page keeps"))}</span><ul>{rules}</ul></aside></div></div></section>')


CSS = r"""
:root{--ground:#F3F5F8;--surface:#FFFFFF;--surface-2:#EAEEF3;--border:#D7DEE6;--border-strong:#AEBAC8;--ink:#171E27;--ink-2:#3F4B59;--ink-3:#5A6773;
--accent:#CC0000;--accent-ink:#A30000;--accent-wash:#FBEAE8;--steel:#286C88;--steel-wash:#E4EFF5;--amber:#96620A;--amber-ink:#7F5207;--amber-wash:#FAF1DC;--good:#1E7A55;--good-wash:#E3F2EA;--violet:#5B2E91;--violet-wash:#EEE7F7;--mast:#151515;--shadow:0 1px 2px rgba(23,30,39,.05),0 10px 30px -18px rgba(23,30,39,.35)}
*{box-sizing:border-box;min-width:0}html{scroll-behavior:smooth;scroll-padding-top:112px}@media(prefers-reduced-motion:reduce){html{scroll-behavior:auto}}
body{margin:0;background:var(--ground);color:var(--ink);font:16px/1.55 "Red Hat Text","Segoe UI",system-ui,sans-serif;-webkit-font-smoothing:antialiased}
h1,h2,h3{font-family:"Red Hat Display","Red Hat Text",system-ui,sans-serif;margin:0;line-height:1.1;letter-spacing:-.018em;text-wrap:balance}
p{margin:0}a{color:var(--accent-ink)}code{font-family:"Red Hat Mono",ui-monospace,monospace;font-size:.86em;background:var(--surface-2);padding:1px 6px;border-radius:5px}
.wrap{max-width:1240px;margin:0 auto;padding-left:max(20px,env(safe-area-inset-left,0px));padding-right:max(20px,env(safe-area-inset-right,0px))}
.eyebrow{font-family:"Red Hat Mono",ui-monospace,monospace;font-size:.68rem;font-weight:600;text-transform:uppercase;letter-spacing:.16em;color:var(--ink-3);display:block}
.mast{background:var(--mast);color:#fff;position:sticky;top:0;z-index:5;border-bottom:4px solid var(--accent)}
.mast .wrap{display:flex;align-items:center;gap:18px;min-height:60px;flex-wrap:wrap;padding-block:8px}
.brand{color:#fff;text-decoration:none;font-family:"Red Hat Display",sans-serif;font-weight:900;font-size:1.15rem;display:flex;align-items:center;gap:10px;white-space:nowrap}
.brand i{display:inline-block;width:10px;height:10px;background:var(--accent);border-radius:2px}
.brand span{font-weight:500;color:#d6d6d6;font-family:"Red Hat Text",sans-serif;font-size:.95rem}
.mast nav{display:flex;gap:2px;flex-wrap:wrap;margin-left:auto}
.mast nav a{color:#e6e6e6;text-decoration:none;font-size:.9rem;font-weight:500;padding:8px 12px;border-radius:6px}
.mast nav a:hover{background:#2a2a2a;color:#fff}.mast nav a:focus-visible{outline:2px solid #fff;outline-offset:2px;color:#fff}
.org{font-family:"Red Hat Mono",ui-monospace,monospace;font-size:.74rem;letter-spacing:.1em;text-transform:uppercase;color:#bdbdbd;width:100%}
.hero{background:var(--surface);border-bottom:1px solid var(--border)}
.hero .wrap{display:grid;grid-template-columns:minmax(0,1.15fr) minmax(0,1fr);gap:clamp(24px,4vw,56px);align-items:center;padding-block:clamp(32px,5vw,64px)}
.hero h1{font-size:clamp(2rem,4.6vw,3.4rem);font-weight:900;margin-top:10px;max-width:16ch}
.hero .lead{font-size:clamp(1.05rem,1.5vw,1.22rem);color:var(--ink-2);max-width:60ch;margin-top:14px;line-height:1.55}
.cta{display:flex;gap:10px;flex-wrap:wrap;margin-top:22px}
.btn{font-weight:700;font-size:.95rem;text-decoration:none;border-radius:100px;padding:11px 20px;background:var(--accent);color:#fff;border:1px solid var(--accent)}
.btn.ghost{background:var(--surface);color:var(--accent-ink)}.btn:hover{filter:brightness(.92)}.btn:focus-visible{outline:2px solid var(--ink);outline-offset:2px}
.search{margin-top:22px;display:flex;gap:8px;align-items:center;max-width:520px}
.search input{flex:1;font:inherit;padding:11px 14px;border:1px solid var(--border-strong);border-radius:10px;background:var(--surface);color:var(--ink)}
.search input:focus{outline:2px solid var(--steel);outline-offset:1px}
.search output{font-family:"Red Hat Mono",ui-monospace,monospace;font-size:.7rem;color:var(--ink-3);white-space:nowrap}
.hero-art svg{width:100%;height:auto;display:block}
.band{padding-block:clamp(28px,4vw,52px)}.band.alt{background:var(--surface);border-top:1px solid var(--border);border-bottom:1px solid var(--border)}
.sec-head{display:flex;gap:16px;align-items:center;margin-bottom:14px}
.sec-head .ico{width:44px;height:44px;color:var(--accent);flex:none}
.sec-head h2{font-size:clamp(1.4rem,2.4vw,2rem);font-weight:800}
.lead{font-size:1.06rem;color:var(--ink-2);max-width:72ch;line-height:1.6;margin:0 0 14px}
.note{font-size:.92rem;color:var(--ink-3);max-width:80ch;line-height:1.5;margin:6px 0 0}
.tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:14px;margin-top:18px}
.tile{display:flex;flex-direction:column;gap:8px;background:var(--surface);border:1px solid var(--border);border-radius:14px;padding:16px 16px 14px;text-decoration:none;color:var(--ink);box-shadow:var(--shadow);transition:transform .12s ease,border-color .12s ease;min-height:150px}
.tile:hover{transform:translateY(-2px);border-color:var(--accent)}.tile:focus-visible{outline:2px solid var(--steel);outline-offset:2px;border-color:var(--steel)}
.tile[hidden]{display:none}
.tile-top{display:flex;align-items:center;gap:10px}
.tile .ico{width:30px;height:30px;color:var(--accent);flex:none}
.tile .kind{font-family:"Red Hat Mono",ui-monospace,monospace;font-size:.7rem;letter-spacing:.14em;text-transform:uppercase;color:var(--ink-3);font-weight:700}
.tile h3{font-size:1.05rem;font-weight:800;line-height:1.2}
.tile p{font-size:.9rem;color:var(--ink-2);line-height:1.45;flex:1}
.tile .meta{font-family:"Red Hat Mono",ui-monospace,monospace;font-size:.74rem;color:var(--ink-3);letter-spacing:.04em;display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.tile.online{border-style:dashed}.onl{margin-left:auto;font-family:"Red Hat Mono",ui-monospace,monospace;font-size:.7rem;letter-spacing:.1em;text-transform:uppercase;color:var(--amber);border:1px solid var(--amber);border-radius:100px;padding:1px 8px}
.rung{font-family:"Red Hat Mono",ui-monospace,monospace;font-size:.7rem;font-weight:700;letter-spacing:.1em;text-transform:uppercase;border:1px solid;border-radius:100px;padding:1px 8px}
.r-data{color:var(--accent-ink);border-color:var(--accent);background:var(--accent-wash)}.r-information{color:#C2410C;border-color:#C2410C;background:#FFEDD5}.r-knowledge{color:var(--good);border-color:var(--good);background:var(--good-wash)}.r-judgement{color:var(--violet);border-color:var(--violet);background:var(--violet-wash)}
.sub{margin-top:26px}.sub-h{font-size:1.15rem;font-weight:800;padding-top:16px;border-top:1px solid var(--border)}
.badge{flex:none}
.accts{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:14px;margin-top:16px}
.acct{display:flex;gap:14px;align-items:flex-start;background:var(--ground);border:1px solid var(--border);border-radius:14px;padding:16px}
.acct h3{font-size:1.05rem;font-weight:800;margin-bottom:6px}.acct p{font-size:.9rem;color:var(--ink-2);line-height:1.45;margin:0 0 4px}.acct b{color:var(--ink)}
.two{display:grid;grid-template-columns:minmax(0,1.3fr) minmax(0,1fr);gap:24px;align-items:start}
.steps{margin:0;padding-left:1.3em;display:grid;gap:10px;font-size:.98rem;line-height:1.5}.steps b{color:var(--ink)}
.rules{background:var(--amber-wash);border:1px solid var(--border);border-left:5px solid var(--amber);border-radius:12px;padding:16px 18px}
.rules .eyebrow{color:var(--amber-ink)}
.hero-art .sub{font-size:11.5px}
@media(max-width:640px){.hero-art .sub{display:none}}
.rules ul{margin:8px 0 0;padding-left:1.2em;display:grid;gap:6px;font-size:.92rem;line-height:1.45}
footer{border-top:1px solid var(--border);background:var(--surface)}
footer .wrap{padding-block:22px;display:flex;flex-wrap:wrap;gap:10px 22px;align-items:center;font-size:.86rem;color:var(--ink-2)}
footer a{font-weight:700;text-decoration:none}
@media(max-width:860px){html{scroll-padding-top:16px}.mast{position:static}.hero .wrap{grid-template-columns:1fr}.two{grid-template-columns:1fr}.mast nav{margin-left:0}}
@media(max-width:640px){.tiles{grid-template-columns:1fr}.sec-head{align-items:flex-start}}
"""

HERO_ART = '''<svg viewBox="0 0 640 400" role="img" aria-label="The data-to-judgement ladder beside the two kinds of model: a forecast model that gives a number and a language model that gives language, both feeding a person who decides.">
<rect width="640" height="400" rx="18" fill="var(--surface-2)"/>
<g font-family="Red Hat Text, sans-serif">
<text x="32" y="44" font-size="12" font-weight="700" letter-spacing="2.2" fill="var(--ink-2)">THE LADDER THE KIT TEACHES</text>
<g stroke="var(--border-strong)" stroke-width="2"><line x1="60" y1="70" x2="60" y2="350"/><line x1="244" y1="70" x2="244" y2="350"/></g>
<g stroke-width="2.5">
<line x1="60" y1="330" x2="244" y2="330" stroke="var(--accent)"/><line x1="60" y1="250" x2="244" y2="250" stroke="#C2410C"/><line x1="60" y1="170" x2="244" y2="170" stroke="var(--good)"/><line x1="60" y1="90" x2="244" y2="90" stroke="var(--violet)"/>
</g>
<g font-size="15" font-weight="800"><text x="72" y="321" fill="var(--accent-ink)">DATA</text><text x="72" y="241" fill="#C2410C">INFORMATION</text><text x="72" y="161" fill="var(--good)">KNOWLEDGE</text><text x="72" y="81" fill="var(--violet)">JUDGEMENT</text></g>
<g font-size="11.5" fill="var(--ink-2)" class="sub"><text x="72" y="346">returns, logs, observations</text><text x="72" y="266">a score, a forecast, one case</text><text x="72" y="186">guidance, runbooks, discussions</text><text x="72" y="106">a determination someone signs</text></g>
<g>
<rect x="262" y="92" width="166" height="96" rx="12" fill="var(--surface)" stroke="var(--steel)" stroke-width="2"/>
<text x="345" y="118" text-anchor="middle" font-size="13" font-weight="800" fill="var(--steel)">PREDICTIVE</text>
<text x="345" y="141" text-anchor="middle" font-size="15" font-weight="700" fill="var(--ink)">gives a number</text>
<text x="345" y="162" text-anchor="middle" font-size="11.5" fill="var(--ink-2)" class="sub">a forecast, a risk score</text>
<text x="345" y="178" text-anchor="middle" font-size="11.5" fill="var(--ink-2)" class="sub">scored against what happened</text>
<rect x="262" y="212" width="166" height="96" rx="12" fill="var(--surface)" stroke="var(--violet)" stroke-width="2"/>
<text x="345" y="238" text-anchor="middle" font-size="13" font-weight="800" fill="var(--violet)">GENERATIVE</text>
<text x="345" y="261" text-anchor="middle" font-size="15" font-weight="700" fill="var(--ink)">gives language</text>
<text x="345" y="282" text-anchor="middle" font-size="11.5" fill="var(--ink-2)" class="sub">explains, drafts, routes, cites</text>
<text x="345" y="298" text-anchor="middle" font-size="11.5" fill="var(--ink-2)" class="sub">grounded, metered, audited</text>
<path d="M428 140h30v120h-30" fill="none" stroke="var(--ink-3)" stroke-width="2"/><path d="M458 200h26" stroke="var(--ink-3)" stroke-width="2"/><path d="M482 194l8 6-8 6z" fill="var(--ink-3)"/>
<rect x="492" y="150" width="130" height="100" rx="12" fill="var(--surface)" stroke="var(--accent)" stroke-width="2"/>
<circle cx="557" cy="182" r="13" fill="var(--accent-wash)" stroke="var(--accent)" stroke-width="2"/><path d="M537 224c4-13 36-13 40 0" fill="none" stroke="var(--accent)" stroke-width="2"/>
<text x="557" y="241" text-anchor="middle" font-size="11" font-weight="800" letter-spacing="0" fill="var(--accent-ink)">A PERSON DECIDES</text>
</g>
<text x="320" y="376" text-anchor="middle" font-size="12" fill="var(--ink-2)" class="sub">two kinds of model on one governed platform</text>
<text x="320" y="391" text-anchor="middle" font-size="12" fill="var(--ink-2)" class="sub">automation executes what was decided; it never decides</text>
</g></svg>'''

JS = r"""
(function(){
  var q=document.getElementById('q'), out=document.getElementById('q-out'), tiles=Array.prototype.slice.call(document.querySelectorAll('.tile'));
  function apply(){ var v=(q.value||'').trim().toLowerCase(), n=0; tiles.forEach(function(t){ var hit=!v||t.getAttribute('data-text').indexOf(v)>=0; t.hidden=!hit; if(hit)n++; });
    document.querySelectorAll('.sub').forEach(function(s){ s.hidden=!s.querySelector('.tile:not([hidden])'); });
    out.value = v ? n+' of '+tiles.length+' items' : tiles.length+' items'; }
  if(q){ q.addEventListener('input', apply); apply(); }
  if(location.protocol==='file:'){ var n=document.getElementById('filenote'); if(n) n.hidden=false; }
})();
"""


def render_landing(cfg: dict) -> str:
    nav = ''.join(f'<a href="#{E(s["id"])}">{E(s.get("nav", s["title"]))}</a>' for s in cfg['sections'])
    nav += f'<a href="#accounts">{E(cfg.get("accounts", {}).get("nav", "Other accounts"))}</a><a href="#run">{E(cfg.get("run", {}).get("nav", "Run it"))}</a>'
    hero = cfg['hero']
    btns = ''.join(f'<a class="btn{" ghost" if i else ""}" href="{E(b["href"])}">{E(b["label"])}</a>' for i, b in enumerate(hero.get('buttons', [])))
    secs = ''.join(section(s) for s in cfg['sections'])
    foot = cfg.get('footer', {})
    links = ''.join(f'<a href="{E(l["href"])}"{" target=_blank rel=noopener" if l["href"].startswith("http") else ""}>{E(l["label"])}</a>' for l in foot.get('links', []))
    return f'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>{E(cfg['title'])}</title>
<meta name="description" content="{E(cfg.get('description', ''))}">
<link rel="stylesheet" href="fonts/fonts.css">
<style>{CSS}</style>
</head>
<body>
<header class="mast"><div class="wrap">
  <a class="brand" href="#top"><i></i>{E(cfg.get('brand', 'Red Hat'))} <span>{E(cfg['title'])}</span></a>
  <nav aria-label="Sections">{nav}</nav>
  <span class="org">{E(cfg.get('org_line', ''))}</span>
</div></header>
<main id="top">
<section class="hero"><div class="wrap">
  <div>
    <span class="eyebrow">{E(hero.get('eyebrow', ''))}</span>
    <h1>{E(hero['title'])}</h1>
    <p class="lead">{E(hero['lead'])}</p>
    <div class="cta">{btns}</div>
    <form class="search" role="search" onsubmit="return false"><label for="q" class="eyebrow" style="display:none">Filter</label><input id="q" type="search" placeholder="{E(hero.get('filter_placeholder', 'Filter the catalogue'))}" autocomplete="off"><output id="q-out" for="q"></output></form>
    <p class="note" id="filenote" hidden>{E(cfg.get('file_note', ''))}</p>
  </div>
  <div class="hero-art">{HERO_ART}</div>
</div></section>
{secs}
{accounts_html(cfg)}
{run_html(cfg)}
</main>
<footer><div class="wrap">{links}<span>{E(foot.get('line', ''))}</span></div></footer>
<script>{JS}</script>
</body>
</html>
'''


# --------------------------------------------------------------------------- audit and packaging

def audit_offline(root: Path) -> list[str]:
    """Every page in the folder must load its resources from the folder; return the offenders."""
    bad = []
    for p in root.rglob('*.html'):
        s = p.read_text(encoding='utf-8', errors='surrogateescape')
        for m in RESOURCE_RE.finditer(s):
            bad.append(f'{p.relative_to(root)}: {m.group(1)}')
        if 'fonts.googleapis.com' in s:
            bad.append(f'{p.relative_to(root)}: a Google Fonts reference survived (an @import inside <style>?)')
    return bad


def audit_links(root: Path) -> list[str]:
    """Relative links and sources in every staged page must resolve inside the folder."""
    out = []
    for p in root.rglob('*.html'):
        if p.name.endswith('.tpl.html'):
            continue  # a generator template, not a page
        s = p.read_text(encoding='utf-8', errors='surrogateescape')
        s = re.sub(r'<script\b[^>]*>.*?</script>', '', s, flags=re.S)  # strings inside scripts are not links
        for m in re.finditer(r'\b(?:href|src|poster)="([^"#?]+)[^"]*"', s):
            h = m.group(1)
            if re.match(r'^(?:[a-z]+:|//|data:)', h) or h.startswith('#'):
                continue
            if not (p.parent / h).exists():
                out.append(f'{p.relative_to(root)} -> {h}')
    return sorted(set(out))


def write_start_here(root: Path, cfg: dict) -> None:
    (root / 'START-HERE.txt').write_text(cfg.get('start_here', 'Open index.html in Chrome.') + '\n', encoding='utf-8')
    # a one-double-click opener for a Windows machine that will not run the unsigned .exe
    opener = ('@echo off\r\n'
              'rem Opens the AI Solution Showcase landing page in Chrome, or in the default browser when Chrome is not installed.\r\n'
              'rem Nothing is installed or changed; this only opens index.html from this folder.\r\n'
              'start "" chrome "%~dp0index.html" 2>nul || start "" "%~dp0index.html"\r\n')
    (root / 'Open-in-Chrome.cmd').write_bytes(opener.encode('ascii'))


def make_tgz(root: Path, dst: Path) -> None:
    with tarfile.open(dst, 'w:gz', compresslevel=6) as tf:
        for p in sorted(root.rglob('*')):
            tf.add(p, arcname=str(p.relative_to(root)), recursive=False)


def make_zip(root: Path, dst: Path) -> None:
    with zipfile.ZipFile(dst, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for p in sorted(root.rglob('*')):
            if p.is_file():
                zf.write(p, arcname=str(p.relative_to(root)))


def make_sh(head: Path, tgz: Path, dst: Path, name: str) -> None:
    text = head.read_text(encoding='utf-8')
    if '__PAYLOAD__' not in text or '__PAYLOAD_LINE__' not in text or '__NAME__' not in text:
        raise SystemExit('launcher-head.sh lost its markers')
    if not text.endswith('\n'):
        text += '\n'
    n = text.count('\n') + 1
    text = text.replace('__PAYLOAD_LINE__', str(n)).replace('__NAME__', name)
    with open(dst, 'wb') as f:
        f.write(text.encode('utf-8'))
        f.write(tgz.read_bytes())
    dst.chmod(dst.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def make_exe(launcher: Path, zip_path: Path, dst: Path) -> None:
    payload = zip_path.read_bytes()
    with open(dst, 'wb') as f:
        f.write(launcher.read_bytes())
        f.write(payload)
        f.write(struct.pack('<Q', len(payload)))
        f.write(b'AIASA261')


def build_launcher_exe(src: Path, dst: Path, name: str) -> bool:
    """Cross-compile the Windows launcher: a GUI-subsystem program (no console window) that
    unpacks its payload with zlib, so it needs libz-mingw-w64-dev beside the compiler."""
    cc = shutil.which('x86_64-w64-mingw32-gcc')
    if not cc:
        return False
    try:
        run([cc, '-O2', '-s', '-static', '-mwindows', f'-DNAME="{name}"', '-o', dst, src, '-lz'])
    except subprocess.CalledProcessError:
        print('!! the launcher did not compile (is libz-mingw-w64-dev installed?); falling back to the prebuilt launcher.exe')
        return False
    return True


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--kit', type=Path, default=HERE.parent, help='the kit repository (default: this one)')
    ap.add_argument('--weather', type=Path, required=True, help='the weather-ai repository')
    ap.add_argument('--vendor', type=Path, required=True, help='folder holding reveal/ (reveal.js 4.6.1 npm package) and marked/ (marked 12.0.2 npm package)')
    ap.add_argument('--out', type=Path, default=HERE.parent / 'dist')
    ap.add_argument('--config', type=Path, default=HERE / 'showcase.json')
    ap.add_argument('--name', default=None, help='bundle name (default: the JSON name)')
    ap.add_argument('--no-launchers', action='store_true', help='stage the folder and the zip only')
    a = ap.parse_args()
    cfg = json.loads(a.config.read_text(encoding='utf-8'))
    name = a.name or cfg['name']
    root = a.out / name
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    print('== fonts'); stage_fonts(a.weather, root)
    print('== kit'); stage_kit(a.kit, a.vendor, root)
    print('== weather'); stage_weather(a.weather, a.vendor, root)
    print('== fonts localised in', localise_fonts(root), 'pages')
    print('== landing'); (root / 'index.html').write_text(render_landing(cfg), encoding='utf-8')
    write_start_here(root, cfg)
    # every link on the landing page must exist in the folder (or be an https link flagged online)
    missing = []
    for m in re.finditer(r'href="([^"#][^"]*)"', (root / 'index.html').read_text(encoding='utf-8')):
        h = m.group(1)
        if h.startswith('http'):
            continue
        if not (root / h.split('#')[0]).exists():
            missing.append(h)
    if missing:
        raise SystemExit('landing links to files that are not in the bundle: ' + ', '.join(missing))
    dangling = audit_links(root)
    if dangling:
        print('!! links to files that are not in the folder (the three partner logos are expected):\n   ' + '\n   '.join(dangling))
    bad = audit_offline(root)
    if bad:
        print('!! pages still loading resources from the network:\n   ' + '\n   '.join(bad))
        raise SystemExit(1)
    print('== offline audit: every page loads from the folder')
    files = sum(1 for p in root.rglob('*') if p.is_file())
    size = sum(p.stat().st_size for p in root.rglob('*') if p.is_file())
    print(f'== staged {files} files, {size / 1e6:.1f} MB')
    zip_path = a.out / f'{name}.zip'
    make_zip(root, zip_path)
    print(f'== {zip_path} ({zip_path.stat().st_size / 1e6:.1f} MB)')
    if a.no_launchers:
        return 0
    tgz = a.out / f'{name}.tgz'
    make_tgz(root, tgz)
    make_sh(HERE / 'launcher-head.sh', tgz, a.out / f'{name}.sh', name)
    tgz.unlink()
    print(f'== {a.out / (name + ".sh")}')
    exe_src = HERE / 'launcher.exe'
    built = a.out / 'launcher.exe'
    if build_launcher_exe(HERE / 'launcher.c', built, name):
        exe_src = built
    elif not exe_src.exists() or name != 'ai-asa-bscalio.261210':
        print('!! no mingw compiler, and the prebuilt showcase/launcher.exe is built for the name ai-asa-bscalio.261210; the .exe was not written')
        return 0
    make_exe(exe_src, zip_path, a.out / f'{name}.exe')
    if built.exists():
        built.unlink()
    print(f'== {a.out / (name + ".exe")}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
