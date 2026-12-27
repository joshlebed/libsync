/* Owner gateway only. Search queries are explicit. Transfers outlive the browser. */
function soulseekPanel() {
  const dialog=$('slDialog'), query=$('slQuery'), list=$('slList'), filter=$('slFilter');
  const sort=$('slSort'), recent=$('slRecent'), defaults='mp3 minbitrate:315';
  let files=[], downloads=[], id='', loading=false, queue=false, epoch=0, timer, limit=100, received=0;
  let spotifySource;
  const speed=n=>!n?'—':n>=1048576?(n/1048576).toFixed(1)+' MB/s':Math.ceil(n/1024)+' KB/s';
  const size=n=>(n/1048576).toFixed(1)+' MB';
  const duration=n=>n?Math.floor(n/60)+':'+String(n%60).padStart(2,'0'):'—';
  const count=n=>n.toLocaleString('en-US');
  const receiptLabels={waiting:'Preparing preview',review:'Ready for review',admitted:'Approved',error:'Needs attention',dismissed:'Set aside',archived:'Archived'};
  const note=text=>{ $('slNotice').textContent=text; $('slNotice').hidden=!text; };
  function detail(top, bottom, cls=''){
    const box=node('div',cls);
    box.append(node('strong','',top),node('small','',bottom));
    return box;
  }
  async function api(path,body){
    const response=await fetch('/soulseek/'+path,body?{
      method:'POST',body:JSON.stringify(body),headers:{'Content-Type':'application/json','X-libsync':'1'}
    }:{cache:'no-store'});
    const result=await response.json();
    if(!response.ok)throw Object.assign(Error(result.error||'Soulseek unavailable.'),{status:response.status});
    return result;
  }
  function compare(a,b){
    const free=Number(b.free)-Number(a.free);
    const waiting=(a.queue??Infinity)-(b.queue??Infinity);
    const by={queue:waiting||free,slots:free,speed:b.speed-a.speed,bitrate:b.bitrate-a.bitrate,length:b.length-a.length};
    return Number(a.locked)-Number(b.locked)||by[sort.value]||b.speed-a.speed||waiting||a.name.localeCompare(b.name);
  }
  function matches(file,terms){
    const name=file.filename.toLowerCase();
    return terms.every(term=>{
      const rate=/^(?:minbitrate|mbr):(\d+)$/.exec(term);
      if(rate)return file.bitrate>=Number(rate[1]);
      if(['mp3','flac','wav','aiff','m4a','aac','ogg','opus','alac'].includes(term))return name.endsWith('.'+term);
      return term.startsWith('-')?!name.includes(term.slice(1)):name.includes(term);
    });
  }
  function result(file){
    const row=node('div','slRow slResult');
    const title=detail(file.name,file.user,'slFile');
    title.title=file.filename;
    const quality=detail(file.bitrate?file.bitrate+' kbps':'—',duration(file.length)+' · '+size(file.size));
    const upload=detail(speed(file.speed),'Upload speed','slSpeed');
    const waiting=file.queue==null?'Queue unknown':count(file.queue)+' queued';
    const slot=detail(file.free?'Free slot':'No free slot',waiting,'slSlot');
    if(file.locked)slot.classList.add('slLocked');
    else if(file.queue>0)slot.classList.add('slWaiting');
    else if(file.free&&file.queue===0)slot.classList.add('slFree');
    const button=node('button','',file.locked?'Locked':'Download');
    button.disabled=file.locked;
    button.setAttribute('aria-label',button.textContent+' '+file.name+' from '+file.user);
    button.onclick=()=>act(button,'download',{id,key:file.key,spotify:spotifySource?.uri});
    row.append(title,quality,upload,slot,button);
    return row;
  }
  function transfer(file){
    const row=node('div','slRow');
    const title=detail(file.name,file.user,'slFile');
    const pct=file.size?Math.min(100,Math.floor(file.bytes*100/file.size)):0;
    const progress=node('progress');
    progress.max=100;progress.value=pct;progress.setAttribute('aria-label','Download progress');
    title.append(progress);
    const queued=!file.finished&&file.state==='Queued, Remotely';
    let state=detail(file.state.replace('Completed, ','').replace('InProgress','Downloading'),speed(file.speed));
    if(queued){
      const place=file.queue==null?'':(file.confirmed?'Position #':'Last #')+count(file.queue);
      state=detail(place||'Queued',file.checking?'Checking position…':place?'Remote queue':'Position unknown','slWaiting');
    }
    if(file.finished&&file.state==='Completed, Succeeded'){
      const target=file.receipt;
      state=detail('Downloaded',target?receiptLabels[target.state]||'In Staging':'Awaiting intake');
    }
    row.append(title,detail(pct+'%',size(file.size)),state);
    if(!file.finished){
      const stop=node('button','','Cancel');
      stop.onclick=()=>act(stop,'cancel',{id:file.id});
      row.append(stop);
    }else if(file.receipt){
      const review=node('button','','Staging ›');
      review.setAttribute('aria-label','Open '+file.name+' in Staging');
      review.onclick=()=>{
        dialog.close();
        window.dispatchEvent(new CustomEvent('staging-open',{detail:file.receipt.id}));
      };
      row.append(review);
    }
    return row;
  }
  function render(){
    $('slDownloads').textContent='Downloads'+(downloads.length?' · '+downloads.length:'');
    const terms=filter.value.toLowerCase().split(/\s+/).filter(Boolean);
    const rows=queue?downloads:files.filter(f=>matches(f,terms)).sort(compare);
    $('slSummary').textContent=queue?downloads.length+' transfers on the server':
      !id&&!loading?'Search by artist and title':loading?'Searching… · '+received+' files reported':
        rows.length+' of '+files.length+' audio files';
    $('slHint').textContent=queue?'Positions update about once a minute when peers respond. Files stay on the server for review.':
      'A free slot can still have a queue. Only download files you have permission to use.';
    const pos=list.scrollTop;
    list.replaceChildren(...rows.slice(0,limit).map(queue?transfer:result));
    if(!rows.length)list.append(node('div','spEmpty',queue?'No transfers yet.':
      loading?'Waiting for peers. Results appear when the search finishes.':!id?'Choose a track in Spotify → To find or enter a search above.':
      files.length?'No matches for this filter. Clear it or lower the minimum bitrate.':'No results. Try a shorter title or a different spelling.'));
    if(rows.length>limit){
      const more=node('button','slMore','Show more');
      more.onclick=()=>{limit+=100;render();};
      list.append(more);
    }
    list.scrollTop=pos;
  }
  function view(showQueue){
    queue=showQueue; limit=100; list.scrollTop=0;
    $('slResults').setAttribute('aria-pressed',String(!queue));
    $('slDownloads').setAttribute('aria-pressed',String(queue));
    $('slForm').hidden=queue;recent.hidden=queue;
    render();
  }
  async function status(turn){
    const state=await api('status');
    if(turn!==epoch)return;
    const label=$('slConnection');
    label.textContent=state.online?'Connected':'Offline';
    label.classList.toggle('online',state.online);
    downloads=state.downloads;
    recent.replaceChildren(new Option('Recent searches',''),...state.recent.map(r=>new Option(r.query,r.id)));
    if(queue)render();
    else $('slDownloads').textContent='Downloads'+(downloads.length?' · '+downloads.length:'');
  }
  async function update(turn){
    clearTimeout(timer);
    try{
      if(queue||!id)await status(turn);
      else {
        const result=await api('results/'+encodeURIComponent(id));
        if(turn!==epoch)return;
        files=result.files;loading=!result.complete;received=result.received;
        render();
      }
      if(turn===epoch&&(queue||loading))timer=setTimeout(()=>update(turn),queue?3500:1900);
    }catch(error){
      if(turn===epoch){
        loading=false;render();note(error.message);
        if(queue)timer=setTimeout(()=>{note('');update(turn);},8000);
      }
    }
  }
  async function search(previous='',retry=true){
    if(previous||query.value.trim()!==spotifySource?.text)spotifySource=undefined;
    const turn=++epoch;
    clearTimeout(timer);note(''); files=[];id='';received=0;loading=true;view(false);
    $('slSubmit').disabled=true;
    try{
      const key=previous||(await api('search',{query:query.value.trim()})).id;
      if(turn!==epoch)return;
      id=key;
      status(turn).catch(()=>{});
      await update(turn);
    }catch(error){
      if(turn!==epoch)return;
      if(error.status===429&&retry){
        const text=query.value;
        note('Waiting for the next search slot…');
        timer=setTimeout(()=>{
          if(turn!==epoch)return;
          if(query.value===text)search('',false);
          else {loading=false;render();note('');}
        },6500);
      }else {loading=false;render();note(error.message);}
    }finally{if(turn===epoch)$('slSubmit').disabled=false;}
  }
  function change(showQueue){
    const turn=++epoch;
    clearTimeout(timer);note('');view(showQueue);$('slSubmit').disabled=false;
    if(!showQueue&&!id)loading=false;
    update(turn);
  }
  async function act(button,path,body){
    const turn=++epoch;
    clearTimeout(timer);button.disabled=true;note('');
    try{
      const result=await api(path,body);
      if(turn===epoch){
        change(true);
        if(result.matchSaved===false)note('Queued. Choose the Spotify match manually in Staging.');
      }
    }catch(error){
      if(turn===epoch){
        note(error.message);button.disabled=false;
        if(queue||loading)timer=setTimeout(()=>update(turn),3500);
      }
    }
  }
  function open(text='',uri){
    if(dialog.open)return;
    spotifySource=uri?{text:text.trim(),uri}:undefined;
    query.value=text;files=[];downloads=[];id='';loading=false;
    filter.value=defaults;sort.value='queue';
    $('slConnection').textContent='Checking server…';
    $('slConnection').classList.remove('online');
    dialog.showModal();
    if(text)search();
    else{change(false);query.focus();}
  }
  dialog.onclose=()=>{
    ++epoch;clearTimeout(timer);id='';files=[];downloads=[];query.value='';
    list.replaceChildren();recent.replaceChildren();note('');
    $('slSubmit').disabled=false;
  };
  $('slForm').onsubmit=e=>{e.preventDefault();search();};
  recent.onchange=()=>{if(recent.value){query.value=recent.selectedOptions[0].text;search(recent.value);}};
  filter.oninput=sort.onchange=()=>{limit=100;list.scrollTop=0;render();};
  filter.onkeydown=e=>{if(e.key==='Enter')e.preventDefault();};
  $('slReset').onclick=()=>{filter.value=defaults;sort.value='queue';filter.oninput();};
  $('slDownloads').onclick=()=>change(true);
  $('slResults').onclick=()=>change(false);
  $('slRefresh').onclick=()=>change(queue);
  $('slClose').onclick=()=>dialog.close();
  for(const key of ['slOpen','slFromSpotify']){$(key).hidden=false;$(key).onclick=()=>open();}
  if(location.hash==='#soulseek'){history.replaceState(null,'',location.pathname);open();}
  return {open};
}
