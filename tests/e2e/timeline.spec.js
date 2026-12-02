// The game timeline: the slider under the win probability chart and the step buttons in its heading read the score at
// every minute of game time, overtime too. Each minute's score is the game file's (build.py, from the play-by-play), each
// period's last minute is the score by period's running total, the last is the final, the scoreboard follows, and the
// slider's handle sits on the chart's cursor.
import {test, expect} from '@playwright/test';
import {DESKTOP, PHONE, prepare, settled, go, noSidewaysScroll} from './site.js';

const END = p => p <= 4 ? 600 * p : 2400 + 300 * (p - 4);   // seconds of game time at the end of period p

async function openGame(page, pick, arg) {
  await page.goto('./');
  await settled(page);
  const code = await page.evaluate(pick, arg);
  await go(page, `#game/${code}`, () => document.body.classList.contains('gm-on') && !!document.querySelector('#gm-min'));
  return page.evaluate(c => fetch(`${META.path}games/${c}.json`).then(r => r.json()), code);
}
// [home score, away score, scoreboard showing a minute]
const board = page => page.evaluate(() => ['.gm-tm.h em', '.gm-tm.a em'].map(s => +document.querySelector(`#game ${s}`).textContent)
  .concat(document.querySelector('#game .gm-hero').classList.contains('at')));
const setMinute = (page, m) => page.$eval('#gm-min', (el, v) => { el.value = String(v); el.dispatchEvent(new Event('input', {bubbles: true})); }, m);
const value = page => page.$eval('#gm-min', el => +el.value);

