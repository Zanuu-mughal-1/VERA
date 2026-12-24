// Keep the homepage photo available when the remote image is unreachable.
(() => {
  const hero = document.querySelector('.vera-interview img[src^="https://images.pexels.com/"]');
  if (!hero) return;
  const useLocalPhoto = () => { hero.src = 'media/vera-interview.jpg'; };
  if (hero.complete) {
    if (!hero.naturalWidth) useLocalPhoto();
  } else {
    hero.addEventListener('error', useLocalPhoto, { once: true });
  }
})();

const all=(q,root=document)=>Array.from(root.querySelectorAll(q));const one=(q,root=document)=>root.querySelector(q);const page=location.pathname.split("/").pop()||"index.html";const products=[["Sourcing","sourcing","Find candidates and plan outreach.","Search for candidates by role, skills and experience.","4291af41fdca35.webp"],["Application Review","application-review","Review applicants against your criteria.","Compare each application to the role and inspect the evidence for each match.","8b0af197c82814.webp"],["Screening","screening","Run consistent screening interviews.","Review answers to role-specific questions and decide who moves forward.","ca8001fead125a.webp"],["Notes","interview-notes","Keep the conversation in focus.","Turn interviews into structured notes for the hiring team.","005719aeb84e60.webp"],["Reports","reports","See patterns across interviews.","Explore your pipeline, identify delays and compare interview feedback.","vera-preview-56cf977e955c9e.svg"],["Alden AI Recruiter","alden","Meet Alden, your AI recruiter.","See why each candidate fits, review a draft and choose an interview time.",null]];document.addEventListener("keydown",e=>{if(e.altKey&&e.key.toLowerCase()==="m")location.href="directory.html"});all("button[aria-controls]").forEach(b=>{const pane=document.getElementById(b.getAttribute("aria-controls"));if(!pane||pane.getAttribute("role")!=="group")return;function update(open){b.setAttribute("aria-expanded",String(open));pane.hidden=!open;pane.setAttribute("aria-hidden",String(!open));pane.style.height=open?"auto":"0px";pane.style.overflow="hidden";const plus=one(".c-bkvMLW",b);if(plus)plus.style.transform=open?"rotate(0deg)":"rotate(90deg)"}b.onclick=()=>update(b.getAttribute("aria-expanded")!=="true")});const cards=all(".c-hGSDVX"),initial=cards.map(c=>c.innerHTML);function choose(i){const[label,slug,title,text,img]=products[i];all('button[aria-pressed][aria-label^="Show "]').forEach(b=>{const on=b.ariaLabel==="Show "+label;b.setAttribute("aria-pressed",String(on));b.dataset.localActive=String(on);if(!on)all('[class*="active-true"]',b).forEach(x=>{x.style.background="transparent";x.style.color="inherit"})});cards.forEach((card,n)=>{card.innerHTML=initial[n];if(!i)return;one("h3",card).textContent=title;one("p",card).textContent=text;const panel=one(".c-eaSNcw",card);if(panel){if(slug==="alden"){
  panel.classList.add("alden-panel");
  panel.innerHTML=aldenPreview();
}else{panel.className="local-panel";panel.innerHTML='<a href="'+slug+'.html"><img src="media/'+img+'" alt="'+label+'"></a>'}}});all(".c-gUedWM").forEach(a=>{a.href=slug+".html";a.ariaLabel="Open "+label+" product page"})}all('button[aria-label^="Show "][aria-pressed]').forEach(b=>{let i=products.findIndex(p=>"Show "+p[0]===b.ariaLabel);if(i>=0)b.onclick=()=>choose(i)});const dlg=document.createElement("dialog");dlg.className="tour";document.body.append(dlg);function show(content){dlg.innerHTML='<button class="close" aria-label="Close">\xD7</button>'+content;one(".close",dlg).onclick=()=>dlg.close();if(!dlg.open)dlg.showModal()}function tour(i=0){const[label,slug,title,text,img]=products[i];show("<h2>"+label+"</h2><p>"+text+"</p>"+(slug==="alden"?aldenPreview():'<img alt="'+label+'" src="media/'+img+'">')+'<footer><a href="'+slug+'.html">Explore '+label+' \u2197</a><button class="prev">\u2190</button>'+(i+1)+' / 6<button class="next">\u2192</button></footer>');one(".prev",dlg).onclick=()=>tour((i+5)%6);one(".next",dlg).onclick=()=>tour((i+1)%6)}
const stage = document.getElementById('default-inline-widget');
if (stage) {
  stage.innerHTML = '<div class="local-demo"><strong>Schedule a product walkthrough</strong><p role="status">Checking booking availability…</p><a href="sign-up.html">Create an account</a></div>';
  const status = stage.querySelector('[role=status]');
  fetch('/api/booking', {cache: 'no-store'})
    .then(response => response.ok ? response.json() : Promise.reject())
    .then(({url}) => {
      if (!url) {
        status.textContent = 'Online booking is currently unavailable.';
        return;
      }
      const calendar = document.createElement('a');
      calendar.href = url;
      calendar.textContent = 'Choose a meeting time';
      calendar.rel = 'noreferrer';
      status.replaceChildren(calendar);
    })
    .catch(() => { status.textContent = 'Unable to reach the booking service.'; });
}
// Only directory and article listings use the local page filter.
const listingSearch = one('.c-oWrLS, .c-ezSBVC') ? all('input[type=search]') : [];
let category="",query="";function filter(){let count=0;all(".c-oWrLS").forEach(group=>{const match=!category||one("h2",group)?.textContent.trim()===category;let any=false;all("a",group).forEach(a=>{const ok=match&&(a.innerText+" "+a.href).toLowerCase().includes(query);a.classList.toggle("filtered",!ok);any=any||ok});group.classList.toggle("filtered",!any);if(any)count++});all(".c-ezSBVC").forEach(a=>{const txt=(a.textContent+" "+a.href).toLowerCase().replaceAll("-"," ");const ok=txt.includes(query)&&(!category||category.toLowerCase().split(" ").some(t=>txt.includes(t)));a.classList.toggle("filtered",!ok);if(ok)count++});const input=listingSearch.find(e=>e.offsetWidth);if(input){let note=one("#matches");if(!note){note=document.createElement("p");note.id="matches";input.parentElement.after(note)}note.textContent=count?"":"No results on this page."}}listingSearch.forEach(el=>el.oninput=()=>{query=el.value.toLowerCase().trim();filter()});all(".c-grakzq,.c-kUKQeS").forEach(b=>b.onclick=()=>{category=/^all/i.test(b.textContent)?"":b.textContent.trim();all(".c-grakzq,.c-kUKQeS").forEach(a=>{a.dataset.localActive=String(a.textContent===b.textContent);a.classList.remove("c-kUKQeS-hAFNRE-cv","c-grakzq-eKVliV-selected-true")});filter()});all("button").forEach(b=>{if(b.onclick||b.closest("form")||b.closest("header"))return;const label=(b.ariaLabel||b.textContent).trim();if(/next|previous/i.test(label)){b.onclick=()=>{const dir=/previous/i.test(label)?-1:1,scope=b.closest("section")||b.parentElement.parentElement.parentElement;const strip=all("div,ul",scope).find(e=>e.clientWidth>100&&e.scrollWidth>e.clientWidth+40&&e.children.length>=2);if(strip){strip.style.overflowX="auto";strip.scrollBy({left:dir*strip.clientWidth*.8,behavior:"smooth"})}else tour(dir<0?5:0)}}else if(/watch|play|video/i.test(label)){b.onclick=()=>{const video=b.parentElement.querySelector("video[src]");if(video){show('<h2>Video \xB7 online</h2><video style="width:100%" controls></video>');one("video",dlg).src=video.src}else tour(Math.max(0,products.findIndex(p=>p[1]+".html"===page)))}}else if(label)b.onclick=()=>show('<h2>Workspace access</h2><p>Open a job in your workspace to review real applications.</p><footer><a href="workspace.html#jobs">Open workspace</a></footer>')});const observer=new IntersectionObserver(items=>items.forEach(({isIntersecting,target})=>{if(isIntersecting){target.classList.add("enter");observer.unobserve(target)}}));all("[data-reveal]").forEach(el=>observer.observe(el));

