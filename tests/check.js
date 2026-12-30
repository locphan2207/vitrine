// Opens every page at desktop and phone size and fails on script errors, missing files,
// broken pictures or sideways scrolling. Also checks what visitors get when a room has too few stories,
// when the chosen door photos are gone, and when there are no stories yet. Run: node tests/check.js [folder for screenshots]
// The page comes from site/, the stories and photos from content/ (or the folder in CONTENT_DIR).
const { chromium } = require('playwright'), http = require('http'), fs = require('fs'), path = require('path');
const ROOT = path.join(__dirname, '..'), SITE = path.join(ROOT, 'site'), OUT = process.argv[2];
const CONTENT = path.resolve(ROOT, process.env.CONTENT_DIR || 'content');
const TYPE = { '.html': 'text/html', '.json': 'application/json', '.jpg': 'image/jpeg' };
const SIZES = [[1280, 800], [390, 844]];
const bad = [];
let items;
try { items = JSON.parse(fs.readFileSync(path.join(CONTENT, 'items.json'))); } catch (e) { console.log(e.message); }
if (!Array.isArray(items) || !items.length) {
  console.log(`FAILED\nNo stories to check: ${CONTENT} needs an items.json with stories, and an img folder with their photos. See "Stories and photos" in AGENTS.md.`);
  process.exit(1);
}
// collect.py saves this in place of a headline we may not copy.
for (const x of items) if (x.title.startsWith('[Write our own')) bad.push(`no headline yet: ${x.id} ${x.url}`);
// Each case is the same page with its own items.json, served under /<case>/.
const cases = { given: { body: JSON.stringify(items) } };
const server = http.createServer((q, r) => {
  const [, name, rest] = q.url.split('?')[0].match(/^\/([^/]*)\/?(.*)$/), c = cases[name];
  if (c && rest === 'items.json') { r.writeHead(c.status || 200, { 'content-type': 'application/json' }); return r.end(c.body); }
  const f = path.join(rest.startsWith('img/') ? CONTENT : SITE, rest || 'index.html');
  fs.readFile(f, (e, d) => {
    if (e) { if (!q.url.includes('favicon')) bad.push('missing ' + q.url); r.writeHead(404); return r.end(); }
    r.setHeader('content-type', TYPE[path.extname(f)] || 'text/plain'); r.end(d);
  });
});
const slug = n => n.toLowerCase().replace(' ', '-');
// Rooms may share a photo only when neither has a spare. `photos` is { room: [ids] }.
const shared = (photos, spare) => Object.entries(photos).flatMap(([n, ids]) => ids.filter(id =>
  Object.entries(photos).some(([m, o]) => m !== n && o.includes(id)) && spare(n, Object.values(photos).flat())).map(id => `${n} repeats ${id}`));

async function checkStories(b, url, name, list, page) {
  const fail = m => bad.push(`${name}: ${m}`);
  const count = n => list.filter(x => x.rooms.includes(n)).length;
  const open = page.rooms.filter(n => count(n) >= page.min), hidden = page.rooms.filter(n => !open.includes(n));
  await Promise.all(SIZES.map(async ([width, height]) => {
    const p = await b.newPage({ viewport: { width, height } }), doors = {}, bigs = {};
    p.on('pageerror', e => fail(`${width} ${e.message}`));
    for (const n of ['home', ...open, ...hidden]) {
      // A new address after # alone doesn't reload the page, so start afresh each time.
      await p.goto('about:blank'); await p.goto(`${url}${name}/#${slug(n)}`);
      await p.waitForSelector('#app a img'); await p.waitForTimeout(name === 'given' ? 400 : 0);
      if (OUT && name === 'given' && !hidden.includes(n)) await p.screenshot({ path: path.join(OUT, `${slug(n)}-${width}.png`) });
      for (let i = 0; !open.includes(n) && i < 50 && await p.locator('.more').first().isVisible().catch(() => false); i++) await p.locator('.more').first().click();
      const s = await p.evaluate(async () => {
        const im = [...document.images], id = i => i.getAttribute('src').replace(/^img\/|(-big)?\.jpg$/g, ''); im.forEach(i => i.loading = 'eager');
        await Promise.all(im.map(i => i.decode().catch(() => 0)));
        const texts = q => [...document.querySelectorAll(q)].map(e => e.firstChild.textContent);
        const f = [...document.querySelectorAll('footer:not([hidden])')];
        return { stories: document.querySelectorAll('#app a[target]').length,
          broken: im.filter(i => !i.naturalWidth).length, sideways: document.documentElement.scrollWidth - innerWidth,
          title: document.title, doors: texts('.d span'), menu: texts('nav[aria-label=Rooms] a'),
          mailto: document.querySelectorAll('a[href^="mailto:"]').length,
          headerSvgs: document.querySelectorAll('.cover svg, nav svg').length,
          footer: f.length === 1 && f[0].offsetHeight > 0 && f[0].querySelectorAll('svg path').length === 3 && f[0].textContent.trim() === 'Vitrine' && !f[0].querySelector('a'),
          links: [...new Set([...document.querySelectorAll('#app a[target]')].map(a => a.getAttribute('href')))],
          cover: [...document.querySelectorAll('.cover img')].map(id), full: [...document.querySelectorAll('.stack img')].map(id) };
      });
      console.log(name, width, slug(n), hidden.includes(n) ? '(hidden, leads home)' : '', JSON.stringify({ stories: s.stories, broken: s.broken, sideways: s.sideways }));
      if (s.broken || s.sideways > 0 || !s.stories) fail(`${width} ${n} ${JSON.stringify({ stories: s.stories, broken: s.broken, sideways: s.sideways })}`);
      if (s.mailto) fail(`${width} ${n} unexpected mailto link`);
      if (!s.footer) fail(`${width} ${n} missing or invalid colophon footer`);
      if (s.headerSvgs) fail(`${width} ${n} header or nav should remain text-only`);
      if (open.includes(n)) {
        if (s.title !== `${n} | Vitrine`) fail(`${width} ${n} didn't open`);
        if (s.menu.join() !== open.join()) fail(`${width} ${n} menu lists ${s.menu}, expected ${open}`);
        doors[n] = s.cover; bigs[n] = s.full;
      } else {
        if (s.title !== 'Vitrine') fail(`${width} #${slug(n)} should lead home, got "${s.title}"`);
        if (s.doors.join() !== open.join()) fail(`${width} doors are ${s.doors}, expected ${open}`);
        const lost = list.filter(x => !s.links.includes(x.url)); if (lost.length) fail(`${width} home leaves out ${lost.map(x => x.id)}`);
      }
    }
    const has = big => (n, used) => list.some(x => x.rooms.includes(n) && (!big || x.b) && !used.includes(x.id));
    for (const m of [...shared(doors, has(false)), ...shared(bigs, has(true))]) fail(`${width} ${m}`);
    await p.close();
  }));
}