for (const [name, dev, lang, theme] of [['desktop', DESKTOP, 'en', 'light'], ['phone', PHONE, 'tr', 'dark'], ['phone', PHONE, 'en', 'light'], ['desktop', DESKTOP, 'tr', 'dark']]) {
  test.describe(`${name} ${lang} ${theme}`, () => {
    test.use(dev);
    test('the timeline reads the score at every minute', async ({page}) => {
      const problems = await prepare(page, {lang, theme});
      const g = await openGame(page, () => META.games[0][0]);
      const mins = END(g.q.length) / 60;
      expect(g.sc.length, 'one score a minute, tip-off to the final').toBe(mins + 1);
      expect(await page.$eval('#gm-min', el => [+el.min, +el.max, +el.value])).toEqual([0, mins, mins]);
      expect(await board(page), 'the final shows until the reader moves').toEqual([g.hs, g.as, false]);
      for (let m = 0; m <= mins; m++) {
        await setMinute(page, m);
        const [h, a] = g.sc[m];
        expect(await board(page), `minute ${m}`).toEqual([h, a, true]);
        expect(await page.textContent('#gm-wp .gm-wp-at')).toContain(`${h} – ${a}`);
      }
      expect(g.sc[0]).toEqual([0, 0]);
      let h = 0, a = 0;
      for (const [i, [qh, qa]] of g.q.entries()) {
        h += qh; a += qa;
        expect(g.sc[END(i + 1) / 60], `end of period ${i + 1}`).toEqual([h, a]);
      }
      expect([h, a], 'the last minute is the final').toEqual([g.hs, g.as]);
      // the step buttons go a minute at a time and stop at the ends
      await setMinute(page, 1);
      await page.click('.gm-steps [data-min="-1"]');
      await page.click('.gm-steps [data-min="-1"]');
      expect(await value(page)).toBe(0);
      for (let i = 0; i < 3; i++) await page.click('.gm-steps [data-min="1"]');
      expect(await value(page)).toBe(3);
      expect((await board(page)).slice(0, 2)).toEqual(g.sc[3]);
      // the handle's centre is on the chart's cursor
      const [thumb, cur] = await page.evaluate(() => {
        const s = document.querySelector('#gm-min'), r = s.getBoundingClientRect(), c = document.querySelector('#gm-wp .gm-wp-cur').getBoundingClientRect();
        return [r.left + 11 + (+s.value / +s.max) * (r.width - 22), c.left];
      });
      expect(Math.abs(thumb - cur), 'handle under the cursor').toBeLessThanOrEqual(2);
      // the keyboard moves the slider too
      await page.focus('#gm-min');
      await page.keyboard.press('ArrowRight');
      expect(await value(page)).toBe(4);
      expect((await board(page)).slice(0, 2)).toEqual(g.sc[4]);
      // another tab and back keeps the minute
      await page.click('#game button[data-tab="box"]');
      expect(await board(page), 'the box score shows the final').toEqual([g.hs, g.as, false]);
      await page.click('#game button[data-tab="summary"]');
      expect(await value(page)).toBe(4);
      expect(await board(page)).toEqual([...g.sc[4], true]);
      if (name === 'desktop') {
        // a hover on the chart previews the minute under the pointer (score and scoreboard); leaving it goes back to the
        // slider's minute; a click holds the minute, and a real drag of the slider moves it
        const r = await page.$eval('#gm-wp', el => { const b = el.getBoundingClientRect(); return [b.left, b.top, b.width, b.height]; });
        const mins = END(g.q.length) / 60, at = f => Math.round(f * mins);
        await page.mouse.move(r[0] + r[2] * 0.8, r[1] + r[3] / 2);
        expect(await board(page), 'hover shows the minute under the pointer').toEqual([...g.sc[at(0.8)], true]);
        expect(await page.textContent('#gm-wp .gm-wp-at')).toContain(`${g.sc[at(0.8)][0]} – ${g.sc[at(0.8)][1]}`);
        await page.mouse.move(r[0] + r[2] / 2, r[1] - 80);
        expect(await board(page), 'back to minute 4').toEqual([...g.sc[4], true]);
        expect(await value(page)).toBe(4);
        await page.mouse.click(r[0] + r[2] * 0.25, r[1] + r[3] / 2);
        await page.mouse.move(r[0] + r[2] / 2, r[1] - 80);
        expect(await value(page), 'a click holds its minute').toBe(at(0.25));
        expect(await board(page)).toEqual([...g.sc[at(0.25)], true]);
        const s = await page.$eval('#gm-min', el => { const b = el.getBoundingClientRect(); return [b.left + 11, b.top + b.height / 2, b.width - 22]; });
        const x0 = s[0] + s[2] * at(0.25) / mins;
        await page.mouse.move(x0, s[1]);
        await page.mouse.down();
        for (let i = 1; i <= 8; i++) await page.mouse.move(x0 + i * s[2] / mins, s[1]);
        await page.mouse.up();
        expect(await value(page), 'a drag of the slider moves it minute by minute').toBe(at(0.25) + 8);
        expect(await board(page)).toEqual([...g.sc[at(0.25) + 8], true]);
      } else {
        // a tap on the chart chooses the minute under the finger
        const r = await page.$eval('#gm-wp', el => { const b = el.getBoundingClientRect(); return [b.left, b.top, b.width, b.height]; });
        const m = Math.round(0.6 * END(g.q.length) / 60);
        await page.touchscreen.tap(r[0] + r[2] * 0.6, r[1] + r[3] / 2);
        expect(await value(page), 'a tap chooses its minute').toBe(m);
        expect(await board(page)).toEqual([...g.sc[m], true]);
        await noSidewaysScroll(page, 'game page');
      }
      await setMinute(page, Math.round(mins * 0.55));
      await page.$eval('#gm-wp', el => el.scrollIntoView({block: 'center'}));
      await page.screenshot({path: `test-results/timeline-${name}-${lang}-${theme}.png`});
      expect(problems, 'the page reported errors').toEqual([]);
    });
  });
}

// overtime: five more minutes, each reading the play-by-play, the last the final
test.describe('overtime', () => {
  test.use(DESKTOP);
  test('the timeline runs through overtime', async ({page}) => {
    const problems = await prepare(page);
    const ot = await page.goto('./').then(() => settled(page)).then(() => page.evaluate(async () => {
      for (const [code] of META.games) { const g = await fetch(`${META.path}games/${code}.json`).then(r => r.json()); if (g.q.length > 4) return code; }
      return null;
    }));
    test.skip(!ot, 'no game this season has gone to overtime yet');
    const g = await openGame(page, c => c, ot);
    expect(await page.$eval('#gm-min', el => +el.max)).toBe(END(g.q.length) / 60);
    await page.click('.gm-steps [data-min="-1"]');
    expect(await value(page)).toBe(END(g.q.length) / 60 - 1);
    expect((await board(page)).slice(0, 2)).toEqual(g.sc.at(-2));
    expect(await page.textContent('#gm-wp .gm-wp-at small')).toMatch(/· 1:00$/);
    await setMinute(page, END(g.q.length) / 60);
    expect((await board(page)).slice(0, 2)).toEqual([g.hs, g.as]);
    await setMinute(page, 40);
    expect(await page.textContent('#gm-wp .gm-wp-at small'), 'the end of regulation reads as the fourth quarter').toMatch(/4 · 0:00$/);
    expect(problems, 'the page reported errors').toEqual([]);
  });
});
