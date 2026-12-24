(()=>{
const one=s=>document.querySelector(s),all=s=>Array.from(document.querySelectorAll(s))
const directory = new URL('directory.html', document.currentScript.src)
document.addEventListener('keydown', e => {
 if(e.altKey && e.key.toLowerCase()==='m') location.href=directory.href
})
const search=one('input[type=search]'),category=one('.tools select'),items=all('[data-item]'),columns=all('.board section'),more=one('.more')
let limit=24
function filter(){
 let count=0
 for(const item of items){
 const ok=(!category||!category.value||category.value===item.dataset.type)&&(columns.length?item.querySelector('strong'):item).textContent.toLowerCase().includes(search.value.trim().toLowerCase())
 item.hidden=!ok||++count>limit
 }
 if(columns.length){
 for(let col of columns){
 let n=col.querySelectorAll('article:not([hidden])').length
 col.querySelector('output').value=n
 col.querySelector('.empty').hidden=n>0
 }
 }else{
 one('.tools output').value=count+' result'+(count===1?'':'s')
 more.hidden=count<=limit
 one('.none').hidden=count>0
 }
}
if(search){
 search.oninput=()=>{limit=24;filter()}
 if(category)category.onchange=search.oninput
 if(more)more.onclick=()=>{limit+=24;filter()}
 items.forEach(item=>{
 const select=item.querySelector('select')
 if(select)select.onchange=()=>{columns[select.selectedIndex].querySelector('.empty').before(item);filter();select.focus()}
 })
 one('.reset').onclick=()=>{
 search.value=''
 if(category)category.selectedIndex=0
 if(columns.length)items.forEach((item,i)=>{item.querySelector('select').selectedIndex=i;columns[i].querySelector('.empty').before(item)})
 search.oninput();search.focus()
 }
 filter()
}
const check=one('.check')
if(check){
 check.onchange=()=>{
 let n=all('.check input:checked').length
 one('progress').value=n
 one('output').value=n+' of '+one('progress').max+' complete'
 }
 check.onchange()
}
const copy=one('.copy')
if(copy)copy.onclick=async()=>{
 try{await navigator.clipboard.writeText(all('ol li').map(li=>li.textContent).join('\n'));copy.textContent='Questions copied'}
 catch{getSelection().selectAllChildren(one('ol'));copy.textContent='Selected · Press Ctrl+C'}
 setTimeout(()=>copy.textContent='Copy questions',2800)
}
})()
