// Firefox WebDriver BiDi, driven against the isolated server in test_site_navigation.py.
import assert from 'node:assert/strict';
import fs from 'node:fs';
const [origin, port, output] = process.argv.slice(2);
const pages = JSON.parse(fs.readFileSync(0,'utf8'));
const socket = new WebSocket('ws://127.0.0.1:'+port+'/session');
// Commands are sequential. Keep transport failures tied to the active operation.
async function waitForBiDi(label, timeoutMs, start) {
  let timer;
  try {
    return await new Promise((resolve,reject)=>{
      timer=setTimeout(()=>reject(new Error(`timed out after ${timeoutMs} ms`)),timeoutMs);
      socket.onerror=event=>reject(new Error(event.message || 'WebSocket error'));
      socket.onclose=event=>reject(new Error(`WebSocket closed (${event.code}) ${event.reason}`));
      start(resolve,reject);
    });
  } catch (error) {
    throw new Error(`[VERA-NAV] ${label}: ${error.message}`, {cause:error});
  } finally {
    clearTimeout(timer);
    socket.onopen=socket.onmessage=socket.onerror=socket.onclose=null;
  }
}
let id=0;
function command(method,params={}) {
  const requestId=++id;
  // A single evaluation can scan every public page at one viewport width.
  const timeoutMs=method==='script.evaluate' ? 120000 : 30000;
  return waitForBiDi(`${method} id=${requestId}`,timeoutMs,(resolve,reject)=>{
    if(socket.readyState!==WebSocket.OPEN) throw new Error('WebSocket is not open');
    socket.onmessage = event=>{
      let m;
      try { m=JSON.parse(event.data); }
      catch { return reject(new Error('Invalid BiDi JSON response')); }
      if(!m || typeof m!=='object') return reject(new Error('Invalid BiDi response'));
      if(m.method==='log.entryAdded' && m.params?.text?.startsWith('[VERA-NAV]')) {
        console.log(m.params.text);
        return;
      }
      if(m.id!==requestId) return;
      if(m.error) reject(new Error(`${m.error}: ${m.message}`));
      else if(!('result' in m)) reject(new Error('Missing BiDi result'));
      else resolve(m.result);
    };
    socket.send(JSON.stringify({id:requestId, method,params}));
  });
}
async function tracedCommand(label,method,params={}) {
  console.log(`[VERA-NAV] ${label}-start`);
  const result=await command(method,params);
  console.log(`[VERA-NAV] ${label}-complete`);
  return result;
}
let context;
const go=async path=>{
  console.log(`[VERA-NAV] navigate-start path=${path}`);
  const result=await command('browsingContext.navigate',{context,url:origin+path,wait:'complete'});
  console.log(`[VERA-NAV] navigate-complete path=${path}`);
  return result;
};
async function run(expression,label='script.evaluate') {
  console.log(`[VERA-NAV] ${label}-start`);
  const result=await command('script.evaluate',{target:{context},expression,awaitPromise:true});
  if(result.type==='exception') throw new Error(`script.evaluate (${label}): ${result.exceptionDetails.text}`);
  console.log(`[VERA-NAV] ${label}-complete`);
  return result.result.value;
}
async function key(value) {
  await command('input.performActions',{context,actions:[{type:'key',id:'keyboard',actions:[
    {type:'keyDown',value},{type:'keyUp',value}
  ]}]});
}

