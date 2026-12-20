const catalog = `
sourcing|Sourcing|Find the people behind the skills.|Describe the work, then explore a sample talent pool and refine your shortlist.
application-review|Application Review|Read beyond the résumé.|Set the criteria that matter and see the evidence behind each recommendation.
screening|Screening|Ask better follow-up questions.|Build a structured screen and practice reviewing a candidate’s answers.
interview-notes|Interview Notes|Stay in the conversation.|Explore how a conversation becomes a summary, a scorecard and a follow-up.
reports|Reports|Where does hiring slow down?|Explore sample pipeline data by stage and team.
alden|Alden AI Recruiter|Meet Alden.|Walk through a search from the first brief to the next interview.
outreach|Outreach|Make the first message count.|Build a sequence around something a candidate actually worked on.
referrals|Employee referrals|Who knows your next hire?|Explore shared work, education and skills before asking for an introduction.
job-posts|Job Posts|Write a clearer job post.|Review the scope, working arrangements and expectations before publishing.
intake-debrief-notes|Intake and debrief notes|Keep the team aligned.|Compare a hiring manager’s brief with the evidence discussed in a debrief.
assistant|Interview Assistant|Ask VERA.|Revisit a sample interview and trace each answer to the conversation.
integrations|Integrations|Explore the directory.|Browse compatible workflow categories. Listings are for discovery only.
index|Home|See the work behind every application.|VERA helps hiring teams compare résumés, examine project evidence and decide who to interview.
about|About VERA|Make hiring easier to explain.|We’re building VERA so a recruiter can show exactly why a candidate made the shortlist.
careers|Careers|Build VERA with us.|Meet the disciplines behind our recruiting tools. Explore sample roles and our working principles.
loading-ideas|Design challenge|Make waiting interesting.|Design a loading moment while VERA reviews applications.
demo|Book a demo|Plan your 30 minute demo.|Choose a product for a guided preview. No meeting will be booked.
desktop|Desktop app|Notes at your desk.|Preview our plans for capturing interviews without a meeting bot.
directory|Page directory|Explore VERA.|Press Alt + M from any site page to return here.
pricing|Sourcing pricing
pricing-application-review|Application Review pricing
pricing-notes|Notetaker pricing
pricing-all-agents|All agents pricing
referral|Customer referral program|Introduce another hiring team.|Preview how both companies could earn a month of account credit.
wall-of-love|Wall of Love|Inside hiring teams.|Illustrative comments from fictional teams, shown for layout review.
privacy|Privacy and security|Protect candidate information.|Explore the controls built into the workspace API and questions to resolve before recording.
resources|Resources|The hiring library.
blog|Blog|Field notes for recruiters.
product-updates|Product updates|What’s changing in VERA.
case-study|Case studies|Hiring workflows in practice.
catawiki|Catawiki story|A closer look at interview handoffs.|Illustrative workflow only. No customer relationship or results are claimed.
10x-recruiting|10x Recruiting|Conversations about hiring.
events|Events|Join the conversation.
ai-in-recruiting|AI in Recruiting|Inside AI recruiting.
recruiter-screen|Recruiter Screen|A live series for recruiters.
interview-questions|Interview Questions Hub|Get specific in interviews.
ai-hiring-alignment-report|Hiring alignment report|Hiring alignment in 2026.
ai-hiring-alignment-report-2026-deep-dive|Research deep dive|When reviewers disagree.
privacy-policy|Privacy Policy
data-processing-agreement|Data Processing Agreement
terms-of-service|Terms of Service
eula|End User Licence Agreement
website-terms-of-use|Website Terms of Use`.trim().split('\n').map(row=>row.split('|'))
const pages=[null,...catalog]
const id=catalog.findIndex(p=>p[0]+'.html'===location.pathname.split('/').pop())+1||13
const $=s=>document.querySelector(s), all=s=>[...document.querySelectorAll(s)]
const esc=s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;')
const link=(i,label=pages[i][1],cls='')=>`<a class="${cls}" href="${pages[i][0]}.html">${label}</a>`
const links=ids=>ids.map(i=>link(i)).join('')
const products=[1,2,3,4,5,6], pricing=[20,21,22,23], library=[27,28,29,30,32,33,34,35,36,37]
const btn=(label,action,cls='')=>`<button type="button" class="${cls}" data-action="${action}">${label}</button>`
const options=items=>items.map(t=>`<option>${t}</option>`).join('')
const select=(name,items)=>`<select aria-label="${name}" id="${name}">${options(items)}</select>`
const tabs=(items,n,fn)=>`<div class="row tabs">${items.map((t,i)=>btn(t,fn+i,i===n?'active':'')).join('')}</div>`
const cards=items=>`<div class="grid">${items.map(([a,b,c=''])=>`<article><h3>${a}</h3><p>${b}</p>${c}</article>`).join('')}</div>`
const faq=items=>`<section><h2>Common questions</h2>${items.map(([q,a])=>`<details><summary>${q}</summary><p>${a}</p></details>`).join('')}</section>`
const preview='<small>Interactive preview · Fictional data</small>'
const local=!location.pathname.startsWith('/static/site/')||location.protocol==='file:'
const analyzer=local?btn('Open analyzer ↗','offline','primary'):'<a class="primary" href="/">Open analyzer ↗</a>'
const brand=link(13,'<span class="mark">V</span> VERA','brand')
const [,title,headline,description]=pages[id]
const home=id===13
const hero=`<div class="intro"><small>${home?'VERA  /  Recruiting platform':title}</small><h1>${headline||(pricing.includes(id)?'Choose your plan.':title)}</h1><p>${description||''}</p>${home?`<div class="row">${analyzer}${btn('Watch product tour ▷','watch')}</div>`:''}</div>`
document.body.innerHTML=`
<div class="announcement">${link(6,'Meet Alden, your AI recruiter &nbsp; →')}</div>
<header>${brand}${btn('Menu ☰','menu','mobile')}<nav>
<details><summary>Platform</summary><div class="dropdown">${links([...products,7,8,9,10,11,12])}</div></details>
<details><summary>Customers</summary><div class="dropdown">${links([25,30,24])}</div></details>
${link(20,'Pricing')}${link(15)}<span></span>${btn('Sign in','login','plain')}${local?btn('Start for free','offline'):'<a href="/">Start for free</a>'}${link(17,'Book a demo ↗','primary')}
</nav></header>
<main>${hero}<div id="content"></div></main>
<footer><div>${brand}<p>Verified Evidence Resume Analyzer</p>${link(19,'All pages ↗')}</div><div>${links(products)}</div><div>${links([14,15,16,18,12,26,27])}</div><div>${links([39,40,41,42,43])}<a href="https://www.linkedin.com/">LinkedIn ↗</a></div></footer>
<dialog><form method="dialog"><button aria-label="Close">×</button></form><div id="modal"></div></dialog>`
const show=html=>{$('#modal').innerHTML=html;$('dialog').showModal()}
const notice=msg=>show('<h3>'+msg+'</h3>')
const data=[
['Maya Chen','Backend engineer','PostgreSQL','Led a zero downtime migration for a payments service.'],
['Sam Patel','Platform engineer','Kafka','Designed an event pipeline with replay and recovery.'],
['Noor Ali','Product designer','Figma','Shipped a shared design system for mobile banking.'],
['Leo Reed','Account executive','SaaS','Managed a portfolio of enterprise software accounts.']]
const person=i=>`<div class="person"><b class="avatar a${i}">${data[i][0].split(' ').map(s=>s[0]).join('')}</b><div><strong>${data[i][0]}</strong><br>${data[i][1]}</div><em>${data[i][2]}</em></div>`
let product=home||id===14||id===17?1:id,step=0,pick=0,skill=0,time='',draft='',query='',ratings={},question='How did you prevent data loss during migration?',criterion='PostgreSQL in production',choice='',topic=0
function alden(){
 const name=data[pick][0]
 return tabs(['Brief','Shortlist','Outreach','Schedule','Feedback'],step,'step')+[
 '<h3>Which skill matters most?</h3>'+tabs(['PostgreSQL','Kafka'],skill,'skill'),
 '<h3>Choose a candidate</h3>'+[skill,1-skill].map(i=>person(i)+btn((pick===i?'✓ ':'')+'Select '+data[i][0],'pick'+i)).join(''),
 '<h3>Draft for '+name+'</h3><textarea aria-label="Message" id="draft">'+esc(draft||'Hi '+name.split(' ')[0]+', your work on '+(pick?'event recovery':'database migrations')+' caught my attention. Could we talk about a backend role this week?')+'</textarea>',
 '<h3>'+name+' · Sample reply</h3><p>Thursday afternoon works for me.</p>'+tabs(['2 PM','3 PM','4 PM'],['2 PM','3 PM','4 PM'].indexOf(time),'time'),
 '<h3>'+name+' · '+(time?'Thursday at '+time:'No time selected')+'</h3><p>Nothing was sent or booked.</p>'+btn('Adjust shortlist','step1')
 ][step]+'<div class="row">'+btn('Reset','reset')+(step?btn('Back','step'+(step-1)):'')+(step<4?btn(['Build shortlist','Write draft','Approve preview','Review'][step],'step'+(step+1),'primary'):'')+'</div>'
}
function sourcing(){
 const terms=query.toLowerCase().split(/\W+/).filter(w=>w.length>2)
 const matches=data.map((row,i)=>[i,terms.filter(t=>row.join(' ').toLowerCase().includes(t)).length]).filter(r=>r[1]).sort((a,b)=>b[1]-a[1])
 return '<h3>Who are you hiring?</h3><textarea id="query" aria-label="Role description" placeholder="Describe a role or paste an intake brief…">'+esc(query)+'</textarea>'+tabs(['Engineer','Account executive','Designer','Intake template'],-1,'example')+btn('Start searching →','search','primary')+(query?matches.map(([i])=>person(i)+'<p>'+data[i][3]+'</p>'+tabs(['Yes','Maybe','No'],ratings[i],'rate'+i)).join('')||'<p>No matches in the four sample profiles.</p>':person(0)+person(1))
}
function panel(){
 switch(product){
 case 1:return sourcing()
 case 2:return '<h3>Ideal candidate profile</h3><label>Required experience<input id="criterion" value="'+esc(criterion)+'"></label>'+btn('Approve criterion','approve')+person(0)+'<p>'+data[0][3]+'</p><strong>'+(/postgres|migration/i.test(criterion)?'Supporting evidence · '+data[0][2]:'Needs manual review')+'</strong><p>'+choice+'</p>'+analyzer
 case 3:return '<h3>Question builder</h3><textarea aria-label="Question" id="question">'+esc(question)+'</textarea>'+btn('Preview question','question')+'<p>'+esc(question)+'</p><blockquote>Maya · We compared row counts and ran a shadow read before switching traffic.</blockquote><p>Rubric · Look for validation and a rollback plan.</p>'+tabs(['Progress','Reject'],-1,'decision')+'<strong>'+choice+'</strong>'
 case 4:return tabs(['Notes','Summary','Technical'],topic,'topic')+person(0)+'<blockquote>'+['08:21 · “We compared row counts before switching traffic.”','Maya owned migration validation. Ask who led the rollback plan.','PostgreSQL · Shadow reads, row counts and staged traffic. Recovery time remains unclear.'][topic]+'</blockquote>'+link(11,'Ask about this interview →')
 case 5:return tabs(['All teams','Engineering','Sales'],topic,'topic')+'<h3>How many reached each stage?</h3>'+['Applications','Screens','Interviews','Offers'].map((s,i)=>{const n=[[120,60,25,6],[80,36,15,4],[40,24,10,2]][topic][i];return s+' · '+n+'<meter min="0" max="120" value="'+n+'"></meter>'}).join('')+'<p>Largest drop by volume · Application review</p>'
 case 6:return alden()
 case 7:return person(0)+'<p>Sample contact · maya@example.com</p>'+tabs(['Day 1','Day 4','Performance'],topic,'topic')+(topic===2?'<h3>24 sent · 8 replies</h3><p>Shared mailbox · Engineering hiring</p>':'<textarea aria-label="Sequence draft" id="sequence">'+esc(messages[topic])+'</textarea><p>Stop follow-ups on reply. Drafts stay in this tab.</p>')
 case 8:return '<h3>Backend engineer · Network matches</h3>'+person(0)+'<p>Alex and Maya worked at North Labs, studied at City College and both use PostgreSQL.</p>'+btn('Ask Alex for an introduction','intro')+'<p>'+choice+'</p>'
 case 9:return tabs(['Draft','Published'],topic,'topic')+'<textarea aria-label="Job post" id="post">'+esc(posts[topic])+'</textarea>'+btn('Check post','check')+'<p>'+choice+'</p>'
 case 10:return tabs(['Intake','Debrief'],topic,'topic')+'<h3>'+['Which skills are essential?','What evidence did we hear?'][topic]+'</h3><p>'+['Hiring manager · Prioritize production database migrations over certifications.','Interviewer · Maya verified the migration. Ask about recovery ownership.'][topic]+'</p>'+movie(topic?4:2)
 case 11:return tabs(['What did Maya test?','What is missing?','Summarize'],topic,'topic')+'<blockquote>'+['Row counts and shadow reads · 08:21','No recovery time was given. Ask for a concrete example.','Maya described a staged database migration with validation.'][topic]+'</blockquote>'+btn('Watch how it works ▷','watch')
 }
}
const messages=['Hi Maya, could we talk about your migration work?','Hi Maya, would Thursday work for a short call?'],posts=['We need a backend engineer.','Full time engineer · Lahore · Hybrid']
function movie(n){return '<video controls muted playsinline preload="metadata" src="tour'+n+'.mp4"></video><div class="row">'+btn('Unmute','sound')+btn('Restart','restart')+'</div>'}
function renderPanel(){
 $('#panel').innerHTML='<div class="panelHead"><b>'+pages[product][1]+'</b>'+preview+'</div>'+panel()+(product<=6?'<hr>'+link(product,'Explore '+pages[product][1]+' ↗'):'')
}
function tour(){
 return '<div id="tour">'+(product<=6&&[13,14,17].includes(id)?tabs(products.map(i=>pages[i][1]),product-1,'product'):'')+'<div class="stage"><div id="panel"></div></div></div>'
}

