// Opens every page at desktop and phone size and fails on script errors, missing files,
// broken pictures or sideways scrolling. Run: node tests/check.js [folder for screenshots]
const { chromium } = require('playwright'), http = require('http'), fs = require('fs'), path = require('path');
const SITE = path.join(__dirname, '../site'), OUT = process.argv[2];
const TYPE = { '.html': 'text/html', '.json': 'application/json', '.jpg': 'image/jpeg' };
const PAGES = ['home', 'kitchen', 'living-room', 'dining-room', 'bathroom', 'bedroom', 'outdoor'];
const bad = [];
const server = http.createServer((q, r) => {
  const f = path.join(SITE, q.url.split('?')[0].replace(/\/$/, '/index.html'));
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
        return { stories: document.querySelectorAll('#app a[target]').length, videos: document.querySelectorAll('#app a.v').length,
          broken: im.filter(i => !i.naturalWidth).length, sideways: document.documentElement.scrollWidth - innerWidth };
      });
      console.log(width, name, JSON.stringify(s));
      if (s.broken || s.sideways > 0 || !s.stories) bad.push(`${width} ${name} ${JSON.stringify(s)}`);
    }
  }));
  await b.close(); server.close();
  console.log(bad.length ? 'FAILED\n' + bad.join('\n') : 'PASSED'); process.exitCode = bad.length ? 1 : 0;
});
