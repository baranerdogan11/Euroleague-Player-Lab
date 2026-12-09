// Wins added and the wildest games, both read off the win probability curves. A player's wins added must read the same on
// the Leaders page (Advanced, Totals) and in his page's role strip, and the Leaders board must list the top of the table.
// The Games page lists the five games whose curve travelled furthest and the five biggest comebacks; each figure must be
// the one its game page's chart gives, the lists follow the club picked, and a single round shows none.
import {test, expect} from '@playwright/test';
import {DESKTOP, PHONE, prepare, settled, go, noSidewaysScroll} from './site.js';

const readList = (page, id) => page.evaluate(sel => [...document.querySelectorAll(`${sel} a.gs-w`)].map(a => ({code: a.getAttribute('href').split('/')[1], v: a.querySelector('.v').textContent.trim(), text: a.textContent})), id);

test.describe('desktop', () => {
  test.use(DESKTOP);
  test('wins added agrees between Leaders and player pages', async ({page}) => {
    test.setTimeout(120000);
    const problems = await prepare(page);
    await page.goto('./#leaders');
    await settled(page);
    await page.waitForFunction(() => document.querySelectorAll('#ld-wrap tbody tr').length > 10);
    await page.click('#ld-group button[data-v="advanced"]');
    await page.click('#ld-mode button[data-v="tot"]');
    await page.click('#ld-wrap th[data-k="wpa"] button');
    await expect(page.locator('#ld-wrap th.on')).toHaveAttribute('data-k', 'wpa');
    const top = await page.evaluate(() => { const i = [...document.querySelectorAll('#ld-wrap thead th')].findIndex(th => th.dataset.k === 'wpa');
      return [...document.querySelectorAll('#ld-wrap tbody tr')].slice(0, 5).map(tr => ({href: tr.querySelector('td.pl a').getAttribute('href'), v: tr.children[i].textContent.trim()})); });
    expect(top.length).toBe(5);
    const nums = top.map(r => parseFloat(r.v));
    for (let i = 1; i < nums.length; i++) expect(nums[i]).toBeLessThanOrEqual(nums[i - 1]);
    expect(nums[0]).toBeGreaterThan(0);
    // the board shows five names with signed two-decimal values
    const board = await page.evaluate(() => [...document.querySelectorAll('.ld-board[data-k="wpa"] li i')].map(i => i.textContent.trim()));
    expect(board.length).toBe(5);
    for (const v of board) expect(v).toMatch(/^[+-]?\d+\.\d\d$/);
    const bad = [];
    for (const r of top) {
      await go(page, r.href, () => !document.querySelector('#role').hidden && !!document.querySelector('#role [data-def="wpa"], #role [data-def^="wpa "]'));
      const mine = await page.evaluate(() => document.querySelector('#role [data-def^="wpa"]').closest('div').querySelector('b').textContent.trim());
      if (mine !== r.v) bad.push(`${r.href}: player page ${mine} vs Leaders ${r.v}`);
    }
    expect(bad).toEqual([]);
    expect(await page.locator('#role > div').count()).toBe(7);
    expect(problems, 'the page reported errors').toEqual([]);
  });

  test('wildest games and comebacks come from the game charts', async ({page}) => {
    test.setTimeout(120000);
    const problems = await prepare(page);
    await page.goto('./#games');
    await settled(page);
    await page.waitForFunction(() => document.querySelectorAll('#gs-swing a.gs-w').length === 5);
    const swing = await readList(page, '#gs-swing'), back = await readList(page, '#gs-back');
    expect(back.length).toBe(5);
    const s = swing.map(r => parseFloat(r.v));
    for (let i = 1; i < s.length; i++) expect(s[i]).toBeLessThanOrEqual(s[i - 1]);
    const b = back.map(r => r.v.startsWith('<') ? 0 : parseFloat(r.v));
    for (let i = 1; i < b.length; i++) expect(b[i]).toBeGreaterThanOrEqual(b[i - 1]);
    // each figure is the one the game's own chart gives
    const check = await page.evaluate(async ([sw, bk]) => {
      const out = [];
      const curve = async code => (await (await fetch(`${META.path}games/${code}.json`)).json());
      for (const r of sw) { const g = await curve(r.code), v = g.wp.v, x = v.reduce((a, y, i) => i ? a + Math.abs(y - v[i - 1]) : 0, 0) / 1000;
        if (f1(x) !== r.v) out.push(`swing ${r.code}: chart ${f1(x)} vs list ${r.v}`); }
      for (const r of bk) { const g = await curve(r.code), low = Math.round(Math.min(...g.wp.v.map(y => g.hs > g.as ? y : 1000 - y)) / 10);
        const txt = low < 1 ? t('<1%') : t('{p}%', {p: low});
        if (txt !== r.v) out.push(`comeback ${r.code}: chart ${txt} vs list ${r.v}`); }
      return out;
    }, [swing, back]);
    expect(check).toEqual([]);
    // a club's own lists: every row names it; a single round shows none
    const club = await page.evaluate(() => META.games[0][3]);
    await page.selectOption('#gs-club', club);
    await page.waitForFunction(() => document.querySelectorAll('#gs-swing a.gs-w').length > 0);
    const name = await page.evaluate(c => shortName(c), club);
    for (const r of await readList(page, '#gs-swing')) expect(r.text).toContain(name);
    await page.selectOption('#gs-club', '');
    const rnd = await page.evaluate(() => String(META.games[0][1]));
    await page.selectOption('#gs-round', rnd);
    await expect(page.locator('.gs-wild')).toHaveCount(0);
    // a row opens its game
    await page.selectOption('#gs-round', '');
    await page.click('#gs-swing a.gs-w >> nth=0');
    await page.waitForFunction(c => location.hash === `#game/${c}`, swing[0].code);
    expect(problems, 'the page reported errors').toEqual([]);
  });
});

for (const lang of ['en', 'tr']) test.describe(`phone ${lang}`, () => {
  test.use(PHONE);
  test('lists and the role strip fit a phone', async ({page}, info) => {
    const problems = await prepare(page, {lang, theme: lang === 'tr' ? 'dark' : 'light'});
    await page.goto('./#games');
    await settled(page);
    await page.waitForFunction(() => document.querySelectorAll('#gs-back a.gs-w').length === 5);
    expect(await page.textContent('#gs-swing h3')).toBe(lang === 'tr' ? 'En çılgın maçlar' : 'Wildest games');
    await noSidewaysScroll(page, 'games');
    await page.locator('.gs-wild').screenshot({path: info.outputPath(`wild-390-${lang}.png`)});
    const code = await page.evaluate(() => META.clubs[0].code);
    await go(page, `#${code}`, () => document.body.classList.contains('cb-on'));
    await go(page, `#${code}/${await page.evaluate(() => team().players.find(p => p.cur && p.cur.role && p.cur.role.wpa != null).pid)}`, () => !document.querySelector('#role').hidden);
    // seven cells, two to a row, the last across the strip; no label cut
    const cells = await page.evaluate(() => [...document.querySelectorAll('#role > div')].map(d => { const r = d.getBoundingClientRect(), s = d.querySelector('span'); return {w: r.width, cut: s.scrollWidth > s.clientWidth + 1}; }));
    expect(cells.length).toBe(7);
    expect(cells[6].w).toBeGreaterThan(cells[0].w * 1.8);
    expect(cells.filter(c => c.cut)).toEqual([]);
    await noSidewaysScroll(page, 'player');
    await page.locator('#role').screenshot({path: info.outputPath(`role-390-${lang}.png`)});
    expect(problems, 'the page reported errors').toEqual([]);
  });
});