// A story's own `focus` decides its crop; anything but a number from 0 to 100 leaves it to the page's FOCUS list.
async function checkFocus(b, url, name, table) {
  const values = [0, -1, 100, 101, 33.5, '40', null, true], want = {};
  const list = [...items].sort((x, y) => (y.id in table) - (x.id in table)).map((x, i) => {
    const focus = values[i % values.length];
    want[x.id] = [0, 100, 33.5].includes(focus) ? focus : table[x.id] ?? 50;
    return { ...x, focus };
  });
  cases[name] = { body: JSON.stringify(list) };
  const p = await b.newPage({ viewport: { width: 390, height: 844 } });
  p.on('pageerror', e => bad.push(`${name}: ${e.message}`));
  await p.goto(`${url}${name}/`); await p.waitForSelector('#app a img');
  for (let i = 0; i < 50 && await p.locator('.more').first().isVisible().catch(() => false); i++) await p.locator('.more').first().click();
  const got = await p.evaluate(() => [...document.querySelectorAll('#app a[target] img')].map(i =>
    [i.getAttribute('src').replace(/^img\/|(-big)?\.jpg$/g, ''), parseFloat(getComputedStyle(i).objectPosition)]));
  const wrong = got.filter(([id, x]) => x !== want[id]);
  console.log(name, 390, JSON.stringify({ photos: got.length, wrong: wrong.length }));
  if (!got.length || wrong.length) bad.push(`${name}: wrong crop, or none, on ${wrong.map(([id, x]) => `${id} (${x}%, expected ${want[id]}%)`)}`);
  await p.close();
}

// The cover picks the newest wide, large story with cover: true; otherwise the newest wide non-DIY one.
async function checkCover(b, url) {
  const wide = x => x.b && x.w > x.h;
  const wides = items.filter(wide);
  if (wides.length < 2) return bad.push('cover: need at least two wide, large stories to check cover selection');
  const first = wides[0], second = wides[1];
  const marked = items.map(x => {
    const y = { ...x }; delete y.cover;
    if (x.id === first.id) y.cover = 'yes';
    if (x.id === second.id) y.cover = true;
    return y;
  });
  const diyFirst = items.map(x => {
    const y = { ...x }; delete y.cover;
    if (x.id === first.id) y.kind = 'DIY';
    if (x.id === second.id) y.kind = 'Home tours';
    return y;
  });
  for (const [name, list, want] of [['cover-marked', marked, second.id], ['cover-fallback', diyFirst, second.id]]) {
    cases[name] = { body: JSON.stringify(list) };
    const p = await b.newPage({ viewport: { width: 1280, height: 800 } });
    p.on('pageerror', e => bad.push(`${name}: ${e.message}`));
    await p.goto(`${url}${name}/`); await p.waitForSelector('.cover img');
    const got = await p.evaluate(() => document.querySelector('.cover img').getAttribute('src').replace(/^img\/|(-big)?\.jpg$/g, ''));
    console.log(name, 1280, JSON.stringify({ cover: got, expected: want }));
    if (got !== want) bad.push(`${name}: cover is ${got}, expected ${want}`);
    await p.close();
  }
}

