const {chromium}=require(process.env.G16_PLAYWRIGHT_PATH||'playwright');
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
(async()=>{
  const browser=await chromium.launch({channel:'msedge',headless:true});
  const context=await browser.newContext({viewport:{width:1280,height:800},hasTouch:true});
  const page=await context.newPage(),errors=[];
  let workspaceLoads=0;
  page.on('request',request=>{
    if(new URL(request.url()).pathname==='/harness/'&&request.isNavigationRequest())workspaceLoads++;
  });
  page.on('pageerror',error=>errors.push(error.stack||error.message));
  try{
    await page.goto('https://localhost:18761');await page.waitForFunction(()=>state.auth?.local);
    await page.locator('#device-name').fill('Unified chat QA');
    await page.locator('#pair-code').fill(fs.readFileSync(path.join(__dirname,'../.state/private/pairing-code.txt'),'utf8').trim());
    await page.locator('#pair-form button').click();await page.waitForFunction(()=>state.paired&&state.auth?.owner&&state.socket?.readyState===WebSocket.OPEN);
    await page.locator('#more-toggle').click();
    await page.locator('[data-page="chat"]').click();
    const workspace=page.frameLocator('#workspace-frame');
    const draft=workspace.locator('textarea').first();
    await draft.fill('Unsent navigation check');
    for(const [width,height] of [[1280,800],[390,844]]){
      await page.setViewportSize({width,height});
      await page.locator('[data-page="home"]').click();
      assert.equal(await page.locator('#workspace-frame').isVisible(),false);
      await page.locator('#more-toggle').click();
      await page.locator('[data-page="chat"]').click();
      await draft.waitFor();
      assert.equal(await draft.inputValue(),'Unsent navigation check');
      const bounds=await page.locator('#workspace-frame').boundingBox();
      assert(bounds&&bounds.width>=width-32&&bounds.height>=height-130);
      assert.equal(await page.locator('.surface-bar').isVisible(),false);
      assert.equal(await workspace.locator('input[type="password"]').count(),0);
    }
    await page.evaluate(()=>{
      Object.defineProperty(document,'hidden',{configurable:true,value:true});
      document.dispatchEvent(new Event('visibilitychange'));
    });
    assert.equal(await page.locator('#workspace-frame').isVisible(),false);
    await page.evaluate(()=>{
      delete document.hidden;
      document.dispatchEvent(new Event('visibilitychange'));
    });
    await draft.waitFor();
    assert.equal(await draft.inputValue(),'Unsent navigation check');
    assert.equal(workspaceLoads,1);
    await page.locator('[data-page="home"]').click();
    await page.route('**/api/chat/status',route=>route.fulfill({json:{ready:false,locked:true,enabled:true}}));
    await page.locator('#workspace-frame').waitFor({state:'detached'});
    assert.deepEqual(errors,[]);
  }finally{
    await page.evaluate(async()=>{await fetch('/api/logout',{method:'POST',headers:{'Content-Type':'application/json'}})}).catch(()=>{});
    await context.close();await browser.close();
  }
})().catch(error=>{console.error(error.stack||String(error));process.exitCode=1});
