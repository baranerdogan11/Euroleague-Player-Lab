// Four factors (build.py four_factors, FF in template.html): the standings Factors view ranks every club on the eight
// figures; each club's value and place there must read exactly as in its club page's Four factors table, a place there
// opens the view sorted on that factor, a club's season figures must come back from summing its game pages' box totals,
// and a game page's Four factors rows must match its own box totals.
import {test, expect} from '@playwright/test';
import {DESKTOP, PHONE, prepare, settled, go, noSidewaysScroll} from './site.js';

const OFF = ['efg', 'tov', 'orb', 'ftr'], DEF = ['oefg', 'otov', 'drb', 'oftr'], LOW = new Set(['tov', 'oefg', 'oftr']);
const readTable = page => page.evaluate(() => Object.fromEntries([...document.querySelectorAll('#st-ff-body tr')].map(tr => [tr.dataset.club,
  {rank: tr.children[0].textContent.trim(), ...Object.fromEntries([...tr.querySelectorAll('td[data-k]')].map(td => [td.dataset.k, td.textContent.trim()]))}])));
// the eight figures from two box totals, written out again here so the page's arithmetic is checked, not reused
const r1 = v => (Math.round(v * 10 + 1e-9) / 10).toFixed(1);
const side = (a, b) => { const fga = a.fga2 + a.fga3; return [r1(100 * (a.fgm2 + 1.5 * a.fgm3) / fga), r1(100 * a.tov / (fga + 0.44 * a.fta + a.tov)), r1(100 * a.oreb / (a.oreb + b.dreb)), r1(100 * a.ftm / fga)]; };
const eight = (a, b) => { const o = side(a, b), d = side(b, a); return [...o, d[0], d[1], r1(100 * a.dreb / (a.dreb + b.oreb)), d[3]]; };
const close = (a, b) => Math.abs(parseFloat(a) - parseFloat(b)) <= 0.1001;   // the season figure is rounded once in Python, once here

