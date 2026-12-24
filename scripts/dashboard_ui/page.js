// Draws the page from the data block. Every value goes in as text, never as HTML. Links are built and checked by dashboard.py.
const read=id=>JSON.parse(document.getElementById(id).textContent);
const D=read('data'),TEXT=read('text'),STAGES=['design','develop','test','review','merge'],KINDS=['all','bug','security','client','enhancement'];
const memory={get(k){try{return localStorage.getItem('crewkit.'+k)}catch{return null}},set(k,v){try{localStorage.setItem('crewkit.'+k,v)}catch{}}};
const session={get(k){try{return sessionStorage.getItem(k)||''}catch{return ''}},set(k,v){try{sessionStorage.setItem(k,v)}catch{}}};
let view=memory.get('view')==='route'?'route':'board',find=session.get('find'),kind=KINDS.includes(session.get('kind'))?session.get('kind'):'all';
const say=(key,values={})=>(TEXT[key]??key).replace(/\{(\w+)\}/g,(_,k)=>values[k]??'');
const span=(at,length)=>{
  if(at==null)return '?';
  const s=Math.max(0,(Date.now()-new Date(at))/1000);
  if(!(s>=0))return '?';
  const [unit,n]=s<60?['Now',0]:s<3600?['Min',s/60]:s<172800?['Hour',s/3600]:['Day',s/86400];
  return say(length?'for'+unit:unit.toLowerCase(),{n:Math.floor(n)}).replace(/(\d) /,'$1\u00a0');
};
const make=(tag,name,...inside)=>{const e=document.createElement(tag);if(name)e.className=name;e.append(...inside.filter(x=>x!=null&&x!==''));return e};
const own=value=>make('bdi','',String(value));
const link=(text,url,name)=>{const e=make(url?'a':'span',name,own(text));if(url){e.href=url;e.rel='noreferrer'}return e};
const clocks=[];
const clock=(tag,name,words)=>{const e=make(tag,name),tick=()=>{const t=words();if(e.textContent!==t)e.textContent=t};tick();clocks.push(tick);return e};

const chatName=t=>t.chat?.name||t.agent;
const chatState=t=>t.chat?.state?say(t.chat.state,{ago:span(t.chat.since)}):t.chat?'':say('noChat');
const taskName=t=>link(t.title||say('untitled'),t.url,'name');
const number=t=>'#'+t.issue;
const status=t=>t.ask?say('waits',{ago:span(t.ask.at,1)}):[t.blocked&&say('blocked'),t.completed&&say('completed'),t.guessed?!t.completed&&say('guessed'):say('since',{ago:span(t.stageAt,1)})].filter(Boolean).join(', ');
const asks=()=>D.tasks.filter(t=>t.ask).sort((a,b)=>String(a.ask.at).localeCompare(String(b.ask.at)));
const answer=(t,text)=>t.chat?.url?link(text,t.chat.url,'go'):null;
const nothingWaits=()=>say(D.decisions.length?'onlyDecisions':'noAsks',{n:D.decisions.length});
const empty=(text,known=true)=>make('p','soft',known?text:say('unknown'));
const labels=i=>i.labels.map(l=>TEXT['label_'+l]||l).join(', ');
const press=(text,on,act)=>{const b=make('button','',text);b.type='button';b.setAttribute('aria-pressed',on);b.onclick=act;return b};