const providers=[
 ['Greenhouse','ATS','greenhouse.com'],['Ashby','ATS','ashbyhq.com'],['Lever','ATS','lever.co'],['Workday','ATS','workday.com'],['Google Meet','Video','meet.google.com'],['Zoom','Video','zoom.us'],['Microsoft Teams','Video','teams.microsoft.com'],['Google Calendar','Calendar','calendar.google.com'],['Calendly','Calendar','calendly.com'],['Okta','SSO','okta.com'],['Gmail','Communication','mail.google.com'],['Outlook','Communication','outlook.com'],['Slack','Communication','slack.com']]
const providerLink=([name,category,domain])=>'<a href="https://'+domain+'/">'+name+' ↗</a>'
const filterBar='<input id="filter" type="search" placeholder="Search…" aria-label="Search">'
function directory(){
 const listing=id===12?providers.map(p=>[providerLink(p),p[1]]):[...catalog.map((p,i)=>[link(i+1),'Local']),...providers.map(p=>[providerLink(p),'Online'])]
 return '<div class="row">'+filterBar+(id===12?select('category',['All integrations',...new Set(providers.map(p=>p[1]))]):'<label><input type="checkbox" id="only"> Local only</label>')+'</div><div class="grid">'+listing.map(([name,cat])=>'<article data-cat="'+cat+'"><small>'+cat+'</small><h3>'+name+'</h3></article>').join('')+'</div><p id="empty" hidden>No matches. Try another search.</p>'
}
function plans(){
 const names=['Sourcing','Application Review','Notetaker','All agents']
 return '<div class="row tabs">'+pricing.map((p,i)=>link(p,names[i],id===p?'active':'')).join('')+'</div><p>Illustrative monthly plans in USD. No payment is collected.</p>'+(id===21?'<label>Monthly application reviews <output id="amount">500</output><input type="range" min="0" max="5" value="2" id="volume"></label>':'')+'<div id="plans"></div>'+faq([['Can I change my volume?','Use the application review slider to model different monthly allowances.'],['What about history and retention?','Call history, retention windows and service guarantees would be agreed before enrollment.']])
}
function price(n=2){
 const allowances=[100,250,500,1000,2500,5000]
 const tiers=id===20?[['Free','10 profiles · Filtered search'],['Pro','$39 introductory, then $59 per user · 100 profiles and AI searches'],['Max','$99 introductory, then $149 per user · 500 profiles, maps, enrichment and outreach']]:id===21?[['Free','25 reviews · Basic criteria'],['Pro','$'+[19,39,69,119,249,399][n]+' · '+allowances[n]+' advanced reviews with support']]:id===22?[['Free','5 calls per user · Transcription and notes'],['Pro','$29 per user · Unlimited calls and priority processing']]:[['All agents','Sourcing, review, screening, notes, reports and Alden. '+link(17,'Product tour')]]
 $('#plans').innerHTML=cards([...tiers,['Enterprise','Custom pricing · Workspace controls, onboarding and service commitments']].map(([a,b])=>[a,b,link(17,'Speak to sales →')]))
 if($('#amount'))$('#amount').value=allowances[n]
}
const team=()=>cards([['Engineering','Build predictable scoring tools.'],['Design','Make evidence easy to compare.'],['Recruiting','Test the workflow with hiring teams.']].map(([a,b])=>['<span class="avatar">'+a[0]+'</span> '+a,b,link(15,'Meet the team →')]))
function company(){
 switch(id){
 case 15:return team()+'<h2>How we work</h2>'+tabs(['Principles','Team chat','Activity'],0,'culture')+'<p id="culture">Show the evidence. Invite a second opinion. Keep people in control.</p><details><summary>See more sample roles</summary>'+cards([['Engineering','Backend engineer · Lahore · Hybrid'],['Product','Product designer · Remote'],['Operations','Recruiting coordinator · Lahore · On site']])+'</details>'+link(16,'Try the design challenge →')
 case 16:return '<div class="loading">Reviewing applications…</div><form class="preview"><label>Your idea<textarea minlength="10" maxlength="1500" required></textarea></label><label>Name<input required></label>'+select('discipline',['Product design','Brand design','Both'])+'<label>Email<input type="email" required></label><label>LinkedIn<input type="url" required></label><label>Portfolio (optional)<input type="url"></label><button>Preview submission</button></form>'
 case 18:return '<h2>Download for '+(/Mac/.test(navigator.platform)?'Mac':'Windows')+'</h2><p>Installer unavailable. This page previews the desktop offering.</p><details><summary>Other downloads</summary>macOS and Windows builds are pending.</details>'+link(4,'Explore Interview Notes →')
 case 24:return '<label>Sample referral link<input readonly id="ref" value="https://example.com/vera?ref=sample"></label>'+btn('Copy sample link','copy')+faq([['Who qualifies?','In this example, a new company qualifies after its first paid month. Self referrals are excluded.'],['Are there limits?','A single credit per company is shown. Timing, limits and contact details are pending confirmation.']])
 case 25:return cards([['Maya Chen','“We could explain every interview invitation.”','Talent lead · Grove'],['Sam Patel','“The debrief started with concrete examples.”','Manager · Field'],['Noor Ali','“I could see which questions were still open.”','Recruiter · North']].map(([a,b,c],i)=>['<span class="avatar a'+i+'">'+a[0]+'</span> '+a,b,c]))+link(17,'Book a demo →')
 case 26:return cards([['Workspace access','Role and job permissions govern access through the workspace API.'],['Recording notice','Confirm consent and offer an alternative before capturing a call.'],['Retention','Set deletion schedules for audio, video, code samples and transcripts.']])+movie(4)+faq([['Can I opt out?','Ask the interviewer for an unrecorded conversation.'],['How do I request deletion?','Contact the hiring organization with the interview date and role.']])+link(39)
 }
}
const topics=['Alden','Sourcing','Notetaker','Application Review','Outreach','Reporting','Changelog','Integrations']
const stories=[
 ['Define a useful search brief','Start with the outcome expected in month three. Separate the essential database skill from tools the team can teach.',6],
 ['Find adjacent experience','Look for evidence of similar work under different job titles. A platform engineer may own the migration you need.',1],
 ['Keep quotes separate from conclusions','Pair each observation with a timestamp. Ask a second reviewer to check the interpretation before the debrief.',4],
 ['Score migration experience','Ask how the candidate validated the cutover. Give partial credit for identifying a risk and full credit for explaining a tested recovery plan.',2],
 ['Write a specific opening','Mention one relevant project, explain the connection to the role and ask one question. Review the message before sending.',7],
 ['Compare pipeline stages','Compare the same hiring period and team. Look at counts and conversion together to avoid overinterpreting a small group.',5],
 ['Review a job version','Keep a copy of the approved criteria alongside the results. When the role changes, start a new version.',9],
 ['Map the handoff','Identify who owns each field before connecting a tracking system. Keep the hiring decision with a named reviewer.',12]]
