/* Playwright acceptance; credentials and cookie state never enter the report. */
const {chromium}=require(process.env.CIF_PLAYWRIGHT_MODULE||'playwright');
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const base=process.env.CIF_WEB_TEST_URL||'http://127.0.0.1:18514';
const output=process.env.CIF_WEB_TEST_OUTPUT;
const localTLS=process.env.CIF_WEB_TEST_LOCAL_TLS==='1';
if(localTLS)assert.ok(['127.0.0.1','localhost'].includes(new URL(base).hostname));
assert.ok(output&&process.env.CIF_WEB_CREDENTIALS_FILE);
const credentials=Object.fromEntries(fs.readFileSync(process.env.CIF_WEB_CREDENTIALS_FILE,'utf8')
  .split(/\r?\n/).filter(x=>x.includes(':')).map(x=>{
    const at=x.indexOf(':');return [x.slice(0,at).trim(),x.slice(at+1).trim()]}));
fs.mkdirSync(output,{recursive:true});
(async()=>{
  const browser=await chromium.launch({executablePath:process.env.CIF_TEST_BROWSER||'/usr/bin/google-chrome',
    headless:true,args:['--no-sandbox','--no-proxy-server']});
  const result={base,checks:[],errors:[]},check=name=>{result.checks.push(name);console.log('PASS',name)};
  const newContext=options=>browser.newContext({ignoreHTTPSErrors:localTLS,...options});
  const track=page=>{page.on('pageerror',e=>result.errors.push(e.message));
    page.on('console',message=>{if(message.type()==='error'&&/Content Security Policy|Refused to execute/.test(message.text()))
      result.errors.push('Login script blocked by CSP')})};
  const fill=async page=>{await page.locator('#username').fill(credentials['用户名']);
    await page.locator('#password').fill(credentials['密码'])};
  const submit=async page=>{await page.getByRole('button',{name:'登录',exact:true}).click();
    await page.waitForURL(base+'/')};
  try{
    let context=await newContext({viewport:{width:1440,height:1000}}),page=await context.newPage();track(page);
    await page.goto(base+'/auth/login');
    assert.equal(await page.locator('#remember-account').isChecked(),false);
    assert.equal(await page.locator('#remember-login').isChecked(),false);
    await page.screenshot({path:path.join(output,'login_options.png'),fullPage:true});
    check('login_options_unchecked_by_default');
    await page.setViewportSize({width:390,height:844});
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth));
    await page.screenshot({path:path.join(output,'login_mobile.png'),fullPage:true});check('mobile_login_no_overflow');
    await page.setViewportSize({width:1440,height:1000});
    await fill(page);await page.locator('#remember-account').check();await page.locator('#remember-login').check();
    await submit(page);
    const cookies=await context.cookies(base),session=cookies.find(c=>c.name==='__Host-cif_session');
    assert.ok(session&&session.httpOnly&&session.secure);
    assert.ok(session.expires-Date.now()/1000>29*86400);check('remembered_cookie_has_30_day_expiry');
    const preference=await page.evaluate(()=>JSON.parse(localStorage.getItem('cif-login-preferences-v1')));
    assert.deepEqual(preference,{username:credentials['用户名'],autoLogin:true});
    assert.ok(!JSON.stringify(preference).includes(credentials['密码']));check('only_username_and_preference_in_local_storage');
    const styles=await page.evaluate(()=>{
      const props=['fontFamily','fontSize','paddingTop','paddingRight','borderRadius','width'];
      return ['#mode-text','#logout'].map(selector=>{const css=getComputedStyle(document.querySelector(selector));
        return props.map(key=>css[key])})});
    assert.deepEqual(styles[0],styles[1]);
    assert.equal(await page.locator('nav #logout').count(),1);
    await page.screenshot({path:path.join(output,'sidebar_logout.png'),fullPage:true});check('logout_matches_modeling_navigation');
    for(const route of ['/help','/feedback','/account','/admin']){
      await page.goto(base+route);assert.equal(await page.locator('nav #logout').count(),1)}
    check('logout_present_in_all_authenticated_pages');
    const state=await context.storageState();await context.close();
    context=await newContext({storageState:state,viewport:{width:1440,height:1000}});
    page=await context.newPage();track(page);await page.goto(base+'/auth/login');
    await page.waitForURL(base+'/');assert.equal((await context.request.get(base+'/api/me')).status(),200);
    check('new_browser_context_enters_without_password');
    const oldCookie=session.name+'='+session.value;
    await page.getByRole('button',{name:'退出登录',exact:true}).click();await page.waitForURL(base+'/auth/login');
    assert.equal(await page.locator('#username').inputValue(),credentials['用户名']);
    assert.equal(await page.locator('#password').inputValue(),'');
    assert.equal((await context.request.get(base+'/api/me')).status(),401);
    assert.equal((await context.request.get(base+'/api/me',{headers:{Cookie:oldCookie}})).status(),401);
    check('logout_revokes_remembered_cookie_and_keeps_saved_username');
    await page.locator('#remember-account').uncheck();await page.reload();
    assert.equal(await page.locator('#username').inputValue(),'');check('unchecking_forgets_username');
    await fill(page);await page.locator('#remember-login').uncheck();await submit(page);
    const ordinary=(await context.cookies(base)).find(c=>c.name==='__Host-cif_session');
    assert.ok(ordinary.expires-Date.now()/1000<=8*3600&&ordinary.expires-Date.now()/1000>7*3600);
    check('ordinary_login_keeps_eight_hour_expiry');
    await page.getByRole('button',{name:'退出登录',exact:true}).click();await page.waitForURL(base+'/auth/login');
    await context.close();
    context=await newContext();await context.addInitScript(()=>{
      for(const method of ['getItem','setItem','removeItem'])Object.defineProperty(Storage.prototype,method,{
        value(){throw new DOMException('Storage disabled','SecurityError')}})});
    page=await context.newPage();track(page);await page.goto(base+'/auth/login');await fill(page);
    await page.locator('#remember-account').check();await submit(page);
    assert.equal((await context.request.get(base+'/api/me')).status(),200);
    await page.getByRole('button',{name:'退出登录',exact:true}).click();await page.waitForURL(base+'/auth/login');
    check('login_works_when_browser_storage_is_disabled');
    await context.close();assert.deepEqual(result.errors,[]);check('no_javascript_or_csp_errors');result.passed=true;
  }finally{fs.writeFileSync(path.join(output,'browser_checks.json'),JSON.stringify(result,null,2));await browser.close()}
})().catch(error=>{console.error(error);process.exitCode=1});