test.describe('desktop', () => {
  test.use(DESKTOP);
  test('factors table agrees with every club page and with the game pages', async ({page}) => {
    test.setTimeout(240000);
    const problems = await prepare(page);
    await page.goto('./#standings');
    await settled(page);
    await page.click('#st-view button[data-v="factors"]');
    await expect(page).toHaveURL(/#standings\/factors\/efg$/);
    const n = await page.evaluate(() => Object.values(META.ratings).filter(r => r.g && r.ff).length);
    await expect(page.locator('#st-ff-body tr')).toHaveCount(n);
    const vals = {}, ranks = {};
    for (const [first, keys] of [['efg', OFF], ['oefg', DEF]]) {
      await page.click(`#st-ff-side button[data-ff="${first}"]`);
      for (const k of keys) {
        await page.click(`#st-ff th[data-k="${k}"] button`);
        await expect(page).toHaveURL(new RegExp(`#standings/factors/${k}$`));
        const tab = await readTable(page);
        const order = Object.keys(tab).map(c => parseFloat(tab[c][k]));
        for (let i = 1; i < order.length; i++) expect(LOW.has(k) ? order[i] >= order[i - 1] : order[i] <= order[i - 1], `${k} sorted best first`).toBe(true);
        for (const [c, r] of Object.entries(tab)) { (vals[c] ||= {})[k] = r[k]; (ranks[c] ||= {})[k] = r.rank; }
      }
    }
    const mismatches = [];
    for (const club of Object.keys(vals)) {
      await go(page, `#${club}`, () => document.querySelectorAll('#cb-ff td[data-k]').length === 8);
      const cells = await page.evaluate(() => Object.fromEntries([...document.querySelectorAll('#cb-ff td[data-k]')].map(td => { const a = td.nextElementSibling.querySelector('a'); return [td.dataset.k, {val: td.textContent.trim(), rank: a.textContent.trim(), href: a.getAttribute('href')}]; })));
      for (const k of [...OFF, ...DEF]) {
        if (cells[k].val !== vals[club][k]) mismatches.push(`${club} ${k}: club page ${cells[k].val} vs table ${vals[club][k]}`);
        if (parseInt(cells[k].rank, 10) !== parseInt(ranks[club][k], 10)) mismatches.push(`${club} ${k} rank: club page ${cells[k].rank} vs table ${ranks[club][k]}`);
        expect(cells[k].href).toBe(`#standings/factors/${k}`);
      }
    }
    expect(mismatches).toEqual([]);
    // a club's season figures come back from its game pages' box totals
    const clubs = Object.keys(vals).slice(0, 2);
    for (const club of clubs) {
      const sums = await page.evaluate(async code => {
        const d = await (await fetch(`${META.path}${code}.json`)).json(), seen = new Set();
        for (const p of d.players) for (const g of ((p.cur && p.cur.games) || [])) seen.add(g.code);
        const z = () => ({fgm2: 0, fga2: 0, fgm3: 0, fga3: 0, ftm: 0, fta: 0, tov: 0, oreb: 0, dreb: 0}), me = z(), opp = z();
        for (const c of seen) { const g = await (await fetch(`${META.path}games/${c}.json`)).json(), o = g.home === code ? g.away : g.home;
          if (g.home !== code && g.away !== code) continue; // a player who moved clubs brings games from his old club
          for (const k of Object.keys(me)) { me[k] += g.tot[code][k]; opp[k] += g.tot[o][k]; } }
        return {me, opp};
      }, club);
      const want = eight(sums.me, sums.opp);
      [...OFF, ...DEF].forEach((k, i) => expect(close(vals[club][k], want[i]), `${club} ${k}: ${vals[club][k]} vs game pages ${want[i]}`).toBe(true));
    }
    // a place opens the table on that factor, the club marked
    const club = clubs[0];
    await go(page, `#${club}`, () => document.querySelectorAll('#cb-ff td[data-k]').length === 8);
    await page.click('#cb-ff td[data-k="drb"] + td a');
    await settled(page);
    await expect(page.locator('#st-ff')).toBeVisible();
    await expect(page.locator('#st-ff th.on')).toHaveAttribute('data-k', 'drb');
    await expect(page.locator(`#st-ff-body tr.me[data-club="${club}"]`)).toHaveCount(1);
    // a game page's rows from its own box totals
    const code = await page.evaluate(() => META.games[0][0]);
    await go(page, `#game/${code}`, () => document.querySelectorAll('#gm-ff .row').length === 4);
    const g = await page.evaluate(async c => (await (await fetch(`${META.path}games/${c}.json`)).json()), code);
    const rows = await page.evaluate(() => [...document.querySelectorAll('#gm-ff .row')].map(r => [r.dataset.k, r.querySelector('.v').textContent.trim(), r.querySelector('.v.r').textContent.trim()]));
    const h = eight(g.tot[g.home], g.tot[g.away]), a = eight(g.tot[g.away], g.tot[g.home]);
    expect(rows).toEqual(OFF.map((k, i) => [k, h[i], a[i]]));
    expect(problems, 'the page reported errors').toEqual([]);
  });
});

for (const lang of ['en', 'tr']) test.describe(`phone ${lang}`, () => {
  test.use(PHONE);
  test('factors view fits a phone with every factor in view', async ({page}) => {
    const problems = await prepare(page, {lang});
    for (const k of ['ftr', 'oftr']) {
      await page.goto(`./#standings/factors/${k}`);
      await settled(page);
      await expect(page.locator('#st-ff-body tr').first()).toBeVisible();
      await noSidewaysScroll(page, `standings factors ${k}`);
      const box = await page.locator('#st-ff .scroll').boundingBox();
      for (const th of await page.locator('#st-ff th[data-k]').all()) {
        const b = await th.boundingBox();
        expect(b && b.x + b.width <= box.x + box.width + 1, `${await th.getAttribute('data-k')} column in view without scrolling`).toBe(true);
      }
    }
    const bar = await page.locator('#st-view').boundingBox();
    for (const b of await page.locator('#st-view button:visible').all()) { const r = await b.boundingBox(); expect(r && r.x + r.width <= bar.x + bar.width + 1, 'every standings tab in view').toBe(true); }
    expect(problems, 'the page reported errors').toEqual([]);
  });
});
