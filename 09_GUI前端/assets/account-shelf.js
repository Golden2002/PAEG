'use strict';
/* Only conversation IDs are kept in sessionStorage. The worker owns the transcript.
   Selecting or synchronizing a conversation never calls the inference API. */
window.createAccountShelf = function({$,node,blank,replay,interruption,panel,list,find,editor,keep,label,notice,box,channel}) {
  let owner='', learner='', epoch='', rows=[], active=blank(), editing=null, failed=null;
  let login=0, request=0, loading=false, archived=false, enabled=true, timer, pending, stale=false;
  const pin=$('shelf-pin'), archive=$('shelf-archive'), sync=$('shelf-sync'), error=$('shelf-error');
  const pointer='paeg.account-classroom';
  function position(value) {
    try {
      if(value===null) sessionStorage.removeItem(pointer);
      if(value) sessionStorage.setItem(pointer,value);
      return sessionStorage.getItem(pointer);
    } catch {return null;}
  }
  const say=message=>{notice.textContent=message;};
  const explain=()=>!epoch?'暂时无法同步，请稍后重试。':!enabled?'已暂停保存新对话':stale?
    '会话已更新。请先同步，再继续提问。':'随账号保存，退出后保留';
  const announce=()=>channel?.postMessage({owner,action:'reload'});
  function busy(value) {
    loading=value;
    if(value) panel.setAttribute('aria-busy','true');
    else {
      panel.removeAttribute('aria-busy');
      const send=pending;
      pending=null;
      if(send && send.id===active.id && send.text===box.value && send.mode===currentMode) $('ask-btn').click();
    }
  }
  async function call(action,args={}) {
    const stamp=login;
    const res=await fetch('/api/history',{method:'POST',cache:'no-store',redirect:'error',
      headers:{'Content-Type':'application/json'},signal:AbortSignal.timeout(20000),
      body:JSON.stringify({action,learner_id:learner,epoch,...args})});
    const data=await res.json();
    if(stamp!==login) throw Error('会话身份已变更。');
    if(!res.ok||!data.ok) {
      if(res.status===401 || res.status===403) {
        ReadingRoom.setSession({accounts:true,learner_session:'web_guest'});
        throw Error('请重新登录。');
      }
      throw Error(data.error||'暂时无法同步。');
    }
    return data;
  }
  function clearSearch() {
    find.value='';find.hidden=true;clearTimeout(timer);
    $('shelf-search').setAttribute('aria-expanded','false');
  }
  function draw() {
    $('image-default-notice').textContent=owner && enabled && epoch?
      '文字课堂随账号保存。问题与相关资料将发送至模型服务，请勿填写敏感信息。':
      '问题与相关学习资料将发送至模型服务，请勿填写敏感信息。';
    panel.hidden=!owner;
    const offset=list.scrollTop;
    list.replaceChildren();
    if(!owner) {say('');return;}
    const query=find.value.trim();
    $('shelf-recent').setAttribute('aria-pressed',String(!query&&!archived));
    $('shelf-archived').setAttribute('aria-pressed',String(!query&&archived));
    const today=new Date();today.setHours(0,0,0,0);
    let last='';
    // A just-completed local turn must not move recent items above pinned ones.
    for(const row of [...rows].sort((a,b)=>Number(!!b.pinned)-Number(!!a.pinned)||b.at-a.at)) {
      if(!query && !!row.archived!==archived) continue;
      const at=new Date(row.at);
      const group=query?'搜索结果':row.pinned?'置顶':at>=today?'今天':row.at>=today-6*86400000?'近七天':'更早';
      if(group!==last) list.append(node('li',last=group,'shelf-section'));
      const li=node('li',''),go=node('button','','shelf-go');
      go.title=row.name;
      if(active.id===row.id) go.setAttribute('aria-current','true');
      const time=at>=today?at.toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit',hour12:false}):
        (at.getMonth()+1)+'月'+at.getDate()+'日';
      const state=row.busy*1000>Date.now()?'　正在回答':!row.complete?'　待继续':'';
      go.append(node('span',row.name),node('small',time+'　'+row.count+' 轮'+state+(query&&row.archived?'　已归档':'')));
      go.onclick=()=>open(row,query);
      const more=node('button','…','shelf-more');
      more.setAttribute('aria-label','管理会话 '+row.name);
      more.setAttribute('aria-haspopup','dialog');
      more.onclick=()=>edit(row);
      li.append(go,more);list.append(li);
    }
    if(!list.childElementCount && (query||archived)) list.append(node('li',query?'未找到相关会话。':'还没有归档会话。','shelf-empty'));
    list.scrollTop=offset;
    say(explain());
  }
  const draft=()=>!!box.value.trim() || !$('image-review').hidden;
  function switchable() {
    if(loading || window._genAbort) {say('请先等待本轮结束。');return false;}
    return !draft() || confirm('切换会话会放弃尚未发送的文字或图片。确定继续吗？');
  }
  function display(row,query='',restoreDraft=false) {
    const prior=restoreDraft?box.value:'';
    ReadingRoom.resetChat();
    const mode=row.turns.at(-1)?.mode==='chat'?'chat':'teach';
    if(currentMode!==mode) $('rr-mode-'+mode).click();
    active=row;position(row.id);failed=null;stale=false;
    if(row.turns.length) {
      const match=s=>s.toLowerCase().includes(query.toLowerCase());
      failed=replay(row,query&&row.turns.find(t=>match(t.q)||match(t.a||'')));
    }
    if(prior){box.value=prior;box.dispatchEvent(new Event('input'));}
    draw();
  }
  async function open(row,query='') {
    if(active.id===row.id && active.version===row.version && !stale && !query) {
      $('rr-side').close();chatWin.scrollTop=chatWin.scrollHeight;return;
    }
    if(!switchable()) return;
    const stamp=login, original=box.value;
    ++request;busy(true);
    try {
      const data=await call('read',{id:row.id});
      if(stamp!==login || box.value!==original || window._genAbort) return;
      archived=!!data.row.archived;clearSearch();display(data.row,query);
      refresh();
    } catch(e){if(stamp===login)say(e.message);}
    finally{if(stamp===login)busy(false);}
  }
  async function refresh(reason='passive') {
    if(!owner || (loading && reason!=='login') || editor.open || window._genAbort) return;
    const seq=++request, stamp=login, query=find.value.trim(), target=reason==='login'?position():active.id;
    const manual=reason==='manual';
    sync.classList.add('syncing');
    if(manual){busy(true);say('正在同步…');}
    try {
      const data=await call('list',{query});
      if(seq!==request||stamp!==login||query!==find.value.trim())return;
      const wasEnabled=enabled;
      epoch=data.epoch;enabled=!!data.enabled;rows=data.rows;
      const row=rows.find(r=>r.id===target);
      if(!query && !window._genAbort && !editor.open) {
        const lost=!row && active.version;
        const updated=row && (row.version!==active.version||stale);
        if(lost || (wasEnabled!==enabled && active.turns.length)) {
          display(blank(),'',true);
          say(lost?'这次会话已在其他设备删除。':'保存设置已更新。');
          return;
        }
        if(updated && (!draft() || (manual && $('image-review').hidden))) {
          const value=box.value, {row:next}=await call('read',{id:row.id});
          if(seq!==request||stamp!==login||window._genAbort||value!==box.value||editor.open||!$('image-review').hidden)return;
          archived=!!next.archived;
          display(next,'',manual);
        } else if(updated) stale=true;
      }
      draw();
      if(manual&&!stale)say(enabled?'已同步到当前账号':'已同步，保存仍处于暂停状态。');
    } catch(e) {
      if(seq===request && stamp===login) say('同步未完成，请检查网络后重新同步。');
    } finally {
      if(seq===request)sync.classList.remove('syncing');
      if(stamp===login && (manual||reason==='login'))busy(false);
    }
  }
  function session(who,account) {
    ++login;++request;clearTimeout(timer);
    if(owner && owner!==who) {
      channel?.postMessage({owner,action:'exit'});
      position(null);
    }
    owner=who;learner=STATE.learnerId;
    epoch='';enabled=true;stale=archived=false;rows=[];active=blank();
    editing=failed=pending=null;
    editor.close();label.value='';error.textContent='';clearSearch();
    busy(!!owner);draw();
    if(owner){say('正在读取账号历史…');refresh('login');}
    else if(account==='guest')position(null);
  }
  function begin(q,mode,image) {
    if(!owner||image||!['chat','teach'].includes(mode))return;
    if(window.PAEG_NO_STORAGE?.test(q)) {say('本轮不写入历史会话。');return;}
    ++request;sync.classList.remove('syncing');
    const row=active, stamp=login,turn={q,a:'',mode};
    const spec=enabled && epoch ? {epoch,base:row.version||''} : null;
    failed=null;row.turns.push(turn);
    position(row.id);
    const current=()=>row===active && stamp===login;
    const received=result=>{
      if(!current() || !spec)return;
      const ack=result.history;
      if(!ack?.version){stale=true;say('本轮未确认同步，请保留重要内容。');return;}
      row.version=ack.version;row.name=row.name||row.turns[0].q.slice(0,52);
      row.at=Date.now();row.count=row.turns.length;row.complete=ack.complete;row.busy=0;
      rows=[row,...rows.filter(r=>r.id!==row.id)];draw();announce();
      if(!row.archived && !row.pinned && !archived) list.scrollTop=0;
      if(!ack.complete&&result.status==='completed')say('本轮只保存了问题，请复制重要答复。');
    };
    return {
      spec,acknowledge:received,
      complete(answer,result) {
        if(!current())return;
        turn.a=answer;
        if(!spec)say(enabled?'同步不可用，本轮仅在当前页面显示。':'已暂停保存新对话');
      },
      fail(reason,status) {
        if(!current())return;
        if(status===409) {stale=true;say('请同步后再发送，输入框中的文字将保留。');}
        failed={turn,note:interruption(turn,reason.includes('证据复核')?
          '答复未通过核对。你可以补充条件或重新提问。':reason)};
      }
    };
  }
  function retry(q,mode) {
    if(!failed||failed.note!==chatWin.lastElementChild||failed.turn.q!==q||failed.turn.mode!==mode)return false;
    active.turns.pop();failed.note.remove();failed=null;return true;
  }
  function edit(row) {
    if(loading||window._genAbort)return say('请先等待本轮结束。');
    if(!epoch)return refresh('manual');
    editing=row;error.textContent='';
    $('shelf-title').textContent=row?'管理会话':'管理历史会话';
    $('shelf-name-wrap').hidden=$('shelf-options').hidden=!row;
    $('shelf-policy').hidden=!!row;
    $('shelf-delete').textContent=row?'删除会话':'清空全部会话';
    label.value=row?.name||'';keep.checked=enabled;
    pin.checked=!!row?.pinned;archive.checked=!!row?.archived;
    pin.disabled=archive.checked;
    editor.showModal();if(row)label.select();
  }
  async function change(action,args) {
    const stamp=login, target=editing;
    $('shelf-save').disabled=$('shelf-delete').disabled=true;
    try {
      const data=await call(action,args);
      if(stamp!==login)return;
      editor.close();clearSearch();
      if(action==='clear'||action==='policy'||(action==='delete'&&target.id===active.id)) {
        if(data.epoch)epoch=data.epoch;
        if(action==='policy')enabled=args.enabled;
        if(action==='clear')rows=[];
        display(blank(),'',true);
      }
      if(action==='edit')archived=args.archived;
      announce();await refresh('manual');
    } catch(e){if(stamp===login)error.textContent=e.message;}
    finally{$('shelf-save').disabled=$('shelf-delete').disabled=false;}
  }
  $('shelf-settings').onclick=()=>edit(null);
  archive.onchange=()=>{pin.disabled=archive.checked;if(archive.checked)pin.checked=false;};
  $('shelf-form').onsubmit=e=>{
    e.preventDefault();
    if(editing) return change('edit',{id:editing.id,version:editing.version,name:label.value.trim(),
      pinned:pin.checked,archived:archive.checked});
    if(enabled===keep.checked)return editor.close();
    if(!confirm('更改后将从新会话开始。已有的账号记录和学习摘要都会保留。'))return;
    change('policy',{enabled:keep.checked});
  };
  $('shelf-delete').onclick=()=>{
    if(!confirm((editing?'从所有设备删除这次会话？':'从所有设备清空账号历史？')+'学习摘要和个人画像将保留。'))return;
    if(editing)change('delete',{id:editing.id,version:editing.version,confirm:true});
    else change('clear',{confirm:true});
  };
  $('shelf-tabs').hidden=false;
  $('shelf-search').onclick=()=>{
    if(!find.hidden){clearSearch();refresh();return;}
    find.hidden=false;$('shelf-search').setAttribute('aria-expanded','true');find.focus();
  };
  find.oninput=()=>{list.scrollTop=0;clearTimeout(timer);timer=setTimeout(()=>refresh(),280);};
  find.onkeydown=e=>{if(e.key==='Escape'){e.preventDefault();clearSearch();refresh();}};
  $('shelf-recent').onclick=()=>{archived=false;clearSearch();refresh();};
  $('shelf-archived').onclick=()=>{archived=true;clearSearch();refresh();};
  sync.onclick=()=>refresh('manual');
  const policy=$('shelf-policy');
  policy.querySelector('p').textContent='登录后，课堂文字和闲聊随账号保存，其他设备可以继续阅读和提问。最多保存 100 个会话，每个会话最多 100 轮。暂停后仍可查阅已有记录。';
  policy.querySelector('label').lastChild.textContent=' 将新对话保存到账号';
  if(channel)channel.onmessage=({data})=>{
    if(!owner||data?.owner!==owner)return;
    if(data.action==='exit')ReadingRoom.setSession({accounts:true,learner_session:'web_guest'});
    else if(data.action==='reload')refresh();
  };
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh();});
  addEventListener('online',()=>refresh());
  setInterval(()=>{if(!document.hidden && owner)refresh();},45000);
  return {get lesson(){return active.id;},get loading(){return loading;},
    whenReady(){pending={id:active.id,text:box.value,mode:currentMode};},
    matches:who=>who===owner,session,begin,retry,
    create(){if(switchable()){clearSearch();archived=false;display(blank());box.focus();refresh();}}};
};
