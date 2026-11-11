/* Browser smoke test. Requires Playwright in the test environment, not in the app. */
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const base = process.env.CIF_WEB_TEST_URL || 'http://127.0.0.1:18501';
const out = path.resolve('outputs/local_web_validation');
fs.mkdirSync(out, {recursive:true});
(async()=>{
  const browser = await chromium.launch({executablePath:process.env.CIF_TEST_BROWSER||'/usr/bin/google-chrome',headless:true,args:['--no-sandbox']});
  const context=await browser.newContext({viewport:{width:1440,height:1080},permissions:['clipboard-read','clipboard-write'],acceptDownloads:true});
  const page=await context.newPage(), errors=[], results={base,checks:[],jobs:[]};
  page.on('pageerror',e=>errors.push(e.message));
  const check=(name)=>{results.checks.push(name);console.log('PASS',name)};
  async function parse(){await page.locator('#parse').click();await page.waitForFunction(()=>document.querySelector('#status').textContent.includes('读取完成'),null,{timeout:90000});}
  async function generate(){await page.locator('#generate').click();await page.waitForFunction(()=>!document.querySelector('#cancel').classList.contains('hidden'),null,{timeout:20000});await page.waitForFunction(()=>document.querySelector('#cancel').classList.contains('hidden'),null,{timeout:240000});const id=await page.evaluate(()=>localStorage.getItem('cif-web-job'));const r=await page.request.get(base+'/api/jobs/'+id);const job=await r.json();assert.equal(job.status,'completed',JSON.stringify(job));results.jobs.push(job);return job;}
  try {
    await page.goto(base+'/');
    const imported='NaCl 晶体，空间群 Fm-3m (225)。';
    await page.locator('#file').setInputFiles({name:'utf8_bom.txt',mimeType:'text/plain',buffer:Buffer.from('\uFEFF'+imported)});
    await page.waitForFunction(t=>document.querySelector('#description').value===t,imported);check('txt_utf8_bom_import');
    await page.locator('#file').setInputFiles({name:'gb18030.txt',mimeType:'text/plain',buffer:Buffer.from('TmFDbCC+p8zlo6y/1bzkyLogRm0tM20gKDIyNSmhow==','base64')});
    await page.waitForFunction(t=>document.querySelector('#description').value===t,imported);check('txt_gb18030_import');
    await page.locator('#example').click();await parse();
    assert.match(await page.locator('#parsed').innerText(),/NaCl[\s\S]*225[\s\S]*总配位: 6/);check('text_parse');
    await page.locator('#search').uncheck();const textJob=await generate();
    assert.ok(textJob.result.cif_text.includes('data_NaCl'));check('text_generation');
    await page.frameLocator('#structure').locator('.plotly-graph-div').waitFor({timeout:60000});await page.waitForFunction(()=>{const f=document.querySelector('#structure'),p=f.contentDocument?.getElementById('crystal-view');if(!p)return false;const r=p.getBoundingClientRect();return r.top>=0&&r.top<5&&r.height<=f.clientHeight+2&&r.height>300});check('embedded_structure');
    await page.locator('[data-tab=cif]').click();await page.locator('#copy').click();assert.equal(await page.evaluate(()=>navigator.clipboard.readText()),textJob.result.cif_text);check('copy_full_cif');
    const downloadEvent=page.waitForEvent('download');await page.getByRole('link',{name:'下载 model.cif',exact:true}).click();const download=await downloadEvent;assert.equal(download.suggestedFilename(),'model.cif');await download.saveAs(path.join(out,'downloaded_NaCl.cif'));check('download_cif');
    await page.locator('[data-tab=structure]').click();await page.screenshot({path:path.join(out,'text_result.png'),fullPage:true});
    await page.reload();await page.locator('#results:not(.hidden)').waitFor();assert.equal(await page.locator('#cif').textContent(),textJob.result.cif_text);assert.match(await page.locator('#parsed').innerText(),/NaCl[\s\S]*225/);check('reload_recovers_task');
    const popupEvent=page.waitForEvent('popup');await page.locator('#toolkit').click();const popup=await popupEvent;await popup.waitForURL(/127\.0\.0\.1:\d+\/viewer\//, {timeout:90000});await popup.waitForLoadState('domcontentloaded');await popup.waitForTimeout(2000);assert.ok((await popup.content()).includes('dash'));await popup.screenshot({path:path.join(out,'crystal_toolkit.png')});await popup.close();check('crystal_toolkit_open');
    await page.locator('#mode-keywords').click();await page.locator('#formula').fill('ZnS');await page.locator('#next').click();await page.locator('#prototype').selectOption('zincblende');await page.locator('#next').click();await page.locator('#space-group').fill('216');await page.locator('#next').click();
    await page.locator('#cn-Zn-Zn').fill('0');await page.locator('#cn-Zn-S').fill('4');await page.locator('#shape-Zn').selectOption('tetrahedron');await page.locator('#cn-S-Zn').fill('4');await page.locator('#cn-S-S').fill('0');await page.locator('#shape-S').selectOption('tetrahedron');await page.locator('#next').click();await page.locator('#dimension').selectOption('3');await page.locator('#next').click();await page.locator('#lat-a').fill('5.41');await page.locator('#next').click();await page.waitForFunction(()=>document.querySelector('#parsed').textContent.includes('ZnS'));
    assert.match(await page.locator('#parsed').innerText(),/216[\s\S]*总配位: 4/);check('keyword_wizard');
    await page.screenshot({path:path.join(out,'keywords.png'),fullPage:true});
    // Exercise the local retrieval/search switch as well as direct prototype generation.
    await page.locator('#search').check();const keywordJob=await generate();assert.ok(keywordJob.result.cif_text.includes('data_ZnS'));check('keyword_generation_with_search');
    await page.locator('#mode-text').click();await page.locator('#example').click();await page.locator('#generate').click();await page.locator('#cancel:not(.hidden)').waitFor();await page.locator('#cancel').click();await page.waitForFunction(()=>document.querySelector('#status').textContent.includes('已终止'),null,{timeout:90000});check('cancel_from_browser');
    await page.locator('#description').fill('');await page.locator('#parse').click();await page.waitForFunction(()=>document.querySelector('#status').classList.contains('error'));assert.match(await page.locator('#status').innerText(),/非空/);check('empty_input_error');
    await page.setViewportSize({width:390,height:844});await page.screenshot({path:path.join(out,'mobile.png'),fullPage:true});assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth));check('narrow_layout');
    assert.deepEqual(errors,[]);check('no_page_javascript_errors');
    results.errors=errors;results.passed=true;
  } finally {fs.writeFileSync(path.join(out,'browser_results.json'),JSON.stringify(results,null,2));await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
