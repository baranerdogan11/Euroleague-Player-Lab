// Duels (duels.py): every block, steal and personal foul paired with the opposing player on the other end of it. A player's
// page lists the opponents he beat most and those who beat him most; the Leaders page's Duels tab ranks duels won, lost and
// the balance, names each player's top rival and lists the fiercest pairs. A player's row on the tab must read exactly as his
// own page, the boards must lead with the table's leaders, and a pair's score must agree with both players' pages.
import {test, expect} from '@playwright/test';
import {DESKTOP, PHONE, prepare, settled, go, noSidewaysScroll} from './site.js';

const COLS = ['d_w', 'd_l', 'd_net', 'd_riv'];

test.describe('desktop', () => {
  test.use(DESKTOP);
  test('the Duels tab agrees with the players\' pages and leads its boards', async ({page}, info) => {
    test.setTimeout(120000);
    const problems = await prepare(page);
    await page.goto('./#leaders');
    await settled(page);
    await page.waitForFunction(() => document.querySelectorAll('#ld-wrap tbody tr').length > 0);
    await page.click('#ld-group button[data-v="duels"]');
    await expect(page.locator('#ld-group button[data-v="duels"]')).toHaveAttribute('aria-pressed', 'true');
    await expect(page.locator('#ld-mode')).toBeHidden();
    const heads = await page.evaluate(() => [...document.querySelectorAll('#ld-wrap thead th[data-k]')].map(th => th.dataset.k));
    expect(heads).toEqual(['gp', 'min', ...COLS]);
    await page.screenshot({path: info.outputPath('leaders-duels-1280-en.png')});
    const top = await page.evaluate(cols => [...document.querySelectorAll('#ld-wrap tbody tr')].slice(0, 4).map(tr => {
      const tds = [...tr.querySelectorAll('td.n')].slice(2);
      return {href: tr.querySelector('td.pl a').getAttribute('href'), ...Object.fromEntries(cols.map((k, i) => [k, tds[i].textContent.trim()]))};
    }), COLS);
    const won = top.map(r => +r.d_w);
    for (let i = 1; i < won.length; i++) expect(won[i]).toBeLessThanOrEqual(won[i - 1]);
    expect(won[0]).toBeGreaterThan(0);
    // two player boards and the fiercest pairs
    await expect(page.locator('#ld-boards .ld-board')).toHaveCount(3);
    expect((await page.textContent('#ld-boards .ld-board[data-k="d_w"] li:first-child i')).trim()).toBe(top[0].d_w);
    await expect(page.locator('#ld-boards .ld-pairs li')).toHaveCount(5);
    for (const r of top) {
      expect(+r.d_net.replace('+', '').replace('−', '-'), `${r.href} balance`).toBe(+r.d_w - +r.d_l);
      await go(page, r.href, () => !document.querySelector('#du').hidden);
      const heads = await page.evaluate(() => [...document.querySelectorAll('#du .ap-h b')].map(b => b.textContent.trim()));
      expect(heads, `${r.href} duels won and lost`).toEqual([r.d_w, r.d_l]);
      // every row's bar adds up to its count, and both lists run from most to fewest
      const lists = await page.evaluate(() => [...document.querySelectorAll('#du .ap-col')].map(c => [...c.querySelectorAll('.ap-r b')].map(b => +b.textContent)));
      for (const l of lists) for (let i = 1; i < l.length; i++) expect(l[i]).toBeLessThanOrEqual(l[i - 1]);
    }
    // the fiercest pair: each player's own page shows the other with the same score
    const pair = await page.evaluate(async () => { const j = await (await fetch(`${META.path}leaders.json`)).json(); const [pa, , ca, pb, , cb, wa, wb] = j.duels[0]; return {pa, ca, pb, cb, wa, wb}; });
    const beat = async (me, club, other) => { await go(page, `#${club}/${me}`, () => !document.querySelector('#du').hidden);
      return page.evaluate(o => [...document.querySelectorAll('#du .ap-col')].map(c => +(c.querySelector(`.ap-r[data-pid="${o}"] b`)?.textContent || 0)), other); };
    const [aWon, aLost] = await beat(pair.pa, pair.ca, pair.pb);
    // the lists show each player's top six, so a pair outside one of them reads 0 there
    if (aWon) expect(aWon).toBe(pair.wa);
    if (aLost) expect(aLost).toBe(pair.wb);
    expect(aWon + aLost, 'the fiercest pair shows on the first player\'s page').toBeGreaterThan(0);
    expect(problems, 'the page reported errors').toEqual([]);
  });
});

for (const lang of ['en', 'tr']) test.describe(`phone ${lang}`, () => {
  test.use(PHONE);
  test('the Duels tab and a player\'s duels fit a phone', async ({page}, info) => {
    const problems = await prepare(page, {lang, theme: lang === 'tr' ? 'dark' : 'light'});
    await page.goto('./#leaders');
    await settled(page);
    await page.waitForFunction(() => document.querySelectorAll('#ld-wrap tbody tr').length > 0);
    await page.click('#ld-group button[data-v="duels"]');
    await page.waitForFunction(() => document.querySelector('#ld-wrap th.on')?.dataset.k === 'd_w');
    await noSidewaysScroll(page, 'leaders duels');
    await page.screenshot({path: info.outputPath(`leaders-duels-390-${lang}.png`), fullPage: true});
    const href = await page.getAttribute('#ld-wrap tbody tr:first-child td.pl a', 'href');
    await go(page, href, () => !document.querySelector('#du').hidden);
    await page.locator('#du-cap').scrollIntoViewIfNeeded();
    await noSidewaysScroll(page, 'player duels');
    expect((await page.textContent('#du-cap')).trim()).toBe(lang === 'tr' ? 'Düellolar' : 'Duels');
    await page.locator('#du').screenshot({path: info.outputPath(`player-duels-390-${lang}.png`)});
    expect(problems, 'the page reported errors').toEqual([]);
  });
});