async function checkSourcingLookup() {
  await go('/web/sourcing.html');
  await run(`(() => {
    const item = {job_title:'Engineer', stage:'screened', updated_at:'2026-01-01',
      source_count:0, interview_count:0, job_id:'job'};
    window.fetch = async path => path === '/api/v1/jobs'
      ? Response.json({jobs:['Data Engineer', 'Software Engineer', 'Designer'].map((title, job_id) =>
        ({title, job_id, status:'open', created_at:'2026-01-01', updated_at:'2026-01-01', current_version:1}))})
      : Response.json({total:3, candidates:
      ['CAND-1030', 'CAND-103', 'CAND-104'].map((display_label, application_id) =>
        ({...item, display_label, application_id}))});
    document.querySelector('#candidate-search input').focus();
  })()`);
  for (const char of 'cand-103') await key(char);
  assert.equal(await run('document.querySelector("#matches") === null'), true);
  await key('\uE007');
  const results = 'document.querySelector("#candidate-search-results")';
  assert.equal(await run(results + '.querySelectorAll("article").length'), 1);
  assert.equal(await run(results + '.querySelector("small").textContent'), 'CAND-103');
  assert.equal(await run(results + '.querySelector("p").textContent'), '1 application found');
  await key('9');
  assert.equal(await run(results + '.textContent'), '');
  await key('\uE007');
  assert.match(await run(results + '.textContent'), /No visible applications/);
  assert.equal(await run(results + '.querySelectorAll("article").length'), 0);
  for (const [query, count] of [['engineer', 2], ['data engineer', 1], ['unknown role', 0]]) {
    await run('document.querySelector("#candidate-search input").select()');
    for (const char of query) await key(char);
    await key('\uE007');
    assert.equal(await run(results + '.querySelectorAll("article").length'), count);
    assert.equal(await run(results + '.querySelectorAll("a[href*=sources]").length'), 0);
    if (count) {
      assert.equal(await run(results + '.querySelector("h3").textContent'), 'Data Engineer');
      assert.equal(await run(results + '.querySelector("small").textContent'), 'Job posting');
    }
  }
}