const newsletter='<form class="preview"><h3>Hiring newsletter</h3><input required type="email" placeholder="Work email" aria-label="Work email"><button>Preview subscription</button><small>Nothing is submitted.</small></form>'
function resources(){
 if(id===37)return link(38,'Read the deep dive →','primary')
 if(id===38)return '<p>VERA editorial · 17 December 2026 · 1 min read · Worked example</p><a href="#method">Method</a> / <a href="#results">Findings</a><h2 id="method">Measure agreement</h2><p>Have two interviewers independently review the same ten examples. Record a yes or no for each mandatory criterion before sharing notes.</p><h2 id="results">Eight agreements in ten</h2><meter value="8" max="10"></meter><p>In this fictional exercise, reviewers agreed on eight cases. Both disagreements concerned project ownership. One reviewer counted participation as ownership. The other required a decision made by the candidate.</p><h3>Revise the question</h3><p>Ask what decision the candidate made, which alternatives they considered and how they measured the result. Repeat the exercise with fresh examples. Agreement alone cannot establish accuracy.</p>'+link(37)+newsletter
 if(id===31)return cards([['Background','Consider a marketplace hiring specialists across several categories.'],['Workflow','Capture examples once, then group interview notes by competency.'],['Outcomes to track','Measure time spent writing notes and how often reviewers can locate supporting quotes.']])+link(30)
 const media=[32,33,34,35].includes(id)
 const headlines={
 29:['Alden now previews a five step search','Try a role template','Switch between three note views','Preview an editable criterion','Draft a two message sequence','Filter sample results by team','Review job versions in the API','Find a provider by category'],
 30:['Grove · From a brief to a shortlist','Field · Looking beyond job titles','Cove · Making interview handoffs easier','Hill · Consistent evidence reviews','North · Writing personal introductions','Vale · Reading conversion data','Elm · Versioning a new role','Pine · Planning an ATS handoff'],
 32:['Fixing the first intake call','The hidden cost of narrow searches','A better handoff between interviewers','What counts as evidence?','Getting the first line right','Where candidates drop out','Changing a search midstream','Choosing a source of truth'],
 33:['Brief writing workshop','Sourcing clinic','Note taking lab','Interview scoring workshop','Outreach roundtable','Pipeline office hours','Job approvals Q&A','Integration planning session'],
 34:['Who sets the agent’s goal?','Search terms and missed candidates','Reviewing machine summaries','Testing an AI recommendation','Keeping outreach personal','Reading automated reports','Auditing criteria changes','Connecting tools responsibly'],
 35:['A recruiter’s first week on a role','A day in talent search','The interviewer’s notebook','Comparing scores with a manager','When to follow up','Reading the Friday report','Closing a role','Planning the next hiring cycle']
 }
 return '<div class="row">'+links(library)+'</div><p>Editorial samples · '+(media?'Illustrative program and hosts. Watch local product clips.':'Browse the collection.')+'</p>'+(id===30?link(31,'Featured · Catawiki workflow →'):'')+'<div class="row">'+filterBar+select('category',['All topics',...topics])+(id===30?select('sector',['All industries','Technology','Retail'])+select('size',['All sizes','1–50','51–200']):'')+'</div><div class="grid">'+stories.map(([a,b,p],i)=>{
 const tag=id===33?(i<4?'Upcoming · January ':'Recorded · November ')+(i+1)+(i<4?', 2027':', 2026')+' · Online':media?'Episode '+(i+1)+' · '+data[i%4][0]+' · '+data[i%4][1]+' at Grove':id===36?'VERA editorial · Dec '+(i+1)+', 2026 · 1 min':id===29?'Release preview':id===30?['Technology','Retail'][i%2]+' · '+['1–50','51–200'][Math.floor(i/2)%2]:title
 const h=id===36?['How did you scope your last hire?','What other roles share this skill?','How do you document decisions?','How did you verify a migration?','How do you personalize a message?','How do you measure conversion?','When did you revise a requirement?','Who owned the data transfer?'][i]:headlines[id]?.[i]||a
 return '<article data-cat="'+topics[i]+'"><small>'+topics[i]+'</small><h3>'+h+'</h3><p>'+tag+'</p><details><summary>Read more</summary><p>'+b+'</p>'+link(p)+'</details>'+(media?btn(id===33&&i<4?'Preview registration':'Watch ▷',id===33&&i<4?'register':'clip'+Math.min(p,6)):'')+'</article>'
 }).join('')+'</div><p id="empty" hidden>No matching entries.</p>'+btn(id===33?'Full calendar':'Load more','more')+newsletter
}
const policies=[
 [['Information collected','Specify which website activity, marketing preferences, application documents and sourcing profiles are collected and why.'],['Google services','Identify requested scopes and permitted data uses before enabling an integration.'],['Privacy requests','Provide a verified contact for regional access, correction and deletion requests. Document retention, security and policy updates.']],
 [['Processing scope','Define the hiring organization’s instructions, data categories, duration and responsibilities.'],['Safeguards','Document confidentiality requirements, access controls, subprocessors and incident notification procedures.'],['End of service','Specify return or deletion, assistance with individual requests and safeguards for international transfers.']],
 [['Accounts','Describe registration, authorized users and responsibility for account credentials.'],['Subscriptions','Confirm prices, payment dates, renewal and cancellation rules before accepting payment.'],['Content and termination','Define permitted content, service restrictions, suspension, termination and how changes will be communicated.']],
 [['Licence scope','Identify the licensed software, permitted devices, users and duration.'],['Restrictions','Define redistribution limits and intellectual property ownership.'],['General provisions','Confirm liability limits, termination conditions and obligations after the licence ends.']],
 [['Access','Define permitted visitor use and the information requested through forms.'],['Content and links','Explain content ownership, restrictions on reuse and responsibility for external destinations.'],['Site operation','Document grounds for suspension, dispute handling and how future changes are published.']]]
