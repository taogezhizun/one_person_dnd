const assert = require('node:assert/strict');
const {spawn} = require('node:child_process');
const net = require('node:net');
const path = require('node:path');
const {chromium} = require(process.env.DND_PLAYWRIGHT_MODULE || 'playwright');
const root = path.resolve(__dirname, '../..');
const scenario = process.argv[2] || 'retry';

(async()=>{
  const probe=net.createServer();await new Promise(r=>probe.listen(0,'127.0.0.1',r));const port=probe.address().port;await new Promise(r=>probe.close(r));
  const server=spawn(process.env.DND_TEST_PYTHON||'python3',[path.join(__dirname,'markdown_fixture.py'),String(port),scenario],{cwd:root,env:{...process.env,PYTHONPATH:path.join(root,'src'),DND_AUTH_REQUIRED:'0'},stdio:['ignore','pipe','pipe']});let logs='';server.stderr.on('data',d=>logs+=d);let browser;
  try{
    const origin=`http://127.0.0.1:${port}`;for(let i=0;i<100;i++){try{if((await fetch(origin+'/healthz')).ok)break;}catch{}await new Promise(r=>setTimeout(r,100));}
    browser=await chromium.launch({headless:true,...(process.env.DND_CHROME_PATH?{executablePath:process.env.DND_CHROME_PATH}:{})});const page=await browser.newPage({viewport:{width:390,height:844}});page.on('dialog',d=>d.accept());await page.addInitScript(()=>{window.__dndXss=0;});let navigations=0;page.on('request',request=>{if(request.isNavigationRequest()&&request.url()===origin+'/game')navigations++;});
    const metrics=async()=>await(await page.request.get(origin+'/fixture/metrics')).json();
    await page.goto(origin+'/game');await page.locator('[data-advanced-inputs] summary').click();
    await page.locator('textarea[name=player_text]').fill('Inspect the register for concealed alterations.');await page.locator('input[name=tags]').fill('潜行');await page.locator('textarea[name=state_block]').fill('门边有木箱');
    await page.locator('[data-turn-submit]').click();await page.locator('#chat-history .notice--err').waitFor();await page.waitForFunction(()=>document.querySelector('#turn-form').dataset.turnInFlight!=='1');
    if(scenario==='reasons'){
      const notice=page.locator('#chat-history .notice--err');const displayed=await notice.innerText();assert(displayed.includes('The keeper needs a credible motive'));assert(displayed.includes('<img src=/reason-injection'));assert.equal(await notice.locator('img,script,iframe').count(),0);assert.equal(await page.evaluate(()=>window.__dndXss),0);assert.equal(navigations,1);const rejected=await metrics();assert.equal(rejected.review,2);assert.equal(rejected.narration,2);assert.equal(rejected.world,1);console.log(JSON.stringify({passed:true,scenario,displayed,refreshNeeded:false,xssExecuted:false},null,2));return;
    }
    const attempt=await page.locator('input[name=attempt_id]').inputValue();assert(attempt);const failed=await metrics();assert.equal(failed.rolls,1);assert.equal(failed.world,1);assert.equal(failed.narration,1);assert.equal(failed.review,1);
    await page.reload();assert.equal(await page.locator('input[name=tags]').inputValue(),'潜行');assert.equal(await page.locator('textarea[name=state_block]').inputValue(),'门边有木箱');assert.equal(await page.locator('input[name=attempt_id]').inputValue(),attempt);
    await page.evaluate(()=>localStorage.removeItem('one_person_dnd.turnTags.'+document.querySelector('input[name=session_id]').value));
    await page.reload();assert.equal(await page.locator('input[name=tags]').inputValue(),'潜行');assert.equal(await page.locator('input[name=attempt_id]').inputValue(),attempt);
    await page.locator('[data-turn-submit]').click();await page.waitForFunction(()=>document.querySelectorAll('.chat__content.md').length===2&&document.querySelector('#turn-form').dataset.turnInFlight!=='1');
    const retried=await metrics();assert.equal(retried.rolls,1);assert.equal(retried.world,1);assert.equal(retried.narration,1);assert.equal(retried.review,2);assert.equal(retried.adjudications,1);assert.equal(retried.attempts.length,1);assert.equal(retried.attempts[0].attempt_id,attempt);assert.equal(retried.attempts[0].phase,'published');assert.equal(await page.locator('input[name=attempt_id]').inputValue(),'');assert.equal(await page.locator('input[name=tags]').inputValue(),'潜行');
    const fields=['player_text','tags','state_block'];
    for(const name of fields){
      await page.evaluate(()=>{
        const session=document.querySelector('input[name=session_id]').value;
        localStorage.setItem('one_person_dnd.turnDraft.'+session,'Unsent retry fixture');localStorage.setItem('one_person_dnd.stateBlockDraft.'+session,'Synthetic context');localStorage.setItem('one_person_dnd.turnTags.'+session,'Synthetic tags');localStorage.setItem('one_person_dnd.turnAttempt.'+session,JSON.stringify({attempt_id:'synthetic-edit-identity',player_text:'Unsent retry fixture',tags:'Synthetic tags',state_block:'Synthetic context'}));
      });
      await page.reload();assert.equal(await page.locator('input[name=attempt_id]').inputValue(),'synthetic-edit-identity');await page.locator(`[name=${name}]`).fill('Explicit changed '+name);assert.equal(await page.locator('input[name=attempt_id]').inputValue(),'');
    }
    console.log(JSON.stringify({passed:true,failed,retried,extraRollsOnRetry:0,editedFieldsInvalidateIdentity:fields},null,2));
  }catch(error){console.error(logs);throw error;}finally{if(browser)await browser.close();if(server.exitCode===null){const exited=new Promise(r=>server.once('exit',r));server.kill('SIGTERM');await exited;}}
})().catch(error=>{console.error(error);process.exitCode=1;});