const kindName=k=>{const all=D.issues.items;return say(k)+(all?' '+all.filter(i=>k==='all'||i.labels.includes(k)).length:'')};
const matches=()=>{const w=find.trim().toLowerCase().replace(/^#/,'');
  return (D.issues.items||[]).filter(i=>(kind==='all'||i.labels.includes(kind))&&(i.number+' '+i.title).toLowerCase().includes(w))};
const issuesNote=()=>D.issues.off?say('issuesOff'):!D.issues.items?say(D.issues.failed?'issuesFailed':'issuesWait'):D.issues.failed?say('issuesStale',{ago:span(D.issues.at)}):'';
const search=redraw=>{const e=make('input');e.type='search';e.id='find';e.value=find;e.placeholder=say('find');e.setAttribute('aria-label',say('find'));
  e.oninput=()=>{find=e.value;session.set('find',find);redraw()};return e};
const choose=k=>{kind=k;session.set('kind',k)};

function board(){
  const list=make('div','list'),count=make('span'),pick=make('select'),taken=new Set(D.tasks.map(t=>t.issue));
  const fill=()=>{const found=matches().filter(i=>!taken.has(i.number));count.textContent=D.issues.items?found.length:'';
    list.replaceChildren(...found.map(i=>make('article','card',link(i.title,i.url,'name'),make('p','','#'+i.number+(i.labels.length?', '+labels(i):'')))));
    if(!found.length&&D.issues.items)list.append(empty(say('nothing')))};
  for(const k of KINDS){const o=make('option','',kindName(k));o.value=k;o.selected=k===kind;pick.append(o)}
  pick.setAttribute('aria-label',say('kind'));pick.onchange=()=>{choose(pick.value);fill()};
  const note=issuesNote();
  const columns=[make('section','column backlog',make('h2','',say('github'),count),search(fill),pick,note?make('p','soft',note):null,list)];
  fill();
  STAGES.forEach((stage,at)=>{
    const rows=D.tasks.filter(t=>t.stage===at).sort((a,b)=>!!b.ask-!!a.ask);
    columns.push(make('section','column',make('h2','',say(stage),make('span','',D.known.claims?String(rows.length):'?')),...rows.map(t=>
      make('article','card '+(t.ask?'need':t.chat?.state||''),t.ask?make('div','question',own(t.ask.text)):null,taskName(t),
        clock('p','',()=>number(t)+', '+status(t)),t.ask?answer(t,say('answer')):null,
        make('div','chat',say('chat')+': ',link(chatName(t),t.chat?.url),clock('p','',()=>chatState(t))))),
      rows.length?null:empty(say('emptyColumn'),D.known.claims)));
  });
  return [make('div','board',...columns)];
}

function route(){
  const waiting=asks();
  const cards=waiting.map(t=>make('article','ask',make('h3','',own(t.ask.text)),make('p','',number(t)+' ',own(t.title||'')),clock('p','',()=>status(t)),answer(t,say('answerIn',{chat:chatName(t)}))));
  const rows=D.tasks.slice().sort((a,b)=>!!b.ask-!!a.ask||b.stage-a.stage).map(t=>{
    const stops=make('ol','',...STAGES.map((s,i)=>make('li',i<t.stage?'past':i===t.stage?'here':'',i===t.stage?say(s):null)));
    const facts=[['agent',t.agent],['branch',t.branch],['files',t.scopes.join(', ')]].map(([k,v])=>make('div','',make('dt','',say(k)),make('dd','',own(v||'?'))));
    facts.push(make('div','',make('dt','',say('pr')),make('dd','',t.pr?link('#'+t.pr,t.prUrl):say('none'))),make('div','',make('dt','',say('reserved')),clock('dd','',()=>span(t.reserved))));
    if(t.url)facts.push(make('div','',make('dt','','GitHub'),make('dd','',link(say('open',{n:t.issue}),t.url))));
    const fold=make('details',t.ask?'need':'',make('summary','row',make('div','',make('span','name',own(t.title||say('untitled'))),clock('p','',()=>number(t)+', '+status(t))),
      make('div','track at'+t.stage,make('i'),make('i'),stops),make('div','',link(chatName(t),t.chat?.url),clock('p','',()=>chatState(t)))),make('dl','more',...facts));
    fold.dataset.fold='task'+t.issue;return fold});
  const list=make('ul','issues'),none=empty(say('nothing')),chips=make('div','switch');
  const fill=()=>{const found=matches();list.replaceChildren(...found.map(i=>make('li','',link(i.title,i.url,'name'),make('p','','#'+i.number+(i.labels.length?', '+labels(i):'')))));none.hidden=!!found.length||!D.issues.items;
    chips.replaceChildren(...KINDS.map(k=>press(kindName(k),k===kind,()=>{choose(k);fill();chips.children[KINDS.indexOf(k)].focus()})))};
  fill();
  const note=issuesNote();
  return [make('section','',make('h2','',say('needYou')),waiting.length?make('div','asks',...cards):empty(nothingWaits(),D.known.claims&&D.known.reports)),
    make('section','',make('h2','',say('tasks')),rows.length?make('div','rows',make('div','row head',make('span','',say('task')),make('div','',...STAGES.map(s=>make('span','',say(s)))),make('span','',say('chat'))),...rows):empty(say('noTasks'),D.known.claims)),
    make('section','',make('h2','',say('issues')),make('div','tools',search(fill),chips),note?make('p','soft',note):null,list,none)];
}

function folds(){
  const fold=(key,items)=>{if(!items.length)return null;
    const e=make('details','',make('summary','',say(key,{n:items.length})),key==='decisions'?make('p','soft',say('decisionsHint',{to:[...new Set(items.map(r=>r.to))].join(', ')})):null,
      make('ul','',...items.map(r=>make('li','',make('div','name',own(r.title)),r.text?make('p','',own(r.text)):null,clock('p','soft',()=>say('reportLine',{agent:r.agent,to:r.to,ago:span(r.at)})),make('code','',own(r.id))))));
    e.dataset.fold=key;return e};
  return make('section','folds',fold('decisions',D.decisions),fold('reports',D.reports));
}

let old;
function draw(){
  clocks.length=0;
  const waiting=asks().length;
  document.title=(waiting?'('+waiting+') ':'')+say('title',{name:D.name});
  const pickView=make('div','switch',...['board','route'].map(v=>press(say(v),v===view,()=>{view=v;memory.set('view',v);draw()})));
  pickView.setAttribute('role','group');pickView.setAttribute('aria-label',say('view'));
  old=make('div','alert',clock('p','',()=>say('old',{ago:span(D.drawn)})),make('code','',D.command));old.id='old';
  document.getElementById('app').replaceChildren(
    make('header','',make('h1','',own(D.name)),make('p','',D.known.claims?say('counts',{n:D.tasks.length,m:waiting})+(D.decisions.length?'. '+say('countDecisions',{n:D.decisions.length}):''):''),clock('p','soft',()=>say('updated',{ago:span(D.drawn)})),pickView),
    old,...D.problems.map(p=>{const e=make('p','alert',say('p_'+p.code,p));e.setAttribute('role','alert');return e}),
    ...(view==='route'?route():board()),folds());
  const opened=new Set(session.get('folds').split(' '));
  for(const e of document.querySelectorAll('[data-fold]')){e.open=opened.has(e.dataset.fold);
    e.addEventListener('toggle',()=>{e.open?opened.add(e.dataset.fold):opened.delete(e.dataset.fold);session.set('folds',[...opened].join(' '))})}
  age();
}
// Ages are worked out here, so they stay right while nothing changes in the registry.
function age(){for(const tick of clocks)tick();old.hidden=Date.now()-new Date(D.drawn)<60000||(held>0&&fresh)}
// Reloads put off in a row. A page that was fresh when it loaded is then behind on purpose, not old.
let held=0,fresh=Date.now()-new Date(D.drawn)<60000;
document.getElementById('app').classList.toggle('first',!session.get('seen'));session.set('seen','1');
draw();
resume();
setInterval(age,5000);
// A reload keeps the scroll position of the inner lists and the place in the search field.
function resume(){
  const place=JSON.parse(session.get('place')||'{}');
  for(const [s,[top,left]] of Object.entries(place.scroll||{})){const e=document.querySelector(s);if(e){e.scrollTop=top;e.scrollLeft=left}}
  const field=document.getElementById('find');
  if(place.caret!=null&&field){field.focus({preventScroll:true});field.setSelectionRange(place.caret,place.caret)}
}
addEventListener('pagehide',()=>{
  const scroll={},field=document.activeElement?.id==='find'?document.activeElement:null;
  for(const s of ['.board','.list']){const e=document.querySelector(s);if(e)scroll[s]=[e.scrollTop,e.scrollLeft]}
  session.set('place',JSON.stringify({scroll,caret:field?field.selectionStart:null}));
});
// A reload waits while the reader selects text or uses the keyboard, but for two minutes at most.
const busy=()=>(String(getSelection())||document.activeElement!==document.body)&&++held<8;
setInterval(()=>{if(!document.hidden&&!busy())location.reload()},15000);
document.addEventListener('visibilitychange',()=>{if(!document.hidden)location.reload()});
