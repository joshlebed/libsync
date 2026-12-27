/* Private hub only. A draft never publishes a track or touches native playlists. */
function stagingPanel(){
  const win=$('intake'),rows=$('stRows'),detail=$('stInspect'),panel=$('stPreview');
  const tabs={Inbox:['waiting','review','error'],Admitted:['admitted'],Hidden:['dismissed','archived']};
  const picks=new Set(),filings=new Map(),inbox=['import','new batch'];
  const labels={artist:'Artist',title:'Title',year:'Year',album:'Album',albumArtist:'Album artist',genre:'Genre',
    label:'Label',trackNumber:'Track #',disc:'Disc',isrc:'ISRC',mix:'Mix',remixer:'Remixer',composer:'Composer',
    labels:'Libsync tags',rating:'Rating (0–5)',comments:'Rekordbox comments'};
  const join=p=>p.join(' / '), text=(t,c='sub')=>node('p',c,t), heading=t=>node('h3','',t);
  const norm=t=>(t||'').normalize('NFKD').toLowerCase().replace(/[^\p{L}\p{N}]+/gu,' ').trim();
  const option=(label,value)=>new Option(label,value);
  const identity=r=>({id:r.id,version:r.version});
  let data={items:[]},sp,tab='Inbox',currentId,busy=false,dirty=false,review,timer;
  const current=()=>data.items.find(r=>r.id===currentId);
  const visibleRows=()=>data.items.filter(r=>tabs[tab].includes(r.state)&&
    norm([r.name,r.origin,r.batch,r.draft?.fields.artist,r.draft?.fields.title,r.state,r.prep].join(' ')).includes(norm($('stSearch').value)));
  const eligible=r=>r.state==='review'||r.state==='admitted';
  function message(t='',error=false){
    $('stAlert').className=error?'error':'';
    $('stAlert').textContent=t;
    $('stAlert').hidden=!t;
  }
  async function job(fn){
    if(busy)return;
    busy=true;
    $('stBody').inert=$('stActions').inert=$('stDrop').inert=true;
    message();buttons();
    try{await fn();}catch(e){message(e.message,true);}
    finally{busy=false;$('stBody').inert=$('stActions').inert=$('stDrop').inert=false;buttons();}
  }
  function button(label,fn,cls){
    const b=node('button',cls,label);b.type='button';b.onclick=()=>job(fn);return b;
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
  async function api(path,body){
    const send=body instanceof Blob;
    const res=await fetch('/stage/'+path,body?{method:'POST',headers:{'X-libsync':'1',
      'Content-Type':send?'application/octet-stream':'application/json'},body:send?body:JSON.stringify(body)}:{cache:'no-store'});
    if(!res.headers.get('Content-Type')?.includes('application/json'))throw Error('Reconnect to your private library.');
    const val=await res.json();
    if(!res.ok)throw Error(val.error||'Staging unavailable.');
    return val;
  }
  function picture(r,kind,caption){
    const el=node('figure'),img=node('img');img.alt=caption;img.src='/stage/'+kind+'/'+r.id+'?v='+r.version;
    el.append(img,node('figcaption','',caption));return el;
  }
  function buttons(){
    const showing=!!review,filing=tab==='Admitted';
    for(const id of ['stDrop','stBody','stSave','stAll','stSelection','stReview'])$(id).hidden=showing;
    $('stDrop').hidden=showing||tab!=='Inbox';
    for(const id of ['stPreview','stCommit','stReturn'])$(id).hidden=!showing;
    for(const name in tabs){
      $('st'+name).setAttribute('aria-pressed',String(tab===name));$('st'+name).disabled=showing||busy;
    }
    $('stSelection').textContent=picks.size+' selected';
    $('stReview').textContent=filing?'Review filing':'Review batch';
    $('stReview').disabled=!picks.size;
    $('stCommit').textContent=filing?'Approve filing':'Approve batch';
    $('stSave').hidden=showing||current()?.state!=='review';
    $('stSave').textContent=dirty?'Save draft •':'Save draft';
    $('stAll').hidden=$('stReview').hidden=showing||tab==='Hidden';
    $('stAll').textContent=visibleRows().some(r=>eligible(r)&&!picks.has(r.id))?'Select visible':'Clear visible';
  }
  function changed(){dirty=true;buttons();}
  async function save(){
    const r=current();
    if(!dirty||r?.state!=='review')return;
    const saved=await api('draft',{...identity(r),draft:r.draft});
    Object.assign(r,saved);dirty=false;
  }
  function list(){
    rows.replaceChildren();
    const items=visibleRows();
    if(!items.length)rows.append(text(tab==='Inbox'?'No matching arrivals. Add a track or album to begin.':'No matching tracks.','stEmpty'));
    for(const r of items){
      const row=node('div',r.id===currentId?'current':'');
      if(eligible(r)){
        const box=node('input');box.type='checkbox';box.checked=picks.has(r.id);
        box.setAttribute('aria-label','Include '+r.name);
        box.onchange=()=>{box.checked?picks.add(r.id):picks.delete(r.id);buttons();};row.append(box);
      }
      const b=button('',async()=>{await save();currentId=r.id;render();});
      const f=r.draft?.fields,badge=r.state==='admitted'?(r.prep==='filed'?'Filed':'On server'):r.state;
      b.append(node('small',r.state==='error'?'error':'',badge+' · '+r.origin+' · '+new Date(r.at).toLocaleDateString()),
        node('strong','',f?.title||r.name),node('small','',f?.artist||r.name));
      row.append(b);rows.append(row);
    }
    buttons();
  }
  function playlistPicker(target,onchange,staging){
    const block=node('div'),chips=node('div','stLine'),selector=node('select');
    selector.setAttribute('aria-label','Add playlist');
    const custom=input('','New path, e.g. Sets / Sunset',()=>{});
    function update(){
      chips.replaceChildren();selector.replaceChildren(option('Add a playlist…',''));
      if(staging)chips.append(node('span','stSuccess','import / new batch'));
      for(const [i,p] of target.playlists.entries()){
        chips.append(button(join(p)+' ×',()=>{target.playlists.splice(i,1);update();onchange();}));
      }
      for(const p of catalog?.playlists||[]){
        if((staging&&join(p.parts)===join(inbox))||target.playlists.some(a=>join(a)===join(p.parts)))continue;
        selector.add(option(p.path,JSON.stringify(p.parts)));
      }
    }
    function add(p){
      if(p?.every(Boolean)&&!(staging&&join(p)===join(inbox))&&!target.playlists.some(a=>join(a)===join(p))){
        target.playlists.push(p);onchange();update();
      }
    }
    selector.onchange=()=>{if(selector.value)add(JSON.parse(selector.value));};
    block.append(heading('Playlist destinations'),chips,selector,line(custom,button('Add path',()=>{
      add(custom.value.split(/\s*\/\s*/).map(x=>x.trim()));custom.value='';
    })));
    update();return {block,add};
  }
  function matches(r,picker){
    const d=r.draft;
    const block=node('div'),suggest=node('div'),selectedLink=node('div'),query=input('','Search cached artist or title',draw);
    const manual=input('','Spotify URL or URI',()=>{});
    function choose(value){
      d.spotify=value;changed();draw();list();
    }
    function draw(){
      suggest.replaceChildren();selectedLink.replaceChildren();
      const linked=sp?.rows?.find(x=>x.uri===d.spotify);
      if(d.spotify){
        selectedLink.append(line(text(linked?linked.artist+' · '+linked.title:d.spotify==='libsync:NOT_ON_SPOTIFY'?'Not on Spotify':d.spotify,'stSuccess'),button('Clear',()=>choose(''))));
        for(const id of Object.keys(linked?.sources||{})){
          const p=sp.lists.find(a=>a.id===id&&a.selected);
          if(p)selectedLink.append(line(button('+ '+join(p.parts),()=>picker.add(p.parts))));
        }
      }
      const q=norm(query.value),name=norm(r.name);
      const scores=(sp?.rows||[]).filter(x=>Object.keys(x.sources).some(id=>sp.lists.some(p=>p.id===id&&p.selected))).map(x=>{
        const t=norm(x.title),a=norm(x.artist),hay=a+' '+t;
        if(q)return [x,q.split(' ').every(w=>hay.includes(w))?1:0];
        const title=norm(d.fields.title),artist=norm(d.fields.artist);
        if(d.fields.isrc&&x.isrc&&x.isrc.toUpperCase()===d.fields.isrc.toUpperCase())return [x,12];
        return [x,(t&&title===t?6:t.length>=4&&(name.includes(t)||title.includes(t))?4:0)+(a&&a===artist?2:0)];
      }).filter(pair=>pair[1]>0).sort((a,b)=>b[1]-a[1]).slice(0,q?8:3);
      for(const [x] of scores){
        if(x.uri===d.spotify)continue;
        const details=[x.artist,x.title,x.group,Object.keys(x.sources).length+' lists'];
        if(x.durationMs){
          details.push(Math.round(x.durationMs/1000)+' s');
          if(Math.abs(x.durationMs/1000-r.meta.source.length)>4)details.push('Duration differs');
        }
        if(x.isrc&&d.fields.isrc)details.push(x.isrc.toUpperCase()===d.fields.isrc.toUpperCase()?'Same ISRC':'ISRC differs');
        if(Object.keys(x.sources).some(id=>sp.lists.some(p=>p.id===id&&(p.error||p.expires*1000<Date.now()))))details.push('Stale');
        suggest.append(line(button('Link',()=>choose(x.uri)),text(details.join(' · '),'')));
      }
      if(!scores.length)suggest.append(text('No candidates in this cache. Leave it open or paste a link.'));
    }
    block.append(heading('Spotify match'),text('Check the mix before linking. Pick each destination separately.'),
      selectedLink,query,suggest,line(manual,button('Link track',()=>{
        const m=manual.value.trim().match(/^(?:spotify:track:|https:\/\/open\.spotify\.com\/(?:intl-[a-z]+\/)?track\/)([a-zA-Z0-9]{22})(?:\?.*)?$/);
        if(!m)throw Error('Paste a Spotify track URL or URI.');
        choose('spotify:track:'+m[1]);
      }),button('Not on Spotify',()=>choose('libsync:NOT_ON_SPOTIFY'))));
    draw();return block;
  }
  function artwork(r){
    const d=r.draft,block=node('div'),results=node('div'),art=line(),choice=node('select');
    choice.setAttribute('aria-label','Cover treatment');
    if(r.hasArt)art.append(picture(r,'front','Source'));
    if(r.replacement)art.append(picture(r,'replacement','Replacement'));
    choice.add(option(r.meta.source.copy?'Keep existing cover':'No embedded cover','keep'));
    if(r.hasArt)choice.add(option('Use normalized JPEG','normalize'));
    if(r.replacement)choice.add(option('Use replacement','replace'));
    choice.add(option('Remove artwork','remove'));choice.value=d.art;
    choice.onchange=()=>{d.art=choice.value;changed();};
    const file=node('input');file.type='file';file.accept='image/jpeg,image/png,image/webp';file.hidden=true;
    async function replace(load){
      await save();
      Object.assign(r,await load());render(true);message('Cover saved in draft. Check it before approval.');
    }
    file.onchange=()=>{if(file.files[0])job(()=>replace(()=>api('art?'+new URLSearchParams(identity(r)),file.files[0])));};
    block.append(heading('Cover art & release'),art,line(choice,file,button('Choose image',()=>file.click())),
      text('Search sends the artist and title to MusicBrainz. Cover Art Archive supplies the selected image.'),
      line(button('Search MusicBrainz',async()=>{
        message('Looking up releases…');
        const options=await api('lookup',{artist:d.fields.artist,title:d.fields.title});
        message();results.replaceChildren();
        if(!options.length)results.append(text('No releases found. Try a local image.'));
        for(const x of options)results.append(line(text([x.artist,x.title,x.album,x.year,x.country,x.duration&&Math.round(x.duration/1000)+' s'].filter(Boolean).join(' · '),''),
          button('Use album & year',()=>{
            if(x.year)d.fields.year=x.year;if(x.album)d.fields.album=x.album;changed();render(true);
          }),button('Fetch cover',()=>replace(()=>api('fetch',{...identity(r),release:x.id})))));
      })),results);
    return block;
  }

  function filing(r){
    if(!filings.has(r.id))filings.set(r.id,{uid:r.uid,playlists:structuredClone(r.memberships),labels:catalog?.tracks[r.uid]?.tags.labels||''});
    return filings.get(r.id);
  }
  function render(preserve=false){
    list();
    const top=detail.scrollTop;
    detail.replaceChildren();
    const r=current();
    if(!r){detail.append(text('Choose an arrival to inspect the file, audition it and review possible matches.','stEmpty'));return;}
    detail.append(node('h2','',r.name),text([r.origin,(r.size/1048576).toFixed(1)+' MB',new Date(r.at).toLocaleString()].join(' · ')));
    function act(action){return async()=>{
      await save();await api('action',{...identity(r),action});picks.delete(r.id);await refresh();
    };}
    if(r.state==='waiting'){detail.append(text('Verifying the file and preparing a 320 kbps preview…','stEmpty'));return;}
    if(r.state==='dismissed'){detail.append(line(button('Restore to inbox',act('restore'))));return;}
    if(r.state==='archived'){detail.append(text('The approved record is no longer in the current catalog.'));return;}
    if(r.state==='error'){detail.append(text(r.error,'error'),line(button('Retry',act('retry')),button('Set aside',act('dismiss'))));return;}
    const player=node('audio');player.controls=true;player.preload='none';
    player.src=r.uid?mediaUrl('play',r.uid):'/stage/play/'+r.id;
    player.onplay=()=>audio.pause();detail.append(player);
    if(r.state==='admitted'){
      const d=filing(r),picker=playlistPicker(d,()=>{picks.add(r.id);list();},false);
      detail.append(heading('Approved on server'),text('Start dj on this Mac. Use the Sync desk to sync, prepare an import and check your Rekordbox XML export.'),
        line(button('Open Rekordbox prep on this Mac',()=>window.open('http://127.0.0.1:8789/rekordbox','_blank','noopener,noreferrer'),'primary')),
        text('Confirm your cue points and beat grid in Rekordbox. Remove import / new batch below when filing. This changes catalog playlists only.'),
        picker.block,heading('Libsync tags'),input(d.labels,'Comma-separated labels',value=>{d.labels=value;picks.add(r.id);list();}),
        text('Filing drafts last until you refresh or leave prep. Native removals require separate review.'));
      detail.append(heading('Native verification'),text(data.active?'Active Mac · '+data.active:data.offered?'Handoff offered by '+data.offered:'No active Mac'));
      if(!r.devices?.length)detail.append(text('No verified Rekordbox export yet.'));
      for(const record of r.devices||[]){
        const status=record.ready?'Signed off':record.current?'Verified':'Recheck required';
        detail.append(line(node('strong','',record.device+' · #'+record.id),text(status+' · '+new Date(record.at).toLocaleString(),record.current?'stSuccess':'sub')),
          text(record.cues+' marks · '+record.segments+' grid segments'));
        if(record.late.length)detail.append(text('Review '+record.late.join(', ')+' for CDJ-2000NXS playback.','error'));
        if(record.current&&record.active){
          for(const p of record.playlists){
            if(!r.memberships.some(x=>join(x)===join(p))){
              detail.append(line(button('Add native playlist · '+join(p),()=>picker.add(p))));
            }
          }
        }
      }
      return;
    }
    const d=r.draft,m=r.meta,grid=node('div','stGrid'),picker=playlistPicker(d,changed,true);
    const source=m.source;
    detail.append(text([Math.round(source.length)+' s',source.sampleRate+' Hz',source.bitrate+' kbps',
      source.copy?'Preserve MP3 audio':m.reused?'Reuse verified 320 kbps MP3':'Convert to 320 kbps MP3'].join(' · ')));
    for(const note of m.warnings)detail.append(text(note,'error'));
    if(r.duplicate)detail.append(text('Possible duplicate of '+r.duplicate,'error'));
    detail.append(heading('Working filename'),input(d.name,'MP3 filename',val=>{d.name=val;changed();}),
      heading('Metadata'),text('Edit the proposed values. Source tags appear below each field.'));
    for(const [key,title] of Object.entries(labels)){
      const field=node('label','',title);
      field.append(input(d.fields[key],title,value=>{d.fields[key]=value;changed();}));
      if(m.original[key])field.append(node('small','','File · '+m.original[key]));
      grid.append(field);
    }
    detail.append(grid,matches(r,picker),picker.block,artwork(r),
      check('Keep a second copy if audio matches another track',d.allowDuplicate,v=>{d.allowDuplicate=v;changed();}));
    if(m.losslessSource&&/\.(wav|wave|flac)$/i.test(r.name))detail.append(check('Request removal of the server source after native verification',d.deleteSource,v=>{d.deleteSource=v;changed();}));
    detail.append(line(button('Set aside',act('dismiss'))),text('Saving a draft leaves your catalog and files unchanged.'));
    detail.scrollTop=preserve?top:0;
  }
  function drawReview(){
    const isFiling=tab==='Admitted';
    panel.replaceChildren(node('h2','',review.changes.length+' tracks · revision '+review.revision),
      text('One catalog revision. Rekordbox import and source cleanup are separate steps.'));
    for(const c of review.changes){
      const article=node('article');article.append(heading(c.name));
      if(isFiling){
        article.append(text('Before · '+c.before.map(join).join(', ')),text('After · '+(c.after.map(join).join(', ')||'No playlists'),''),
          text('Labels · '+(c.oldLabels||'—')+' → '+(c.labels||'—'),''));
      }else{
        const r=data.items.find(item=>item.id===c.id);
        article.append(text(c.original+' → '+c.name+' · '+(c.copy?'Preserve audio':c.reused?'Reuse verified MP3':'Convert to 320 kbps MP3')));
        for(const k of new Set([...Object.keys(c.before),...Object.keys(c.fields)])){
          const before=c.before[k]||'',after=c.fields[k]||'';
          if(before||after)article.append(text((labels[k]||k)+' · '+(before===after?after:(before||'—')+' → '+(after||'clear')),before===after?'sub':''));
        }
        const linked=sp?.rows?.find(x=>x.uri===c.spotify);
        article.append(text('Spotify · '+(linked?linked.artist+' · '+linked.title+' · ':'')+(c.spotify||'Unresolved'),''),
          text('Add to · '+c.playlists.map(join).join(', '),'stSuccess'));
        const images=line(text('Artwork · '+c.art,''));
        if(r.hasArt)images.append(picture(r,'front','Source'));
        if(c.art==='replace')images.append(picture(r,'replacement','Approved copy'));
        article.append(images);
        if(c.duplicate)article.append(text('Duplicate of '+c.duplicate,'error'));
        for(const w of c.warnings)article.append(text(w,'error'));
        if(c.deleteSource)article.append(text('Pending removal after verification · '+(c.origin==='server'?'Server download and intake copy':'Intake copy only')+' · '+c.original,'error'));
      }
      panel.append(article);
    }
    panel.scrollTop=0;buttons();
  }
  function schedule(){
    clearTimeout(timer);
    if(!win.open||review)return;
    const waiting=data.items.some(r=>r.state==='waiting');
    timer=setTimeout(async()=>{
      if(busy||review||!win.open){schedule();return;}
      if(!dirty&&!filings.size&&current()?.state!=='review'&&tab==='Inbox'){job(refresh);return;}
      try{
        const latest=await api('status');
        if(busy||review||!win.open)return;
        const old=new Map(data.items.map(r=>[r.id,r]));
        let changed=false;
        for(const r of latest.items){
          const prior=old.get(r.id);
          if(!prior){data.items.unshift(r);changed=true;}
          else if(prior.state==='waiting'&&r.state!=='waiting'){Object.assign(prior,r);changed=true;}
        }
        if(changed){list();message('New arrivals available. Your draft is unchanged.');}
      }catch{message('Unable to check new arrivals. Refresh to retry.',true);}
      schedule();
    },waiting?2400:15000);
  }
  async function refresh(){
    await save();clearTimeout(timer);
    const result=await api('status');
    if(!catalog||catalog.revision!==result.revision||catalog.offline)showCatalog(await request('/catalog'));
    data=result;
    filings.clear();
    const items=visibleRows();
    if(!items.some(x=>x.id===currentId))currentId=items[0]?.id;
    for(const k of picks)if(!data.items.some(r=>r.id===k&&eligible(r)))picks.delete(k);
    $('intakeCount').textContent=String(data.items.filter(r=>tabs.Inbox.includes(r.state)).length);
    render();schedule();if(data.warning)message(data.warning,true);
  }
  async function open(receipt){
    if(win.open)return;
    if($('slDialog').open)$('slDialog').close();
    win.showModal();
    await job(async()=>{
      message('Loading staging…');
      sp=await request('/spotify/results').catch(()=>null);
      message();await refresh();
      if(typeof receipt==='string'){
        const match=data.items.find(r=>r.id===receipt);
        const destination=match&&Object.keys(tabs).find(key=>tabs[key].includes(match.state));
        currentId=destination?receipt:null;
        if(destination)tab=destination;
        $('stSearch').value='';picks.clear();render();
        if(!destination)message('That arrival is unavailable. Choose another track.',true);
        else rows.querySelector('.current')?.scrollIntoView({block:'nearest'});
      }
    });
  }
  async function upload(files){
    await save();
    const tracks=Array.from(files).filter(f=>!f.name.startsWith('.')&&/\.(zip|mp3|wav|wave|flac|aiff?|m4a|aac|ogg|opus|alac)$/i.test(f.name));
    if(!tracks.length)throw Error('Choose audio files, a folder with audio, or a ZIP.');
    const batch=crypto.randomUUID();let added=0,dups=0;
    tab='Inbox';$('stSearch').value='';picks.clear();currentId=null;
    for(const [i,file] of tracks.entries()){
      message('Uploading '+(i+1)+' / '+tracks.length+' · '+file.name);
      const result=await api('upload?'+new URLSearchParams({name:file.name,batch}),file);
      for(const r of result){if(r.duplicate)dups++;else{added++;currentId??=r.id;}}
    }
    await refresh();message(added+' staged · '+dups+' previously received');
  }
  for(const [b,id] of [['stBrowse','stFiles'],['stBrowseFolder','stFolder']]){
    $(b).onclick=()=>$(id).click();$(id).onchange=()=>{const files=[...$(id).files];$(id).value='';if(files.length)job(()=>upload(files));};
  }
  const drop=$('stDrop');
  win.ondragover=e=>{e.preventDefault();if(!review)drop.classList.add('overFile');};
  win.ondragleave=()=>drop.classList.remove('overFile');
  win.ondrop=e=>{e.preventDefault();drop.classList.remove('overFile');const files=[...e.dataTransfer.files];if(!review)job(()=>upload(files));};
  for(const name in tabs)$('st'+name).onclick=()=>job(async()=>{
    await save();tab=name;picks.clear();$('stSearch').value='';currentId=visibleRows()[0]?.id;render();schedule();
  });
  $('stSearch').oninput=list;
  $('stSave').onclick=()=>job(async()=>{await save();list();message('Draft saved on the server.');});
  $('stRefresh').onclick=()=>job(async()=>{sp=await request('/spotify/results').catch(()=>null);await refresh();});
  $('stAll').onclick=()=>{
    const items=visibleRows().filter(eligible),add=items.some(r=>!picks.has(r.id));
    for(const r of items)add?picks.add(r.id):picks.delete(r.id);list();
  };
  $('stReview').onclick=()=>job(async()=>{
    await save();const items=data.items.filter(r=>picks.has(r.id));
    review=tab==='Admitted'?await api('filing',{revision:data.revision,edits:items.map(filing)}):await api('preview',{picks:items.map(identity)});
    drawReview();
  });
  $('stReturn').onclick=()=>{review=null;buttons();message();schedule();};
  $('stCommit').onclick=()=>job(async()=>{
    message('Verifying batch…');
    const result=await api(tab==='Admitted'?'file':'commit',{token:review.token});
    review=null;picks.clear();tab='Admitted';$('stSearch').value='';currentId=null;
    await refresh();message('Saved revision '+result.revision+' · Open the Sync desk on your active Mac.');
  });
  function close(){job(async()=>{await save();review=null;clearTimeout(timer);win.close();});}
  $('stClose').onclick=close;win.oncancel=e=>{e.preventDefault();close();};
  for(const id of ['intakeMobile','intakeOpen','intakeDownloads']){$(id).hidden=false;$(id).onclick=open;}
  window.addEventListener('staging-open',e=>open(e.detail));
  function route(){
    const match=/^#staging(?:\/([a-f0-9]{64}))?$/.exec(location.hash);
    if(match&&!win.open)open(match[1]);
  }
  route();
  window.addEventListener('hashchange',route);
}
