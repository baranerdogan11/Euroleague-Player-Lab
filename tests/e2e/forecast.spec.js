// The standings Forecast view: every club once, ordered by Elo, its record matching the Table view, its odds read from
// META.forecast with the top six never above the top ten, and the view fitting a phone in both languages.
import {test, expect} from '@playwright/test';
import {DESKTOP, PHONE, prepare, settled, noSidewaysScroll} from './site.js';

const pct = s => s === '>99%' ? 99.5 : s === '<1%' ? 0.4 : parseFloat(s);

test.describe('desktop', () => {
  test.use(DESKTOP);
  test('forecast lists every club by Elo and agrees with the table', async ({page}) => {
    const problems = await prepare(page);
    await page.goto('./#standings');
    await settled(page);
    await page.click('#st-view button[data-v="forecast"]');
    await expect(page).toHaveURL(/#standings\/forecast$/);
    await expect(page.locator('#st-fc')).toBeVisible();
    await expect(page.locator('#st-table')).toBeHidden();
    const n = await page.evaluate(() => META.clubs.length);
    await expect(page.locator('#st-fc-body tr')).toHaveCount(n);
    const rows = await page.evaluate(() => [...document.querySelectorAll('#st-fc-body tr')].map(tr => ({club: tr.dataset.club, rank: tr.children[0].textContent.trim(), rec: tr.children[2].textContent.trim(),
      elo: +tr.querySelector('[data-k="elo"]').textContent, top6: tr.querySelector('[data-k="top6"] b').textContent.trim(), top10: tr.querySelector('[data-k="top10"] b').textContent.trim(),
      proj: tr.querySelector('[data-k="proj"]').textContent.trim()})));
    const meta = await page.evaluate(() => ({F: META.forecast, S: Object.fromEntries(META.standings.map(r => [r.code, `${r.w}–${r.l}`]))}));
    expect(new Set(rows.map(r => r.club)).size).toBe(n);
    for (let i = 0; i < rows.length; i++) {
      const r = rows[i], o = meta.F.odds[r.club];
      expect(r.rank).toBe(String(i + 1));
      if (i) expect(r.elo, 'ordered by Elo').toBeLessThanOrEqual(rows[i - 1].elo);
      expect(r.elo).toBe(meta.F.elo[r.club][0]);
      expect(r.rec, `${r.club} record as in the table`).toBe(meta.S[r.club]);
      expect(pct(r.top6)).toBeLessThanOrEqual(pct(r.top10));
      expect(Math.abs(pct(r.top6) - o[0]), `${r.club} top 6`).toBeLessThanOrEqual(0.6);
      const [w, l] = r.proj.split('–').map(Number);
      expect(w + l, `${r.club} projected record covers the season`).toBe(o[3]);
      expect(w).toBeGreaterThanOrEqual(parseInt(r.rec, 10));
    }
    // the Euroleague cuts after places 6 and 10 are drawn on the rows
    await expect(page.locator('#st-fc-body tr.cut')).toHaveCount(2);
    // the new labels open their glossary cards
    for (const id of ['elo', 'top6', 'top10', 'proj']) expect(await page.locator(`#st-fc th[data-def="${id}"]`).count(), `${id} label has a definition`).toBe(1);
    await page.click('#st-view button[data-v="table"]');
    await expect(page).toHaveURL(/#standings$/);
    await expect(page.locator('#st-fc')).toBeHidden();
    expect(problems, 'the page reported errors').toEqual([]);
  });
});

for (const lang of ['en', 'tr']) test.describe(`phone ${lang}`, () => {
  test.use(PHONE);
  test('forecast fits a phone with both odds columns in view', async ({page}) => {
    const problems = await prepare(page, {lang, theme: lang === 'tr' ? 'dark' : 'light'});
    await page.goto('./#standings/forecast');
    await settled(page);
    await expect(page.locator('#st-fc-body tr').first()).toBeVisible();
    await noSidewaysScroll(page, 'standings forecast');
    const box = await page.locator('#st-fc .scroll').boundingBox();
    for (const k of ['elo', 'top6', 'top10']) {
      const td = await page.locator(`#st-fc-body tr:first-child [data-k="${k}"]`).boundingBox();
      expect(td && td.x + td.width <= box.x + box.width + 1, `${k} column in view without scrolling`).toBe(true);
    }
    await expect(page.locator('#st-view button[data-v="forecast"]')).toHaveText(lang === 'tr' ? 'Tahmin' : 'Forecast');
    expect(problems, 'the page reported errors').toEqual([]);
  });
});