// The tab favicon is an inline adaptive SVG data URI supporting light and dark schemes.
async function checkFavicon(b, url) {
  const p = await b.newPage({ viewport: { width: 1280, height: 800 } });
  p.on('pageerror', e => bad.push(`favicon: ${e.message}`));
  await p.goto(`${url}given/`);
  const info = await p.evaluate(async () => {
    const link = document.querySelector('head link[rel="icon"][type="image/svg+xml"]');
    const href = link?.getAttribute('href') || '';
    if (!href.startsWith('data:image/svg+xml,')) return { ok: false, reason: 'missing or non-data-URI svg favicon' };
    const raw = decodeURIComponent(href.slice('data:image/svg+xml,'.length));
    const doc = new DOMParser().parseFromString(raw, 'image/svg+xml');
    if (doc.querySelector('parsererror')) return { ok: false, reason: 'favicon SVG failed XML parse' };
    const svg = doc.documentElement;
    if (svg.tagName.toLowerCase() !== 'svg' || svg.getAttribute('viewBox') !== '0 0 80 80')
      return { ok: false, reason: `unexpected svg root or viewBox (${svg.getAttribute('viewBox')})` };
    const paths = svg.querySelectorAll('path').length;
    const hasDark = /prefers-color-scheme\s*:\s*dark/.test(raw);
    const img = new Image();
    img.src = href;
    await img.decode().catch(() => 0);
    return { ok: paths === 3 && hasDark && img.naturalWidth > 0 && img.naturalHeight > 0, paths, hasDark, w: img.naturalWidth, h: img.naturalHeight };
  });
  console.log('favicon', JSON.stringify(info));
  if (!info.ok) bad.push(`favicon: ${info.reason || JSON.stringify(info)}`);
  await p.close();
}

async function checkMessage(b, url, name, text) {
  for (const [width, height] of SIZES) {
    const p = await b.newPage({ viewport: { width, height } });
    p.on('pageerror', e => bad.push(`${name}: ${width} ${e.message}`));
    await p.goto(`${url}${name}/`);
    const found = await p.getByText(text).waitFor({ timeout: 5000 }).then(() => 1, () => 0);
    const s = await p.evaluate(() => ({
      sideways: document.documentElement.scrollWidth - innerWidth,
      mailto: document.querySelectorAll('a[href^="mailto:"]').length,
      visibleFooter: document.querySelectorAll('footer:not([hidden])').length
    }));
    console.log(name, width, found ? `"${text}"` : 'WRONG MESSAGE');
    if (!found || s.sideways > 0) bad.push(`${name}: ${width} expected "${text}"${s.sideways > 0 ? ', scrolls sideways' : ''}`);
    if (s.mailto) bad.push(`${name}: ${width} unexpected mailto link`);
    if (s.visibleFooter) bad.push(`${name}: ${width} footer should stay hidden on message view`);
    if (OUT && name === 'no-items') await p.screenshot({ path: path.join(OUT, `opens-soon-${width}.png`) });
    await p.close();
  }
}

server.listen(0, async () => {
  const b = await chromium.launch(), url = `http://localhost:${server.address().port}/`;
  try {
    const p = await b.newPage(); await p.goto(url + 'given/');
    const page = await p.evaluate(() => ({ rooms: Object.keys(ROOMS), picks: Object.values(ROOMS), min: MIN_STORIES, focus: FOCUS })); await p.close();
    const lists = { given: items }, count = n => items.filter(x => x.rooms.includes(n)).length;
    // Take the smallest open room to one story below the limit.
    const small = page.rooms.filter(n => count(n) >= page.min).sort((m, n) => count(m) - count(n))[0];
    if (small) { let left = page.min - 1; lists['below-limit'] = items.filter(x => !x.rooms.includes(small) || left-- > 0); }
    else bad.push(`no room has ${page.min} stories, so the below-limit case can't be checked`);
    lists['picks-gone'] = items.filter(x => !page.picks.includes(x.id));
    for (const n in lists) { cases[n] = { body: JSON.stringify(lists[n]) }; if (lists[n].length) await checkStories(b, url, n, lists[n], page); }
    await checkFocus(b, url, 'own-focus', page.focus);
    await checkCover(b, url);
    await checkFavicon(b, url);
    Object.assign(cases, { 'no-items': { status: 404, body: '' }, 'empty-list': { body: '[]' }, 'server-error': { status: 500, body: '' }, 'broken-json': { body: '[{' } });
    for (const n of ['no-items', 'empty-list']) await checkMessage(b, url, n, 'Vitrine opens soon');
    for (const n of ['server-error', 'broken-json']) await checkMessage(b, url, n, 'The stories didn’t load');
  } catch (e) { bad.push(e.message); }
  await b.close(); server.close();
  console.log(bad.length ? 'FAILED\n' + bad.join('\n') : 'PASSED'); process.exitCode = bad.length ? 1 : 0;
});
