// Opens every page at desktop and phone size and fails on script errors, missing files,
// broken pictures or sideways scrolling. Run: node tests/check.js [folder for screenshots]
// The page comes from site/, the stories and photos from content/ (or the folder in CONTENT_DIR).
const { chromium } = require('playwright'), http = require('http'), fs = require('fs'), path = require('path');
const ROOT = path.join(__dirname, '..'), SITE = path.join(ROOT, 'site'), OUT = process.argv[2];
const CONTENT = path.resolve(ROOT, process.env.CONTENT_DIR || 'content');
const TYPE = { '.html': 'text/html', '.json': 'application/json', '.jpg': 'image/jpeg' };
const PAGES = ['home', 'kitchen', 'living-room', 'dining-room', 'bathroom', 'bedroom', 'outdoor'];
const bad = [];
let items;
try { items = JSON.parse(fs.readFileSync(path.join(CONTENT, 'items.json'))); } catch (e) { console.log(e.message); }
if (!Array.isArray(items) || !items.length) {
  console.log(`FAILED\nNo stories to check: ${CONTENT} needs an items.json with stories, and an img folder with their photos. See "Stories and photos" in AGENTS.md.`);
  process.exit(1);
}
// collect.py saves this in place of a headline we may not copy.
for (const x of items) if (x.title.startsWith('[Write our own')) bad.push(`no headline yet: ${x.id} ${x.url}`);
const server = http.createServer((q, r) => {
  const u = q.url.split('?')[0].replace(/\/$/, '/index.html');
  const f = path.join(u === '/items.json' || u.startsWith('/img/') ? CONTENT : SITE, u);
  fs.readFile(f, (e, d) => {
    if (e) { if (!q.url.includes('favicon')) bad.push('missing ' + q.url); r.writeHead(404); return r.end(); }
    r.setHeader('content-type', TYPE[path.extname(f)] || 'text/plain'); r.end(d);
  });
});
server.listen(0, async () => {
  const b = await chromium.launch(), url = `http://localhost:${server.address().port}/#`;
  await Promise.all([[1280, 800], [390, 844]].map(async ([width, height]) => {
    const p = await b.newPage({ viewport: { width, height } });
    p.on('pageerror', e => bad.push(`${width} ${e.message}`));
    for (const name of PAGES) {
      await p.goto(url + name); await p.waitForSelector('#app a img'); await p.waitForTimeout(400);
      if (OUT) await p.screenshot({ path: path.join(OUT, `${name}-${width}.png`) });
      for (let i = 0; name === 'home' && i < 50 && await p.locator('.more').first().isVisible().catch(() => false); i++) await p.locator('.more').first().click();
      const s = await p.evaluate(async () => {
        const im = [...document.images]; im.forEach(i => i.loading = 'eager');
        await Promise.all(im.map(i => i.decode().catch(() => 0)));
        return { stories: document.querySelectorAll('#app a[target]').length,
          broken: im.filter(i => !i.naturalWidth).length, sideways: document.documentElement.scrollWidth - innerWidth };
      });
      console.log(width, name, JSON.stringify(s));
      if (s.broken || s.sideways > 0 || !s.stories) bad.push(`${width} ${name} ${JSON.stringify(s)}`);
    }
  }));
  await b.close(); server.close();
  console.log(bad.length ? 'FAILED\n' + bad.join('\n') : 'PASSED'); process.exitCode = bad.length ? 1 : 0;
});
