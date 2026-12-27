// A preview never changes a draft. Only the hub can resolve its version-bound choices.
function showAutoFill(plan,{api,labels,inspect,done}){
  const win=$('autoFill'),body=$('afItems'),apply=$('afApply'),online=$('afOnline'),mirror=$('afMirror');
  const kinds={...labels,spotify:'Spotify',playlist:'Playlist',tag:'Tag',art:'Artwork',name:'Filename'};
  const dependent=new Set(['tag','playlist','rating']);
  let running=false,saving=false,closed=false,stopping=false,controller;
  const items=plan.items.map(item=>({item,card:node('article'),choices:[]}));
  function status(t='',error=false){
    $('afStatus').textContent=t;$('afStatus').hidden=!t;$('afStatus').classList.toggle('error',error);
  }
  function picks(){
    const selected=[];
    for(const {item,choices,comment,skipped} of items){
      const keys=[];
      const link=choices.find(c=>c.kind==='spotify');
      const tags=item.labels.split(',').map(s=>s.trim()).filter(Boolean);
      for(const [i,c] of choices.entries()){
        const depends=dependent.has(c.kind)&&link&&!link.box.checked;
        c.box.disabled=!!depends||c.loading;
        c.line.classList.toggle('afMuted',!!depends);
        if(c.box.checked&&!c.box.disabled){
          keys.push(i);if(c.kind==='tag')tags.push(c.value);
        }
      }
      const comments=!skipped&&mirror.checked&&item.canComment&&!!tags.length&&!tags.some(t=>/[*/]/.test(t));
      comment.hidden=!comments;
      comment.textContent=comments?'Rekordbox comments · /* '+tags.join(' / ')+' */':'';
      if(keys.length||comments)selected.push({id:item.id,keys,comments});
    }
    return selected;
  }
  function update(){
    const selected=picks(),n=selected.length;
    $('afTotal').textContent=n+' of '+items.length+' drafts';
    apply.disabled=!n||running||saving;
    online.disabled=stopping||saving||(!running&&!items.some(x=>x.item.online));
    online.textContent=running?(stopping?'Stopping…':'Stop lookup'):'Find metadata & covers';
  }
  function addChoice(x,c){
    const line=node('label','afChoice'),box=node('input'),content=node('span');
    const value=c.display||(Array.isArray(c.value)?c.value.join(' / '):c.value);
    box.type='checkbox';box.checked=c.checked;box.onchange=()=>{x.skipped=false;update();};
    box.setAttribute('aria-label',kinds[c.kind]+' · '+value);
    const choice={...c,box,line,loading:false};x.choices.push(choice);
    if(c.before)content.append(node('s','',c.before),' → ');
    content.append(node('strong','',value));
    if(c.kind!=='playlist')content.append(node('small','',c.source));
    line.append(box,node('span','afKind',kinds[c.kind]),content);
    if(c.kind==='art'){
      const image=node('img');
      image.alt='Proposed front cover';choice.loading=true;
      image.onload=()=>{if(!closed){choice.loading=false;update();}};
      image.onerror=()=>{if(!closed){box.checked=false;content.append(node('small','error','Cover unavailable. Reopen Auto-fill.'));update();}};
      image.src='/stage/proposed/'+plan.token+'/'+x.item.id;
      line.append(image);
    }
    const row=node('div','afRow');row.append(line);
    if(c.kind==='spotify'||c.release){
      const a=node('a','',c.release?'Release ↗':'Spotify ↗');
      a.href=c.release?'https://musicbrainz.org/release/'+c.release:'https://open.spotify.com/track/'+c.value.split(':').at(-1);
      a.rel='noreferrer';a.target='_blank';row.append(a);
    }
    x.list.append(row);
  }
  function draw(x,item){
    const {card}=x;
    if(!x.list){
      const head=node('div','afTrack'),skip=node('button','','Skip track'),edit=node('button','','Edit draft');
      head.append(node('h3','',item.name),skip,edit);
      x.list=node('div');x.notes=node('div','afNotes');x.comment=node('div','afComment');
      card.append(head,x.list,x.comment,x.notes);body.append(card);
      skip.onclick=()=>{x.skipped=true;for(const c of x.choices)c.box.checked=false;update();};
      edit.onclick=()=>{if(!saving){close();inspect(item.id);}};
    }
    for(const c of item.changes.slice(x.choices.length)){
      addChoice(x,c);
      if(x.skipped)x.choices.at(-1).box.checked=false;
    }
    x.item=item;
    x.notes.textContent=item.notes.join(' ')||(!item.changes.length?'No local changes suggested.':'');
  }
  function close(){
    if(saving)return;
    closed=true;controller?.abort();win.close();body.replaceChildren();
  }
  online.onclick=async()=>{
    if(running){stopping=true;controller?.abort();update();return;}
    running=true;update();
    const waiting=items.filter(x=>x.item.online&&!x.skipped);
    let failures=0,checked=0;
    for(const x of waiting){
      if(closed||stopping)break;
      status('Checking '+(++checked)+' of '+waiting.length+' · '+x.item.name);
      controller=new AbortController();
      try{
        const fresh=await api('enrich',{token:plan.token,id:x.item.id},{signal:controller.signal});
        if(closed)return;
        draw(x,fresh);update();
      }catch(e){
        if(closed||stopping)break;
        failures++;x.notes.textContent=e.message;
        if([409,429,502,503].includes(e.status)||e.offline)break;
      }
    }
    if(closed)return;
    status(stopping?'Lookup stopped. Completed suggestions are still available.':
      failures?'Lookup incomplete. Check the affected draft or try again later. Local suggestions are available.':
      'Release search complete. Review each edition and cover.',!!failures);
    running=stopping=false;update();
  };
  apply.onclick=async()=>{
    if(running||saving)return;
    const chosen=picks();
    if(!chosen.length)return;
    saving=true;body.inert=true;mirror.disabled=true;update();status('Saving the selected draft changes…');
    try{
      const result=await api('fill',{token:plan.token,picks:chosen});
      saving=false;close();done(result);
    }catch(e){
      status(e.message,true);
    }finally{saving=false;body.inert=false;mirror.disabled=false;if(!closed)update();}
  };
  win.oncancel=e=>{e.preventDefault();close();};
  $('afCancel').onclick=$('afClose').onclick=close;
  mirror.checked=false;mirror.onchange=update;
  $('afSubtitle').textContent='Check each suggestion. Your files and library change only after batch approval.';
  body.replaceChildren();status();
  for(const x of items)draw(x,x.item);
  update();win.showModal();body.scrollTop=0;body.focus();
}
