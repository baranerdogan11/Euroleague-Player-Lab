// Clutch time (lineups.py): the last five minutes of the fourth quarter or an overtime with the margin at five or less. The Leaders
// page's Clutch tab, a player's Clutch line on his page and a club page's Clutch section all read the same numbers: a player's row
// on the tab must read exactly as his own page, the boards must lead with the table's leaders, and a club's record and top scorer
// must agree with the build's per-club summary.
import {test, expect} from '@playwright/test';
import {DESKTOP, PHONE, prepare, settled, go, noSidewaysScroll} from './site.js';

const COLS = ['c_pts', 'c_min', 'c_fg', 'c_fgp', 'c_ft', 'c_pm'];

test.describe('desktop', () => {
  test.use(DESKTOP);
  test('the Clutch tab agrees with the players\' pages and leads its boards', async ({page}) => {
    test.setTimeout(120000);
    const problems = await prepare(page);
    await page.goto('./#leaders');
    await settled(page);
    await page.waitForFunction(() => document.querySelectorAll('#ld-wrap tbody tr').length > 0);
    await page.click('#ld-group button[data-v="clutch"]');
    await expect(page.locator('#ld-group button[data-v="clutch"]')).toHaveAttribute('aria-pressed', 'true');
    await expect(page.locator('#ld-mode')).toBeHidden();
    const heads = await page.evaluate(() => [...document.querySelectorAll('#ld-wrap thead th[data-k]')].map(th => th.dataset.k));
    expect(heads).toEqual(['gp', 'min', ...COLS]);
    // the table sorts by clutch points, best first; the board leads with the same player and number
    const top = await page.evaluate(cols => [...document.querySelectorAll('#ld-wrap tbody tr')].slice(0, 5).map(tr => {
      const tds = [...tr.querySelectorAll('td.n')].slice(2);
      return {href: tr.querySelector('td.pl a').getAttribute('href'), ...Object.fromEntries(cols.map((k, i) => [k, tds[i].textContent.trim()]))};
    }), COLS);
    const pts = top.map(r => +r.c_pts);
    for (let i = 1; i < pts.length; i++) expect(pts[i]).toBeLessThanOrEqual(pts[i - 1]);
    expect(pts[0]).toBeGreaterThan(0);
    await expect(page.locator('#ld-boards .ld-board')).toHaveCount(4);
    expect((await page.textContent('#ld-boards .ld-board[data-k="c_pts"] li:first-child i')).trim()).toBe(top[0].c_pts);
    // each of the top five reads the same on his own page
    for (const r of top) {
      await go(page, r.href, () => !document.querySelector('#cl-wrap').hidden);
      const own = await page.evaluate(() => [...document.querySelectorAll('#cltab tbody td')].map(td => td.textContent.trim()));
      const [, min, p, fg, ft, pm] = own;
      expect(p, `${r.href} points`).toBe(r.c_pts);
      expect(min, `${r.href} minutes`).toBe(r.c_min);
      expect(fg.split(' ')[0].replace('/', '-'), `${r.href} field goals`).toBe(r.c_fg);
      expect(ft.replace('/', '-'), `${r.href} free throws`).toBe(r.c_ft);
      expect(pm, `${r.href} plus-minus`).toBe(r.c_pm);
      if (r.c_fgp !== '–') expect(fg).toContain(r.c_fgp);
    }
    expect(problems, 'the page reported errors').toEqual([]);
  });

  test('a club page shows its clutch record, rating, top scorer and closing fives', async ({page}) => {
    const problems = await prepare(page);
    await page.goto('./');
    await settled(page);
    const club = await page.evaluate(() => Object.entries(META.clutch).sort((a, b) => b[1][0] - a[1][0])[0][0]);
    await go(page, `#${club}`, () => document.querySelectorAll('#cb-cl .st-tile').length === 4 && document.querySelectorAll('#cb-rt .st-tile').length === 4);
    const [g, w, l] = await page.evaluate(c => META.clutch[c], club);
    expect(g).toBe(w + l);
    expect((await page.textContent('#cb-cl .st-tile[data-k="clrec"] .val')).trim()).toBe(`${w}-${l}`);
    const scorers = page.locator('#cb-cl ~ .cl-two .cb-wrap:nth-child(2) tbody tr');
    expect(await scorers.count()).toBeGreaterThan(0);
    const firstName = (await scorers.first().locator('td.nm').textContent()).trim();
    expect((await page.textContent('#cb-cl .st-tile[data-k="clpts"] .val')).trim()).toBe(firstName);
    // closing fives: five names each, the most clutch minutes first
    const fives = await page.evaluate(() => [...document.querySelectorAll('#cb-cl ~ .cl-two .cb-wrap:first-child tbody tr')].map(tr => ({n: tr.querySelector('td.nm').textContent.split('·').length, min: parseFloat(tr.children[2].textContent)})));
    expect(fives.length).toBeGreaterThan(0);
    for (const f of fives) expect(f.n).toBe(5);
    for (let i = 1; i < fives.length; i++) expect(fives[i].min).toBeLessThanOrEqual(fives[i - 1].min);
    expect(problems, 'the page reported errors').toEqual([]);
  });
});

for (const lang of ['en', 'tr']) test.describe(`phone ${lang}`, () => {
  test.use(PHONE);
  test('the Clutch tab and a club\'s Clutch section fit a phone', async ({page}, info) => {
    const problems = await prepare(page, {lang, theme: lang === 'tr' ? 'dark' : 'light'});
    await page.goto('./#leaders');
    await settled(page);
    await page.waitForFunction(() => document.querySelectorAll('#ld-wrap tbody tr').length > 0);
    await page.click('#ld-group button[data-v="clutch"]');
    await page.waitForFunction(() => document.querySelector('#ld-wrap th.on')?.dataset.k === 'c_pts');
    await noSidewaysScroll(page, 'leaders clutch');
    await page.screenshot({path: info.outputPath(`leaders-clutch-390-${lang}.png`)});
    const club = await page.evaluate(() => Object.keys(META.clutch)[0]);
    await go(page, `#${club}`, () => document.querySelectorAll('#cb-cl .st-tile').length === 4);
    await noSidewaysScroll(page, 'club clutch');
    // tile labels are never cut
    const cut = await page.evaluate(() => [...document.querySelectorAll('#cb-cl .st-tile .lab')].filter(el => el.scrollWidth > el.clientWidth + 1).map(el => el.textContent));
    expect(cut).toEqual([]);
    await page.locator('#cb-clutch').scrollIntoViewIfNeeded();
    await page.screenshot({path: info.outputPath(`club-clutch-390-${lang}.png`)});
    expect(problems, 'the page reported errors').toEqual([]);
  });
});