function content(){
 if(id===19)return directory()
 if(id===12)return directory()+faq([['Can I connect an account here?','This directory links to provider websites. It does not request permission or sync records.'],['What is an ATS?','An applicant tracking system stores roles, applications and hiring stages.']])
 if(pricing.includes(id))return plans()
 if(id>=39)return '<p>Draft outline for review. No binding terms have been issued here.</p>'+cards(policies[id-39])
 if(id>=27)return resources()
 if([15,16,18,24,25,26].includes(id))return company()
 let html=(id===17?select('selector',products.map(i=>pages[i][1]))+btn('Preview','preview'):'')+tour()
 if(id===17)return html+btn('Previous','prev')+btn('Next','next')
 if(id===14)html+='<h2>Our team</h2>'+team()+link(12)
 if(home)html+='<h2>From brief to interview</h2>'+cards([['01 / Shortlist',person(1),link(6,'Try Alden →')],['02 / Ask VERA','What did Maya test before switching traffic?',link(11,'Read the answer →')],['03 / Track progress','120 applications → 60 screens<meter value=".5"></meter>',link(5,'See sample reports →')]])+'<h2>Workspace security</h2>'+tabs(['Access','Approvals','Exports'],0,'security')+'<p id="security">Assign access by workspace and role.</p>'
 if([1,2,3,4,5,6,7,8,9,10,11].includes(id))html+='<h2>Explore the workflow</h2>'+cards(workflows[id-1].split('|').map((t,i)=>['0'+(i+1),t]))
 if([2,3,4,5,14].includes(id))html+='<h2>Watch the walkthrough</h2>'+movie(id===14?1:id)
 return html+faq([['What can I try here?',home?'Choose any of the six product tabs to explore a sample workflow.':description],['Can I use real résumés?','Open the Flask analyzer to evaluate PDFs and DOCX files. The examples here use fictional profiles.'],['Will VERA contact anyone?','No. The previews do not send messages, schedule calls or update external systems.']])
}
const workflows=[
'Describe a role or use an intake template.|Compare matching sample profiles.|Mark Yes, Maybe or No for each person.',
'Review the proposed criteria.|Compare evidence and identify missing details.|Open the analyzer for a ranked batch.',
'Write a question and define the rubric.|Preview an example answer.|Record a simulated decision.',
'Capture key quotes.|Review the summary.|Bring unanswered questions into the debrief.',
'Select a team.|Compare stage volumes.|Investigate where candidates leave.',
'Choose a priority and build a shortlist.|Write a message and preview a time.|Review the choice and refine the shortlist.',
'Check the sample contact.|Edit each message in the sequence.|Review replies in the shared mailbox.',
'Describe the role.|Check a shared connection.|Ask a colleague privately without contacting the candidate.',
'Compare draft and published examples.|Check missing details.|Revise the post before review.',
'Capture the role requirements.|Review the candidate evidence.|Identify a follow-up question.',
'Choose a question.|Locate the supporting answer.|Bring the gap to the next interview.']
$('#content').innerHTML=content()
if($('#panel'))renderPanel()
if(home && !matchMedia('(prefers-reduced-motion: reduce)').matches){
 const input=$('#query'), sample='Backend engineer with PostgreSQL experience'
 let cursor=0
 const typing=setInterval(()=>{
  if(!input.isConnected||document.activeElement===input||cursor===sample.length)return clearInterval(typing)
  input.placeholder=sample.slice(0,++cursor)
 },75)
}
if($('#plans'))price()


