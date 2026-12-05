// Real customer selection and printed invoices, using only the local demo API.
import { spawn } from 'node:child_process';
import { mkdir, writeFile } from 'node:fs/promises';
import { resolve } from 'node:path';
import assert from 'node:assert/strict';

const api = 'http://127.0.0.1:8010';
const health = await fetch(api + '/health');
assert.equal(health.headers.get('X-ANNCY-Mode'), 'fictional-volatile-demo', 'This check must use the isolated demonstration');
const output = resolve('../.qa/customer-branches');
await mkdir(output, {recursive:true});
const browser = spawn('C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe', [
  '--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
  '--disable-background-networking', '--disable-extensions', '--remote-debugging-port=9225',
  `--user-data-dir=${resolve(output, 'edge-' + Date.now())}`, 'about:blank',
], {windowsHide:true, stdio:'ignore'});
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
const errors = [], branchRequests = [];
let socket, call, evaluate, holdNext = false, failNext = false, heldRequest;
try {
  let page;
  for (let attempt = 0; attempt < 100; attempt++) {
    try { page = (await (await fetch('http://127.0.0.1:9225/json/list')).json()).find(row => row.type === 'page'); } catch {}
    if (page) break;
    await sleep(100);
  }
  assert(page, 'Edge DevTools did not start');
  socket = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { socket.onopen = resolve; socket.onerror = reject; });
  let sequence = 0;
  const pending = new Map();
  call = (method, params = {}) => new Promise((resolve, reject) => {
    const id = ++sequence;
    pending.set(id, {resolve, reject});
    socket.send(JSON.stringify({id, method, params}));
  });
  socket.onmessage = event => {
    const data = JSON.parse(event.data);
    if (data.id) {
      const request = pending.get(data.id);
      if (request) { pending.delete(data.id); data.error ? request.reject(new Error(JSON.stringify(data.error))) : request.resolve(data.result); }
    } else if (data.method === 'Runtime.exceptionThrown') errors.push(data.params.exceptionDetails);
    else if (data.method === 'Fetch.requestPaused') void (async () => {
      const {requestId, request} = data.params;
      if (request.method === 'GET' && /\/pos\/companies\/[^/]+\/branches$/.test(new URL(request.url).pathname)) {
        branchRequests.push(new URL(request.url).pathname);
        if (holdNext) { holdNext = false; heldRequest = requestId; return; }
        if (failNext) { failNext = false; await call('Fetch.failRequest', {requestId, errorReason:'Failed'}); return; }
      }
      await call('Fetch.continueRequest', {requestId});
    })().catch(error => errors.push(String(error)));
  };
  evaluate = async expression => {
    const result = await call('Runtime.evaluate', {expression, returnByValue:true, awaitPromise:true});
    if (result.exceptionDetails) throw new Error(JSON.stringify(result.exceptionDetails));
    return result.result.value;
  };
  const wait = async (expression, label) => {
    for (let attempt = 0; attempt < 200; attempt++) { if (await evaluate(expression)) return; await sleep(100); }
    throw new Error('Timed out: ' + label);
  };
  const edit = (name, value) => evaluate(`(()=>{const field=document.querySelector('[name="'+${JSON.stringify(name)}+'"]');field.value=${JSON.stringify(value)};field.dispatchEvent(new Event(field.tagName==='SELECT'?'change':'input',{bubbles:true}));})()`);
  const click = label => evaluate(`Array.from(document.querySelectorAll('button')).find(button=>button.textContent.trim()===${JSON.stringify(label)})?.click()`);
  const branchValues = () => evaluate(`Array.from(document.querySelector('[name="branch"]')?.options||[]).map(option=>option.value).filter(Boolean)`);
  const branchesReady = count => wait(`document.querySelector('[name="branch"]')?.options.length===${count + 1}&&!document.querySelector('[name="branch"]').disabled`, 'loaded branch list');
  const add = async product => { await edit('product', product); await wait(`!!document.querySelector('.selected-product')`, 'selected product'); await click('Add to sale'); await wait(`!!document.querySelector('.cart-line')`, 'cart'); };
  const chooseCustomer = async (id, count) => {
    const before = branchRequests.length;
    await edit('customer', id);
    await branchesReady(count);
    assert.equal(branchRequests.length, before + 1, 'Selecting a customer must make a fresh API request');
    assert.equal(branchRequests.at(-1), `/pos/companies/${id}/branches`);
  };
  await call('Runtime.enable');
  await call('Page.enable');
  await call('Fetch.enable', {patterns:[{urlPattern:api + '/*', requestStage:'Request'}]});
  await call('Emulation.setDeviceMetricsOverride', {width:1440, height:1000, deviceScaleFactor:1, mobile:false});
  await call('Page.navigate', {url:'http://127.0.0.1:4210'});
  await wait(`document.body.innerText.includes('Open demonstration')`, 'demo login');
  await click('Open demonstration');
  await wait(`document.querySelector('[name="customer"]')?.options.length>=4`, 'POS configuration');

  await chooseCustomer('anncy-trolley', 20);
  const trolleyBranches = await branchValues();
  assert(trolleyBranches.includes('trolley-mishref'));
  assert(trolleyBranches.every(id => id.startsWith('trolley-')));
  await add('trolley-rose-1');
  assert(await evaluate(`document.querySelector('.complete-sale').disabled`), 'Branch must be selected before checkout');
  await edit('branch', 'trolley-fintas');
  await wait(`!document.querySelector('.complete-sale').disabled`, 'branch enables checkout');
  await chooseCustomer('anncy-mutlaa', 5);
  assert.deepEqual(await branchValues(), ['mutlaa-n6', 'mutlaa-n9', 'mutlaa-n10', 'mutlaa-n11', 'mutlaa-n8']);
  assert.equal(await evaluate(`document.querySelector('[name="branch"]').value`), '', 'Old branch selection leaked to another customer');
  assert.equal(await evaluate(`document.querySelectorAll('.cart-line').length`), 0);

  // An earlier customer's response must not replace the current branch list.
  holdNext = true;
  await edit('customer', 'anncy-trolley');
  for (let attempt = 0; attempt < 100 && !heldRequest; attempt++) await sleep(50);
  assert(heldRequest, 'Branch request was not intercepted');
  assert.deepEqual(await branchValues(), [], 'Previous branches must clear while the next request loads');
  assert(await evaluate(`document.querySelector('[name="branch"]').disabled`));
  await chooseCustomer('anncy-mutlaa', 5);
  await edit('branch', 'mutlaa-n9');
  await call('Fetch.continueRequest', {requestId:heldRequest});
  heldRequest = null;
  await sleep(700);
  assert.deepEqual(await branchValues(), ['mutlaa-n6', 'mutlaa-n9', 'mutlaa-n10', 'mutlaa-n11', 'mutlaa-n8']);
  assert.equal(await evaluate(`document.querySelector('[name="branch"]').value`), 'mutlaa-n9');

  // An old failure must also be ignored after switching back to the same customer.
  holdNext = true;
  await edit('customer', 'anncy-trolley');
  for (let attempt = 0; attempt < 100 && !heldRequest; attempt++) await sleep(50);
  assert(heldRequest);
  await chooseCustomer('anncy-mutlaa', 5);
  await chooseCustomer('anncy-trolley', 20);
  await edit('branch', 'trolley-fintas');
  await call('Fetch.failRequest', {requestId:heldRequest, errorReason:'Failed'});
  heldRequest = null;
  await sleep(700);
  assert.deepEqual(await branchValues(), trolleyBranches);
  assert.equal(await evaluate(`document.querySelector('[name="branch"]').value`), 'trolley-fintas');
  assert(!await evaluate(`!!document.querySelector('.branch-error')`));

  failNext = true;
  await edit('customer', 'anncy-mutlaa');
  await wait(`!!document.querySelector('.branch-error')`, 'failed branch request');
  await add('mutlaa-balloon');
  assert.deepEqual(await branchValues(), [], 'Failed requests must not show fallback branches');
  assert(await evaluate(`document.querySelector('.complete-sale').disabled`), 'Branch failure must prevent checkout');
  await click('Retry branches');
  await branchesReady(5);
  await edit('branch', 'mutlaa-n10');
  await wait(`!document.querySelector('.complete-sale').disabled`, 'retried branches enable checkout');
  await click('Create unpaid invoice');
  await wait(`!!document.querySelector('.receipt-result a')`, 'Multaa invoice saved');
  const multaaPath = await evaluate(`document.querySelector('.receipt-result a').getAttribute('href')`);
  const multaa = await (await fetch(api + multaaPath, {headers:{Authorization:'Bearer local-fictional-demo'}})).json();
  assert.equal(multaa.branch_id, 'mutlaa-n10');
  assert.equal(multaa.branch_name_en, 'N10');
  await evaluate(`document.querySelector('.receipt-result a').click()`);
  await wait(`document.querySelector('.invoice-branch b')?.textContent==='N10'`, 'selected Multaa branch on invoice');
  await call('Emulation.setEmulatedMedia', {media:'print'});
  assert(await evaluate(`document.querySelector('.invoice-branch').getBoundingClientRect().height>0`), 'Branch missing from print layout');
  const pdf = await call('Page.printToPDF', {printBackground:true, preferCSSPageSize:true});
  await writeFile(resolve(output, 'multaa-n10-invoice.pdf'), Buffer.from(pdf.data, 'base64'));
  await call('Emulation.setEmulatedMedia', {media:''});

  await evaluate(`document.querySelector('nav a[href="/pos"]').click()`);
  await wait(`document.querySelector('[name="customer"]')?.options.length>=4`, 'return to POS');
  await chooseCustomer('anncy-trolley', 20);
  await edit('branch', 'trolley-fintas');
  await add('trolley-rose-1');
  await click('Create unpaid invoice');
  await wait(`!!document.querySelector('.receipt-result a')`, 'Trolley invoice saved');
  await evaluate(`document.querySelector('.receipt-result a').click()`);
  await wait(`document.querySelector('.invoice-branch b')?.textContent==='Fintas'`, 'English Trolley branch');
  await evaluate(`document.querySelectorAll('.nav-footer .nav-action')[0].click()`);
  await wait(`document.querySelector('.invoice-branch b')?.textContent==='الفنطاس'`, 'Arabic Trolley branch');
  const arabicPdf = await call('Page.printToPDF', {printBackground:true, preferCSSPageSize:true});
  await writeFile(resolve(output, 'trolley-fintas-invoice-ar.pdf'), Buffer.from(arabicPdf.data, 'base64'));
  await writeFile(resolve(output, 'trolley-fintas-invoice-ar.png'), Buffer.from((await call('Page.captureScreenshot', {captureBeyondViewport:true})).data, 'base64'));
  await evaluate(`document.querySelectorAll('.nav-footer .nav-action')[0].click()`);
  await evaluate(`document.querySelector('nav a[href="/pos"]').click()`);
  await wait(`document.querySelector('[name="customer"]')?.options.length>=4`, 'POS without branches');
  await edit('customer', 'anncy-saad');
  await add('saad-roses');
  await wait(`!document.querySelector('.complete-sale').disabled`, 'customers without branches can checkout');
  assert(!await evaluate(`!!document.querySelector('[name="branch"]')`));
  assert.deepEqual(errors, [], 'Browser runtime errors');
  process.stdout.write('PASS: fresh customer branch API requests, 20/5 isolated options, stale responses, failed requests and retry, selected branches saved and printed in English/Arabic, customers without branches\n');
} catch (error) {
  if (call) try { await writeFile(resolve(output, 'failure.png'), Buffer.from((await call('Page.captureScreenshot', {captureBeyondViewport:true})).data, 'base64')); } catch {}
  throw error;
} finally {
  if (call) try { await call('Browser.close'); } catch {}
  socket?.close();
  browser.kill();
}