async function inspect(pages, width) {
  const rows=[];
  for(const page of pages) {
    const log=phase=>console.log(`[VERA-NAV] width=${width} page=${page} phase=${phase}`);
    log('iframe-load-start');
    const frame=document.createElement('iframe');
    frame.width=width;frame.height=860;
    const done=new Promise(resolve=>{
      frame.addEventListener('load',()=>{log('iframe-load-event');resolve();},{once:true});
    });
    frame.src='/web/'+page;
    document.body.append(frame);
    await done;
    log('iframe-load-complete');
    await new Promise(r=>setTimeout(r,25));
    if(page==='workspace.html') {
      log('signed-out-redirect-wait-start');
      for(let attempt=0;attempt<50;attempt++){
        if(frame.contentWindow.location.pathname.endsWith('/sign-in.html') && frame.contentDocument.readyState==='complete') break;
        await new Promise(resolve=>setTimeout(resolve,30));
      }
      if(!frame.contentWindow.location.pathname.endsWith('/sign-in.html')) throw new Error('Signed-out workspace did not redirect');
      log('signed-out-redirect-complete');
    }
    log('dom-scan-start');
    const doc=frame.contentDocument;
    const row={page,width,issues:[],controls:0,menus:0};
    if (!doc.body || !doc.title || doc.title.startsWith('404')) row.issues.push('Page unavailable');
    if (doc.documentElement.scrollWidth>frame.contentWindow.innerWidth+3)
      row.issues.push('Overflow '+doc.documentElement.scrollWidth);
    for (const selector of ['[data-site-header] .vn-bar nav', '.vn-faq', '[data-site-footer] footer']) {
      if (doc.querySelectorAll(selector).length !== 1) row.issues.push('Missing or duplicate '+selector);
    }
    const faq=doc.querySelector('.vn-faq');
    if (faq) {
      if (frame.contentWindow.getComputedStyle(faq).backgroundColor !== 'rgb(0, 8, 5)') row.issues.push('FAQ background');
      if (Math.abs(faq.offsetWidth - doc.documentElement.clientWidth)>2) row.issues.push('FAQ width '+faq.offsetWidth);
      const first=faq.querySelector('details');
      if (!first?.open) row.issues.push('First answer missing');
      else {
        first.querySelector('summary').click();
        if (first.open) row.issues.push('FAQ did not collapse');
        first.querySelector('summary').click();
        if (!first.open) row.issues.push('FAQ did not reopen');
      }
    }
    const checked=new Set();
    function scan() {
      for(const el of doc.querySelectorAll('a[href],button,input:not([type=hidden]),select,textarea,summary,[role=button]')) {
        if (!el.getClientRects().length || checked.has(el) || el.closest('[hidden],[inert],[aria-hidden=true]') || frame.contentWindow.getComputedStyle(el).visibility==='hidden') continue;
        checked.add(el);
        row.controls++;
        const labelled=el.getAttribute('aria-labelledby')?.split(/\s+/).map(id=>doc.getElementById(id)?.textContent).join(' ');
        const name=[el.getAttribute('aria-label'),labelled,el.textContent,el.title,el.querySelector('img')?.alt,
          el.querySelector('svg')?.getAttribute('aria-label'),el.querySelector('svg title')?.textContent,
          el.labels?.[0]?.textContent,el.placeholder].some(v=>v?.trim());
        if(!name) row.issues.push('Unnamed '+el.outerHTML.slice(0,120));
        if(el.tabIndex<0 && !el.disabled && !el.closest('[role=tablist]')) row.issues.push('Not tabbable '+el.outerHTML.slice(0,100));
        if(el.tagName==='A' && el.origin===location.origin && el.pathname.startsWith('/web/')) {
          const file=decodeURIComponent(el.pathname.slice(5))||'index.html';
          if(file.endsWith('.html') && !pages.includes(file)) row.issues.push('Missing '+file);
          if(new URL(el.href).searchParams.has('demo')) row.issues.push('Sample link');
        }
      }
    }
    scan();
    const toggle=doc.querySelector('[aria-controls=vera-mobile], #toggle');
    if(toggle?.getClientRects().length) {
      toggle.click();scan();
      if(toggle.getAttribute('aria-expanded')!=='true') row.issues.push('Mobile menu failed');
      row.menus++;
    }
    for(const b of doc.querySelectorAll('[aria-controls=vera-menu],#vera-mobile button,header details summary')) {
      if(!b.getClientRects().length) continue;
      b.click();row.menus++;scan();
      if(b.getAttribute('aria-controls') && b.getAttribute('aria-expanded')!=='true') row.issues.push('Menu failed '+b.textContent.trim());
      b.click();
    }
    rows.push(row);
    frame.remove();
    log('page-audit-complete');
  }
  return JSON.stringify(rows);
}
try {
  console.log('[VERA-NAV] websocket-open-start');
  await waitForBiDi('websocket-open',15000,resolve=>{socket.onopen=resolve;});
  console.log('[VERA-NAV] websocket-open-complete');
  await tracedCommand('session-new','session.new',{capabilities:{}});
  ({context}=await tracedCommand('browsing-context-create','browsingContext.create',{type:'tab'}));
  await tracedCommand('log-subscribe','session.subscribe',{events:['log.entryAdded']});
  await go('/__scan');
  const results=[];
  for(const width of [1366,390]) {
    const rows=JSON.parse(await run('('+inspect.toString()+')('+JSON.stringify(pages)+','+width+')',`public-scan-width-${width}`));
    results.push(...rows);
    fs.writeFileSync(output,JSON.stringify(results));
  }
  for(const width of [1366,390]) {
    await command('browsingContext.setViewport',{context,viewport:{width,height:850}});
    await checkSourcingLookup();
    await go('/web/index.html');
    const selector=width>900?'[aria-controls=vera-menu]':'[aria-controls=vera-mobile]';
    await run(`document.querySelector('${selector}').focus()`);
    await key(width>900?'\uE015':'\uE007');
    assert.equal(await run(`document.querySelector('${selector}').ariaExpanded`),'true');
    await key('\uE00C');
    assert.equal(await run(`document.activeElement.matches('${selector}') && document.activeElement.ariaExpanded==='false'`),true);
    await go('/web/sign-in.html');
    await run("document.querySelector('#email').focus()");
    await key('\uE004');
    assert.equal(await run('document.activeElement.id'),'password');
    await run("document.querySelector('[href=\"recover.html\"]').focus()");
    await key('\uE007');
    await new Promise(resolve=>setTimeout(resolve,350));
    assert.equal(await run('location.pathname'),'/web/recover.html');
  }
  console.log(results.length+' views, '+results.reduce((n,r)=>n+r.controls,0)+' visible controls');
} finally {socket.close();}