let csrf=''
function showSession(token){
 csrf=token
 const sign=$('[data-action="login"]')
 if(sign){sign.textContent='Sign out';sign.dataset.action='logout'}
}
if(!local && location.pathname.startsWith('/static/site/')){
 fetch('/api/v1/auth/me',{cache:'no-store'}).then(r=>r.ok?r.json():null)
 .then(session=>{if(session?.csrf_token)showSession(session.csrf_token)}).catch(()=>{})
}
let expanded=false
function filter(){
 let count=0
 const term=$('#filter').value.toLowerCase()
 all('[data-cat]').forEach(el=>{
 let match=el.textContent.toLowerCase().includes(term)&&(!$('#only')?.checked||el.dataset.cat==='Local')&&['category','sector','size'].every(k=>!$('#'+k)?.selectedIndex||(k==='category'?el.dataset.cat===$('#'+k).value:el.textContent.includes($('#'+k).value)))
 if(match)count++
 el.hidden=!match||(!expanded&&id>=27&&count>4)
 })
 $('#empty').hidden=!!count
 if($('[data-action="more"]'))$('[data-action="more"]').hidden=expanded||count<=4
}
if($('#filter'))filter()
document.addEventListener('input',e=>{
 const t=e.target
 if($('#filter'))filter()
 if(t.id==='volume')price(+t.value)
 if(t.id==='draft')draft=t.value
 if(t.id==='sequence')messages[topic]=t.value
 if(t.id==='post')posts[topic]=t.value
})
document.addEventListener('keydown',e=>{if(e.altKey&&e.key.toLowerCase()==='m'){e.preventDefault();location.href='directory.html'}})
$('dialog').onclose=()=>$('#modal').replaceChildren()
document.addEventListener('submit',async e=>{
 if(e.target.matches('[method=dialog]'))return
 e.preventDefault()
 if(e.target.id!=='auth')return notice('Preview complete. No information was sent.')
 const status=$('#status')
 try{
 const r=await fetch('/api/v1/auth/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(Object.fromEntries(new FormData(e.target)))})
 status.textContent=r.ok?'Signed in to the workspace API.':r.status===503?'Workspace authentication is not configured.':'Sign in failed. Check your credentials or try later.'
 if(r.ok){
   e.target.reset()
   const {csrf_token}=await r.json()
   showSession(csrf_token)
 }
 }catch{status.textContent='Unable to reach VERA.'}
})
function change(i){
 product=i;topic=step=0;choice=''
 if($('#selector'))$('#selector').selectedIndex=i-1
 all('#tour > .tabs button').forEach((b,j)=>b.classList.toggle('active',j===i-1))
 renderPanel()
}
document.addEventListener('click',async e=>{
 const b=e.target.closest('[data-action]')
 if(!e.target.closest('nav details'))all('nav details').forEach(d=>d.open=false)
 if(!b)return
 const action=b.dataset.action, n=Number(action.at(-1))
 switch(action.replace(/\d+$/,'')){
 case 'menu':return $('nav').classList.toggle('open')
 case 'offline':return notice('Start frontend/web_app.py with the project dependencies, then open the Flask homepage for the analyzer and sign in through Explore VERA.')
 case 'logout':{
  try{
   const r=await fetch('/api/v1/auth/logout',{method:'POST',headers:{'X-CSRF-Token':csrf}})
   if(!r.ok)return notice('Could not end this session. Reload and try again.')
   csrf=''
   b.textContent='Sign in'
   b.dataset.action='login'
   return notice('Signed out.')
  }catch{return notice('Cannot reach the workspace. Please retry sign out.')}
 }
 case 'login':return local?notice('Sign in is available when served by VERA Flask.'):show('<form id="auth"><h2>Workspace sign in</h2><label>Email<input type="email" name="email" required></label><label>Password<input type="password" name="password" required></label><button>Sign in</button><p id="status" role="status"></p></form>')
 case 'product':return change(n+1)
 case 'prev':return change(product===1?6:product-1)
 case 'next':return change(product%6+1)
 case 'preview':return change($('#selector').selectedIndex+1)
 case 'watch':case 'clip':
 show(movie(n||Math.min(product,6)))
 return $('#modal video').play().catch(()=>{}) 
 case 'sound':{const v=b.parentNode.previousElementSibling;v.muted=!v.muted;b.textContent=v.muted?'Unmute':'Mute';return v.play()}
 case 'restart':{const v=b.parentNode.previousElementSibling;v.currentTime=0;return v.play()}
 case 'step':if(step===3&&n===4&&!time)return notice('Choose a sample time to continue.');step=n;break
 case 'skill':skill=pick=n;draft=time='';break
 case 'pick':pick=n;draft=time='';break
 case 'time':time=['2 PM','3 PM','4 PM'][n];break
 case 'reset':skill=pick=step=0;draft=time='';break
 case 'example':query=['Backend engineer','Account executive','Product designer','Role: \nRequired skills: \nLocation: '][n];break
 case 'search':query=$('#query').value.trim();if(!query)return notice('Add a role or skill to start searching.');break
 case 'rate':ratings[action.at(-2)]=n;break
 case 'approve':if(!$('#criterion').value.trim())return notice('Add a requirement first.');criterion=$('#criterion').value;choice='Approved for this preview';break
 case 'question':question=$('#question').value;choice='';break
 case 'decision':question=$('#question').value;choice=n?'Rejected in preview':'Advanced in preview';break
 case 'topic':topic=n;choice='';break
 case 'intro':choice='Introduction requested in preview. No message sent.';break
 case 'check':choice=[[/remote|hybrid|on site/i,'work mode'],[/salary|pay|PKR/i,'pay range'],[/full time|part time/i,'hours']].filter(([r])=>!r.test(posts[topic])).map(([,t])=>'Add '+t).join(' · ')||'Basic details present';break
 case 'security':case 'culture':{
 let key=action.slice(0,-1)
 $('#'+key).textContent=(key==='security'?['Assign access by workspace and role.','Hiring managers approve job versions.','Export access can be granted separately.']:['Show the evidence. Invite a second opinion. Keep people in control.','Design · Can reviewers trace the score? Engineering · Let’s show the source next to each requirement.','Example sprint · 4 interviews, 2 prototypes and 1 scoring review.'])[n]
 ;[...b.parentNode.children].forEach(x=>x.classList.toggle('active',x===b));return}
 case 'copy':try{await navigator.clipboard.writeText($('#ref').value);b.textContent='Copied'}catch{$('#ref').select();b.textContent='Press Ctrl + C'}return
 case 'more':expanded=true;return filter()
 case 'register':return notice('Sample event. Registration is not open.')
 default:return
 }
 renderPanel()
})
all('nav details').forEach(el=>el.ontoggle=()=>{if(el.open)all('nav details').forEach(d=>{if(d!==el)d.open=false})})

