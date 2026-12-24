(() => {
  // Shared by top-level pages and the nested article and case study pages.
  const root = document.currentScript.getAttribute('src').startsWith('../') ? '../' : '';
  const site = path => root + path;
  const header = document.querySelector('[data-site-header]');
  const footer = document.querySelector('[data-site-footer]');
  const home = `<a class="vn-home" href="${site('index.html')}" aria-label="Vera AI home"><img src="${site('media/vera-logo.svg')}" alt="VERA" width="108" height="29"></a>`;
  const menuButton = name => `<div><button type="button" aria-expanded="false">${name}<svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><path d="m2 4 4 4 4-4" stroke="currentColor" stroke-width="1.5" fill="none"/></svg></button></div>`;
  header.insertAdjacentHTML('beforebegin', `<a class="vn-announcement" href="${site('sourcing.html')}">Tell VERA who you need. See who fits and why. <span aria-hidden="true">→</span></a>`);
  header.innerHTML = `
    <header class="vn-desktop">
      <div class="vn-bar">
        ${home}
        <nav aria-label="Main navigation">
          ${menuButton('Platform')}${menuButton('Recruiting')}${menuButton('Customers')}
          <a href="${site('pricing.html')}">Pricing</a>
          <a href="${site('careers.html')}">Careers</a>
        </nav>
        <div class="vn-actions">
          <a href="${site('sign-in.html')}">Sign in</a>
          <a href="${site('sign-up.html')}">Start for free</a>
          <a class="vn-book" href="${site('demo.html')}">Book a demo</a>
          <a class="vn-alden" href="${site('alden.html')}" aria-describedby="vn-alden-preview">Alden AI Recruiter <span aria-hidden="true">↗</span></a>
          <div class="vn-preview" role="tooltip" id="vn-alden-preview">
            <div>
              <strong>Alden by VERA</strong>
              <p>Your autonomous AI recruiter finds candidates, drafts personalized outreach, and schedules interviews with your approval.</p>
            </div>
          </div>
        </div>
      </div>
    </header>
    <header class="vn-mobile">
      <div class="vn-bar">${home}
        <button type="button" aria-expanded="false" aria-label="Open navigation" class="vn-toggle">
          <svg width="24" height="24" viewBox="0 0 24 24" aria-hidden="true"><path d="M2 6h20M2 12h20M2 18h20" stroke="currentColor" stroke-width="1.6"/></svg>
        </button>
      </div>
    </header>`;

  const columns = {
    Product: [['sourcing','Sourcing'], ['application-review','Application Review'], ['screening','Screening'],
      ['interview-notes','Notes'], ['reports','Reports'], ['outreach','Outreach'], ['job-posts','Job Posts'],
      ['referrals','Referrals'], ['alden','Alden']],
    Explore: [['wall-of-love','Wall of Love'], ['desktop','Download'], ['referral','Referral Program']],
    Company: [['about','About'], ['pricing','Pricing'], ['careers','Careers'], ['privacy-policy','Privacy Policy'],
      ['terms-of-service','Terms of Service'], ['trust','Trust Center']]
  };
  footer.innerHTML = `<footer>
    <div class="vn-brand">
      <svg aria-label="VERA" width="39" height="29" viewBox="0 0 227 168"><path fill="currentColor" d="M0 24H72L110 88 71 168ZM81 168 162 0H227L164 141Z"/></svg>
      <div><div class="vn-social"><a href="https://www.linkedin.com/">LinkedIn</a><a href="https://x.com/">Twitter</a><a href="${site('wall-of-love.html')}">G2</a></div>
      <small>© 2026 Vera AI</small></div>
    </div>
    ${Object.entries(columns).map(([name, links]) => `<div class="vn-column"><strong>${name}</strong>
      ${links.map(([key, label]) => `<a href="${site(key+'.html')}">${label}</a>`).join('')}
    </div>`).join('')}
  </footer>`;

  // Pages with their own answers use the same native accordion as the homepage.
  if (!document.querySelector('.vn-faq')) {
    const slot = document.querySelector('[data-site-faq]') || footer;
    slot.insertAdjacentHTML('beforebegin', `<section class="vn-faq" id="faq" aria-labelledby="faq-title">
  <h2 id="faq-title">FAQ</h2>
  <details open><summary>Who is Vera AI built for?</summary><div>Anyone involved in hiring. Recruiters, hiring managers, and executive search partners all use Vera AI. So do Fortune 500s, fast-growing startups, industries, and recruiting agencies. If you're hiring, Vera AI is for you.</div></details>
  <details><summary>Can I use individual agents, or do I need the whole platform?</summary><div>Every user gets access to the full platform, but you only use and pay for the agents you need. Start with only the sourcing agent, notetaker, or application review, and add more functionality as required.</div></details>
  <details><summary>How long does it take to get up and running with Vera AI?</summary><div>You can run a search or start recording an interview in under 45 seconds. Getting started is simple: create an account with your work email, connect your tools, and configure your preferences. Most teams are fully up and running the same day.</div></details>
  <details><summary>Does Vera AI integrate with my ATS, CRM, or other tools?</summary><div>Likely yes. Vera AI integrates with a wide range of ATS platforms and CRM tools including Ashby, Greenhouse, Lever, Gem, and SmartRecruiters, plus your scheduling, phone, and video conferencing tools.  If you don't see your tool listed, talk to the team for an estimate on when it'll be available.</div></details>
  <details><summary>How does the AI learn how we define a great hire?</summary><div>Everything starts with the role. Vera AI builds an Ideal Candidate Profile (ICP) from your job description, then continuously improves it based on your hiring decision. Everything from sourcing feedback, to application review outcomes, to interview results are factored in. You can layer in team-level preferences, role-specific criteria, and additional context like resumes and hiring rubrics. Each input makes the ICP more accurate and aligned with how your team actually hires.<br/><br/>As the ICP evolves, you remain in full control. It clearly documents what the AI is looking for and why candidates are evaluated the way they are. Every decision includes candidate-level rationale, so your team can understand the reasoning behind each recommendation. You can review, edit, or override the ICP and its outputs at any time.</div></details>
  <details><summary>What does it mean that Vera AI is agentic?</summary><div>Most AI only responds when you prompt it. Agentic AI can take action on its own, based on instructions you've already given. With Vera AI, this means work happens in the background without your team needing to manually kick things off.<br/><br/>For example: after an intake call, the sourcing agent automatically starts searching for candidates using the role requirements and context you've just discussed. No one has to press “go.”<br/><br/>Because agents share context and act independently, teams don't need to repeat information or manually connect steps. This helps reduce administrative work, keeps processes consistent, and ensures decisions are based on up-to-date information across the hiring workflow.</div></details>
  <details><summary>Can I import transcripts from another platform when switching to Vera AI?</summary><div>Yes — we support bulk imports for customers migrating from another tool. Format is flexible as long as each file in the batch is consistent. We need the transcript, participant names, and start time for each interview; participant emails are helpful but not required. To get started, reach out to us and we'll have a script written and run for you.</div></details>
</section>`);
  }

  const desktop = header.querySelector('.vn-desktop');
  const mobile = header.querySelector('.vn-mobile');
  const toggle = mobile.querySelector('.vn-toggle');
  const alden = desktop.querySelector('.vn-alden');
  const preview = desktop.querySelector('.vn-preview');
  const allowPreview = () => { preview.hidden = false; };
  alden.addEventListener('pointerenter', allowPreview);
  alden.addEventListener('focus', allowPreview);
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape') preview.hidden = true;
  });

  // Sample the page underneath the transparent bar, skipping the menu itself.
  const updateContrast = () => {
    const bounds = header.getBoundingClientRect();
    const y = bounds.top + bounds.height / 2;
    let dark = false;
    for (const element of document.elementsFromPoint(innerWidth / 2, y)) {
      if (header.contains(element)) continue;
      const [r, g, b, alpha = 1] = getComputedStyle(element).backgroundColor.match(/[\d.]+/g).map(Number);
      if (alpha < 0.5) continue;
      dark = 0.299 * r + 0.587 * g + 0.114 * b < 145;
      break;
    }
    header.classList.toggle('vn-dark', dark);
    header.classList.toggle('vn-scrolled', scrollY > 40);
  };
  let frame;
  const scheduleContrast = () => {
    if (frame) return;
    frame = requestAnimationFrame(() => {
      frame = null;
      updateContrast();
    });
  };
  window.addEventListener('scroll', scheduleContrast, {passive:true});
  window.addEventListener('resize', scheduleContrast);
  window.addEventListener('pageshow', scheduleContrast);
  updateContrast();

  const buttons = [...desktop.querySelectorAll('nav button')];
  const icons = {
    outreach:'M3 5h18v14H3z M3 6l9 7 9-7',
    'job-posts':'M3 7h18v13H3z M8 7V4h8v3 M3 12h18 M12 11v3',
    referrals:'M14 20v-2a6 6 0 0 0-12 0v2 M12 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0 M19 8v6m-3-3h6',
    referral:'M3 9h18v4H3z M5 13v8h14v-8 M12 9v12 M12 9C2 9 6-2 12 9C18-2 22 9 12 9',
    sourcing:'M5 21h14 M19 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0',
    evaluate:'M5 3h10l4 4v14H5z M9 13l2 2 5-5',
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
    ['evaluate','CV Evaluator','Compare CVs with a job description'],
    ['outreach','Outreach','Reach candidates with personalized messages'],
    ['job-posts','Job Posts','Write and publish job descriptions']
  ];
  const referrals = [
    ['referrals','Referrals','Find candidates through your team'],
    ['referral','Referral Program','Introduce another team to VERA']
  ];
  const customers = [['wall-of-love','Wall of Love','What customers are saying about us']];
  const href = key => 'href="'+site(key+'.html')+'"';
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
      ? group('Recruiting tools',recruiting)+group('Referrals',referrals)
      : group('Agents',agents)+group('How it works',platform);
    if(compact) return columns+(name==='Recruiting'?group('',[['alden','Alden','Meet your AI recruiter']]):'');
    const card = '<div class="vn-lime">&#9679; Alden <em>by</em> <img src="'+site('media/vera-logo.svg')+'" alt="VERA"></div>Open workspace jobs with Alden';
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
    `<a href="${site('pricing.html')}">Pricing</a><a href="${site('careers.html')}">Careers</a>`;
  for(const label of ['Sign in','Start for free','Book a demo','Alden AI Recruiter']){
    const source=label==='Alden AI Recruiter' ? alden : [...desktop.querySelectorAll('a')].find(a=>a.textContent.trim()===label);
    if(!source && label==='Start for free')continue;
    const a=document.createElement('a');
    a.href=source?.href || site('alden.html');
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
  desktop.querySelectorAll('.vn-bar a').forEach(a=>a.onmouseenter=close);
  document.addEventListener('pointerdown',e=>{if(owner&&!owner.closest('header').contains(e.target))close()});
  document.addEventListener('focusin',e=>{if(owner&&!owner.closest('header').contains(e.target))close()});
  document.addEventListener('keydown',e=>{if(owner&&e.key==='Escape'){owner.focus();close()}});
  window.addEventListener('resize',close);

  // Sync public header with the authenticated VERA session.
  const acctChannel = typeof BroadcastChannel === 'function' ? new BroadcastChannel('vera-session') : null;
  let activeSession = null;
  let acctNode = null;
  let acctMenuOpen = false;
  let drawerAcctNode = null;
  const authLinksDesktop = [...desktop.querySelectorAll('.vn-actions a[href$="sign-in.html"], .vn-actions a[href$="sign-up.html"]')];
  const authLinksMobile = [...drawer.querySelectorAll('a[href$="sign-in.html"], a[href$="sign-up.html"]')];

  const acctInitials = email => {
    const local = String(email || 'V').split('@')[0].trim();
    const parts = local.split(/[._-]+/).filter(Boolean);
    if (parts.length >= 2) return (parts[0][0] + parts[1][0]).toUpperCase();
    return local.slice(0, 2).toUpperCase() || 'V';
  };
  const acctLabel = email => {
    const raw = String(email || '').split('@')[0].trim() || 'Account';
    return raw.length > 18 ? raw.slice(0, 17) + '…' : raw;
  };
  const setAcctMenu = open => {
    acctMenuOpen = Boolean(open);
    if (!acctNode) return;
    const btn = acctNode.querySelector('.vn-acct-btn');
    const menu = acctNode.querySelector('.vn-acct-menu');
    if (btn) btn.setAttribute('aria-expanded', String(acctMenuOpen));
    if (menu) menu.hidden = !acctMenuOpen;
  };
  const doLogout = async btn => {
    if (btn) btn.disabled = true;
    try {
      const headers = {};
      if (activeSession?.csrf_token) headers['X-CSRF-Token'] = activeSession.csrf_token;
      const res = await fetch('/api/v1/auth/logout', {
        method: 'POST',
        credentials: 'same-origin',
        headers,
      });
      if (res.ok || res.status === 401) {
        acctChannel?.postMessage('signed-out');
        renderAuthState(null);
        if (document.getElementById("shell")) location.replace(site("sign-in.html"));
      } else if (btn) {
        btn.disabled = false;
      }
    } catch {
      if (btn) btn.disabled = false;
    }
  };
  const renderAuthState = data => {
    activeSession = data && data.user ? data : null;
    const signedIn = Boolean(activeSession);
    authLinksDesktop.forEach(a => { a.hidden = signedIn; });
    authLinksMobile.forEach(a => { a.hidden = signedIn; });
    if (acctNode) { acctNode.remove(); acctNode = null; acctMenuOpen = false; }
    if (drawerAcctNode) { drawerAcctNode.remove(); drawerAcctNode = null; }
    if (!signedIn) return;

    const email = activeSession.user.email || 'Signed in';
    const ini = acctInitials(email);
    const shortName = acctLabel(email);
    const actionsRow = desktop.querySelector('.vn-actions');
    if (actionsRow) {
      acctNode = document.createElement('div');
      acctNode.className = 'vn-account';
      const trigger = document.createElement('button');
      trigger.type = 'button';
      trigger.className = 'vn-acct-btn';
      trigger.setAttribute('aria-haspopup', 'menu');
      trigger.setAttribute('aria-expanded', 'false');
      trigger.setAttribute('aria-label', 'Account menu for ' + email);
      const av = document.createElement('span');
      av.className = 'vn-acct-avatar';
      av.setAttribute('aria-hidden', 'true');
      av.textContent = ini;
      const nm = document.createElement('span');
      nm.className = 'vn-acct-name';
      nm.textContent = shortName;
      const chev = document.createElement('span');
      chev.className = 'vn-acct-chev';
      chev.setAttribute('aria-hidden', 'true');
      trigger.append(av, nm, chev);

      const menu = document.createElement('div');
      menu.className = 'vn-acct-menu';
      menu.setAttribute('role', 'menu');
      menu.hidden = true;
      const head = document.createElement('div');
      head.className = 'vn-acct-head';
      const headLabel = document.createElement('small');
      headLabel.textContent = 'Signed in as';
      const headEmail = document.createElement('strong');
      headEmail.textContent = email;
      head.append(headLabel, headEmail);
      const wsLink = document.createElement('a');
      wsLink.setAttribute('role', 'menuitem');
      wsLink.href = site('workspace.html#home');
      wsLink.textContent = 'Open workspace';
      const signOutBtn = document.createElement('button');
      signOutBtn.type = 'button';
      signOutBtn.setAttribute('role', 'menuitem');
      signOutBtn.className = 'vn-acct-signout';
      signOutBtn.textContent = 'Sign out';
      signOutBtn.addEventListener('click', () => doLogout(signOutBtn));
      menu.append(head, wsLink, signOutBtn);

      trigger.addEventListener('click', () => {
        if (!acctMenuOpen) close();
        setAcctMenu(!acctMenuOpen);
      });
      trigger.addEventListener('keydown', e => {
        if (e.key === 'ArrowDown') {
          e.preventDefault();
          close();
          setAcctMenu(true);
          wsLink.focus();
        }
      });
      acctNode.append(trigger, menu);
      const anchor = authLinksDesktop[0];
      if (anchor && anchor.parentElement === actionsRow) actionsRow.insertBefore(acctNode, anchor);
      else actionsRow.prepend(acctNode);
    }

    drawerAcctNode = document.createElement('div');
    drawerAcctNode.className = 'vn-drawer-account';
    const dMeta = document.createElement('div');
    dMeta.className = 'vn-drawer-acct-meta';
    const dAv = document.createElement('span');
    dAv.className = 'vn-acct-avatar';
    dAv.setAttribute('aria-hidden', 'true');
    dAv.textContent = ini;
    const dEmail = document.createElement('span');
    dEmail.className = 'vn-drawer-acct-email';
    dEmail.textContent = email;
    dMeta.append(dAv, dEmail);
    const dWs = document.createElement('a');
    dWs.href = site('workspace.html#home');
    dWs.className = 'vn-drawer-ws';
    dWs.textContent = 'Open workspace';
    const dOut = document.createElement('button');
    dOut.type = 'button';
    dOut.className = 'vn-drawer-signout';
    dOut.textContent = 'Sign out';
    dOut.addEventListener('click', () => doLogout(dOut));
    drawerAcctNode.append(dMeta, dWs, dOut);
    const mAnchor = authLinksMobile[0];
    if (mAnchor && mAnchor.parentElement === drawer) drawer.insertBefore(drawerAcctNode, mAnchor);
    else drawer.append(drawerAcctNode);
  };

  let authReqId = 0;
  const loadSessionState = async () => {
    if (location.protocol === 'file:') return;
    const id = ++authReqId;
    try {
      const res = await fetch('/api/v1/auth/me', { credentials: 'same-origin', cache: 'no-store' });
      if (id !== authReqId) return;
      if (!res.ok) { renderAuthState(null); return; }
      const data = await res.json().catch(() => null);
      if (id !== authReqId) return;
      renderAuthState(data && data.user ? data : null);
    } catch {
      // Offline — keep existing header unchanged.
    }
  };
  document.addEventListener('pointerdown', e => {
    if (acctMenuOpen && acctNode && !acctNode.contains(e.target)) setAcctMenu(false);
  });
  document.addEventListener('keydown', e => {
    if (acctMenuOpen && e.key === 'Escape') {
      const btn = acctNode?.querySelector('.vn-acct-btn');
      setAcctMenu(false);
      btn?.focus();
    }
  });
  window.addEventListener('resize', () => setAcctMenu(false));
  window.addEventListener('pageshow', e => { if (e.persisted) loadSessionState(); });
  if (acctChannel) {
    acctChannel.onmessage = event => {
      if (event.data === 'signed-out') { authReqId++; renderAuthState(null); }
      else if (event.data === 'account-changed' || event.data === 'workspace-changed') loadSessionState();
    };
  }
  loadSessionState();
})();


