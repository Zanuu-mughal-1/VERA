(() => {
  const desktop = document.querySelector('header.c-dXJiIJ');
  const mobile = document.querySelector('header.c-jmgXfw');
  // Home already has a solid white header.
  if (!document.querySelector('link[href="styles/index.css"]')) {
    // Keep the bar clear and contrast its labels with the section underneath.
    let pending = false;
    const updateHeader = () => {
      pending = false;
      const scrolled = window.scrollY > 40;
      desktop.classList.toggle('floating', scrolled);
      mobile.classList.toggle('floating', scrolled);
      if (!scrolled) return;
      const bar = desktop.offsetWidth ? desktop : mobile;
      const bounds = bar.firstElementChild.getBoundingClientRect();
      const y = bounds.top + bounds.height / 2;
      if (y < 0 || y >= innerHeight) return;
      let ink = '#001b12';
      for (const el of document.elementsFromPoint(innerWidth / 2, y)) {
        if (bar.contains(el)) continue;
        const rgba = getComputedStyle(el).backgroundColor.match(/[\d.]+/g);
        if (!rgba || +rgba[3] < 0.5) continue;
        if (rgba[0] * .299 + rgba[1] * .587 + rgba[2] * .114 < 145) ink = 'white';
        break;
      }
      bar.style.setProperty('--nav-ink', ink);
    };
    const scheduleHeader = () => {
      if (!pending) requestAnimationFrame(updateHeader);
      pending = true;
    };
    scheduleHeader();
    window.addEventListener('scroll', scheduleHeader, {passive:true});
    window.addEventListener('resize', scheduleHeader);
  }
  const toggle = mobile.querySelector('[aria-label="Open navigation"]');
  const platformTrigger = desktop.querySelector('nav button').parentElement;
  const recruitingTrigger = platformTrigger.cloneNode(true);
  recruitingTrigger.innerHTML = recruitingTrigger.innerHTML.replace('Platform', 'Recruiting');
  platformTrigger.after(recruitingTrigger);
  const buttons = [...desktop.querySelectorAll('nav button')];
  const icons = {
    outreach:'M3 5h18v14H3z M3 6l9 7 9-7',
    'job-posts':'M3 7h18v13H3z M8 7V4h8v3 M3 12h18 M12 11v3',
    referrals:'M14 20v-2a6 6 0 0 0-12 0v2 M12 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0 M19 8v6m-3-3h6',
    referral:'M3 9h18v4H3z M5 13v8h14v-8 M12 9v12 M12 9C2 9 6-2 12 9C18-2 22 9 12 9',
    sourcing:'M5 21h14 M19 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0',
    'application-review':'M3 11l6 6L21 5',
    screening:'M3 6h4M5 4v4M5 12v3M10 6v13M15 3v18M20 8v9',
    'interview-notes':'M12 5a8 8 0 1 0 5 14M17 3v6m-3-3h6M12 14h5',
    reports:'M5 5h8M5 9h14M5 13h14M5 17h14',
    'wall-of-love':'M12 20 4 12C-1 6 7 1 12 7 17 1 25 6 20 12Z',
  };

  const agents = [
    ['sourcing','Sourcing','Find your next great hire'],
    ['application-review','Application Review','Evaluate 100% of applicants'],
    ['screening','Screening','Talk to every candidate'],
    ['interview-notes','Notes','Interview notes done for you'],
    ['reports','Reports','Structured data for your entire funnel'],
    ['alden','Alden AI Recruiter','Source, contact and schedule candidates']
  ];
  const platform = [['privacy','Privacy & Security','Enterprise-grade'],['trust','Trust Center','SOC 2, GDPR, and more']];
  const recruiting = [
    ['outreach','Outreach','Reach candidates with personalized messages'],
    ['job-posts','Job Posts','Write and publish job descriptions']
  ];
  const referrals = [
    ['referrals','Referrals','Find candidates through your team'],
    ['referral','Referral Program','Introduce another team to VERA']
  ];
  const customers = [['wall-of-love','Wall of Love','What customers are saying about us']];
  const href = key => 'href="'+key+'.html"';
  function icon(key) {
    const shape = icons[key] ? '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="'+icons[key]+'"/></svg>' : '<i></i>';
    return '<span class="vn-icon" aria-hidden="true">'+shape+'</span>';
  }
  function group(label,rows) {
    return '<div class="vn-group">'+(label?'<div class="vn-label">'+label+'</div>':'')+rows.map(([key,name,desc])=>
      '<a class="vn-item" '+href(key)+'>'+(rows===platform?'':icon(key))+'<span>'+name+'<small>'+desc+'</small></span></a>'
    ).join('') + '</div>';
  }
  function content(name,compact=false) {
    if(name==='Customers') return group('',customers);
    const columns = name==='Recruiting'
      ? group('Candidate outreach',recruiting)+group('Referrals',referrals)
      : group('Agents',agents)+group('How it works',platform);
    if(compact) return columns+(name==='Recruiting'?group('',[['alden','Alden','Meet your AI recruiter']]):'');
    const card = '<div class="vn-lime">&#9679; Alden <em>by</em> <img src="media/vera-logo.svg" alt="VERA"></div>Explore a sample search with Alden';
    return columns+'<div class="vn-feature"><div class="vn-label">Featured</div><a '+href('alden')+'>'+card+'</a></div>';
  }
  const panel = document.createElement('div');
  panel.className='vn-panel';
  panel.id='vera-menu';
  panel.hidden=true;
  desktop.append(panel);
  const drawer = document.createElement('nav');
  drawer.id='vera-mobile';
  drawer.className='vn-drawer';
  drawer.hidden=true;
  drawer.setAttribute('aria-label','Main navigation');
  mobile.append(drawer);
  toggle.setAttribute('aria-controls',drawer.id);
  const names=['Platform','Recruiting','Customers'];
  drawer.innerHTML=names.map(name=>'<div class="vn-section"><button type="button" aria-expanded="false" aria-controls="vn-'+name+'">'+name+'</button><div hidden id="vn-'+name+'">'+content(name,true)+'</div></div>').join('')+
    '<a href="pricing.html">Pricing</a><a href="careers.html">Careers</a>';
  for(const label of ['Sign in','Start for free','Book a demo','Alden AI Recruiter']){
    const source=[...desktop.querySelectorAll('a')].find(a=>a.textContent.trim()===label);
    if(!source && label==='Start for free')continue;
    const a=document.createElement('a');
    a.href=source?.getAttribute('href') || (label==='Book a demo'?'demo.html':'alden.html');
    if(source?.target){a.target='_blank';a.rel='noopener noreferrer'}
    a.textContent=label;
    a.className=label==='Book a demo'?'vn-demo':label.startsWith('Alden')?'vn-out':'vn-muted';
    if(a.className==='vn-out')drawer.append(document.createElement('hr'));
    drawer.append(a);
  }
  const sections=[...drawer.querySelectorAll('button')];
  function expand(active) {
    for(const b of sections){
      b.setAttribute('aria-expanded',String(b===active));
      b.nextElementSibling.hidden=b!==active;
    }
  }
  sections.forEach(b=>b.onclick=()=>{expand(b.nextElementSibling.hidden?b:null);if(b.getBoundingClientRect().top<drawer.getBoundingClientRect().top)drawer.scrollTop+=b.getBoundingClientRect().top-drawer.getBoundingClientRect().top-8});
  let owner, timer;
  function close(){
    clearTimeout(timer);
    owner?.setAttribute('aria-expanded','false');
    owner=null;
    panel.hidden=drawer.hidden=true;
    desktop.classList.remove('vn-open');
    mobile.classList.remove('vn-open');
    toggle.setAttribute('aria-label','Open navigation');
    expand(null);
  }
  function show(b){
    clearTimeout(timer);
    if(owner===b)return;
    close();
    owner=b;
    b.setAttribute('aria-expanded','true');
    const compact=b===toggle;
    const header=compact?mobile:desktop;
    header.classList.add('vn-open');
    if(compact){
      toggle.setAttribute('aria-label','Close navigation');
      drawer.hidden=false;
      drawer.scrollTop=0;
    } else {
      panel.dataset.menu=b.textContent.trim();
      panel.innerHTML=content(panel.dataset.menu);
      panel.hidden=false;
      panel.scrollTop=0;
    }
    header.style.setProperty('--vn-space',Math.max(100,innerHeight-header.firstElementChild.getBoundingClientRect().bottom-16)+'px');
  }
  toggle.onclick=()=>owner===toggle?close():show(toggle);
  for(const b of buttons){
    b.setAttribute('aria-controls',panel.id);
    b.onpointerenter=e=>{if(e.pointerType==='mouse')show(b)};
    b.onclick=e=>owner===b&&e.pointerType!=='mouse'?close():show(b);
    b.onkeydown=e=>{if(e.key==='ArrowDown'){e.preventDefault();show(b);panel.querySelector('a').focus()}};
  }
  desktop.onpointerleave=()=>{if(owner&&owner!==toggle)timer=setTimeout(close,180)};
  desktop.onpointerenter=()=>clearTimeout(timer);
  desktop.querySelectorAll('.c-cItHFD a').forEach(a=>a.onmouseenter=close);
  document.addEventListener('pointerdown',e=>{if(owner&&!owner.closest('header').contains(e.target))close()});
  document.addEventListener('focusin',e=>{if(owner&&!owner.closest('header').contains(e.target))close()});
  document.addEventListener('keydown',e=>{if(owner&&e.key==='Escape'){owner.focus();close()}});
  window.addEventListener('resize',close);
})();


