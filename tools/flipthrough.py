#!/usr/bin/env python3
"""Build the flip-through: every minifigure, one photo per frame, no transitions.

Needs Pillow and ffmpeg. The deck order is read off index.html with Playwright
so the video matches the ladder the site actually draws, rather than a second
copy of the sorting rules that could drift from it.

    python3 tools/flipthrough.py                 # all of them, 100 per file
    python3 tools/flipthrough.py --chunk 200 --hold 0.2

Writes video/ , which is not tracked - the files are large and rebuildable.
"""
import argparse, json, os, shutil, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
W, H = 1080, 1920
TARGET = W / H

# Not people. The animals come off their tag and their job title; these four are
# a monument, a television set and two parasites that clip onto a head. The
# Statue of Liberty stays - her card says she is a walking person, not a statue -
# and so do the Missile, the Current and the Vessel, which are robots and bodies.
NOT_PEOPLE = {"the-mini-statue", "the-television",
              "the-brain-parasites", "the-friendly-alien-sucker"}
ANIMAL_ROLES = {"Horse", "Beast", "Bear", "Dog", "Shark", "Dinosaur", "Ape", "Cat",
                "Frog", "Spider", "Rat", "Crab", "Jellyfish", "Snake", "Bird",
                "Scorpion", "Ant", "Fish", "Camel", "Tauntaun", "Duck",
                "Alligator", "Squid", "Dragon", "Hedgehog", "Monkey", "Wolf",
                "Parrot", "Owl"}

# How far down each deck to go before switching sides. Best of the good, best of
# the bad, then wider and wider until both run out.
CUTS = [10, 50, 100, 200, 400, None]

ORDER_JS = r"""
const { chromium } = require('/opt/node22/lib/node_modules/playwright');
(async () => {
  const b = await chromium.launch();
  const p = await b.newPage({ viewport: { width: 1400, height: 1000 } });
  await p.goto('file://' + process.argv[2] + '/index.html', { waitUntil: 'networkidle' });
  const out = {};
  for (const side of ['good', 'bad']) {
    await p.evaluate(s => document.querySelector(`#sides button[data-side="${s}"]`)?.click(), side);
    await p.waitForTimeout(1200);
    out[side] = await p.evaluate(s =>
      [...document.getElementById('grid-' + s).querySelectorAll('button.card')].map(c => c.dataset.id), side);
  }
  await b.close();
  process.stdout.write(JSON.stringify(out));
})();
"""

DATA_JS = r"""
const fs = require('fs');
global.window = {};
eval(fs.readFileSync(process.argv[2] + '/data/collection.js', 'utf8'));
eval(fs.readFileSync(process.argv[2] + '/data/wide.js', 'utf8'));
const C = (typeof COLLECTION !== 'undefined') ? COLLECTION : window.COLLECTION;
const W = (typeof WIDE !== 'undefined') ? WIDE : window.WIDE;
process.stdout.write(JSON.stringify({ figures: C.map(f => ({
  id: f.id, name: f.name, faction: f.faction, role: f.role || '',
  tags: f.tags || [],
  images: (f.images || []).map(i => typeof i === 'string' ? i : i.src).filter(Boolean),
})), wide: W }));
"""


def node(src, *args):
    with tempfile.NamedTemporaryFile('w', suffix='.js', delete=False) as fh:
        fh.write(src)
        path = fh.name
    try:
        return json.loads(subprocess.run(['node', path, *args], cwd=ROOT,
                                         capture_output=True, text=True, check=True).stdout)
    finally:
        os.unlink(path)


def is_person(f):
    return (f['id'] not in NOT_PEOPLE
            and 'animal' not in f['tags']
            and f['role'] not in ANIMAL_ROLES)


def sequence(figs, decks, wide):
    by = {f['id']: f for f in figs}
    good = [by[i] for i in decks['good'] if i in by and is_person(by[i])]
    bad = [by[i] for i in decks['bad'] if i in by and is_person(by[i])]
    seq, gp, bp = [], 0, 0
    for cut in CUTS:
        g_end = len(good) if cut is None else min(cut, len(good))
        b_end = len(bad) if cut is None else min(cut, len(bad))
        seq += good[gp:g_end] + bad[bp:b_end]
        gp, bp = g_end, b_end
    # the portrait if there is one, otherwise whatever the card leads with
    for f in seq:
        f['src'] = next((s for s in f['images'] if s not in wide), f['images'][0])
    return seq


