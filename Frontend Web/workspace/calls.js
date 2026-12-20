function createCalls({ic,link,btn,esc,popup,toast,modal,iconBtn}){
 const q=s=>document.querySelector(s)
 const sidebar=(section,p,plan)=>{
 const demo=p.company==='VERA'&&p.workspace==='Hiring team'
 const company=demo?'XYZ Co.':p.company
 const items=[['home','House','Home'],['calls','Video','Calls'],['sourcing','Search','Sourcing'],['review','Mail','Application Review'],['reports','ChartColumn','Reports'],['jobs','Text','Job Posts'],['templates','PanelsTopLeft','Templates'],['candidates','UserRound','Candidates']]
 const more=[['outreach','Send','Outreach'],['screening','Phone','Screening'],['interviews','CalendarDays','Interviews'],['alden','Sparkles','Alden'],['assistant','MessageSquare','Assistant'],['knowledge','FileText','Knowledge base'],['referrals','UserPlus','Referrals'],['offers','BriefcaseBusiness','Offers'],['team','Users','Team'],['settings','Settings','Settings']]
 const item=([key,icon,name])=>link(key,ic(icon,17)+name+(key==='calls'?'<em title="Sample call count">128</em>':''),section===key?'current':'')
 return `<aside class="rail">
 <div class="brand"><a href="#home"><img src="media/vera-logo.svg" width="151" alt="VERA"></a>${iconBtn('menu','PanelLeft','Collapse sidebar')}</div>
 ${btn('workspace',`<b>${esc(company.slice(0,1))}</b><span>${esc(company)}<small>${plan?esc(plan)+' plan':demo?'Scale plan':esc(p.workspace)}</small></span>${ic('ChevronDown',15)}`,'org')}
 <nav><a href="workspace.html#analyze">${ic('FileText',17)}Quick review</a>${items.map(x=>(x[0]==='templates'?'<label>Library</label>':'')+item(x)).join('')}
 <details class="otherTools" ${more.some(x=>x[0]===section)?'open':''}><summary>${ic('Ellipsis',17)}More${ic('ChevronDown',14)}</summary>${more.map(item).join('')}</details></nav>
 ${btn('account',`<b>${esc(p.name==='Zain'&&demo?'PA':p.name.slice(0,2).toUpperCase())}</b><span>${p.name==='Zain'&&demo?'Priya Anand':esc(p.name)}<small>${p.name==='Zain'&&demo?'priya@xyz.co':esc(p.role)}</small></span>`,'rail-user')}
 </aside><button class="veil" data-act="menu" aria-label="Close sidebar"></button>`
 }
 const summary="Strong full-stack engineer who led a high-leverage “Templates” initiative that cut new-customer onboarding from days to minutes. Demonstrated clear ownership, customer empathy, and the judgment to frame an ambiguous bet around learning. Communicated crisply and asked sharp questions about the team's roadmap."
 const sections=[
 ["Standout project: self-serve onboarding templates",[
 "Built a feature that lets a user connect a data source and instantly receive a pre-configured dashboard with the right metrics and graphs already in place.",
 "Reframed onboarding from a manual, multi-day setup into a guided, minutes-long experience.",
 "Started the work as a time-boxed spike to validate feasibility before committing the wider team."],[0,1,2,3]],
 ["Genesis & the problem it solved",[
 "Customer feedback showed users wanted value quickly but weren't willing to invest the setup time required to get there.",
 "Engineers were independently feeling the same friction, which validated the problem from two directions.",
 'A cross-functional "how might we" session with design, product, and engineering turned the pain point into a concrete bet.'],[2,3]]
 ]
 const skills=[['Ownership','Drove the bet end to end','Strong'],['Customer obsession','Anchored to user friction','Strong'],['Collaboration','Cross-functional framing','Covered'],['Technical depth','Backend stretch project','Covered']]
 const lines=[
 [751,"Tell me about a project where you're really proud of the impact you had."],
 [768,"At my last company we built a feature called Templates. The goal was to cut onboarding time, so instead of configuring a dashboard from scratch, you connect a data source and get a pre-built dashboard with the right metrics already in place."],
 [800,'What was the genesis of it?'],
 [804,'Customer feedback, mostly. People wanted something working quickly but didn\'t want to invest the setup time. Engineers felt the same friction, so we ran a "how might we" session with design, product, and eng and turned it into a real bet.'],
 [842,'And how did you end up leading it?']]
 const time=n=>Math.floor(n/60)+':'+String(n%60).padStart(2,'0')
 const speaker=i=>i%2?'Daniel Okafor':'Priya Anand'
 const control=(action,text,icon,size=16)=>`<button data-call="${action}">${icon?ic(icon,size):''}${text}</button>`
 let format='Bullets',length='Standard',topic='Topic Highlights',timer
 function notes(){
 const list=sections.map(([heading,points,sources],index)=>{
 const entries=length==='Short'?points.slice(0,1):points
 return `<section><h3>${heading} ${control('source'+index,sources.length+' sources','MessageSquare',11)}</h3>${format==='Bullets'?'<ul>'+entries.map(x=>'<li>'+x+'</li>').join('')+'</ul>':'<p>'+entries.join(' ')+'</p>'}</section>`
 }).join('')
 const competencies=`<section><h3>Signal on competencies</h3><div class="competencies">${skills.map(([name,sub,rating])=>`<div><i>${ic('Check',14)}</i><span>${name}<small>${sub}</small></span><b>${rating}</b></div>`).join('')}</div></section>`
 return `<div class="tldr"><strong>${ic('Star',14)} TLDR</strong>${length==='Short'?summary.split('. ')[0]+'.':summary}</div>`+(topic==='Competencies'?competencies+list:list+competencies)
 }
 function transcriptLine(text,i){
 const breaks=[[],['Templates.','instead of','a data','metrics'],[],[]][i]||[]
 let html=text.replace('"how might we" session','<mark>"how might we" session</mark>')
 for(const word of breaks)html=html.replace(word+' ',word+'<br class="ref-break"> ')
 return html
 }
 function view(){
 return `<div class="work record">
 <header>${iconBtn('menu','Menu','Open sidebar')}<button class="crumb" data-call="library">Calls</button><span class="slash">/</span><strong>Final-stage interview · Daniel Okafor</strong>
 <div class="callactions">${control('translate','Translate','Languages') }${control('copy','Copy','Copy')}<div class="send">${control('send','Send to Ashby')}<button aria-label="Export options" data-call="export">${ic('ChevronDown')}</button></div></div></header>
 <div class="splitcall"><div class="paper">
 <div class="tools-call">${control('topic','<i>'+ic('Check',12)+'</i><span>'+topic+'</span>'+ic('ChevronDown',15))}${control('length','Length','AlignCenter',14)}${control('format','Format','AlignLeft',14)}</div>
 <div class="candidate"><b>DO</b><div><h1>Daniel Okafor</h1><p>Senior Software Engineer · Final-stage interview</p></div><strong>Recommendation: Strong Yes</strong></div>
 <div class="facts" title="Sample interview data · No live sync">${[['CalendarDays','May 27, 2026'],['Clock3','41 min'],['Mic','Candidate talk-time 62%'],['ListFilter','14 questions'],['Check','Synced to Ashby']].map(([icon,t])=>`<span>${ic(icon,14)}${t}</span>`).join('')}</div>
 <div id="notes">${notes()}</div></div>
 <div class="recording"><div class="player" aria-label="Simulated call timeline">
 <span>Daniel Okafor</span><button data-call="play" title="Preview timeline · no recording attached" aria-label="Play silent timeline">DO</button>
 <div><input type="range" aria-label="Call position" min="0" max="2480" value="768"><div><time>12:48</time><time>41:20</time></div></div></div>
 <div class="transcript-title"><h2>Transcript</h2>${control('copyText','Copy','Copy',14)}${control('download','Download','Download',14)}</div>
 ${lines.map(([sec,text],i)=>`<div class="turn" id="turn${i}"><b>${i%2?'DO':'PA'}</b><div><div><strong>${speaker(i)}</strong><small>${i%2?'Candidate':'Interviewer'}</small><button data-call="jump${i}">${time(sec)}</button></div>${transcriptLine(text,i)}${i===1?' '+ic('MessageSquare',11):''}</div></div>`).join('')}
 </div></div></div>`
 }
 function stop(){clearInterval(timer);timer=null}
 function seek(t,highlight=false){
 const slider=q('.player input')
 slider.value=t;slider.style.setProperty('--progress',100*t/2480+'%')
 q('.player time').textContent=time(+t)
 q('.turn.highlight')?.classList.remove('highlight')
 if(highlight){
 const i=lines.findLastIndex(([s])=>s<=t)
 if(i>=0&&t<865)q('#turn'+i).classList.add('highlight')
 }
 }
 function transcript(){return lines.map(([s,t],i)=>time(s)+' '+speaker(i)+'\n'+t).join('\n\n')}
 function noteText(){return 'Daniel Okafor\n'+q('#notes').innerText}
 function download(name,text){
 const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([text],{type:'text/plain'}));a.download='Daniel-Okafor-'+name+'.txt';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000)
 }
 const choices=(title,options)=>popup(title,options.map(([k,t])=>`<button data-call="${k}" class="row">${t}</button>`).join(''))
 const translations={
 Spanish:'Daniel lideró un proyecto de plantillas que redujo la configuración inicial de varios días a minutos. Demostró responsabilidad, empatía con los clientes y buen criterio. Se comunicó con claridad y preguntó por los planes del equipo.',
 Urdu:'ڈینیئل نے ٹیمپلیٹس کے منصوبے کی قیادت کی جس سے نئے صارفین کے لیے ابتدائی سیٹ اپ کا وقت کئی دنوں سے کم ہو کر چند منٹ رہ گیا۔ انہوں نے ذمہ داری، صارفین کی ضروریات کی سمجھ اور اچھے فیصلے کا مظاہرہ کیا۔ انہوں نے واضح گفتگو کی اور ٹیم کے آئندہ منصوبوں کے بارے میں سوالات پوچھے۔'
 }
 document.addEventListener('input',e=>{if(e.target.matches('.player input'))seek(+e.target.value,true)})
 document.addEventListener('click',async e=>{
 const k=e.target.closest('[data-call]')?.dataset.call
 if(!k)return
 modal.close()
 if(k==='library'){location.hash='interviews/library';return}
 if(k==='open')return q('.paper').scrollTo(0,0)
 if(k==='play'){
 const b=q('.player button')
 if(timer){stop();b.textContent='DO';b.setAttribute('aria-label','Play silent timeline');return}
 toast('Timeline preview only. No recording attached.')
 if(+q('.player input').value===2480)seek(0)
 b.innerHTML=ic('Pause');b.setAttribute('aria-label','Pause timeline')
 timer=setInterval(()=>{const t=+q('.player input').value+1;seek(t,true);if(t>=2480)b.click()},1000);return
 }
 if(k.startsWith('jump'))return seek(lines[+k.slice(4)][0],true)
 if(k.startsWith('source'))return choices('Transcript sources',sections[+k.slice(6)][2].map(i=>['locate'+i,time(lines[i][0])+' · '+lines[i][1]]))
 if(k.startsWith('locate')){const i=+k.slice(6);seek(lines[i][0],true);q('#turn'+i).scrollIntoView({block:'center'});return}
 if(k==='translate')return choices('Translate summary',Object.keys(translations).map(t=>[t,t]))
 if(translations[k])return popup(k+' · Summary',`<article dir="auto">${translations[k]}</article>`)
 if(k==='send')return popup('Ashby · Demo', '<article>The sync status is sample data. No account is connected and no notes will be sent.</article><div class="actions">'+control('saveNotes','Download notes','Download')+'</div>')
 if(k==='export')return choices('Export interview',[['saveNotes','Download notes'],['download','Download transcript']])
 if(k==='saveNotes'||k==='download')return k==='download'?download('transcript',transcript()):download('notes',noteText())
 if(k.startsWith('copy')){
 const text=k==='copy'?noteText():transcript()
 try{await navigator.clipboard.writeText(text);toast('Copied to clipboard')}catch{popup('Select and copy','<textarea readonly>'+esc(text)+'</textarea>');modal.querySelector('textarea').select()}
 return
 }
 if(k==='topic')return choices('Notes view',[['topics','Topic Highlights'],['skills','Competencies']])
 if(k==='length')return choices('Length',[['short','Short'],['standard','Standard']])
 if(k==='format')return choices('Format',[['bullets','Bullets'],['paragraphs','Paragraphs']])
 if(k==='skills'||k==='topics')topic=k==='skills'?'Competencies':'Topic Highlights'
 if(k==='short'||k==='standard')length=k==='short'?'Short':'Standard'
 if(k==='bullets'||k==='paragraphs')format=k==='bullets'?'Bullets':'Paragraphs'
 q('#notes').innerHTML=notes();q('[data-call=topic] span').textContent=topic
 })
 return {view,sidebar,stop}
}
