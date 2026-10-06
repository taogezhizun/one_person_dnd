const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const net = require('node:net');
const path = require('node:path');
const { chromium } = require(process.env.DND_PLAYWRIGHT_MODULE || 'playwright');
const root = path.resolve(__dirname, '../..');

async function inspectNarration(page, index) {
  return page.locator('.chat__content.md').nth(index).evaluate(element => ({
    heading: element.querySelector('h2')?.textContent,
    bold: element.querySelector('strong')?.textContent,
    emphasis: element.querySelector('em')?.textContent,
    safeHref: element.querySelector('a[href="https://example.com/harbor"]')?.getAttribute('href'),
    unsafeTags: element.querySelectorAll('script,iframe').length,
    unsafeAttributes: [...element.querySelectorAll('*')].flatMap(node => [...node.attributes]).filter(attribute => /^on/i.test(attribute.name) || /javascript:/i.test(attribute.value)).length,
    divs: element.querySelectorAll('div').length,
    rendered: !element.hasAttribute('data-md'),
  }));
}

(async () => {
  const probe = net.createServer();
  await new Promise(resolve => probe.listen(0, '127.0.0.1', resolve));
  const port = probe.address().port;
  await new Promise(resolve => probe.close(resolve));
  const server = spawn(process.env.DND_TEST_PYTHON || 'python3', [path.join(__dirname, 'markdown_fixture.py'), String(port)], {cwd:root, env:{...process.env, PYTHONPATH:path.join(root,'src'),DND_AUTH_REQUIRED:'0'},stdio:['ignore','pipe','pipe']});
  let logs = '';
  server.stderr.on('data', data => logs += data);
  let browser;
  try {
    const origin = `http://127.0.0.1:${port}`;
    for(let i=0;i<100;i++) {
      try { if((await fetch(origin+'/healthz')).ok) break; } catch {}
      await new Promise(resolve=>setTimeout(resolve,100));
    }
    browser = await chromium.launch({headless:true,...(process.env.DND_CHROME_PATH?{executablePath:process.env.DND_CHROME_PATH}:{})});
    const page = await browser.newPage();
    await page.addInitScript(() => { window.__dndXss = 0; });
    await page.goto(origin+'/game');
    await page.waitForFunction(() => document.querySelector('.chat__content.md')&&!document.querySelector('.chat__content.md').hasAttribute('data-md'));
    assert.equal(await page.evaluate(()=>window.DOMPurify.version), '3.4.16');
    const history = await inspectNarration(page, 0);
    assert.equal(history.heading, 'Harbor report');
    assert.equal(history.bold, 'Safe bold');
    assert.equal(history.emphasis, 'safe emphasis');
    assert.equal(history.safeHref, 'https://example.com/harbor');
    assert.equal(history.unsafeTags, 0);
    assert.equal(history.unsafeAttributes, 0);
    assert(history.divs > 0, 'Deep-nesting fixture must exercise the parser');
    // Adapted from upstream 3.4.16 test/fixtures/expect.mjs nesting regressions.
    const mutationCases = [
      '<form><math><mtext></form><form><mglyph><style><img src=x onerror=window.__dndXss=10>',
      '<math><mtext><table><mglyph><style><math href=javascript:window.__dndXss=11>CLICK</math>',
      '<math><mtext><table><mglyph><style><!--</style><img title="--&gt;&lt;img src=1 onerror=window.__dndXss=12&gt;">',
      '<form><math><mtext></form><form><mglyph><svg><mtext><style><path id="</style><img onerror=window.__dndXss=13 src>">',
      '<div>'.repeat(500)+'<math><mtext><table><mglyph><svg><mtext><style><path id="</style><img onerror=window.__dndXss=14 src>">'+'</div>'.repeat(500),
    ];
    const mutation = await page.evaluate(cases => cases.map(dirty => {
      let html = window.DOMPurify.sanitize(dirty);
      const probe = document.createElement('div');
      for(let round=0;round<2;round++) {
        probe.innerHTML = html;
        html = probe.innerHTML;
      }
      document.body.appendChild(probe);
      const unsafe = [...probe.querySelectorAll('*')].flatMap(node=>[...node.attributes]).filter(attribute=>/^on/i.test(attribute.name)||/javascript:/i.test(attribute.value)).length + probe.querySelectorAll('script,iframe').length;
      probe.remove();
      return {unsafe};
    }), mutationCases);
    assert(mutation.every(item=>item.unsafe===0),JSON.stringify(mutation));
    await page.locator('textarea[name="player_text"]').fill('Read the public report again.');
    await page.locator('[data-turn-submit]').click();
    await page.waitForFunction(() => document.querySelectorAll('.chat__content.md').length===2&&!document.querySelectorAll('.chat__content.md')[1].hasAttribute('data-md'));
    const final = await inspectNarration(page, 1);
    assert.deepEqual(final, history, 'History and SSE-final narration must use the same sanitizer');
    await page.waitForTimeout(200);
    assert.equal(await page.evaluate(()=>window.__dndXss), 0);
    await page.reload();
    await page.waitForFunction(() => document.querySelectorAll('.chat__content.md').length===2&&!document.querySelectorAll('.chat__content.md')[1].hasAttribute('data-md'));
    assert.deepEqual(await inspectNarration(page, 1), history);
    assert.equal(await page.evaluate(()=>window.__dndXss), 0);
    console.log(JSON.stringify({version:'3.4.16',history,final,mutationCases:mutation.length,xssExecuted:false,passed:true},null,2));
  } catch(error) { console.error(logs); throw error; }
  finally {
    if(browser) await browser.close();
    if(server.exitCode===null) {
      const exited = new Promise(resolve=>server.once('exit',resolve));
      server.kill('SIGTERM');
      await exited;
    }
  }
})().catch(error=>{console.error(error);process.exitCode=1;});
