// Current company register: real browser, local demonstration API only.
import { spawn } from 'node:child_process';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { resolve } from 'node:path';
import assert from 'node:assert/strict';

const uiOrigin=new URL(process.env.ANNCY_QA_URL||'http://127.0.0.1:4210').origin;
const output=resolve('../.qa');await mkdir(output,{recursive:true});
const documentChecks=process.env.ANNCY_QA_DOCUMENTS==='1';
const offlineNames=process.env.ANNCY_QA_LOCAL_MODELS==='1';
const downloadRoot=resolve(output,'soa-download-'+Date.now());await mkdir(downloadRoot,{recursive:true});
const browser=spawn('C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',[
  '--headless=new','--disable-gpu','--no-first-run','--no-default-browser-check',
  '--disable-background-networking','--disable-extensions','--remote-debugging-port=9224',
  `--user-data-dir=${resolve(output,'simple-pos-edge-'+Date.now())}`,'about:blank',
],{windowsHide:true,stdio:'ignore'});
const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms));
const headers={Authorization:'Bearer local-fictional-demo'};
let socket,call,evaluate,loseSale=false,loseExpense=false,loseReceipt=false,loseReturn=false,loseCorrection=false,loseCompany=false,losePrice=false,loseProof=false;
const errors=[],requests=[],sales=[],expenses=[],receipts=[],returns=[],corrections=[],createdCompanies=[],priceUpdates=[],proofUpdates=[];
const today=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Kuwait',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());
const monthStart=today.slice(0,7)+'-01';
const receiptReference='QA-RECEIPT-'+Date.now();
const amountText=fils=>(fils/1000).toFixed(3);
const companyAccounts=async()=>{const response=await fetch('http://127.0.0.1:8010/reports/company-accounts?as_of='+today,{headers});if(!response.ok)throw new Error(await response.text());return response.json();};
const expenseDescription='QA packaging cost '+Date.now();
try{
  let page;
  for(let n=0;n<100;n++){try{page=(await(await fetch('http://127.0.0.1:9224/json/list')).json()).find(p=>p.type==='page');if(page)break;}catch{}await sleep(100);}
  assert(page,'Edge DevTools did not start');socket=new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((resolve,reject)=>{socket.onopen=resolve;socket.onerror=reject;});
  let id=0;const pending=new Map();
  call=(method,params={})=>new Promise((resolve,reject)=>{const request=++id;pending.set(request,{resolve,reject});socket.send(JSON.stringify({id:request,method,params}));});
  socket.onmessage=event=>{const data=JSON.parse(event.data);
    if(data.id){const p=pending.get(data.id);if(p){pending.delete(data.id);data.error?p.reject(new Error(JSON.stringify(data.error))):p.resolve(data.result);}}
    else if(data.method==='Runtime.exceptionThrown')errors.push(data.params.exceptionDetails);
    else if(data.method==='Network.requestWillBeSent'){const request=data.params.request;if(request.url.startsWith('http://127.0.0.1:8010'))requests.push(new URL(request.url).pathname);}
    else if(data.method==='Fetch.requestPaused')void(async()=>{
      const {requestId,request}=data.params;const path=new URL(request.url).pathname;
      const isCorrection=/^\/invoices\/[^/]+\/mark-unpaid$/.test(path);
      const isPrice=/^\/pos\/companies\/[^/]+\/prices$/.test(path);
      const isProof=/^\/invoices\/[^/]+\/receipt-proof$/.test(path);
      if(request.method==='POST'&&(['/invoices','/expenses','/customer-payments','/returns','/company-returns','/pos/companies'].includes(path)||isCorrection||isPrice||isProof)){
        const key=Object.entries(request.headers).find(([name])=>name.toLowerCase()==='idempotency-key')?.[1];
        const records={'/invoices':sales,'/expenses':expenses,'/customer-payments':receipts,'/returns':returns,'/company-returns':returns,'/pos/companies':createdCompanies};
        (isProof?proofUpdates:isCorrection?corrections:isPrice?priceUpdates:records[path]).push({body:request.postData,key});
        if(path==='/invoices'&&loseSale||path==='/expenses'&&loseExpense||path==='/customer-payments'&&loseReceipt||(path==='/returns'||path==='/company-returns')&&loseReturn||path==='/pos/companies'&&loseCompany||isCorrection&&loseCorrection||isPrice&&losePrice||isProof&&loseProof){
          if(isProof)loseProof=false;else if(isPrice)losePrice=false;else if(path==='/pos/companies')loseCompany=false;else if(isCorrection)loseCorrection=false;else if(path==='/invoices')loseSale=false;else if(path==='/expenses')loseExpense=false;else if(path==='/customer-payments')loseReceipt=false;else loseReturn=false;
          const result=await fetch(request.url,{method:'POST',headers:{...headers,'Content-Type':'application/json','Idempotency-Key':key},body:request.postData});
          assert(result.ok,await result.text());
          await call('Fetch.fulfillRequest',{requestId,responseCode:503,responseHeaders:[{name:'Content-Type',value:'application/json'},{name:'Access-Control-Allow-Origin',value:uiOrigin}],body:Buffer.from(JSON.stringify({detail:'QA interrupted response after commit'})).toString('base64')});return;
        }
      }
      await call('Fetch.continueRequest',{requestId});
    })().catch(error=>errors.push(String(error)));
  };
  evaluate=async expression=>{const result=await call('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(result.exceptionDetails)throw new Error(JSON.stringify(result.exceptionDetails));return result.result.value;};
  const wait=async(expression,label)=>{for(let n=0;n<150;n++){if(await evaluate(`!!(${expression})`))return;await sleep(100);}throw new Error('Timed out: '+label+' '+await evaluate('document.body.innerText.slice(0,1800)'));};
  const click=label=>evaluate(`Array.from(document.querySelectorAll('button')).find(b=>b.textContent.trim()===${JSON.stringify(label)})?.click()`);
  const edit=(name,value)=>evaluate(`(()=>{const input=document.querySelector('[name="'+${JSON.stringify(name)}+'"]');input.value=${JSON.stringify(value)};input.dispatchEvent(new Event(input.tagName==='SELECT'?'change':'input',{bubbles:true}));})()`);
  const nav=async path=>{await evaluate(`document.querySelector('nav a[href=${JSON.stringify(path)}]').click()`);await wait(`location.pathname===${JSON.stringify(path)}`,'navigation '+path);};
  const add=async id=>{await edit('product',id);await wait(`document.querySelector('.selected-product')`,'selected product');await click('Add to sale');await wait(`document.querySelector('.cart-line')`,'cart line');};
  const assertDesktopShell=async()=>{
    const state=await evaluate(`(()=>{
      const side=document.querySelector('.side'),bar=document.querySelector('.app-topbar');
      const icon=document.querySelector('.sidebar-workspace svg');
      const sideBox=side.getBoundingClientRect(),barBox=bar.getBoundingClientRect();
      return {
        sidebarColor:getComputedStyle(side).backgroundColor,
        mobileBrand:getComputedStyle(document.querySelector('.mobile-brand')).display,
        closeButton:document.querySelector('.sidebar-close')?getComputedStyle(document.querySelector('.sidebar-close')).display:'none',
        brandingIconBounded:!icon||icon.getBoundingClientRect().width<=32&&icon.getBoundingClientRect().height<=32,
        topbarColumn:getComputedStyle(bar).gridColumnStart,
        topbarOutsideSidebar:barBox.left>=sideBox.right-1,
        profileLayout:getComputedStyle(document.querySelector('.topbar-user')).display,
        profileNameLayout:getComputedStyle(document.querySelector('.topbar-user strong')).display,
      };
    })()`);
    assert.equal(state.sidebarColor,'rgb(23, 61, 50)','Shared workspace stylesheet is missing or overridden: sidebar has the legacy colour');
    assert.equal(state.mobileBrand,'none','Desktop unexpectedly exposes the mobile header brand');
    assert.equal(state.closeButton,'none','Desktop unexpectedly exposes the mobile navigation close button');
    assert(state.brandingIconBounded,'Sidebar branding SVG is unstyled or oversized');
    assert.equal(state.topbarColumn,'2','Topbar is using the old full-width grid layout');
    assert(state.topbarOutsideSidebar,'Topbar overlaps the desktop sidebar');
    assert.equal(state.profileLayout,'flex','Profile layout is missing the shared workspace styles');
    assert.equal(state.profileNameLayout,'block','Profile name and company are running together');
  };
  await call('Runtime.enable');await call('Page.enable');await call('Network.enable');
  await call('Browser.setDownloadBehavior',{behavior:'allow',downloadPath:downloadRoot});
  await call('Fetch.enable',{patterns:[{urlPattern:'http://127.0.0.1:8010/*',requestStage:'Request'}]});
  await call('Emulation.setDeviceMetricsOverride',{width:1440,height:1100,deviceScaleFactor:1,mobile:false});
  await call('Page.navigate',{url:uiOrigin});
  await wait(`document.body.innerText.includes('Open demonstration')`,'demo login');
  await writeFile(resolve(output,'professional-ui-login.png'),Buffer.from((await call('Page.captureScreenshot',{captureBeyondViewport:true})).data,'base64'));
  await click('Open demonstration');
  await wait(`location.pathname==='/pos'&&document.querySelector('[name="customer"]')?.options.length===4`,'customer-first POS');
  await assertDesktopShell();
  assert.deepEqual(await evaluate(`Array.from(document.querySelectorAll('nav a')).map(a=>a.getAttribute('href'))`),['/pos','/companies','/company-prices','/invoices','/statements','/payments','/returns','/expenses']);
  const openingAccounts=await companyAccounts();
  assert.equal(openingAccounts.companies.length,3,'Company overview must include all three configured companies');
  const openingSaad=openingAccounts.companies.find(row=>row.customer.id==='anncy-saad');assert(openingSaad,'Saad account is missing');
  const openingBalance=openingSaad.balance_fils;
  const openingTrolley=openingAccounts.companies.find(row=>row.customer.id==='anncy-trolley');assert(openingTrolley,'Trolley account is missing');
  assert(await evaluate(`document.querySelector('[name="product"]').disabled`));
  assert.equal(await evaluate(`document.querySelector('[name="company"]').value`),'Anncy Flowers');
  for(const [customer,count,name,price] of [['anncy-trolley',4,'Bouquet rose','8.093'],['anncy-mutlaa',6,'Zohour Banch','4.500'],['anncy-saad',5,'Astomeriya','3.400']]){
    await edit('customer',customer);await wait(`document.querySelector('[name="product"]').options.length===${count+1}`,'customer catalogue');
    assert.equal(await evaluate(`document.querySelector('[name="product"]').options[1].textContent.trim()`),name,'Product dropdown must contain names only');
    assert(!await evaluate(`Array.from(document.querySelector('[name="product"]').options).some(option=>/KWD|\\d+\\.\\d{3}/.test(option.textContent))`),'Product dropdown includes a price');
    const firstProduct=await evaluate(`document.querySelector('[name="product"]').options[1].value`);await edit('product',firstProduct);
    await wait(`document.querySelector('.selected-product strong')?.textContent.includes('${price}')`,'customer unit price is shown separately');
    assert.equal(await evaluate(`document.querySelector('[name="payment-status"]').value`),'unpaid','Company sales must default to unpaid');
    assert(!await evaluate(`!!document.querySelector('[name="payment-method"]')`),'Unpaid sale unexpectedly asks for a received-payment method');
    assert.equal(await evaluate(`document.querySelector('[name="discount-type"]').value`),'none');
    assert.equal(await evaluate(`document.querySelector('[name="discount-value"]').value`),'0');
  }
  await add('saad-rose-baby');assert(await evaluate(`document.querySelector('.selected-product strong').textContent.includes('4.000')`));
  await evaluate(`document.querySelector('.quantity-stepper button:last-child').click()`);await wait(`document.querySelector('.cart-line input').value==='2'`,'increase quantity control');
  await evaluate(`document.querySelector('.quantity-stepper button:first-child').click()`);await wait(`document.querySelector('.cart-line input').value==='1'`,'decrease quantity control');
  await edit('product-search','liliyem');await wait(`!document.querySelector('.selected-product')&&document.querySelector('[name="product"]').options.length===2`,'search clears the previous selection');
  await edit('product-search','895060123734');await evaluate(`document.querySelector('[name="product-search"]').dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}))`);
  await wait(`document.querySelectorAll('.cart-line').length===2&&document.querySelector('.selected-product strong').textContent.includes('4.500')`,'barcode adds the correct customer product');
  await edit('customer','anncy-mutlaa');await wait(`document.querySelectorAll('.cart-line').length===0`,'switch clears old customer cart');
  await add('mutlaa-baby-rose');assert(await evaluate(`document.querySelector('.selected-product strong').textContent.includes('6.250')`));
  await edit('customer','anncy-saad');await add('saad-liliyem');
  assert.equal(await evaluate(`document.querySelector('[name="discount-type"]').value`),'none');
  assert.equal(await evaluate(`document.querySelector('[name="discount-value"]').value`),'0');
  await evaluate(`(()=>{const input=document.querySelector('.cart-line input');input.value='1.5';input.dispatchEvent(new Event('input',{bubbles:true}));input.blur();})()`);
  await wait(`document.querySelector('.quantity-error')&&document.querySelector('.cart .primary.full').disabled`,'fractional quantity blocked');
  await evaluate(`(()=>{const input=document.querySelector('.cart-line input');input.value='16';input.dispatchEvent(new Event('input',{bubbles:true}));})()`);
  assert.equal(await evaluate(`document.querySelector('[name="payment-status"]').value`),'unpaid');
  await evaluate(`document.querySelector('.sale-extras summary').click()`);await wait(`document.querySelector('.sale-extras').open`,'optional order details');await edit('po-number','PO-SIMPLE-QA');
  await wait(`document.querySelector('.cart .total bdi').textContent.includes('72.000')&&!document.querySelector('.cart .primary.full').disabled`,'bill total and payment');
  await writeFile(resolve(output,'simple-pos-desktop.png'),Buffer.from((await call('Page.captureScreenshot',{captureBeyondViewport:true})).data,'base64'));
  loseSale=true;await click('Create unpaid invoice');await wait(`document.body.innerText.includes('Retry original sale')`,'uncertain sale retry');
  assert(await evaluate(`document.querySelector('[name="customer"]').disabled&&document.querySelector('[name="product"]').disabled`));
  await click('Retry original sale');await wait(`document.querySelector('.receipt-result a')`,'official invoice');
  assert.deepEqual(sales[0],sales[1]);
  const saleBody=JSON.parse(sales[0].body);assert.equal(saleBody.branch_id,null);assert(!('warehouse_id' in saleBody)&&!('channel_id' in saleBody));
  const invoicePath=await evaluate(`document.querySelector('.receipt-result a').getAttribute('href')`);
  const invoice=await(await fetch('http://127.0.0.1:8010'+invoicePath,{headers})).json();
  assert.equal(invoice.total_fils,72000);assert.equal(invoice.inventory_tracked,false);assert.equal(invoice.po_number,'PO-SIMPLE-QA');
  assert.equal(invoice.payment_method,'on_account','A sale with no received-payment choice must remain outstanding');
  assert.equal(saleBody.payment_method,'on_account');
  await evaluate(`document.querySelector('.receipt-result a').click()`);await wait(`document.querySelector('.invoice-paper')`,'invoice detail');
  assert(!await evaluate(`document.body.innerText.includes('Channel · branch')`));
  assert(!await evaluate(`document.querySelector('.invoice-footer').textContent.includes('Employee reference')||document.querySelector('.invoice-footer').textContent.includes('Invoice reference')`));
  await writeFile(resolve(output,'professional-ui-invoice.png'),Buffer.from((await call('Page.captureScreenshot',{captureBeyondViewport:true})).data,'base64'));
  const pdf=await call('Page.printToPDF',{printBackground:true,preferCSSPageSize:true});await writeFile(resolve(output,'simple-pos-invoice.pdf'),Buffer.from(pdf.data,'base64'));
  assert(await evaluate(`!!document.querySelector('[name="invoice-receipt-photo"]')`),'Invoice is missing the stamped photo upload field');
  if(documentChecks){
    await call('DOM.enable');const document=await call('DOM.getDocument');
    const fileInput=await call('DOM.querySelector',{nodeId:document.root.nodeId,selector:'[name="invoice-receipt-photo"]'});
    loseProof=true;await call('DOM.setFileInputFiles',{nodeId:fileInput.nodeId,files:[resolve('public/branding/anncy-logo.jpg')]});
    await wait(`document.body.innerText.includes('Retry saving proof')`,'receipt proof retry after committed response interruption');
    assert(await evaluate(`document.querySelector('[name="invoice-receipt-photo"]').disabled`),'Unconfirmed proof must keep its original file');
    await click('Retry saving proof');await wait(`document.body.innerText.includes('Stamped invoice saved as customer receipt proof.')`,'stamped photo saved');
    assert.deepEqual(proofUpdates[0],proofUpdates[1],'Proof retry changed its file or key');
    const confirmed=await(await fetch('http://127.0.0.1:8010'+invoicePath,{headers})).json();
    assert(confirmed.receipt_proof?.file_id,'Uploaded photo was not linked to the invoice');
    assert.deepEqual({...confirmed,receipt_proof:null},invoice,'Photo upload changed the issued invoice or balance state');
    const privatePhoto=await(await fetch('http://127.0.0.1:8010'+invoicePath+'/receipt-proof/download-url',{headers})).json();
    const image=await fetch(privatePhoto.download_url);assert(image.ok);assert((await image.arrayBuffer()).byteLength>0);
    await writeFile(resolve(output,'invoice-receipt-proof.png'),Buffer.from((await call('Page.captureScreenshot',{captureBeyondViewport:true})).data,'base64'));
    await call('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true});await sleep(200);
    assert(await evaluate(`document.documentElement.scrollWidth<=innerWidth`),'mobile invoice photo field overflow');
    await writeFile(resolve(output,'invoice-receipt-proof-mobile.png'),Buffer.from((await call('Page.captureScreenshot',{captureBeyondViewport:true})).data,'base64'));
    await call('Emulation.setDeviceMetricsOverride',{width:1440,height:1100,deviceScaleFactor:1,mobile:false});
  }
  await nav('/invoices');await wait(`document.querySelectorAll('tbody tr').length>0`,'invoice journal');
  await assertDesktopShell();
  assert(!await evaluate(`Array.from(document.querySelectorAll('th')).some(th=>th.textContent.trim()==='Branch')`));
  await writeFile(resolve(output,'professional-ui-invoices.png'),Buffer.from((await call('Page.captureScreenshot',{captureBeyondViewport:true})).data,'base64'));
  // Company account: a 72 KWD credit sale, a 12 KWD receipt, then a 9 KWD return credit.
  // Use the pre-run balance so the QA script remains safe to repeat in one demo session.
  const selectSaadStatement=async expected=>{
    await wait(`document.querySelector('[name="statement-customer"]')&&!document.querySelector('[name="statement-customer"]').disabled`,'SOA customer selector');
    await edit('statement-customer','anncy-saad');await click('Show statement');
    await wait(`document.querySelector('.statement-closing-balance')?.textContent.includes('${amountText(expected)}')`,'selected company statement balance');
    await wait(`document.querySelector(".company-account-card[data-customer-id='anncy-saad'] .company-current-balance")?.textContent.includes('${amountText(expected)}')`,'current company outstanding');
  };
  await nav('/statements');await selectSaadStatement(openingBalance+72000);
  assert.equal((await companyAccounts()).companies.find(row=>row.customer.id==='anncy-saad').balance_fils,openingBalance+72000);
  await edit('account-kind','receipt');await edit('account-amount','12.000');await edit('account-method','bank_transfer');
  await edit('account-reference',receiptReference);await edit('account-reason','QA company payment received');
  loseReceipt=true;await click('Record payment');await wait(`document.body.innerText.includes('Retry original request')`,'uncertain company receipt retry');
  assert(await evaluate(`document.querySelector('.account-entry fieldset').disabled`),'uncertain receipt fields must stay frozen');
  await click('Retry original request');await wait(`document.querySelector(".company-account-card[data-customer-id='anncy-saad'] .company-current-balance")?.textContent.includes('${amountText(openingBalance+60000)}')`,'receipt reduces outstanding');
  assert.deepEqual(receipts[0],receipts[1],'receipt retry changed its original key or body');
  assert.equal((await companyAccounts()).companies.find(row=>row.customer.id==='anncy-saad').balance_fils,openingBalance+60000);
  await wait(`document.querySelector('.soa-table')?.textContent.includes(${JSON.stringify(receiptReference)})`,'receipt reference in company SOA');

  await nav('/returns');await wait(`document.querySelector('[name="return-customer"]')?.options.length===4`,'goods return customers');
  await edit('return-customer','anncy-saad');
  assert.equal(await evaluate(`document.querySelector('[name="return-invoice-number"]')?.tagName`),'INPUT','Invoice No. input is missing');
  assert.equal(await evaluate(`!!document.querySelector('[name="return-start"]')`),false,'Return page still asks for invoice date filters');
  await wait(`Array.from(document.querySelector('[name="return-product"]')?.options||[]).some(option=>option.value==='saad-liliyem')`,'company sold products available without an invoice picker');
  assert.deepEqual(await evaluate(`Array.from(document.querySelector('[name="return-product"]').options).map(option=>option.value).filter(Boolean).sort()`),['saad-astomeriya','saad-crazy','saad-liliyem','saad-rose-baby','saad-roses'],'Return dropdown must include the full company catalogue');
  await edit('return-product','saad-liliyem');await edit('return-quantity','2');await edit('return-condition','good');
  await wait(`document.querySelector('.return-selected-product')?.textContent.trim()==='Liliyem'`,'selected sold product name below dropdown');
  const goodsReturnReason='QA goods returned by company '+Date.now(),goodsReturnInvoice='QA-INV-'+Date.now();await edit('return-reason',goodsReturnReason);
  assert(await evaluate(`document.querySelector('[name="return-invoice-number"]').required`),'Invoice / Bill No. must be mandatory');
  assert(await evaluate(`document.querySelector('.return-form button[type="submit"]').disabled`),'Return must require an invoice / bill number');
  await edit('return-invoice-number','   ');assert(await evaluate(`document.querySelector('.return-form button[type="submit"]').disabled`),'Whitespace must not satisfy the required invoice / bill number');
  await edit('return-invoice-number',goodsReturnInvoice);const returnDay=await evaluate(`document.querySelector('[name="return-date"]').value`);
  loseReturn=true;await click('Record goods return');await wait(`document.body.innerText.includes('Retry original return')`,'uncertain goods return retry');
  assert(await evaluate(`(()=>{const input=document.querySelector('[name="return-quantity"]');return input.disabled||input.closest('fieldset')?.disabled;})()`),'uncertain return fields must stay frozen');
  assert(await evaluate(`document.querySelector('[name="return-invoice-number"]').closest('fieldset').disabled`),'Invoice No. must stay frozen for a return retry');
  await click('Retry original return');await wait(`document.querySelector('.return-result')&&document.body.innerText.includes('Goods return recorded.')`,'goods return saved');
  assert.deepEqual(returns[0],returns[1],'goods return retry changed its original key or body');
  const returnBody=JSON.parse(returns[0].body);
  assert.equal(returnBody.invoice_reference,goodsReturnInvoice,'Return retry lost the entered invoice number');
  assert(!('invoice_id' in returnBody),'Return request should not require an invoice');assert.equal(returnBody.product_id,'saad-liliyem');assert.equal(returnBody.qty_milli,2000);
  assert(!('warehouse_id' in returnBody),'simple goods return unexpectedly requires a warehouse');
  assert.equal((await companyAccounts()).companies.find(row=>row.customer.id==='anncy-saad').balance_fils,openingBalance+51000);
  const historyResponse=await fetch('http://127.0.0.1:8010/company-returns?'+new URLSearchParams({customer_id:'anncy-saad',start:monthStart,end:today}),{headers});
  assert(historyResponse.ok,await historyResponse.clone().text());const history=await historyResponse.json();
  const recordedReturns=history.items.filter(row=>row.reason===goodsReturnReason&&row.product_id==='saad-liliyem');
  assert.equal(recordedReturns.length,1,'retry duplicated the goods return');assert.equal(recordedReturns[0].refund_fils,9000);
  assert.equal(recordedReturns[0].date,returnDay);
  assert.equal(recordedReturns[0].invoice_reference,goodsReturnInvoice,'Return history lost the entered invoice number');
  await wait(`document.querySelector('.return-history-panel')?.textContent.includes(${JSON.stringify(goodsReturnInvoice)})`,'entered invoice number displayed in return history');
  assert.equal(await evaluate(`document.querySelector('.return-history-panel tbody tr td:first-child').textContent.trim()`),returnDay,'Return records must show only the date in the first column');
  assert(await evaluate(`!new RegExp('RET-[A-F0-9]{12}').test(document.querySelector('.return-history-panel').textContent+document.querySelector('.return-result').textContent)`),'Internal return IDs must not appear in return records or confirmation');
  assert.equal(await evaluate(`document.querySelector('[name="return-invoice-number"]').value`),'','Saved invoice number should clear for the next return');
  await writeFile(resolve(output,'goods-returns.png'),Buffer.from((await call('Page.captureScreenshot',{captureBeyondViewport:true})).data,'base64'));
  await call('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true});await sleep(300);
  assert(await evaluate(`document.documentElement.scrollWidth<=innerWidth`),'mobile goods returns overflow');
  await writeFile(resolve(output,'goods-returns-mobile.png'),Buffer.from((await call('Page.captureScreenshot',{captureBeyondViewport:true})).data,'base64'));
  await call('Emulation.setDeviceMetricsOverride',{width:1440,height:1100,deviceScaleFactor:1,mobile:false});
  await nav('/statements');await selectSaadStatement(openingBalance+51000);
  await wait(`document.querySelector('.soa-table')?.textContent.includes(${JSON.stringify(goodsReturnInvoice)})`,'entered invoice / bill number shown on SOA');
  assert(await evaluate(`!new RegExp('RET-[A-F0-9]{12}').test(document.querySelector('.soa-table').textContent)`),'SOA must use invoice / bill numbers for returns');
  assert(await evaluate(`document.querySelector('.soa-table')?.textContent.includes('9.000')`),'return credit is absent from company SOA');
  if(documentChecks)assert(await evaluate(`!!document.querySelector('.soa-proof-view')`),'SOA is missing the saved stamped photo link');
  await click('Download PDF');let downloadedPdf;
  for(let attempt=0;attempt<150;attempt++){try{downloadedPdf=await readFile(resolve(downloadRoot,`ANNCY-SOA-SAA-${monthStart}-${today}.pdf`));if(downloadedPdf.subarray(0,5).toString()==='%PDF-')break;}catch{}await sleep(100);}
  assert(downloadedPdf?.subarray(0,5).toString()==='%PDF-','SOA download icon did not save a PDF file');
  await writeFile(resolve(output,'company-soa-downloaded.pdf'),downloadedPdf);
  await writeFile(resolve(output,'company-soa.png'),Buffer.from((await call('Page.captureScreenshot',{captureBeyondViewport:true})).data,'base64'));
  await writeFile(resolve(output,'company-soa.pdf'),Buffer.from((await call('Page.printToPDF',{printBackground:true,preferCSSPageSize:true})).data,'base64'));
  const exportResponse=await fetch('http://127.0.0.1:8010/exports/statement.xlsx?'+new URLSearchParams({customer_id:'anncy-saad',start:monthStart,end:today}),{headers});
  assert(exportResponse.ok,await exportResponse.clone().text());const workbook=Buffer.from(await exportResponse.arrayBuffer());assert.equal(workbook.subarray(0,2).toString(),'PK');await writeFile(resolve(output,'company-soa.xlsx'),workbook);

  // Only an explicit received-payment choice may settle a sale at checkout.
  // Correcting an accidental paid sale must restore the amount due without changing its invoice source.
  await nav('/pos');await wait(`document.querySelector('[name="customer"]')?.options.length===4`,'POS ready for received-payment test');
  await edit('customer','anncy-trolley');await add('trolley-bouquet-rose');
  await wait(`document.querySelector('[name="branch"]')?.options.length===20&&!document.querySelector('[name="branch"]').disabled`,'Trolley branches');await edit('branch','trolley-fintas');
  await evaluate(`(()=>{const input=document.querySelector('.cart-line input');input.value='20';input.dispatchEvent(new Event('input',{bubbles:true}));})()`);
  await wait(`document.querySelector('.cart .total bdi').textContent.includes('161.860')`,'Trolley screenshot total');
  assert.equal(await evaluate(`document.querySelector('[name="payment-status"]').value`),'unpaid');
  await edit('payment-status','received');await wait(`document.querySelector('[name="payment-method"]')`,'received-payment method is required');
  assert(await evaluate(`document.querySelector('.cart .primary.full').disabled`),'Received-payment checkout must require an explicit method');
  await edit('payment-method','cash');await wait(`!document.querySelector('.cart .primary.full').disabled`,'received cash checkout ready');
  const paidSaleIndex=sales.length;await click('Complete sale');await wait(`document.querySelector('.receipt-result a')`,'paid invoice issued');
  assert.equal(JSON.parse(sales[paidSaleIndex].body).payment_method,'cash');
  const paidInvoicePath=await evaluate(`document.querySelector('.receipt-result a').getAttribute('href')`);
  const paidInvoiceResponse=await fetch('http://127.0.0.1:8010'+paidInvoicePath,{headers});assert(paidInvoiceResponse.ok,await paidInvoiceResponse.clone().text());
  const paidInvoice=await paidInvoiceResponse.json();assert.equal(paidInvoice.total_fils,161860);assert.equal(paidInvoice.payment_method,'cash');
  assert.equal(paidInvoice.branch_id,'trolley-fintas');assert.equal(paidInvoice.branch_name_en,'Fintas');
  let trolleyAccount=(await companyAccounts()).companies.find(row=>row.customer.id==='anncy-trolley');
  assert.equal(trolleyAccount.balance_fils,openingTrolley.balance_fils,'Deliberately received cash should not increase outstanding');
  assert.equal(trolleyAccount.received_fils,openingTrolley.received_fils+161860,'Received cash is missing from the company receipt total');
  await evaluate(`document.querySelector('.receipt-result a').click()`);await wait(`document.querySelector('.unpaid-correction-panel')`,'paid invoice exposes audited correction');
  await evaluate(`(()=>{const panel=document.querySelector('.unpaid-correction-panel');if(panel.tagName==='DETAILS'&&!panel.open)panel.querySelector('summary').click();})()`);
  await wait(`document.querySelector('[name="unpaid-correction-reason"]')&&!document.querySelector('[name="unpaid-correction-reason"]').disabled`,'unpaid correction reason');
  const correctionReason='QA payment not received; correct accidental cash checkout';await edit('unpaid-correction-reason',correctionReason);
  loseCorrection=true;await click('Mark as unpaid');await wait(`document.body.innerText.includes('Retry unpaid correction')`,'uncertain unpaid correction retry');
  assert(await evaluate(`(()=>{const input=document.querySelector('[name="unpaid-correction-reason"]');return input.disabled||input.closest('fieldset')?.disabled;})()`),'Uncertain correction must keep its original details frozen');
  await click('Retry unpaid correction');await wait(`document.querySelector('.invoice-paper')&&/Unpaid|payment pending/i.test(document.querySelector('.invoice-paper').textContent)`,'invoice is effectively unpaid after correction');
  assert.equal(corrections.length,2,'Expected one correction attempt and its retry');assert.deepEqual(corrections[0],corrections[1],'Unpaid correction retry changed its key or body');
  assert.equal(JSON.parse(corrections[0].body).reason,correctionReason);assert.equal(JSON.parse(corrections[0].body).expected_total_fils,161860);
  const correctedInvoiceResponse=await fetch('http://127.0.0.1:8010'+paidInvoicePath,{headers});assert(correctedInvoiceResponse.ok,await correctedInvoiceResponse.clone().text());
  const correctedInvoice=await correctedInvoiceResponse.json();assert.equal(correctedInvoice.payment_method,'on_account');assert.equal(correctedInvoice.original_payment_method,'cash');assert(correctedInvoice.payment_correction?.id,'Corrected invoice is missing its audit correction ID');assert.equal(correctedInvoice.payment_correction.reason,correctionReason);assert.equal(correctedInvoice.total_fils,161860);
  trolleyAccount=(await companyAccounts()).companies.find(row=>row.customer.id==='anncy-trolley');
  assert.equal(trolleyAccount.balance_fils,openingTrolley.balance_fils+161860,'Unpaid correction did not restore outstanding exactly once');
  assert.equal(trolleyAccount.received_fils,openingTrolley.received_fils,'Erroneous cash settlement still appears as money received');
  await writeFile(resolve(output,'unpaid-invoice-correction.png'),Buffer.from((await call('Page.captureScreenshot',{captureBeyondViewport:true})).data,'base64'));
  const correctedStatementResponse=await fetch('http://127.0.0.1:8010/reports/statement?'+new URLSearchParams({customer_id:'anncy-trolley',start:monthStart,end:today}),{headers});
  assert(correctedStatementResponse.ok,await correctedStatementResponse.clone().text());const correctedStatement=await correctedStatementResponse.json();
  const correctionRows=correctedStatement.rows.filter(row=>row.kind==='payment_correction'&&row.invoice_id===paidInvoice.id);
  assert.equal(correctionRows.length,1,'Retry duplicated the unpaid correction debit');assert.equal(correctionRows[0].debit_fils,161860);assert.equal(correctionRows[0].credit_fils,0);
  const originalSettlement=correctedStatement.rows.find(row=>row.kind==='settlement'&&row.invoice_id===paidInvoice.id&&row.credit_fils===161860);assert(originalSettlement,'Audit correction removed the original recorded settlement');assert.equal(originalSettlement.payment_reversed,true);assert.equal(originalSettlement.payment_correction_id,correctedInvoice.payment_correction.id);
  await nav('/statements');await wait(`document.querySelector(".company-account-card[data-customer-id='anncy-trolley']")&&!document.querySelector(".company-account-card[data-customer-id='anncy-trolley']").disabled`,'Trolley statement card');
  await evaluate(`document.querySelector(".company-account-card[data-customer-id='anncy-trolley']").click()`);
  await wait(`document.querySelector('.statement-closing-balance')?.textContent.includes('${amountText(openingTrolley.balance_fils+161860)}')`,'corrected outstanding appears in company SOA');
  await wait(`Array.from(document.querySelectorAll(".soa-table tr[data-entry-kind='payment_correction']")).some(row=>row.textContent.includes(${JSON.stringify(paidInvoice.number)}))`,'audited payment correction is visible in SOA');
  await writeFile(resolve(output,'payment-correction-soa.png'),Buffer.from((await call('Page.captureScreenshot',{captureBeyondViewport:true})).data,'base64'));
  await selectSaadStatement(openingBalance+51000);
  await call('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true});await sleep(300);
  assert(await evaluate(`document.documentElement.scrollWidth<=innerWidth`),'mobile company SOA overflow');
  await writeFile(resolve(output,'company-soa-mobile.png'),Buffer.from((await call('Page.captureScreenshot',{captureBeyondViewport:true})).data,'base64'));
  await nav('/returns');await wait(`document.querySelector('[name="return-customer"]')`,'mobile goods returns');await sleep(200);
  assert(await evaluate(`document.documentElement.scrollWidth<=innerWidth`),'mobile goods returns overflow');
  await writeFile(resolve(output,'goods-returns-mobile.png'),Buffer.from((await call('Page.captureScreenshot',{captureBeyondViewport:true})).data,'base64'));
  await call('Emulation.setDeviceMetricsOverride',{width:1440,height:1100,deviceScaleFactor:1,mobile:false});
  await nav('/payments');await wait(`document.querySelector('[name="payment-company"]')&&!document.querySelector('[name="payment-company"]').disabled`,'dedicated Payments tab');
  await edit('payment-company','anncy-trolley');await wait(`document.querySelector('.account-entry')?.textContent.includes('Trolley')&&!document.querySelector('[name="account-method"]').disabled`,'payment company selected');
  await edit('account-method','cash');
  assert.equal(await evaluate(`document.querySelector('[name="account-reference"]')===null`),true,'Cash must not require bank or cheque reference');
  assert(await evaluate(`document.querySelector('[name="payment-slip"]')&&!document.querySelector('[name="payment-slip"]').required`),'Payment slip must be optional');
  await edit('account-amount','10.000');await edit('account-reason','QA cash payment without reference or slip');
  await wait(`Array.from(document.querySelectorAll('button')).some(button=>button.textContent.trim()==='Record payment'&&!button.disabled)`,'cash payment form valid');const cashReceiptIndex=receipts.length;loseReceipt=true;await click('Record payment');await wait(`document.body.innerText.includes('Retry original request')`,'cash receipt interrupted after commit');
  await click('Retry original request');await wait(`document.body.innerText.includes('Account entry recorded.')`,'cash payment recorded without reference');
  assert.deepEqual(receipts[cashReceiptIndex],receipts[cashReceiptIndex+1],'cash retry changed automatic reference or key');
  const cashBody=JSON.parse(receipts[cashReceiptIndex].body);assert.match(cashBody.reference,/^CASH-/);assert.equal(cashBody.payment_method,'cash');assert(!cashBody.receipt_file_id);
  assert.equal((await companyAccounts()).companies.find(row=>row.customer.id==='anncy-trolley').balance_fils,openingTrolley.balance_fils+151860,'cash payment did not reduce outstanding exactly once');
  await wait(`document.body.innerText.includes(${JSON.stringify(cashBody.reference)})`,'automatic reference in payment history');
  await writeFile(resolve(output,'company-payments.png'),Buffer.from((await call('Page.captureScreenshot',{captureBeyondViewport:true})).data,'base64'));
  await call('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true});await sleep(300);
  assert(await evaluate(`document.documentElement.scrollWidth<=innerWidth`),'mobile payments overflow');
  await writeFile(resolve(output,'company-payments-mobile.png'),Buffer.from((await call('Page.captureScreenshot',{captureBeyondViewport:true})).data,'base64'));
  await call('Emulation.setDeviceMetricsOverride',{width:1440,height:1100,deviceScaleFactor:1,mobile:false});
  await nav('/expenses');await wait(`document.querySelector('[name="expense-description"]')`,'expense form');
  await wait(`document.querySelector('[name="expense-vendor"]')?.options.length>=5`,'expense vendors loaded');
  const vendorOptions=await evaluate(`Array.from(document.querySelector('[name="expense-vendor"]').options).map(option=>option.textContent.trim())`);
  for(const name of ['Uni Party','Al Khuzami Evet Company','Joy','+ Add new vendor'])assert(vendorOptions.includes(name),'Missing expense vendor: '+name);
  await edit('expense-vendor','uni-party');await edit('expense-vendor','__add_vendor__');await wait(`document.querySelector('[name="expense-new-vendor"]')`,'new vendor cancellation form');await click('Cancel');
  assert.equal(await evaluate(`document.querySelector('[name="expense-vendor"]').value`),'uni-party','Cancelling vendor entry did not restore the selected vendor');
  const expenseVendorName='QA Expense Vendor '+Date.now(),expenseBill='QA-BILL-'+Date.now();
  await edit('expense-vendor','__add_vendor__');await wait(`document.querySelector('[name="expense-new-vendor"]')`,'inline new vendor form');
  await edit('expense-new-vendor',expenseVendorName);await click('Add vendor');
  await wait(`!document.querySelector('[name="expense-new-vendor"]')&&document.querySelector('[name="expense-vendor"]')?.selectedOptions[0]?.textContent===${JSON.stringify(expenseVendorName)}`,'new vendor saved and selected');
  const expenseVendorId=await evaluate(`document.querySelector('[name="expense-vendor"]').value`);
  const vendorsResponse=await fetch('http://127.0.0.1:8010/expense-vendors',{headers});assert(vendorsResponse.ok);assert((await vendorsResponse.json()).some(row=>row.id===expenseVendorId&&row.name===expenseVendorName),'New vendor did not persist');
  await edit('expense-bill-id',expenseBill);
  await edit('expense-description',expenseDescription);await edit('expense-category','packaging');await edit('expense-amount','12.345');
  loseExpense=true;await click('Save expense');await wait(`document.body.innerText.includes('Retry original expense')`,'uncertain expense retry');
  assert(await evaluate(`document.querySelector('.expense-form fieldset').disabled`));
  await click('Retry original expense');await wait(`document.body.innerText.includes('Expense saved.')&&Array.from(document.querySelectorAll('tbody tr')).some(row=>row.textContent.includes(${JSON.stringify(expenseBill)}))`,'expense saved and listed');
  assert.deepEqual(expenses[0],expenses[1]);
  assert.equal(JSON.parse(expenses[0].body).vendor_id,expenseVendorId);assert.equal(JSON.parse(expenses[0].body).bill_id,expenseBill);
  assert.equal(await evaluate(`Array.from(document.querySelectorAll('tbody tr')).filter(row=>row.textContent.includes(${JSON.stringify(expenseBill)})).length`),1);
  assert(await evaluate(`Array.from(document.querySelectorAll('tbody tr')).some(row=>row.textContent.includes(${JSON.stringify(expenseVendorName)})&&row.textContent.includes(${JSON.stringify(expenseBill)}))`),'Expense record is missing vendor or bill ID');
  for(const [suffix,vendor,category,amount] of [['rent',expenseVendorId,'rent',7005],['other-vendor','joy','packaging',9999]]){
    const response=await fetch('http://127.0.0.1:8010/expenses',{method:'POST',headers:{...headers,'Content-Type':'application/json','Idempotency-Key':'qa-expense-'+suffix+'-'+Date.now()},body:JSON.stringify({date:today,description:'QA filter '+suffix,amount_fils:amount,category,payment_method:'cash',vendor_id:vendor,bill_id:'QA-'+suffix})});assert(response.ok,await response.text());
  }
  await edit('expense-month',today.slice(0,7));await edit('expense-filter-vendor',expenseVendorId);await edit('expense-filter-category','packaging');await click('Show expenses');
  await wait(`document.querySelector('.expense-record-count')?.textContent.trim()==='1 records'&&document.querySelector('.expense-metric-total strong')?.textContent.includes('12.345')`,'vendor/category/month expense total');
  assert.equal(await evaluate(`document.querySelectorAll('tbody tr').length`),1);
  await edit('expense-filter-category','rent');await click('Show expenses');
  await wait(`document.querySelector('.expense-metric-total strong')?.textContent.includes('7.005')&&document.querySelector('tbody')?.textContent.includes('QA-rent')`,'rent total for selected vendor');
  await edit('expense-filter-category','flower_purchases');await click('Show expenses');
  await wait(`document.querySelector('.expense-record-count')?.textContent.trim()==='0 records'&&document.querySelector('.expense-metric-total strong')?.textContent.includes('0.000')`,'empty expense filter');
  await edit('expense-filter-category','');await click('Show expenses');
  await wait(`document.querySelector('.expense-record-count')?.textContent.trim()==='2 records'&&document.querySelector('.expense-metric-total strong')?.textContent.includes('19.350')`,'all categories for selected vendor');
  assert(await evaluate(`document.querySelector('table.mobile-records').scrollWidth<=document.querySelector('table.mobile-records').parentElement.clientWidth`),'desktop expense amounts require horizontal scrolling');
  await writeFile(resolve(output,'simple-pos-expenses.png'),Buffer.from((await call('Page.captureScreenshot',{captureBeyondViewport:true})).data,'base64'));
  await call('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true});await sleep(300);
  assert(await evaluate(`document.documentElement.scrollWidth<=innerWidth`),'mobile expenses overflow');
  assert(await evaluate(`document.querySelector('table.mobile-records').scrollWidth<=document.querySelector('table.mobile-records').parentElement.clientWidth`),'expense cards require horizontal scrolling');
  await writeFile(resolve(output,'professional-ui-expenses-mobile.png'),Buffer.from((await call('Page.captureScreenshot',{captureBeyondViewport:true})).data,'base64'));
  await nav('/invoices');await wait(`document.querySelector('.invoice-overview')`,'mobile invoices');await sleep(200);assert(await evaluate(`document.documentElement.scrollWidth<=innerWidth`),'mobile invoices overflow');
  assert(await evaluate(`document.querySelector('table.mobile-records').scrollWidth<=document.querySelector('table.mobile-records').parentElement.clientWidth`),'invoice cards require horizontal scrolling');
  assert(await evaluate(`document.querySelector('.invoice-open').clientWidth>200`),'mobile invoice action is too narrow');
  await writeFile(resolve(output,'professional-ui-invoices-mobile.png'),Buffer.from((await call('Page.captureScreenshot',{captureBeyondViewport:true})).data,'base64'));
  await call('Emulation.setDeviceMetricsOverride',{width:1440,height:1100,deviceScaleFactor:1,mobile:false});
  await nav('/companies');await wait(`document.querySelector('[name="company-name"]')&&!document.querySelector('[name="company-name"]').disabled`,'company creation page');
  if(documentChecks){
    await edit('company-name','Go Digital');await evaluate(`document.querySelector('[name="company-name"]').dispatchEvent(new FocusEvent('blur'))`);await sleep(500);
    assert.equal(await evaluate(`document.querySelector('[name="company-arabic"]').value`),'','English input must not populate the Arabic field');
    await edit('company-name','');await edit('company-arabic','جو ديجيتال');await evaluate(`document.querySelector('[name="company-arabic"]').dispatchEvent(new FocusEvent('blur'))`);await sleep(500);
    assert.equal(await evaluate(`document.querySelector('[name="company-name"]').value`),'','Arabic input must not populate the English field');
    assert(!requests.includes('/pos/company-name-translation'),'Typing a company name made a translation request');
    await edit('company-name','');await edit('company-arabic','');
  }
  const customName=offlineNames?'Go Digital':'QA Flower Company '+Date.now();await edit('company-name',customName);
  if(!offlineNames)await edit('company-arabic','شركة الزهور التجريبية');
  await edit('company-product-name-0','Custom Rose Bouquet');await edit('company-product-price-0','2.345');await edit('company-product-barcode-0','QA-CUSTOM-ROSE');
  await evaluate(`document.querySelector('.company-add-product').click()`);await wait(`document.querySelector('[name="company-product-name-1"]')`,'second company product');
  await edit('company-product-name-1','Custom Lily');await edit('company-product-price-1','3.500');
  await wait(`!document.querySelector('.company-save').disabled`,'new company form valid');loseCompany=true;await click('Save company & products');await wait(`document.body.innerText.includes('Retry original company')`,'company retry after committed response interruption');
  assert(await evaluate(`document.querySelector('[name="company-name"]').disabled||document.querySelector('[name="company-name"]').closest('fieldset').disabled`),'company retry must freeze original fields');
  await click('Retry original company');await wait(`document.body.innerText.includes('Company created.')`,'company catalogue saved');
  assert.deepEqual(createdCompanies[0],createdCompanies[1],'Company retry changed its body or key');
  const configResponse=await fetch('http://127.0.0.1:8010/pos/configuration',{headers});assert(configResponse.ok);const config=await configResponse.json();
  const customCompanies=config.customers.filter(row=>row.name_en===customName);assert.equal(customCompanies.length,1,'Company retry duplicated the company');const custom=customCompanies[0];
  if(offlineNames){
    assert(!('name_ar' in JSON.parse(createdCompanies[0].body)),'The browser generated an Arabic name before saving');
    assert.equal(custom.name_ar,'جو ديجيتال','Saved company does not have the confirmed Arabic brand name');
    await wait(`document.querySelector('.company-saved-other-name')?.textContent.trim()==='جو ديجيتال'`,'saved Arabic name displayed from the API result');
    await writeFile(resolve(output,'company-names-after-save.png'),Buffer.from((await call('Page.captureScreenshot',{captureBeyondViewport:true})).data,'base64'));
  }
  assert.equal(custom.products.length,2);assert.equal(custom.products[0].sale_price_fils,2345);assert.equal(custom.products[1].sale_price_fils,3500);
  await writeFile(resolve(output,'companies.png'),Buffer.from((await call('Page.captureScreenshot',{captureBeyondViewport:true})).data,'base64'));
  await call('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true});await sleep(300);assert(await evaluate(`document.documentElement.scrollWidth<=innerWidth`),'mobile companies overflow');
  await writeFile(resolve(output,'companies-mobile.png'),Buffer.from((await call('Page.captureScreenshot',{captureBeyondViewport:true})).data,'base64'));
  await call('Emulation.setDeviceMetricsOverride',{width:1440,height:1100,deviceScaleFactor:1,mobile:false});
  await nav('/pos');await wait(`Array.from(document.querySelector('[name="customer"]')?.options||[]).some(option=>option.value===${JSON.stringify(custom.id)})`,'new company appears in POS');
  await edit('customer',custom.id);await add(custom.products[0].id);await evaluate(`(()=>{const input=document.querySelector('.cart-line input');input.value='3';input.dispatchEvent(new Event('input',{bubbles:true}));})()`);
  await wait(`document.querySelector('.cart .total bdi').textContent.includes('7.035')`,'new company product price is correct');
  await click('Create unpaid invoice');await wait(`document.querySelector('.receipt-result a')`,'new company invoice saved');
  let customAccount=(await companyAccounts()).companies.find(row=>row.customer.id===custom.id);assert(customAccount,'New company omitted from account overview');assert.equal(customAccount.balance_fils,7035);
  await nav('/returns');await wait(`Array.from(document.querySelector('[name="return-customer"]')?.options||[]).some(option=>option.value===${JSON.stringify(custom.id)})`,'new company available in returns');
  await edit('return-customer',custom.id);await wait(`Array.from(document.querySelector('[name="return-product"]')?.options||[]).some(option=>option.value===${JSON.stringify(custom.products[0].id)})`,'new company returnable product');
  assert.equal(await evaluate(`document.querySelector('[name="return-product"]').options.length`),3,'Custom company unsold product is missing');
  await edit('return-product',custom.products[1].id);await edit('return-reason','QA unsold product selection');await edit('return-invoice-number','QA-CUSTOM-RETURN-'+Date.now());
  await wait(`document.querySelector('.return-selected-product')?.textContent.trim()==='Custom Lily'&&document.querySelector('.return-quantity-info bdi')?.textContent.trim()==='0'`,'unsold product name and zero return availability');
  assert(await evaluate(`document.querySelector('[name="return-quantity"]').disabled`),'Unsold product quantity must be disabled');
  assert(await evaluate(`document.querySelector('.return-form button[type="submit"]').disabled`),'Unsold product must not create account credit');
  assert(await evaluate(`document.querySelector('.return-credit-preview strong').textContent.includes('0.000')`),'Unsold product preview must be zero');
  await writeFile(resolve(output,'goods-returns-unsold-product.png'),Buffer.from((await call('Page.captureScreenshot',{captureBeyondViewport:true})).data,'base64'));
  await edit('return-product',custom.products[0].id);await edit('return-reason','QA direct product return without invoice choice');
  await wait(`document.querySelector('.return-credit-preview strong').textContent.includes('2.345')`,'automatic return credit preview');
  await click('Record goods return');await wait(`document.querySelector('.return-result')&&document.body.innerText.includes('Goods return recorded.')`,'new company return saved');
  customAccount=(await companyAccounts()).companies.find(row=>row.customer.id===custom.id);assert.equal(customAccount.balance_fils,4690,'Automatic return failed to reduce newcompanybalance');
  await writeFile(resolve(output,'company-direct-return.png'),Buffer.from((await call('Page.captureScreenshot',{captureBeyondViewport:true})).data,'base64'));
  await nav('/payments');await wait(`Array.from(document.querySelector('[name="payment-company"]')?.options||[]).some(option=>option.value===${JSON.stringify(custom.id)})`,'new company available for payments');
  await edit('payment-company',custom.id);await wait(`document.querySelector('.account-entry')?.textContent.includes(${JSON.stringify(customName)})`,'new company payment form');

  await nav('/company-prices');await wait(`document.querySelector('[name="price-company"]')?.options.length===5`,'company price editor');
  await edit('price-company','anncy-trolley');await wait(`document.querySelectorAll('.price-row').length===4`,'original company price list');
  assert(await evaluate(`document.querySelector('.prices-save').disabled`),'Unchanged prices should not be saved');
  await edit('price-trolley-baby-rose','7.250');await wait(`!document.querySelector('.prices-save').disabled`,'edited company price');
  assert(await evaluate(`document.querySelector('[name="price-company"]').disabled`),'Company selection must be locked while edits are unsaved');
  losePrice=true;await click('Save prices');await wait(`document.body.innerText.includes('Retry original prices')`,'price update retry after committed response interruption');
  assert(await evaluate(`document.querySelector('#price-trolley-baby-rose').closest('fieldset').disabled`),'Price retry must lock the original values');
  await click('Retry original prices');await wait(`document.body.innerText.includes('Prices saved for Trolley.')`,'original company prices saved');
  assert.deepEqual(priceUpdates[0],priceUpdates[1],'Price retry changed its body or key');
  const updatedConfig=await(await fetch('http://127.0.0.1:8010/pos/configuration',{headers})).json();
  assert.equal(updatedConfig.customers.filter(row=>row.id==='anncy-trolley').length,1,'Edited original company appears twice');
  assert.equal(updatedConfig.customers[0].products.find(row=>row.id==='trolley-baby-rose').sale_price_fils,7250);
  assert.deepEqual(updatedConfig.customers.slice(1),config.customers.slice(1),'Price edit affected another company');
  await writeFile(resolve(output,'company-prices.png'),Buffer.from((await call('Page.captureScreenshot',{captureBeyondViewport:true})).data,'base64'));
  await call('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true});await sleep(250);
  assert(await evaluate(`document.documentElement.scrollWidth<=innerWidth`),'mobile company prices overflow');
  await writeFile(resolve(output,'company-prices-mobile.png'),Buffer.from((await call('Page.captureScreenshot',{captureBeyondViewport:true})).data,'base64'));
  await call('Emulation.setDeviceMetricsOverride',{width:1440,height:1100,deviceScaleFactor:1,mobile:false});
  await edit('price-company',custom.id);await wait(`document.querySelectorAll('.price-row').length===2`,'added company prices');
  await edit('price-'+custom.products[0].id,'2.3456');await wait(`document.querySelector('.price-error')`,'overprecise prices rejected');
  assert(await evaluate(`document.querySelector('.prices-save').disabled`),'Invalid decimal price enabled save');
  await edit('price-'+custom.products[0].id,'2.750');await click('Save prices');await wait(`document.body.innerText.includes('Prices saved for')`,'added company price saved');
  const concurrent=await fetch(`http://127.0.0.1:8010/pos/companies/${custom.id}/prices`,{method:'POST',headers:{...headers,'Content-Type':'application/json','Idempotency-Key':'qa-concurrent-price-'+Date.now()},body:JSON.stringify({products:[{product_id:custom.products[0].id,expected_price_fils:2750,sale_price_fils:2800}]})});
  assert(concurrent.ok,await concurrent.text());
  await edit('price-'+custom.products[0].id,'2.900');await click('Save prices');await wait(`document.body.innerText.includes('A product price changed.')`,'stale company price edit rejected');
  assert(await evaluate(`document.querySelector('.prices-save').disabled`),'Stale editor should require reload');
  await click('Discard & reload');await wait(`document.querySelector('[name="price-${custom.products[0].id}"]')?.value==='2.8'&&!document.querySelector('.prices-reload').disabled`,'latest company price reloaded');
  await edit('price-'+custom.products[0].id,'2.750');await click('Save prices');await wait(`document.body.innerText.includes('Prices saved for')`,'reviewed company price saved');
  await edit('price-'+custom.products[0].id,'3.555');await click('Discard changes');await wait(`document.querySelector('[name="price-${custom.products[0].id}"]')?.value==='2.75'`,'unsaved price discarded');
  await nav('/pos');await wait(`document.querySelector('[name="customer"]')?.options.length>=4`,'POS after company price update');
  await edit('customer',custom.id);await edit('product',custom.products[0].id);await wait(`document.querySelector('.selected-product strong')?.textContent.includes('2.750')`,'POS uses saved company price');
  await nav('/companies');await wait(`document.querySelector('.company-choice[data-company-id="anncy-trolley"]')`,'company directory after price update');
  await evaluate(`document.querySelector('.company-choice[data-company-id="anncy-trolley"]').click()`);await wait(`document.querySelector('.company-catalogue')?.textContent.includes('7.250')`,'company directory reflects saved price');
  await nav('/pos');await wait(`document.querySelector('[name="customer"]')?.options.length>=4`,'return to POS');

  await edit('customer','anncy-trolley');await add('trolley-bouquet-rose');
  await call('Emulation.setDeviceMetricsOverride',{width:1024,height:900,deviceScaleFactor:1,mobile:false});await sleep(300);assert(await evaluate(`document.documentElement.scrollWidth<=innerWidth`),'tablet horizontal overflow');
  await writeFile(resolve(output,'professional-ui-tablet.png'),Buffer.from((await call('Page.captureScreenshot',{captureBeyondViewport:true})).data,'base64'));
  await call('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true});
  await sleep(300);assert(await evaluate(`document.documentElement.scrollWidth<=innerWidth`),'mobile horizontal overflow');
  assert.equal(await evaluate(`getComputedStyle(document.querySelector('.mobile-brand')).display`),'flex','Mobile header brand is not laid out');
  assert.equal(await evaluate(`getComputedStyle(document.querySelector('.side')).visibility`),'hidden','Closed mobile navigation is visible');
  await writeFile(resolve(output,'simple-pos-mobile.png'),Buffer.from((await call('Page.captureScreenshot',{captureBeyondViewport:true})).data,'base64'));
  await evaluate(`document.querySelector('button.mobile-menu').click()`);await wait(`document.querySelector('.navigation-open')`,'mobile menu');
  await wait(`(()=>{const side=document.querySelector('.side'),box=side.getBoundingClientRect();return getComputedStyle(side).visibility==='visible'&&box.left>=-1&&box.right<=innerWidth+1})()`,'mobile drawer is fully inside viewport');
  assert.equal(await evaluate(`document.querySelector('button.mobile-menu').getAttribute('aria-expanded')`),'true');
  assert(await evaluate(`(()=>{const svg=document.querySelector('.sidebar-workspace svg');return !svg||svg.getBoundingClientRect().width<=32&&svg.getBoundingClientRect().height<=32})()`),'Mobile branding SVG is unbounded');
  await evaluate(`document.querySelectorAll('.nav-footer .nav-action')[0].click()`);await wait(`document.documentElement.dir==='rtl'`,'Arabic RTL');
  assert.deepEqual(await evaluate(`Array.from(document.querySelectorAll('nav a .nav-label')).map(n=>n.textContent)`),['نقطة البيع','الشركات','أسعار الشركات','الفواتير','كشف حساب الشركات','الدفعات','مرتجعات البضائع','المصروفات']);
  await evaluate(`document.querySelector('button.mobile-menu').click()`);
  await writeFile(resolve(output,'simple-pos-arabic.png'),Buffer.from((await call('Page.captureScreenshot',{captureBeyondViewport:true})).data,'base64'));
  assert(!requests.some(path=>/^\/(inventory|branches|warehouses|channels|products|price-lists|suppliers)(\/|$)/.test(path)),'register fetched a suspended catalogue or inventory');
  assert.deepEqual(errors,[],'browser runtime errors');
  process.stdout.write('PASS: SOA PDF download saves a real PDF file\n');
  if(documentChecks)process.stdout.write('PASS: stamped invoice photo upload, committed retry, private viewing and SOA link\nPASS: name fields stay unchanged while typing; backend saves and displays bilingual names\n');
  process.stdout.write('PASS: shared shell stylesheet, desktop branding/profile layout and mobile drawer\nPASS: names-only product dropdown, separate customer prices and no automatic discount\nPASS: company sales default unpaid; explicit received cash and audited unpaid correction\nPASS: customer switching, quantity validation, bill total, invoice print/PDF\nPASS: committed sale, expense, receipt, return and unpaid correction retries without duplicates\nPASS: outstanding, receipts, goods returns and payment corrections reconcile with SOA\nPASS: new company/products/prices, catalogue retry deduplication, POS/accounts/payments and automatic goods returns\nPASS: expense records, mobile layout, Arabic RTL, no inventory/branch/warehouse requests\n');
}catch(error){if(call)try{await writeFile(resolve(output,'simple-pos-failure.png'),Buffer.from((await call('Page.captureScreenshot',{captureBeyondViewport:true})).data,'base64'));}catch{}throw error;}
finally{if(call)try{await call('Browser.close');}catch{}socket?.close();browser.kill();}