def render(seq, outdir):
    from PIL import Image
    fitted = []
    for n, f in enumerate(seq):
        im = Image.open(os.path.join(ROOT, f['src'])).convert('RGB')
        w, h = im.size
        if abs(w / h - TARGET) / TARGET <= 0.15:
            # the house format, give or take - fill the frame
            if w / h > TARGET:
                nw = round(h * TARGET)
                im = im.crop(((w - nw) // 2, 0, (w - nw) // 2 + nw, h))
            else:
                nh = round(w / TARGET)
                im = im.crop((0, (h - nh) // 2, w, (h - nh) // 2 + nh))
            im = im.resize((W, H), Image.LANCZOS)
        else:
            # a group shot or an old landscape photo. Cropping these to 9:16
            # cuts most of the figures out, so fit the whole picture instead.
            sc = min(W / w, H / h)
            r = im.resize((max(1, int(w * sc)), max(1, int(h * sc))), Image.LANCZOS)
            im = Image.new('RGB', (W, H), (0, 0, 0))
            im.paste(r, ((W - r.size[0]) // 2, (H - r.size[1]) // 2))
            fitted.append(f['id'])
        im.save(os.path.join(outdir, '%05d.jpg' % n), 'JPEG', quality=86, optimize=True)
    return fitted


def encode(seq, frames, outdir, chunk, hold, fps, crf):
    os.makedirs(outdir, exist_ok=True)
    total, made, i, part = len(seq), [], 0, 1
    while i < total:
        n = min(chunk, total - i)
        name = 'lego-%02d-figures-%03d-%03d.mp4' % (part, i + 1, i + n)
        dst = os.path.join(outdir, name)
        subprocess.run([
            'ffmpeg', '-v', 'error', '-y',
            '-framerate', '%g' % (1 / hold), '-start_number', str(i),
            '-i', os.path.join(frames, '%05d.jpg'),
            '-c:v', 'libx264', '-preset', 'slow', '-crf', str(crf),
            '-pix_fmt', 'yuv420p', '-vf', 'fps=%d' % fps,
            # -frames:v counts frames AFTER the fps filter, so scale it up or
            # each file silently holds a third of the figures it claims to.
            '-frames:v', str(n * fps // int(1 / hold)),
            '-g', str(fps * 2), '-movflags', '+faststart', dst], check=True)
        made.append((name, i, i + n))
        i += n
        part += 1
    return made


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--chunk', type=int, default=100, help='figures per file')
    ap.add_argument('--hold', type=float, default=0.1, help='seconds per photo')
    ap.add_argument('--fps', type=int, default=30, help='output frame rate')
    ap.add_argument('--crf', type=int, default=19, help='x264 quality, lower is better')
    ap.add_argument('--limit', type=int, default=0, help='stop after N figures (for a test run)')
    ap.add_argument('--out', default=os.path.join(ROOT, 'video'))
    a = ap.parse_args()

    if not shutil.which('ffmpeg'):
        sys.exit('ffmpeg not found')

    data = node(DATA_JS, ROOT)
    decks = node(ORDER_JS, ROOT)
    seq = sequence(data['figures'], decks, set(data['wide']))
    if a.limit:
        seq = seq[:a.limit]
    print('%d figures (%d good, %d bad), %d left out as not people'
          % (len(seq), sum(f['faction'] == 'good' for f in seq),
             sum(f['faction'] == 'bad' for f in seq),
             len(data['figures']) - len(seq) if not a.limit else 0))

    frames = tempfile.mkdtemp(prefix='flipthrough-')
    try:
        fitted = render(seq, frames)
        if fitted:
            print('%d photos letterboxed rather than cropped: %s'
                  % (len(fitted), ', '.join(fitted)))
        made = encode(seq, frames, a.out, a.chunk, a.hold, a.fps, a.crf)
    finally:
        shutil.rmtree(frames, ignore_errors=True)

    lines = ['Lego collection flip-through',
             '%d minifigures, %gs each, %dx%d, no audio, no transitions.' % (len(seq), a.hold, W, H),
             'Order: best of the good, best of the bad, then wider each pass.', '']
    for name, lo, hi in made:
        g = sum(f['faction'] == 'good' for f in seq[lo:hi])
        lines += [name,
                  '    starts: %s (%s)' % (seq[lo]['name'], seq[lo]['faction']),
                  '    ends:   %s (%s)' % (seq[hi - 1]['name'], seq[hi - 1]['faction']),
                  '    %d good / %d bad' % (g, hi - lo - g), '']
    open(os.path.join(a.out, 'CONTENTS.txt'), 'w').write('\n'.join(lines))
    for name, lo, hi in made:
        print('  %s  %.1f MB' % (name, os.path.getsize(os.path.join(a.out, name)) / 1048576))


if __name__ == '__main__':
    main()