function aldenPreview() {
  return `<a class="alden-preview" href="alden.html#workspace">
    <span class="ap-summary"><span class="ap-head">Alden</span>
    <span class="ap-copy">Search résumé evidence or review your hiring pipeline.</span>
    <strong>Choose a workspace job →</strong></span></a>`;
}

const sourcingForm = document.getElementById('candidate-search');
if (sourcingForm) {
  const form = sourcingForm;
  const input = form.querySelector('input');
  const button = form.querySelector('button');
  const results = document.getElementById(form.id + '-results');
  const add = (parent, tag, text) => {
    const node = document.createElement(tag);
    node.textContent = text;
    parent.append(node);
    return node;
  };
  const message = (text, href, label) => {
    results.replaceChildren();
    add(results, 'p', text);
    if (href) add(results, 'a', label).href = href;
  };
  const date = value => new Date(value).toLocaleDateString(undefined, {
    day: 'numeric', month: 'short', year: 'numeric'
  });
  const render = (item, candidate) => {
    const card = add(results, 'article', '');
    const stage = candidate ? item.stage : item.status;
    add(card, 'small', candidate ? item.display_label : 'Job posting');
    add(card, 'h3', item.job_title || item.title);
    const facts = add(card, 'dl', '');
    const fact = (label, value) => {
      const field = add(facts, 'div', '');
      add(field, 'dt', label);
      add(field, 'dd', value);
    };
    fact(candidate ? 'Hiring stage' : 'Job status', stage.replaceAll('_', ' '));
    fact('Updated', date(item.updated_at));
    if (candidate) {
      fact('Active sources', item.source_count);
      fact('Interviews', item.interview_count);
      fact('Match score', item.latest_score ?? 'No score yet');
      fact('Evaluation', item.verdict || item.latest_status || 'Not started');
      const summary = item.match_summary;
      if (summary?.total) {
        const categories = {strong: 'strong evidence', professional: 'professional experience',
          project: 'project experience', mentioned: 'mentioned only', missing: 'no evidence found'};
        const breakdown = Object.entries(categories)
          .filter(([key]) => summary[key])
          .map(([key, label]) => summary[key] + ' ' + label);
        add(card, 'p', ['Requirement matches', ...breakdown].join(' · '));
      } else if (!item.source_count) {
        add(card, 'p', 'No active résumé sources. Open Sources to check the application or attach a CV with write access.');
      } else if (!item.latest_run_id) {
        add(card, 'p', 'No evaluation yet. Open the job to review its requirements and start an evaluation.');
      }
    } else {
      fact('Created', date(item.created_at));
      fact('Job version', item.current_version);
    }
    const links = add(card, 'div', '');
    const action = (route, id, label) => {
      add(links, 'a', label).href = 'workspace.html#' + route + '/' + encodeURIComponent(id);
    };
    if (candidate) action('sources', item.application_id, 'View sources');
    if (candidate && item.latest_run_id) action('run', item.latest_run_id, 'View evaluation');
    action('job', item.job_id, 'Open job');
  };

  let pending;
  input.addEventListener('input', () => {
    pending?.abort();
    results.replaceChildren();
    button.disabled = false;
  });
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const query = input.value.trim();
    if (!query) return message('Enter a candidate reference or job title.');
    pending?.abort();
    const controller = new AbortController();
    pending = controller;
    button.disabled = true;
    message('Searching your workspace…');
    try {
      const reference = query.toUpperCase();
      const load = async path => {
        const response = await fetch(path, {cache: 'no-store', signal: controller.signal});
        if (!response.ok) throw response;
        const data = await response.json();
        controller.signal.throwIfAborted();
        return data;
      };
      const findJobs = async () => {
        const {jobs} = await load('/api/v1/jobs');
        const title = query.toLowerCase().replace(/\s+/g, ' ');
        return jobs.filter(job => job.title.toLowerCase().replace(/\s+/g, ' ').includes(title));
      };
      const findApplications = async () => {
        if (!/^[a-z0-9_-]{1,48}$/i.test(query)) return [];
        const params = new URLSearchParams({reference, q: reference});
        const {candidates} = await load('/api/v1/dashboard/candidates?' + params);
        return candidates.filter(item => item.display_label?.trim().toUpperCase() === reference);
      };

      // Prefer standard references. Single words can be titles or custom references.
      const standardRef = /^CAND-\d+$/i.test(query);
      let candidate = standardRef;
      let matches = candidate ? await findApplications() : await findJobs();
      if (!matches.length) {
        candidate = !candidate;
        matches = candidate ? await findApplications() : await findJobs();
      }
      if (controller.signal.aborted) return;
      if (!matches.length) {
        return standardRef
          ? message('No visible applications for “' + query + '”. Check the full reference and your active workspace.',
            'workspace.html#candidates', 'Browse candidates')
          : message('No matches for “' + query + '”. Try a shorter job title or the full candidate reference.',
            'workspace.html#jobs', 'Browse jobs');
      }
      const count = matches.length;
      message(count + (candidate ? ' application' : ' job') + (count === 1 ? '' : 's') + ' found');
      matches.forEach(item => render(item, candidate));
    } catch (error) {
      if (controller.signal.aborted) return;
      if (error.status === 401) {
        return message('Sign in to see private workspace results.', 'sign-in.html', 'Sign in');
      }
      if ([403, 422].includes(error.status)) {
        return message('Select a workspace where you have access to this job.', 'workspace.html', 'Check workspace access');
      }
      message('Search is temporarily unavailable. Try again or open your workspace.', 'workspace.html', 'Open workspace');
    } finally {
      if (pending === controller) button.disabled = false;
    }
  });
}
