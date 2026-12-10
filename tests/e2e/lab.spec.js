// The Lab (#lab): a card per study in META.lab (lab.py), its two numbers as the build wrote them, a verdict on every card,
// the question opening its glossary card, the two-season switch, links from the header menu and every footer, and the
// page fitting a phone in both languages with the five-tab bar unchanged.
import {test, expect} from '@playwright/test';
import {DESKTOP, PHONE, prepare, settled, go, noSidewaysScroll} from './site.js';

const read = page => page.evaluate(() => [...document.querySelectorAll('#lab-grid .lab-card')].map(c => ({k: c.dataset.k,
  big: [...c.querySelectorAll('.lab-big b')].map(b => b.firstChild.textContent.trim()), v: c.querySelector('.lab-v')?.textContent.trim(), def: c.querySelector('h3').dataset.def})));
// the number as the page prints it (1 decimal, + on positive points, % on rates), in English
const fmt = (v, pts) => v == null ? '–' : `${pts && v > 0 ? '+' : ''}${v.toFixed(1)}${pts ? '' : '%'}`;

test.describe('desktop', () => {
  test.use(DESKTOP);
  test('every study shows the build’s numbers, a verdict and its definition', async ({page}) => {
    const problems = await prepare(page);
    await page.goto('./#standings');
    await settled(page);
    await page.click('#lab-lnk');
    await page.waitForFunction(() => document.body.classList.contains('lab-on'));
    await settled(page);
    await expect(page).toHaveURL(/#lab$/);
    const L = await page.evaluate(() => META.lab);
    expect(L, 'META.lab is built').toBeTruthy();
    for (const span of ['cur', 'all']) {
      if (span === 'all') { if (!L.all) continue; await page.click('#lab-span button[data-v="all"]'); }
      const cards = await read(page);
      expect(cards.map(c => c.k)).toEqual(L[span].map(s => s.k));
      for (const [i, s] of L[span].entries()) {
        const pts = ['tout', 'hot'].includes(s.k);
        expect(cards[i].big, `${span} ${s.k}`).toEqual([fmt(s.a, pts), fmt(s.b, pts)]);
        expect(cards[i].v).toBe(s.sig ? 'Real effect' : 'Too early to tell');
        expect(cards[i].def).toBe(`lab-${s.k}`);
        expect(s.na + s.nb).toBeGreaterThan(0);
      }
    }
    // the question opens its definition
    await page.click('#lab-grid .lab-card[data-k="ft2"] h3');
    await expect(page.locator('#def')).toBeVisible();
    await expect(page.locator('#def')).toContainText('Second free throw against the first');
    // the two shots of a trip are counted in pairs
    const ft2 = L.cur.find(s => s.k === 'ft2');
    expect(ft2.na).toBe(ft2.nb);
    // footers link it, the menu link is lit on the page
    expect(await page.locator('.wrap > .foot a[href="#lab"]').count()).toBe(1);
    expect(await page.evaluate(() => getComputedStyle(document.querySelector('#lab-lnk'), '::after').content)).not.toBe('none');
    expect(problems, 'the page reported errors').toEqual([]);
  });

  test('the cover links it', async ({page}) => {
    const problems = await prepare(page);
    await page.goto('./');
    await settled(page);
    await page.click('.cv-foot a[href="#lab"]');
    await page.waitForFunction(() => document.body.classList.contains('lab-on') && document.querySelectorAll('#lab-grid .lab-card').length > 0);
    expect(problems, 'the page reported errors').toEqual([]);
  });
});

for (const lang of ['en', 'tr']) test.describe(`phone ${lang}`, () => {
  test.use(PHONE);
  test('the Lab fits a phone and the tab bar keeps five tabs', async ({page}, info) => {
    const problems = await prepare(page, {lang, theme: lang === 'tr' ? 'dark' : 'light'});
    await page.goto('./');
    await settled(page);
    await go(page, '#lab', () => document.querySelectorAll('#lab-grid .lab-card').length > 0);
    await noSidewaysScroll(page, 'lab');
    expect(await page.locator('#tabbar > *').count()).toBe(5);
    // every card's numbers sit inside the card, uncut
    const cut = await page.evaluate(() => [...document.querySelectorAll('.lab-big b, .lab-big span, .lab-card h3')].filter(e => e.scrollWidth > e.clientWidth + 1 || e.getBoundingClientRect().right > e.closest('.lab-card').getBoundingClientRect().right + 1).map(e => e.textContent));
    expect(cut, 'labels cut or outside their card').toEqual([]);
    if (lang === 'tr') expect(await page.textContent('#lab-grid .lab-card h3')).toContain('İkinci');
    await page.screenshot({path: info.outputPath(`lab-390-${lang}.png`), fullPage: true});
    expect(problems, 'the page reported errors').toEqual([]);
  });
});
