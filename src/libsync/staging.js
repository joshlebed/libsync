/* Private hub only. A draft never publishes a track or touches native playlists.
   What is typed here is the working copy. Saves, polls and refreshes only move
   versions forward, so they never replace an edit that is still on screen. */
function stagingPanel(){
  const win=$('intake'),rows=$('stRows'),detail=$('stInspect'),panel=$('stPreview');
  const fill=$('autoFill');
  const tabs={Inbox:['waiting','review','error'],Admitted:['admitted'],Hidden:['dismissed','archived']};
  const titles={Inbox:'Inbox',Admitted:'Rekordbox prep',Hidden:'Set aside'};
  const words={waiting:'Preparing',error:'Needs attention',dismissed:'Set aside',archived:'Archived'};
  const picked={Inbox:new Set(),Admitted:new Set(),Hidden:new Set()},seen={};
  const filings=new Map(),saving=new Map(),queue=[],inbox=['import','new batch'];
  const directories=new WeakMap(),covers=new WeakMap();
  const STORE='libsync.staging.filing',IDLE=$('stHint').textContent,DROP=$('stDropTitle').textContent;
  const AUDIO=/\.(zip|mp3|wav|wave|flac|aiff?|m4a|aac|ogg|opus|alac)$/i;
  const KEEP=new Set(['base','sent','theirs','fault','retry','epoch','found']);
  const labels={artist:'Artist',title:'Title',year:'Year',album:'Album',albumArtist:'Album artist',genre:'Genre',
    label:'Label',trackNumber:'Track #',disc:'Disc',isrc:'ISRC',mix:'Mix',remixer:'Remixer',composer:'Composer',
    labels:'Libsync tags',rating:'Rating (0–5)',comments:'Rekordbox comments'};
  const shared={album:'Album',albumArtist:'Album artist',year:'Year',genre:'Genre',label:'Label',labels:'Libsync tags'};
  const parts={name:'Filename',playlists:'Playlists',spotify:'Spotify match',art:'Cover',deleteSource:'Source removal',allowDuplicate:'Second copy'};
  const join=p=>p.join(' / '), text=(t,c='sub')=>node('p',c,t), heading=t=>node('h3','',t);
  const norm=t=>(t||'').normalize('NFKD').toLowerCase().replace(/[^\p{L}\p{N}]+/gu,' ').trim();
  const fold=t=>(t||'').normalize('NFC').toLowerCase();
  const option=(label,value)=>new Option(label,value);
  const identity=r=>({id:r.id,version:r.version});
  const plural=(n,one,many=one+'s')=>n+' '+(n===1?one:many);
  const alike=(a,b)=>a.length===b.length&&a.every((part,i)=>fold(part)===fold(b[i])), holds=(list,p)=>list.some(x=>alike(x,p));
  const canon=v=>JSON.stringify(v,(k,x)=>x&&typeof x==='object'&&!Array.isArray(x)?
    Object.fromEntries(Object.entries(x).sort(([a],[b])=>a<b?-1:a>b?1:0)):x);
  // An emptied field and a missing one are the same draft.
  const snap=d=>canon({...d,fields:Object.fromEntries(Object.entries(d.fields).filter(([,v])=>v!==''))});
  let data={items:[]},index=new Map(),sp,tab='Inbox',currentId,busy=false,review,timer,peek,saver,lib,player,sending=null,anchor=-1,down=false;
  let advise=()=>{},regroup=()=>{};
  const byId=id=>index.get(id), current=()=>index.get(currentId), picks=()=>picked[tab];
  const inTab=(r,name=tab)=>tabs[name].includes(r.state);
  const eligible=r=>r.state==='review'||r.state==='admitted';
  const dirty=r=>r.state==='review'&&!!r.draft&&snap(r.draft)!==r.base;
  const named=r=>r.draft?.fields.title||r.name;
  const native=r=>{const d=r.devices||[];return d.some(x=>x.ready)?'Signed off':d.some(x=>x.current)?'Verified':d.length?'Recheck':'Not imported';};
  const hubLabels=r=>catalog?.tracks[r.uid]?.tags.labels||'';
  const twin=r=>data.items.find(x=>x!==r&&x.state==='review'&&x.meta.audio===r.meta.audio);
  const reason=r=>r.theirs?'also edited on another device':blocked(r)||r.fault||'not saved yet';

  function message(t='',error=false,...actions){
    const el=$('stAlert');
    el.className=error?'error':'';
    el.replaceChildren(t,...actions);
    el.hidden=!t;
  }
  // A redraw or a locked panel can drop the focused control. Keep focus in the dialog
  // so Tab and the shortcuts carry on from the track in hand.
  function refocus(from){
    if(!win.open||fill.open)return;
    if(review){panel.focus({preventScroll:true});return;}
    // WebKit may focus the dialog itself when a clicked button disappears.
    for(const el of [from,rows.querySelector('.current button'),$('st'+tab),$('stClose')]){
      if(document.activeElement!==win&&win.contains(document.activeElement))return;
      if(el!==win&&el?.isConnected&&win.contains(el))el.focus({preventScroll:true});
    }
  }
  async function job(fn){
    if(busy)return;
    busy=true;
    const from=document.activeElement;
    $('stBody').inert=$('stActions').inert=$('stDrop').inert=true;
    message();buttons();
    try{await fn();}catch(e){message(e.message,true);}
    finally{busy=false;$('stBody').inert=$('stActions').inert=$('stDrop').inert=false;buttons();refocus(from);}
  }
  // Server actions lock the panel while they run. Local edits never do.
  function button(label,fn,cls){
    const b=node('button',cls,label);b.type='button';b.onclick=()=>job(fn);return b;
  }
  function tap(label,fn,cls){
    const b=node('button',cls,label);b.type='button';
    b.onclick=()=>{try{fn();}catch(e){message(e.message,true);}};return b;
  }
  function line(...children){const el=node('div','stLine');el.append(...children);return el;}
  function input(value,placeholder,fn){
    const el=node('input');el.placeholder=placeholder;el.setAttribute('aria-label',placeholder);
    el.value=value||'';el.oninput=()=>fn(el.value);return el;
  }
  function check(label,value,fn){
    const box=node('input');box.type='checkbox';box.checked=!!value;box.onchange=()=>fn(box.checked);
    const field=node('label','stLine');field.append(box,label);return field;
  }
  async function api(path,body,{keep=false,signal}={}){
    const raw=body instanceof Blob;
    let res;
    try{
      res=await fetch('/stage/'+path,body?{method:'POST',keepalive:keep,signal,headers:{'X-libsync':'1',
        'Content-Type':raw?'application/octet-stream':'application/json'},body:raw?body:JSON.stringify(body)}:{cache:'no-store'});
    }catch(e){
      if(e.name==='AbortError')throw Object.assign(Error('Cancelled'),{aborted:true});
      throw Object.assign(Error('The hub is unreachable. Check your connection.'),{offline:true});
    }
    if(!res.headers.get('Content-Type')?.includes('application/json'))throw Object.assign(Error('Reconnect to your private library.'),{offline:true});
    const val=await res.json();
    if(!res.ok)throw Object.assign(Error(val.error||'Staging unavailable.'),{status:res.status,offline:res.status>=500});
    return val;
  }
  // A preview can be rebuilt. Never replay a write against a different draft.
  async function editOnce(r,fn){
    if(r.theirs)throw Error('Choose which version of this draft to keep first.');
    await persist(r);
    try{return await fn();}
    catch(e){
      if(e.status!==409)throw e;
      await sync();render();
      throw Error('This arrival changed on another device. Check the updated draft and try again.');
    }
  }
  async function again(fn){
    try{return await fn();}catch(e){if(e.status!==409)throw e;}
    await sync();
    return fn();
  }
  function picture(r,kind,caption){
    const el=node('figure'),img=node('img');img.alt=caption;img.src='/stage/'+kind+'/'+r.id+'?v='+r.version;
    el.append(img,node('figcaption','',caption));return el;
  }

  function library(){
    if(!lib||lib.of!==catalog){
      const taken=new Set(),genres=new Set();
      for(const t of Object.values(catalog?.tracks||{})){
        taken.add(fold(t.name));
        if(t.tags.genre)genres.add(t.tags.genre);
      }
      lib={of:catalog,taken};
      $('stGenres').replaceChildren(...[...genres].sort().map(g=>option(g,g)));
    }
    return lib;
  }
  // The hub rejects the whole draft for these, so nothing else in it can be saved either.
  function blocked(r){
    const name=r.draft.name;
    if(!name.trim()||name.startsWith('.')||/[\/\\\x00-\x1f]/.test(name)||new Blob([name]).size>255)return 'Enter a valid working filename';
    for(const [k,v] of Object.entries(r.draft.fields)){
      if([...v].length>512||/[\x00-\x1f]/.test(v))return (labels[k]||k)+' is too long or has control characters';
    }
    return '';
  }
  // Mirrors the hub's review checks so each problem names its track before a batch is sent.
  function issues(r){
    const d=r.draft,out=[],bad=blocked(r),v=k=>(d.fields[k]||'').trim();
    if(bad)out.push(bad);
    else if(!/\.mp3$/i.test(d.name))out.push('Use a filename ending in .mp3');
    else if(library().taken.has(fold(d.name)))out.push('Filename is already in the library');
    if(!v('artist')||!v('title'))out.push('Add artist and title');
    if(v('year')&&!/^[12]\d{3}$/.test(v('year')))out.push('Use a four-digit year');
    if(v('rating')&&!/^[0-5]$/.test(v('rating')))out.push('Use a rating from 0–5');
    if(v('isrc')&&!/^[A-Za-z]{2}[A-Za-z0-9]{3}\d{7}$/.test(v('isrc')))out.push('Check the ISRC');
    if(d.art==='replace'&&!r.replacement)out.push('Choose a replacement cover');
    if(d.art==='normalize'&&!r.hasArt)out.push('No embedded cover to normalize');
    if(r.duplicate&&!d.allowDuplicate)out.push('Confirm the second copy or set it aside');
    return out;
  }
  function problems(items){
    const names=new Map(),sounds=new Map(),out=new Map();
    for(const r of items){
      const found=issues(r),key=fold(r.draft.name);
      if(names.has(key))found.push('Same filename as '+names.get(key));else names.set(key,r.name);
      if(sounds.has(r.meta.audio)&&!r.duplicate&&!r.draft.allowDuplicate)found.push('Same audio as '+sounds.get(r.meta.audio)+'. Confirm the second copy or set one aside');
      else sounds.set(r.meta.audio,r.name);
      if(found.length)out.set(r.id,found);
    }
    return out;
  }
  function chips(r){
    const out=[];
    if(r.state==='review'){
      const todo=issues(r),d=r.draft;
      if(r.theirs)out.push(['Edited elsewhere','error']);
      else if(dirty(r))out.push(r.fault?['Not saved','error']:['Unsaved','stWarn']);
      if(todo.length)out.push([todo[0]+(todo.length>1?' +'+(todo.length-1):''),'error']);
      else if(!r.theirs&&!r.fault)out.push(['Ready for review','stSuccess']);
      if(d.spotify)out.push([d.spotify.startsWith('libsync:')?'Not on Spotify':'Spotify linked','']);
      if(d.playlists.length)out.push([plural(d.playlists.length,'playlist'),'']);
    }else if(r.state==='admitted'){
      if(r.recovery)out.push(['Review recovery','stWarn']);
      out.push(r.prep==='filed'?['Filed','stSuccess']:['To file','']);
      out.push([native(r),'']);
      if(filings.has(r.id))out.push(['Edited','stWarn']);
    }
    return out;
  }
  function visibleRows(){
    const q=norm($('stSearch').value);
    const items=data.items.filter(r=>inTab(r)&&norm([r.name,r.origin,r.batch,r.draft?.fields.artist,r.draft?.fields.title,
      r.draft?.fields.album,words[r.state],...chips(r).map(c=>c[0])].join(' ')).includes(q));
    if(tab==='Admitted')items.sort((a,b)=>(a.prep==='filed')-(b.prep==='filed'));
    return items;
  }
  function targets(){
    const set=picks(),r=current();
    if(set.size)return data.items.filter(x=>set.has(x.id));
    return r&&inTab(r)&&eligible(r)?[r]:[];
  }

  // Filing edits are kept as intent against the hub, so a refresh or a new revision rebases them.
  function plan(r){
    const e=filings.get(r.id);
    if(!e)return r.memberships.map(p=>[...p]);
    return [...r.memberships.filter(p=>!holds(e.drop,p)),...e.add.filter(p=>!holds(r.memberships,p))].map(p=>[...p]);
  }
  function stash(){
    try{filings.size?sessionStorage.setItem(STORE,JSON.stringify([...filings])):sessionStorage.removeItem(STORE);}catch{}
  }
  function unstash(){
    try{
      const paths=p=>Array.isArray(p)&&p.every(x=>Array.isArray(x)&&x.length&&x.every(s=>s&&typeof s==='string'));
      for(const [id,e] of JSON.parse(sessionStorage.getItem(STORE)||'[]')){
        if(typeof id!=='string'||typeof e?.uid!=='string'||!paths(e.add)||!paths(e.drop)||!['string','undefined'].includes(typeof e.labels))continue;
        filings.set(id,{uid:e.uid,add:e.add,drop:e.drop,...(e.labels===undefined?{}:{labels:e.labels})});
        picked.Admitted.add(id);
      }
    }catch{}
  }
  function tidy(id){
    const e=filings.get(id),r=byId(id);
    if(r?.state==='admitted'&&r.uid===e.uid){
      e.add=e.add.filter(p=>!holds(r.memberships,p));
      e.drop=e.drop.filter(p=>holds(r.memberships,p));
      if(e.labels===hubLabels(r))delete e.labels;
      if(e.add.length||e.drop.length||e.labels!==undefined)return;
    }
    filings.delete(id);picked.Admitted.delete(id);
  }
  function file(r,playlists,tags){
    const e=filings.get(r.id)||{uid:r.uid,add:[],drop:[]};
    if(playlists){
      e.add=playlists.filter(p=>!holds(r.memberships,p));
      e.drop=r.memberships.filter(p=>!holds(playlists,p));
    }
    if(tags!==undefined)e.labels=tags;
    filings.set(r.id,e);picked.Admitted.add(r.id);
    tidy(r.id);stash();
  }

  function changed(){
    clearTimeout(saver);saver=setTimeout(flush,1200);
    advise();list();
  }
  async function persist(r,keep=false){
    while(saving.has(r.id))await saving.get(r.id).catch(()=>{});
    if(!dirty(r))return;
    if(blocked(r))throw Error(blocked(r));
    if(r.theirs)throw Error('Also edited on another device. Choose which version to keep.');
    const task=(async()=>{
      for(let attempt=0;;attempt++){
        const sent=r.sent=snap(r.draft);
        try{
          const saved=await api('draft',{...identity(r),draft:r.draft},{keep});
          // Keep the draft object the inspector is editing. Only the version comes back.
          r.version=saved.version;r.base=sent;
          delete r.sent;delete r.fault;delete r.retry;
          return;
        }catch(e){
          if(e.status===409&&!attempt){
            const {redraw}=await sync();
            if(win.open&&!review){if(redraw)render();else list();}
            if(r.state!=='review')throw Error('This arrival is no longer a draft.');
            if(r.theirs)throw Error('Also edited on another device. Choose which version to keep.');
            if(!dirty(r))return;
            continue;
          }
          r.fault=e.message;r.retry=!!e.offline;
          throw e;
        }
      }
    })();
    saving.set(r.id,task);
    try{await task;}finally{saving.delete(r.id);}
  }
  async function flush(keep=false){
    clearTimeout(saver);
    for(const r of data.items.filter(dirty)){
      if(!r.theirs&&!blocked(r))await persist(r,keep).catch(()=>{});
    }
    const left=data.items.filter(dirty);
    if(left.some(r=>r.retry&&!r.theirs&&!blocked(r)))saver=setTimeout(flush,8000);
    if(win.open&&!review)list();
    return left;
  }

  function sig(r){
    return r?canon([r.id,r.state,r.error,r.name,r.spotifyHint,r.hasArt,r.replacement,r.duplicate,r.uid,r.prep,r.memberships,r.devices,
      r.epoch,!!r.theirs,data.active,data.offered]):'';
  }
  function adopt(latest){
    const old=index,was=currentId,before=sig(current()),fresh=[],lost=[];
    const items=latest.items.map(f=>{
      const r=old.get(f.id);
      if(!r){if(f.draft)f.base=snap(f.draft);fresh.push(f);return f;}
      if(f.version<r.version)return r;
      const mine=r.draft,own=mine&&snap(mine),edited=!!mine&&r.base!==undefined&&own!==r.base;
      for(const k of Object.keys(r))if(!(k in f)&&!KEEP.has(k))delete r[k];
      Object.assign(r,f);
      if(!f.draft)return r;
      const theirs=snap(f.draft);
      if(!edited||!['review','dismissed'].includes(f.state)){
        if(edited)lost.push(f.name);
        if(mine&&own===theirs)r.draft=mine;else r.epoch=(r.epoch||0)+1;
        r.base=theirs;
        delete r.theirs;delete r.sent;delete r.fault;delete r.retry;
      }else{
        r.draft=mine;
        if(theirs===own||theirs===r.sent||theirs===r.base){
          r.base=theirs;
          if(r.theirs){delete r.theirs;r.epoch=(r.epoch||0)+1;}
        }else{
          if(!r.theirs||snap(r.theirs)!==theirs)r.epoch=(r.epoch||0)+1;
          r.theirs=f.draft;
        }
      }
      return r;
    });
    data={...latest,items};
    index=new Map(items.map(r=>[r.id,r]));
    for(const [name,set] of Object.entries(picked)){
      for(const id of set){const r=byId(id);if(!r||!eligible(r)||!inTab(r,name))set.delete(id);}
    }
    for(const id of [...filings.keys()])tidy(id);
    stash();
    showCount(items.filter(r=>inTab(r,'Inbox')).length);
    // null means a linked arrival was unavailable. Leave the inspector empty until the reviewer chooses.
    if(currentId!==null&&(!current()||!inTab(current())))currentId=visibleRows()[0]?.id;
    return {fresh,lost,redraw:was!==currentId||before!==sig(current())};
  }
  async function sync(){
    const latest=await api('status');
    if(!catalog||catalog.revision!==latest.revision||catalog.offline)showCatalog(await request('/catalog'));
    return adopt(latest);
  }
  function settle({lost}){
    if(lost.length)message('Changed on another device. Unsaved edits to '+lost.join(', ')+' were not applied.',true);
    else if(data.warning)message(data.warning,true);
  }
  async function refresh(){
    await flush();
    clearTimeout(timer);
    const result=await sync();
    render();schedule();settle(result);
  }
  let countRequest=0;
  function showCount(n){
    countRequest++;
    $('intakeCount').textContent=String(n);
    $('intakeMobile').setAttribute('aria-label','Staging · '+n+' in inbox');
    $('intakeMobile').classList.toggle('pending',n>0);
  }
  // A slow sidebar response must not replace a newer count from an open panel.
  async function glance(){
    clearTimeout(peek);
    const turn=++countRequest;
    if(win.open||sending||document.hidden)return;
    try{
      const {count}=await api('count');
      if(turn!==countRequest)return;
      if(!win.open)showCount(count);
    }catch{if(turn!==countRequest)return;}
    if(!win.open&&!document.hidden)peek=setTimeout(glance,60000);
  }
  function schedule(){
    clearTimeout(timer);
    if(!win.open&&!sending)return;
    timer=setTimeout(async()=>{
      if(!busy&&!review&&!fill.open){
        try{
          const result=await sync();
          if(!review){
            if(result.redraw)render();else list();
            if(result.lost.length)settle(result);
            else if(down)message();
            else if(result.fresh.length&&!sending&&$('stAlert').hidden)message(plural(result.fresh.length,'new arrival')+'. Your drafts are unchanged.');
          }
          down=false;
        }catch{
          if(win.open&&($('stAlert').hidden||down)){down=true;message('Unable to check new arrivals. Your edits are kept. Refresh to retry.',true);}
        }
      }
      schedule();
    },sending||data.items.some(r=>r.state==='waiting')?2400:15000);
  }

  function buttons(){
    const showing=!!review,filing=tab==='Admitted',set=picks(),items=targets(),single=!set.size&&items.length===1;
    for(const id of ['stBody','stAll','stSelection','stHelp'])$(id).hidden=showing;
    $('stDrop').hidden=showing||(tab!=='Inbox'&&!sending);
    for(const id of ['stPreview','stCommit','stReturn'])$(id).hidden=!showing;
    for(const name in tabs){
      const n=data.items.filter(r=>inTab(r,name)&&r.prep!=='filed').length;
      $('st'+name).textContent=titles[name]+(n?' · '+n:'');
      $('st'+name).setAttribute('aria-pressed',String(tab===name));$('st'+name).disabled=showing||busy;
    }
    const unsaved=data.items.filter(dirty).length;
    $('stSave').hidden=showing||tab!=='Inbox'||!data.items.some(r=>r.state==='review');
    $('stSave').textContent=unsaved>1?'Save '+unsaved+' drafts •':unsaved?'Save draft •':'Saved';
    $('stSave').disabled=!unsaved;
    $('stSelection').textContent=set.size+' selected';
    $('stReview').textContent=filing?(single?'Review this filing':'Review filing'):(single?'Review this track':'Review batch');
    $('stFill').hidden=showing||tab!=='Inbox';
    $('stFill').disabled=busy||sending!==null||!items.length;
    $('stReview').disabled=!items.length||(filing&&!items.some(r=>filings.has(r.id)));
    $('stCommit').textContent=review?.filing?'Approve filing':'Approve batch';
    $('stAll').hidden=$('stReview').hidden=showing||tab==='Hidden';
    const visible=visibleRows(),pos=visible.indexOf(current()),open=visible.filter(eligible);
    $('stPrev').disabled=pos<=0;
    $('stNext').disabled=pos>=visible.length-1;
    $('stAll').disabled=!open.length;
    $('stAll').textContent=!open.length||open.some(r=>!set.has(r.id))?'Select visible':'Clear visible';
    $('stHelp').textContent=['Alt ↑ ↓ Previous or next',tab==='Inbox'&&'⌘ / Ctrl S Save',tab!=='Hidden'&&'⌘ / Ctrl Enter Review'].filter(Boolean).join(' · ');
  }
  function select(id,keep=false){
    if(id===currentId)return;
    flush();
    currentId=id;render(keep);
  }
  function step(delta,inList){
    const items=visibleRows(),i=items.findIndex(r=>r.id===currentId);
    const next=items[Math.max(0,Math.min(items.length-1,i+delta))];
    if(!next||next.id===currentId)return;
    select(next.id,true);
    const row=[...rows.children].find(x=>x.dataset.id===next.id);
    row?.scrollIntoView({block:'nearest'});
    if(inList)row?.querySelector('button')?.focus({preventScroll:true});
  }
  function list(){
    const top=rows.scrollTop,active=rows.contains(document.activeElement)&&document.activeElement;
    const hold=active&&[active.closest('[data-id]')?.dataset.id,active.tagName];
    rows.replaceChildren();
    const items=visibleRows(),set=picks();
    if(!items.length)rows.append(text(tab==='Inbox'?'No matching arrivals. Add a track or album to begin.':'No matching tracks.','stEmpty'));
    for(const [i,r] of items.entries()){
      const row=node('div',r.id===currentId?'current':'');
      row.dataset.id=r.id;
      if(eligible(r)){
        const box=node('input');box.type='checkbox';box.checked=set.has(r.id);
        box.setAttribute('aria-label','Include '+r.name);
        box.onclick=e=>{
          const span=e.shiftKey&&anchor>=0?items.slice(Math.min(anchor,i),Math.max(anchor,i)+1).filter(eligible):[r];
          for(const x of span)box.checked?set.add(x.id):set.delete(x.id);
          anchor=i;
          if(span.length>1)list();else buttons();
          regroup();
        };
        row.append(box);
      }
      const b=node('button'),f=r.draft?.fields,marks=node('small','stChips');
      b.type='button';b.onclick=()=>select(r.id);
      b.append(node('small',r.state==='error'?'error':'',[words[r.state],r.origin,new Date(r.at).toLocaleDateString()].filter(Boolean).join(' · ')),
        node('strong','',f?.title||r.name),node('small','',f?.artist||r.name));
      for(const [label,cls] of chips(r))marks.append(node('span',cls,label));
      if(marks.childElementCount)b.append(marks);
      row.append(b);rows.append(row);
    }
    rows.scrollTop=top;
    if(hold)[...rows.children].find(x=>x.dataset.id===hold[0])?.querySelector(hold[1])?.focus({preventScroll:true});
    buttons();
  }
  function playlistPicker(target,onchange,staging){
    const block=node('div'),chosen=node('div','stLine'),selector=node('select');
    selector.setAttribute('aria-label','Add playlist');
    const custom=input('','New path, e.g. Sets / Sunset',()=>{});
    function update(){
      chosen.replaceChildren();selector.replaceChildren(option('Add a playlist…',''));
      if(staging)chosen.append(node('span','stSuccess','import / new batch'));
      for(const [i,p] of target.playlists.entries()){
        chosen.append(tap(join(p)+' ×',()=>{target.playlists.splice(i,1);update();onchange();}));
      }
      for(const p of catalog?.playlists||[]){
        if((staging&&alike(p.parts,inbox))||holds(target.playlists,p.parts))continue;
        selector.add(option(p.path,JSON.stringify(p.parts)));
      }
    }
    function add(p){
      if(p?.every(Boolean)&&!(staging&&alike(p,inbox))&&!holds(target.playlists,p)){
        target.playlists.push(p);update();onchange();
      }
    }
    function typed(){add(custom.value.split(/\s*\/\s*/).map(x=>x.trim()));custom.value='';}
    selector.onchange=()=>{if(selector.value)add(JSON.parse(selector.value));};
    custom.onkeydown=e=>{if(e.key==='Enter'&&!e.metaKey&&!e.ctrlKey){e.preventDefault();typed();}};
    block.append(heading('Playlist destinations'),chosen,selector,line(custom,tap('Add path',typed)));
    update();return {block,add};
  }
  function matches(r,picker){
    const d=r.draft;
    const block=node('div'),suggest=node('div'),selectedLink=node('div'),query=input('','Search cached artist or title',draw);
    const manual=input('','Spotify URL or URI',()=>{});
    function choose(value){
      d.spotify=value;changed();draw();
    }
    function draw(){
      suggest.replaceChildren();selectedLink.replaceChildren();
      const linked=sp?.rows?.find(x=>x.uri===d.spotify);
      if(d.spotify){
        selectedLink.append(line(text(linked?linked.artist+' · '+linked.title:d.spotify==='libsync:NOT_ON_SPOTIFY'?'Not on Spotify':d.spotify,'stSuccess'),tap('Clear',()=>choose(''))));
        for(const id of Object.keys(linked?.sources||{})){
          const p=sp.lists.find(a=>a.id===id&&a.selected);
          if(p)selectedLink.append(line(tap('+ '+join(p.parts),()=>picker.add(p.parts))));
        }
      }
      const q=norm(query.value),name=norm(r.name);
      const scores=(sp?.rows||[]).filter(x=>Object.keys(x.sources).some(id=>sp.lists.some(p=>p.id===id&&p.selected))).map(x=>{
        const t=norm(x.title),a=norm(x.artist),hay=a+' '+t;
        if(q)return [x,q.split(' ').every(w=>hay.includes(w))?1:0];
        if(x.uri===r.spotifyHint)return [x,20];
        const title=norm(d.fields.title),artist=norm(d.fields.artist);
        if(d.fields.isrc&&x.isrc&&x.isrc.toUpperCase()===d.fields.isrc.toUpperCase())return [x,12];
        return [x,(t&&title===t?6:t.length>=4&&(name.includes(t)||title.includes(t))?4:0)+(a&&a===artist?2:0)];
      }).filter(pair=>pair[1]>0).sort((a,b)=>b[1]-a[1]).slice(0,q?8:3);
      for(const [x] of scores){
        if(x.uri===d.spotify)continue;
        const details=[x.artist,x.title,x.group,Object.keys(x.sources).length+' lists'];
        if(x.uri===r.spotifyHint)details.unshift('From your Spotify search');
        if(x.durationMs){
          details.push(Math.round(x.durationMs/1000)+' s');
          if(Math.abs(x.durationMs/1000-r.meta.source.length)>4)details.push('Duration differs');
        }
        if(x.isrc&&d.fields.isrc)details.push(x.isrc.toUpperCase()===d.fields.isrc.toUpperCase()?'Same ISRC':'ISRC differs');
        if(Object.keys(x.sources).some(id=>sp.lists.some(p=>p.id===id&&(p.error||p.expires*1000<Date.now()))))details.push('Stale');
        suggest.append(line(tap('Link',()=>choose(x.uri)),text(details.join(' · '),'')));
      }
      if(!scores.length)suggest.append(text('No candidates in this cache. Leave it open or paste a link.'));
    }
    block.append(heading('Spotify match'),text('Check the mix before linking. Pick each destination separately.'),
      selectedLink,query,suggest,line(manual,tap('Link track',()=>{
        const m=manual.value.trim().match(/^(?:spotify:track:|https:\/\/open\.spotify\.com\/(?:intl-[a-z]+\/)?track\/)([a-zA-Z0-9]{22})(?:\?.*)?$/);
        if(!m)throw Error('Paste a Spotify track URL or URI.');
        manual.value='';message();choose('spotify:track:'+m[1]);
      }),tap('Not on Spotify',()=>choose('libsync:NOT_ON_SPOTIFY'))));
    draw();return block;
  }
  function artwork(r){
    const d=r.draft,block=node('div'),results=node('div'),art=line(),choice=node('select');
    choice.setAttribute('aria-label','Cover treatment');
    if(r.hasArt)art.append(picture(r,'front',r.meta.siblingArt?'Album folder':'Source'));
    if(r.replacement)art.append(picture(r,'replacement','Replacement'));
    choice.add(option(r.meta.source.copy?'Keep existing cover':'No embedded cover','keep'));
    if(r.hasArt)choice.add(option('Use normalized JPEG','normalize'));
    if(r.replacement)choice.add(option('Use replacement','replace'));
    choice.add(option('Remove artwork','remove'));choice.value=d.art;
    choice.onchange=()=>{d.art=choice.value;changed();};
    const image=node('input');image.type='file';image.accept='image/jpeg,image/png,image/webp';image.hidden=true;
    async function replace(load){
      const saved=await editOnce(r,load);
      r.version=saved.version;r.replacement=saved.replacement;r.draft.art='replace';r.base=snap(saved.draft);
      render();message('Cover saved in draft. Check it before approval.');
    }
    function found(){
      results.replaceChildren();
      if(!r.found)return;
      if(!r.found.length)results.append(text('No releases found. Try a local image.'));
      for(const x of r.found)results.append(line(text([x.artist,x.title,x.album,x.year,x.country,x.duration&&Math.round(x.duration/1000)+' s'].filter(Boolean).join(' · '),''),
        tap('Use album & year',()=>{
          if(x.year)d.fields.year=x.year;if(x.album)d.fields.album=x.album;changed();render();
        }),button('Fetch cover',()=>replace(()=>api('fetch',{...identity(r),release:x.id})))));
    }
    image.onchange=()=>{const chosen=image.files[0];image.value='';if(chosen)job(()=>replace(()=>api('art?'+new URLSearchParams(identity(r)),chosen)));};
    block.append(heading('Cover art & release'),art,line(choice,image,tap('Choose image',()=>image.click())),
      text('Search sends the artist and title to MusicBrainz. Cover Art Archive supplies the selected image.'),
      line(button('Search MusicBrainz',async()=>{
        message('Looking up releases…');
        r.found=await api('lookup',{artist:d.fields.artist,title:d.fields.title});
        message();found();
      })),results);
    found();
    return block;
  }
  // Copy release fields from the open draft to the other selected drafts. Empty fields only by default.
  function spread(r){
    const others=data.items.filter(x=>x!==r&&x.state==='review'&&picked.Inbox.has(x.id));
    if(!others.length)return '';
    const box=node('details','stBatch'),body=node('div'),choice={};
    let over=false;
    box.append(node('summary','','Copy from this track to '+plural(others.length,'selected draft')),body);
    box.ontoggle=()=>{
      body.replaceChildren();
      if(!box.open)return;
      for(const k of Object.keys(choice))delete choice[k];
      over=false;
      const d=r.draft;
      body.append(text('Fills empty fields and adds tags and playlists. Existing values stay unless you choose to replace them.'));
      for(const [k,label] of Object.entries(shared)){
        const v=(d.fields[k]||'').trim();
        if(v)body.append(check(label+' · '+v,false,on=>{choice[k]=on;}));
      }
      if(d.playlists.length)body.append(check('Playlists · '+d.playlists.map(join).join(', '),false,on=>{choice.playlists=on;}));
      body.append(check('Replace values already set in those drafts',false,on=>{over=on;}),
        line(button('Apply to '+plural(others.length,'draft'),async()=>{
          const keys=Object.keys(choice).filter(k=>choice[k]);
          if(!keys.length)throw Error('Choose what to copy.');
          let touched=0,kept=0;
          for(const x of others){
            let hit=false;
            for(const k of keys){
              if(k==='playlists'){
                for(const p of d.playlists)if(!holds(x.draft.playlists,p)){x.draft.playlists.push([...p]);hit=true;}
                continue;
              }
              const v=(d.fields[k]||'').trim(),had=(x.draft.fields[k]||'').trim();
              let next=v;
              if(k==='labels'&&had&&!over){
                const have=had.split(',').map(t=>t.trim()).filter(Boolean);
                next=[...have,...v.split(',').map(t=>t.trim()).filter(t=>t&&!have.some(h=>fold(h)===fold(t)))].join(', ');
              }else if(had&&had!==v&&!over){kept++;continue;}
              if(next!==had){x.draft.fields[k]=next;hit=true;}
            }
            if(hit)touched++;
          }
          const left=await flush();
          render();
          message('Updated '+plural(touched,'draft')+(kept?' · kept '+plural(kept,'existing value'):'')+
            (left.length?' · '+plural(left.length,'draft')+' not saved yet':'')+'. Review the batch before approving.',!!left.length);
        })));
    };
    return box;
  }
  function batchFiling(){
    const items=data.items.filter(x=>x.state==='admitted'&&picked.Admitted.has(x.id));
    if(items.length<2)return '';
    const box=node('div','stBatch'),selector=node('select'),known=(catalog?.playlists||[]).map(p=>p.parts);
    const staged=items.filter(x=>holds(plan(x),inbox)),unverified=items.filter(x=>!(x.devices||[]).some(d=>d.current));
    for(const e of filings.values())for(const p of e.add)if(!holds(known,p))known.push(p);
    selector.setAttribute('aria-label','Add a playlist to selected tracks');
    selector.add(option('Add a playlist to all '+items.length+'…',''));
    for(const p of known)if(!alike(p,inbox))selector.add(option(join(p),JSON.stringify(p)));
    selector.onchange=()=>{
      if(!selector.value)return;
      const p=JSON.parse(selector.value);
      for(const x of items)if(!holds(plan(x),p))file(x,[...plan(x),p]);
      render();message('Added '+join(p)+' to '+plural(items.length,'selected track')+'. Review the filing to apply it.');
    };
    box.append(heading(items.length+' selected tracks'),text('Batch changes stay in this page until you review and approve the filing.'),line(selector));
    if(staged.length)box.append(line(tap('Remove import / new batch from '+staged.length,()=>{
      for(const x of staged)file(x,plan(x).filter(p=>!alike(p,inbox)));
      render();message('Marked '+plural(staged.length,'track')+' to leave import / new batch. Review the filing to apply it.');
    })));
    if(unverified.length)box.append(text(plural(unverified.length,'selected track has','selected tracks have')+' no current verified Rekordbox export. Check before filing.','error'));
    if(items.some(x=>filings.has(x.id)))box.append(line(tap('Discard edits for selected',()=>{
      for(const x of items)filings.delete(x.id);
      stash();render();message('Filing edits discarded. The catalog is unchanged.');
    })));
    return box;
  }
  function act(r,action,discard){return async()=>{
    const items=visibleRows(),i=items.indexOf(r);
    const apply=()=>api('action',{...identity(r),action});
    if(action==='dismiss'&&dirty(r)&&blocked(r)&&!r.theirs){
      const unsaved=snap(r.draft);
      if(!discard||discard!==unsaved||current()!==r){
        message(blocked(r)+'. Fix it to save your edits, or set aside the last saved version.',true,
          button('Discard unsaved edits and set aside',act(r,action,unsaved)));
        return;
      }
      // Discard only after the hub accepted the exact version. A failed request keeps edits.
      const saved=await apply();
      r.draft=saved.draft;r.base=snap(saved.draft);r.version=saved.version;
    }else await editOnce(r,apply);
    picks().delete(r.id);
    currentId=(items[i+1]||items[i-1])?.id;
    await refresh();
    if(inTab(r)){currentId=r.id;render();}
    if(action==='dismiss')message('Set aside · '+r.name+'. Nothing was deleted.',false,button('Undo',act(r,'restore')));
  };}

  function inspect(r){
    if(!r){detail.append(text(tab==='Inbox'?'Choose an arrival to inspect the file, audition it and review possible matches.':'Nothing here yet.','stEmpty'));return;}
    detail.append(node('h2','',r.name),text([r.origin,(r.size/1048576).toFixed(1)+' MB',new Date(r.at).toLocaleString()].join(' · ')));
    if(r.state==='waiting'){detail.append(text('Verifying the file and preparing a 320 kbps preview…','stEmpty'));return;}
    if(r.state==='dismissed'){detail.append(line(button('Restore to inbox',act(r,'restore'))));return;}
    if(r.state==='archived'){detail.append(text('The approved record is no longer in the current catalog.'));return;}
    if(r.state==='error'){detail.append(text(r.error,'error'),line(button('Retry',act(r,'retry')),button('Set aside',act(r,'dismiss'))));return;}
    const src=r.uid?mediaUrl('play',r.uid):'/stage/play/'+r.id;
    if(player?.dataset.src!==src){
      player?.pause();
      player=node('audio');player.controls=true;player.preload='none';player.src=src;player.dataset.src=src;
      player.onplay=()=>audio.pause();
    }
    // Reattached in the same task, so a redraw does not interrupt the audition.
    detail.append(player);
    if(r.state==='admitted'){
      if(r.recovery)detail.append(text(r.recovery,'stWarn'));
      const target={playlists:plan(r)},slot=node('div'),edited=node('div');
      const picker=playlistPicker(target,()=>{file(r,target.playlists);list();regroup();note();},false);
      function note(){
        edited.replaceChildren();
        if(filings.has(r.id))edited.append(line(text('Edited here. Not in the catalog until you approve the filing.','stWarn'),
          tap('Discard filing edits',()=>{filings.delete(r.id);picked.Admitted.delete(r.id);stash();render();})));
      }
      regroup=()=>slot.replaceChildren(batchFiling());
      regroup();note();
      detail.append(slot,heading('Approved on server'),text('Start dj on this Mac. Use the Sync desk to sync, prepare an import and check your Rekordbox XML export.'),
        line(tap('Open Rekordbox prep on this Mac',()=>window.open('http://127.0.0.1:8789/rekordbox','_blank','noopener,noreferrer'),'primary')),
        text('Confirm your cue points and beat grid in Rekordbox. Remove import / new batch below when filing. This changes catalog playlists only.'),
        picker.block,heading('Libsync tags'),input(filings.get(r.id)?.labels??hubLabels(r),'Comma-separated labels',value=>{file(r,null,value);list();note();}),
        edited,text('Filing edits stay in this browser tab until you approve them. Native removals require separate review.'));
      detail.append(heading('Native verification'),text(data.active?'Active Mac · '+data.active:data.offered?'Handoff offered by '+data.offered:'No active Mac'));
      if(!r.devices?.length)detail.append(text('No verified Rekordbox export yet.'));
      for(const record of r.devices||[]){
        const status=record.ready?'Signed off':record.current?'Verified':'Recheck required';
        detail.append(line(node('strong','',record.device+' · #'+record.id),text(status+' · '+new Date(record.at).toLocaleString(),record.current?'stSuccess':'sub')),
          text(record.cues+' marks · '+record.segments+' grid segments'));
        if(record.late.length)detail.append(text('Review '+record.late.join(', ')+' for CDJ-2000NXS playback.','error'));
        if(record.current&&record.active){
          for(const p of record.playlists){
            if(!holds(target.playlists,p))detail.append(line(tap('Add native playlist · '+join(p),()=>{picker.add(p);render();})));
          }
        }
      }
      return;
    }
    const d=r.draft,m=r.meta,source=m.source,grid=node('div','stGrid'),todo=node('div'),slot=node('div');
    const picker=playlistPicker(d,changed,true);
    const second=()=>check('Keep a second copy if audio matches another track',d.allowDuplicate,v=>{d.allowDuplicate=v;changed();});
    if(r.theirs){
      const differs=[...new Set([...Object.keys(d.fields),...Object.keys(r.theirs.fields)])].filter(k=>(d.fields[k]||'')!==(r.theirs.fields[k]||'')).map(k=>labels[k]||k);
      for(const [k,label] of Object.entries(parts))if(canon(d[k]||0)!==canon(r.theirs[k]||0))differs.push(label);
      const box=node('div','stBatch');
      box.append(text('Another device also changed this draft. Nothing was overwritten.'+(differs.length?' Differs in '+differs.join(', ')+'.':''),'error'),
        line(button('Keep my edits',async()=>{
          r.base=snap(r.theirs);delete r.theirs;
          await persist(r);
          render();message('Draft saved on the server.');
        }),tap('Use the other version',()=>{
          r.draft=r.theirs;r.base=snap(r.draft);
          delete r.theirs;delete r.fault;delete r.retry;
          render();message();
        })));
      detail.append(box);
    }
    detail.append(text([Math.round(source.length)+' s',source.sampleRate+' Hz',source.bitrate+' kbps',
      source.copy?'Preserve MP3 audio':m.reused?'Reuse verified 320 kbps MP3':'Convert to 320 kbps MP3'].join(' · ')));
    for(const warning of m.warnings)detail.append(text(warning,'error'));
    const copy=r.duplicate||twin(r)?.name;
    if(copy)detail.append(text((r.duplicate?'Possible duplicate of ':'Same audio as another arrival · ')+copy,'error'),second());
    advise=()=>todo.replaceChildren(...issues(r).map(t=>text('Before review · '+t,'error')));
    advise();
    const name=input(d.name,'MP3 filename',val=>{d.name=val;changed();});
    detail.append(todo,heading('Working filename'),line(name,tap('Use artist and title',()=>{
      const clean=[d.fields.artist,d.fields.title].map(t=>(t||'').trim()).filter(Boolean).join(' - ').replace(/[\/\\\x00-\x1f]+/g,' ').replace(/\s+/g,' ').replace(/^\.+/,'').trim();
      if(!clean)throw Error('Add an artist or title first.');
      name.value=d.name=clean+'.mp3';changed();
    })),heading('Metadata'),text('Edit the proposed values. Source tags appear below each field.'));
    for(const [key,title] of Object.entries(labels)){
      const field=node('label','',title),box=input(d.fields[key],title,value=>{d.fields[key]=value;changed();});
      if(key==='genre')box.setAttribute('list','stGenres');
      field.append(box);
      if(m.original[key])field.append(node('small','','File · '+m.original[key]));
      grid.append(field);
    }
    regroup=()=>slot.replaceChildren(spread(r));
    regroup();
    detail.append(grid,matches(r,picker),picker.block,artwork(r),slot);
    if(!copy)detail.append(second());
    if(m.losslessSource&&/\.(wav|wave|flac)$/i.test(r.name))detail.append(check('Request removal of the server source after native verification',d.deleteSource,v=>{d.deleteSource=v;changed();}));
    detail.append(line(button('Set aside',act(r,'dismiss'))),text('Drafts save as you edit. Your catalog and files stay unchanged until you approve a batch.'));
  }
  function render(keep=false){
    const inside=win.contains(document.activeElement);
    list();
    const r=current(),stay=detail.dataset.row===(r?.id||'');
    const held=(stay||keep)&&detail.contains(document.activeElement)?document.activeElement.getAttribute('aria-label'):null;
    const top=stay?detail.scrollTop:0;
    detail.dataset.row=r?.id||'';
    advise=regroup=()=>{};
    library();
    detail.replaceChildren();
    inspect(r);
    detail.scrollTop=top;
    if(held)[...detail.querySelectorAll('input,select')].find(el=>el.getAttribute('aria-label')===held)?.focus({preventScroll:stay});
    if(inside&&!busy)refocus();
    if(!r||!eligible(r))player?.pause();
  }

  async function startReview(previousIds){
    const filing=tab==='Admitted';
    const ids=previousIds||targets().filter(r=>!filing||filings.has(r.id)).map(r=>r.id);
    // A refresh can move a published draft to another tab and focus its neighbor.
    // Rebuild the preview only for the original receipts, never for that neighbor.
    function batch(){
      const records=ids.map(byId),clash=records.find(r=>r?.theirs);
      if(clash){
        currentId=clash.id;render();
        throw Error(named(clash)+' was also changed on another device. Choose which version to keep, then review again.');
      }
      if(records.some(r=>!r||!eligible(r)||!inTab(r)||(filing&&!filings.has(r.id)))){
        render();
        throw Error('The selected tracks changed on another device. Check your selection and review again.');
      }
      return records;
    }
    let result;
    if(filing){
      result=await again(()=>{
        const edits=batch();
        if(!edits.length)throw Error('No filing changes to review. Change a playlist or tag first.');
        return api('filing',{revision:data.revision,edits:edits.map(r=>{
          const e=filings.get(r.id);
          return {uid:r.uid,playlists:plan(r),...(e.labels===undefined?{}:{labels:e.labels})};
        })});
      });
    }else{
      const items=batch(),bad=problems(items);
      if(bad.size){
        const first=byId(bad.keys().next().value),ready=items.filter(r=>!bad.has(r.id));
        if(currentId!==first.id){currentId=first.id;render();}
        message((items.length>1?bad.size+' of '+items.length+' selected need attention. ':'')+named(first)+' · '+bad.get(first.id)[0]+'.',true,
          ...(ready.length?[button('Review the '+ready.length+' ready',async()=>{
            for(const id of bad.keys())picked.Inbox.delete(id);
            await startReview();
          })]:[]));
        return;
      }
      for(const r of items){
        try{await persist(r);}
        catch(e){
          if(currentId!==r.id){currentId=r.id;render();}
          throw Error(named(r)+' could not be saved · '+e.message);
        }
      }
      result=await again(()=>api('preview',{picks:batch().map(identity)}));
    }
    review={...result,filing,ids};
    drawReview();
  }
  function leave(id){
    review=null;
    if(id)currentId=id;
    render();message();schedule();
  }
  function drawReview(){
    const n=review.changes.length,filing=review.filing,count=fn=>review.changes.filter(fn).length;
    const say=facts=>facts.filter(x=>x[0]).map(x=>x[0]+' '+x[1]).join(' · ');
    panel.replaceChildren(node('h2','',plural(n,'track')+' · revision '+review.revision),
      text('One catalog revision. Rekordbox import and source cleanup are separate steps.'));
    if(!filing){
      const facts=say([[count(c=>!c.copy&&!c.reused),'converted to 320 kbps MP3'],[count(c=>!c.spotify),'without a Spotify decision']]);
      const removals=count(c=>c.deleteSource),duplicates=count(c=>c.duplicate);
      const cautions=[removals?'Removal requested for '+plural(removals,'lossless source')+' after verification':'',
        duplicates?plural(duplicates,'duplicate recording'):''].filter(Boolean).join(' · ');
      if(facts)panel.append(text(facts));
      if(cautions)panel.append(text(cautions,'error'));
    }else{
      const bare=count(c=>!c.after.length);
      if(bare)panel.append(text(plural(bare,'track')+' will be in no playlist after this filing.','stWarn'));
    }
    for(const c of review.changes){
      const r=filing?data.items.find(x=>x.uid===c.uid):byId(c.id),article=node('article'),head=line(heading(c.name));
      if(r){
        head.append(tap(filing?'Edit filing':'Edit draft',()=>leave(r.id)));
        if(n>1)head.append(button('Remove from batch',async()=>{
          picks().delete(r.id);review=null;
          try{await startReview();}finally{if(!review)render();}
        }));
      }
      article.append(head);
      if(filing){
        article.append(text('Before · '+(c.before.map(join).join(', ')||'No playlists')),text('After · '+(c.after.map(join).join(', ')||'No playlists'),''),
          text('Labels · '+(c.oldLabels||'—')+(c.oldLabels===c.labels?' · unchanged':' → '+(c.labels||'—')),''));
      }else{
        article.append(text(c.original+' → '+c.name+' · '+(c.copy?'Preserve audio':c.reused?'Reuse verified MP3':'Convert to 320 kbps MP3')));
        for(const k of new Set([...Object.keys(c.before),...Object.keys(c.fields)])){
          const before=c.before[k]||'',after=c.fields[k]||'';
          if(before||after)article.append(text((labels[k]||k)+' · '+(before===after?after:(before||'—')+' → '+(after||'clear')),before===after?'sub':''));
        }
        const linked=sp?.rows?.find(x=>x.uri===c.spotify);
        article.append(text('Spotify · '+(linked?linked.artist+' · '+linked.title+' · ':'')+(c.spotify||'Unresolved'),''),
          text('Add to · '+c.playlists.map(join).join(', '),'stSuccess'));
        const images=line(text('Artwork · '+c.art,''));
        if(r?.hasArt)images.append(picture(r,'front','Source'));
        if(r&&c.art==='replace')images.append(picture(r,'replacement','Approved copy'));
        article.append(images);
        if(c.duplicate)article.append(text('Duplicate of '+c.duplicate,'error'));
        for(const w of c.warnings)article.append(text(w,'error'));
        if(c.deleteSource)article.append(text('Pending removal after verification · '+(c.origin==='server'?'Server download and intake copy':'Intake copy only')+' · '+c.original,'error'));
      }
      panel.append(article);
    }
    panel.scrollTop=0;buttons();
  }

  // Open the tab that holds a linked arrival, whatever its state is now.
  function locate(receipt){
    const match=byId(receipt),home=match&&Object.keys(tabs).find(name=>inTab(match,name));
    if(home){seen[tab]=currentId;tab=home;}
    currentId=home?receipt:null;anchor=-1;$('stSearch').value='';
    render();
    if(!home)message('That arrival is unavailable. Choose another track.',true);
    else rows.querySelector('.current')?.scrollIntoView({block:'nearest'});
  }
  async function open(receipt){
    const linked=typeof receipt==='string';
    if(win.open){if(linked&&!busy&&!review&&!fill.open){flush();locate(receipt);}return;}
    if($('slDialog').open)$('slDialog').close();
    win.showModal();
    await job(async()=>{
      message('Loading staging…');
      const [found,result]=await Promise.all([request('/spotify/results').catch(()=>null),flush().then(sync)]);
      sp=found;
      message();
      if(linked)locate(receipt);else render();
      schedule();settle(result);
    });
  }
  function show(name){
    flush();
    seen[tab]=currentId;tab=name;anchor=-1;$('stSearch').value='';
    const back=byId(seen[name]);
    currentId=back&&inTab(back)?back.id:visibleRows()[0]?.id;
    render();schedule();
  }

  function progress(){
    $('stStop').hidden=!sending;
    $('stDropTitle').textContent=sending?'Uploading '+(sending.done+1)+' of '+(sending.done+queue.length+1):DROP;
    $('stHint').textContent=sending?sending.name+' · You can keep reviewing.':IDLE;
  }
  // Uploads run beside review. One bad file never stops the rest of a batch.
  async function pump(){
    if(sending)return;
    const batch=crypto.randomUUID(),from=currentId,failed=[];
    let added=0,dups=0,stopped=0,first;
    sending={done:0};
    schedule();
    while(queue.length){
      if(sending.cancelled){stopped=queue.length;queue.length=0;break;}
      const upload=queue.shift();
      sending.name=upload.name;sending.stop=new AbortController();progress();buttons();
      try{
        const params=new URLSearchParams({name:upload.name,batch}),cover=covers.get(upload);
        if(cover)params.set('coverBytes',String(cover.size));
        const body=cover?new Blob([cover,upload]):upload;
        const staged=await api('upload?'+params,body,{signal:sending.stop.signal});
        for(const r of staged){if(r.duplicate)dups++;else{added++;first??=r.id;}}
      }catch(e){
        if(e.aborted){stopped=queue.length+1;queue.length=0;break;}
        failed.push({upload,why:e.message});
      }
      sending.done++;
      if(busy||review)continue;
      try{
        const {redraw}=await sync();
        // Open the first new arrival unless the reviewer has moved on or is typing.
        if(first&&byId(first)&&currentId===from&&tab==='Inbox'&&!detail.contains(document.activeElement)){currentId=first;first=null;render();}
        else if(!review){if(redraw)render();else list();}
      }catch{}
    }
    sending=null;progress();buttons();schedule();glance();
    const note=[added+' staged',dups&&dups+' previously received',stopped&&stopped+' cancelled',
      failed.length&&failed.length+' failed · '+failed.slice(0,3).map(x=>x.upload.name+' ('+x.why+')').join(', ')+(failed.length>3?' …':'')].filter(Boolean).join(' · ');
    if(win.open)message(note,!!failed.length,...(failed.length?[tap('Retry failed',()=>{message();enqueue(failed.map(x=>x.upload));})]:[]));
    else notify('Staging · '+note,!!failed.length);
  }
  function enqueue(files){
    const tracks=files.filter(f=>!f.name.startsWith('.')&&AUDIO.test(f.name));
    if(!tracks.length){message('Choose audio files, a folder with audio, or a ZIP.',true);return;}
    // Send a single unambiguous, named sibling per directory. Folder paths stay local.
    const directory=f=>directories.get(f)||f.webkitRelativePath?.split('/').slice(0,-1).join('/');
    const art=new Map();
    for(const f of files){
      const dir=directory(f);
      if(!dir||!f.size||f.size>12*1024**2||!/^(cover|front|folder|album)\.(jpe?g|png|webp)$/i.test(f.name))continue;
      art.set(dir,art.has(dir)?null:f);
    }
    for(const f of tracks){
      const cover=art.get(directory(f));
      if(cover&&!/\.zip$/i.test(f.name))covers.set(f,cover);
    }
    queue.push(...tracks);
    if(tab!=='Inbox')show('Inbox');
    else if($('stSearch').value){$('stSearch').value='';list();}
    progress();pump();
  }
  // Entries must be read before the drop event returns. Folders are walked afterwards.
  async function dropped(transfer){
    const plain=[...transfer.files];
    let entries=[];
    try{entries=[...transfer.items].map(i=>i.webkitGetAsEntry?.()).filter(Boolean);}catch{}
    if(!entries.some(e=>e.isDirectory))return plain;
    const out=[];
    async function walk(entry){
      if(entry.isFile){
        const f=await new Promise((ok,no)=>entry.file(ok,no));
        if(entry.fullPath)directories.set(f,entry.fullPath.split('/').slice(0,-1).join('/'));
        out.push(f);return;
      }
      const reader=entry.createReader();
      for(;;){
        const group=await new Promise((ok,no)=>reader.readEntries(ok,no));
        if(!group.length)break;
        for(const e of group)await walk(e);
      }
    }
    for(const e of entries)await walk(e);
    return out;
  }

  for(const [b,id] of [['stBrowse','stFiles'],['stBrowseFolder','stFolder']]){
    $(b).onclick=()=>$(id).click();$(id).onchange=()=>{const files=[...$(id).files];$(id).value='';if(files.length)enqueue(files);};
  }
  const drop=$('stDrop');
  win.ondragover=e=>{e.preventDefault();if(!review)drop.classList.add('overFile');};
  win.ondragleave=()=>drop.classList.remove('overFile');
  win.ondrop=e=>{
    e.preventDefault();drop.classList.remove('overFile');
    if(!review)dropped(e.dataTransfer).then(enqueue,()=>message('Unable to read the dropped folder. Use Folder instead.',true));
  };
  $('stStop').onclick=()=>{
    if(sending){sending.cancelled=true;sending.stop?.abort();}
  };
  for(const name in tabs)$('st'+name).onclick=()=>show(name);
  $('stSearch').oninput=()=>{anchor=-1;list();};
  $('stPrev').onclick=()=>step(-1,false);
  $('stNext').onclick=()=>step(1,false);
  async function saveNow(){
    const left=await flush();
    if(!left.length){message('Draft saved on the server.');return;}
    if(!left.includes(current())){currentId=left[0].id;render();}
    message(plural(left.length,'draft')+' not saved · '+named(left[0])+' · '+reason(left[0])+'.',true);
  }
  $('stSave').onclick=()=>job(saveNow);
  $('stRefresh').onclick=()=>job(async()=>{sp=await request('/spotify/results').catch(()=>null);await refresh();});
  $('stAll').onclick=()=>{
    const set=picks(),items=visibleRows().filter(eligible),add=items.some(r=>!set.has(r.id));
    for(const r of items)add?set.add(r.id):set.delete(r.id);
    list();regroup();
  };
  $('stFill').onclick=()=>job(async()=>{
    const items=targets();
    if(!items.length||items.length>100)throw Error('Select 1–100 drafts to auto-fill.');
    for(const r of items){
      if(r.theirs)throw Error(named(r)+' · Resolve the conflicting draft first.');
      await persist(r);
    }
    const result=await api('suggest',{picks:items.map(identity)});
    showAutoFill(result,{api,labels,inspect:id=>{locate(id);refocus();},done:result=>job(async()=>{
      await refresh();
      message('Updated '+plural(result.count,'draft')+'. Edit any value or review the batch before publishing.',false,
        button('Undo auto-fill',async()=>{
          if(data.items.some(dirty))throw Error('Save your edits first. Undo requires unchanged drafts.');
          const back=await api('undo-fill',{token:result.undo});
          await refresh();
          message('Restored '+plural(back.count,'draft')+'.');
        }));
    })});
  });
  $('stReview').onclick=()=>job(startReview);
  $('stReturn').onclick=()=>leave();
  $('stCommit').onclick=()=>job(async()=>{
    message('Verifying batch…');
    const filing=review.filing,n=review.changes.length;
    let result;
    try{
      try{result=await api(filing?'file':'commit',{token:review.token});}
      catch(error){
        if(filing||!review.batch||(!error.offline&&error.status!==409))throw error;
        try{result=await api('outcome',{batch:review.batch,revision:review.revision,ids:review.changes.map(c=>c.id)});}
        catch{throw error;}
      }
    }
    catch(e){
      if(e.status!==409)throw e;
      // Never approve a preview the reviewer has not seen. Show what it is now.
      const ids=review.ids;
      review=null;
      try{await sync();await startReview(ids);}finally{if(!review)render();}
      if(review)message('The batch changed before approval. Check the updated preview, then approve again.',true);
      return;
    }
    if(filing)for(const id of review.ids)picked.Admitted.delete(id);
    else for(const c of review.changes)picked.Inbox.delete(c.id);
    review=null;
    if(!filing){seen.Inbox=undefined;tab='Admitted';$('stSearch').value='';currentId=undefined;}
    await refresh();
    const waiting=data.items.filter(r=>inTab(r,'Inbox')).length;
    message('Saved revision '+result.revision+' · '+(filing?plural(n,'track')+' filed.':'Open the Sync desk on your active Mac.'+(waiting?' '+waiting+' still in the inbox.':'')));
  });
  // A click on plain text leaves focus on the page behind this modal. Its keys still belong here.
  document.addEventListener('keydown',e=>{
    if(!win.open||fill.open||e.isComposing||busy)return;
    if(!win.contains(e.target)&&(e.target!==document.body||document.querySelectorAll('dialog[open]').length>1))return;
    const cmd=e.metaKey||e.ctrlKey,key=e.key.toLowerCase(),arrow=key==='arrowdown'||key==='arrowup';
    if(cmd&&key==='s'){e.preventDefault();if(!review&&tab==='Inbox')job(saveNow);}
    else if(cmd&&key==='enter'){e.preventDefault();if(!review&&!$('stReview').hidden&&!$('stReview').disabled)job(startReview);}
    else if(!review&&arrow&&!cmd&&(e.altKey||(e.target.tagName==='BUTTON'&&rows.contains(e.target)))){
      e.preventDefault();step(key==='arrowdown'?1:-1,rows.contains(e.target));
    }
  });
  function close(){if(!busy)win.close();}
  $('stClose').onclick=close;win.oncancel=e=>{e.preventDefault();close();};
  // Also reached when the browser closes the dialog itself, so nothing here may block.
  win.addEventListener('close',()=>{
    review=null;clearTimeout(timer);player?.pause();buttons();
    flush().then(left=>{
      // Spotify compares against the saved drafts. A close event alone can race that save.
      if(!win.open)win.dispatchEvent(new Event('staging-settled'));
      if(left.length&&!win.open)notify(plural(left.length,'staging draft')+' not saved · '+reason(left[0])+'. Reopen Staging to finish.',true);
      glance();
    });
    if(sending)schedule();
  });
  window.addEventListener('beforeunload',e=>{
    if(sending||filings.size||data.items.some(dirty)){e.preventDefault();e.returnValue=true;}
  });
  document.addEventListener('visibilitychange',()=>{
    if(!document.hidden)glance();
    else if(data.items.some(dirty))flush(true);
  });
  unstash();
  for(const id of ['intakeMobile','intakeOpen','intakeDownloads']){$(id).hidden=false;$(id).onclick=open;}
  window.addEventListener('staging-open',e=>open(e.detail));
  function route(){
    const match=/^#staging(?:\/([a-f0-9]{64}))?$/.exec(location.hash);
    if(match&&(match[1]||!win.open))open(match[1]);
  }
  route();glance();
  window.addEventListener('hashchange',route);
}
