/* The live classroom keeps a local reading copy, never a model input.
   Each login has an opaque namespace unrelated to the account or session cookie. */
if (window.PAEG_EDGE) window.LessonShelf = (() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const panel = $('lesson-shelf'), list = $('shelf-items'), find = $('shelf-find');
  const editor = $('shelf-editor'), keep = $('shelf-keep'), label = $('shelf-name');
  const notice = $('shelf-notice'), box = $('question-input');
  const limit = 40, maxAge = 7*86400000, key = 'paeg.current-lesson';
  const blank = () => ({id:crypto.randomUUID(), name:'', turns:[], at:Date.now()});
  let owner = '', current = blank(), rows = [], generation = 0, loading = false;
  let failed = null, editing = null, available = true, saving = true, connection;
  let channel, pendingSend;
  addEventListener('pageshow', e=>{if(e.persisted) location.reload();});
  try { channel = new BroadcastChannel('paeg-shelf-v1'); } catch {}
  const node = (tag, value, cls) => {
    const n = document.createElement(tag);
    n.textContent = value;
    if (cls) n.className = cls;
    return n;
  };
  // Live bundles use the account repository exclusively. Older standalone
  // fixtures retain the login-scoped local implementation.
  if (window.PAEG_ACCOUNT_HISTORY) return window.createAccountShelf({
    $,node,blank,replay,interruption,panel,list,find,editor,keep,label,notice,box,channel
  });
  function store() {
    if (!connection) connection = new Promise((resolve,reject) => {
      const request = indexedDB.open('paeg-classroom-v1',1);
      const timer = setTimeout(()=>reject(Error('storage')),3000);
      request.onupgradeneeded = () => {
        const db = request.result;
        const lessons = db.createObjectStore('lessons',{keyPath:['owner','id']});
        lessons.createIndex('owner','owner');
        lessons.createIndex('expires','expires');
      };
      request.onsuccess = () => {clearTimeout(timer);resolve(request.result);};
      request.onerror = request.onblocked = () => reject(Error('storage'));
    });
    return connection;
  }
  function transaction(db, run) {
    return new Promise((resolve,reject) => {
      const tx = db.transaction('lessons','readwrite');
      const result = run(tx.objectStore('lessons'));
      tx.oncomplete = () => resolve(result?.result);
      tx.onabort = tx.onerror = () => reject(Error('storage'));
    });
  }
  function position(value) {
    try {
      if (value === null) sessionStorage.removeItem(key);
      else if (value) sessionStorage.setItem(key,value);
      return sessionStorage.getItem(key);
    } catch { return null; }
  }
  // Remove by namespace, including sessions created in other tabs.
  function drop(table, who, disable=false) {
    const request = table.index('owner').openKeyCursor(IDBKeyRange.only(who));
    request.onsuccess = () => {
      const cursor = request.result;
      if (cursor) { table.delete(cursor.primaryKey); cursor.continue(); }
      else if (disable) table.put({owner:who,id:'off',expires:Date.now()+maxAge});
    };
  }
  function save(row, remove = []) {
    if (!saving || !available || !owner) return;
    const stamp = generation, who = owner;
    const copy = row && {...row,owner:who,expires:Date.now()+maxAge,turns:row.turns.map(t=>({...t}))};
    return store().then(db => {
      if (stamp!==generation || !saving) return;
      return transaction(db, table => {
        remove.forEach(id => table.delete([who,id]));
        if (copy) table.put(copy);
      });
    }).catch(() => {
      if (stamp===generation) { available=false; draw(); }
    });
  }
  function title(row) {
    return row.name || row.turns[0].q.replace(/\s+/g,' ').slice(0,52);
  }
  function explain() {
    return !available ? '浏览器存储不可用，刷新前请复制重要内容。' :
      loading ? '正在恢复本机记录…' : !saving ? '仅在当前页面显示，刷新后清除。' : '仅存本机，退出登录时清除';
  }
  function draw() {
    panel.hidden = !owner;
    list.replaceChildren();
    notice.textContent = owner ? explain() : '';
    if (!owner) return;
    const query = find.value.trim().toLocaleLowerCase();
    for (const row of rows) {
      const text = title(row);
      const match = s => s.toLocaleLowerCase().includes(query);
      const hit = query ? row.turns.find(t=>match(t.q) || match(t.a||'')) : null;
      if (query && !match(text) && !hit) continue;
      const li = node('li',''), go = node('button','','shelf-go');
      const date = new Date(row.at), today = new Date();
      const day = date.toDateString()===today.toDateString() ?
        date.toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit',hour12:false}) :
        (date.getMonth()+1)+'月'+date.getDate()+'日';
      const last = row.turns.at(-1);
      go.title = text;
      if (row.id===current.id) go.setAttribute('aria-current','true');
      go.append(node('span',text), node('small',day+'　'+row.turns.length+' 轮'+(!last.a?'　待继续':'')));
      if (hit && !match(text)) {
        const body=match(hit.q)?hit.q:hit.a;
        const offset=Math.max(0,body.toLocaleLowerCase().indexOf(query)-6);
        go.insertBefore(node('span',(offset?'…':'')+body.slice(offset,offset+42),'shelf-excerpt'),go.lastChild);
      }
      go.onclick = () => openRow(row,hit);
      const more = node('button','…','shelf-more');
      more.setAttribute('aria-label','管理会话 '+text);
      more.setAttribute('aria-haspopup','dialog');
      more.onclick = () => edit(row);
      li.append(go,more);
      list.append(li);
    }
    if (query && !list.childElementCount) list.append(node('li','没有找到相关对话。'));
    $('shelf-search').disabled = !rows.length && !query;
  }
  function commit(notify=true) {
    current.at = Date.now();
    if (!current.name && current.turns.length>100) current.name=title(current);
    current.turns = current.turns.slice(-100);
    rows = [current,...rows.filter(x=>x.id!==current.id)];
    const expired = rows.splice(limit).map(x=>x.id);
    position(current.id);
    draw();
    const id=current.id, who=owner;
    return save(current,expired)?.then(()=>{
      if (notify && who===owner && available && saving) channel?.postMessage({owner,action:'changed',id,expired});
    });
  }
  function resetSearch() {
    find.value='';find.hidden=true;
    $('shelf-search').setAttribute('aria-expanded','false');
  }
  function interruption(turn,message) {
    const note=node('div','','shelf-interrupted');
    note.setAttribute('role','status');
    const restore=node('button','重新编辑');
    restore.onclick=()=>{
      if (box.value.trim() && box.value.trim()!==turn.q && !confirm('用这道问题替换输入框中尚未发送的文字？')) return;
      box.value=turn.q;
      box.dispatchEvent(new Event('input')); box.focus();
    };
    note.append(node('span', message),restore);
    chatWin.append(note);
    chatWin.scrollTop=chatWin.scrollHeight;
    return note;
  }
  function replay(row,hit) {
    // Restore explicit controls only. Reading a lesson must not update the profile.
    const last=row.turns.at(-1);
    const grade=$('grade-select');
    if ([...grade.options].some(o=>o.value===last.grade)) grade.value=last.grade;
    refreshSubjectOptions();
    subjectSelect.value=last.choice||'';
    STATE.subject=subjectSelect.value;
    refreshSubfields();
    subjectHint();
    let target;failed=null;
    for (const turn of row.turns) {
      const question=addMsg('user',turn.q);
      if (hit===turn) target=question;
      STATE.lastConcept=turn.q;
      if (turn.a) {
        const answer=addMsg('paeg',turn.a);
        if (!turn.social) ReadingRoom.enableTransfer(answer,
          {learner_id:STATE.learnerId,subject:turn.subject,grade_level:turn.grade},
          {subject_detected:turn.subject, learning_intent:turn.intent});
        if (turn.receipt?.length) {
          const detail=node('details','','study-sources');
          detail.append(node('summary','当时的教学依据'));
          for (const line of turn.receipt) detail.append(node('p',line));
          answer.querySelector('.msg-bubble').append(detail);
        }
      } else {
        const note=interruption(turn,'上次没有收到完整答复。');
        if (turn===row.turns.at(-1)) failed={turn,note};
      }
    }
    window.ComposerHistory?.restore?.(row.turns.map(t=>t.q));
    if (target) target.scrollIntoView({block:'start'});
    else chatWin.scrollTop=chatWin.scrollHeight;
    const result=failed;
    if (window.PAEG_ACCOUNT_HISTORY) failed=null;
    return result;
  }
  function ready() {
    if (window._genAbort || loading) { alert('请等待本轮结束，或先停止生成。'); return false; }
    if ((box.value.trim() || !$('image-review').hidden) && !confirm('切换会话会放弃尚未发送的文字或图片。确定继续吗？')) return false;
    return true;
  }
  function openRow(row,hit) {
    if (row.id===current.id) {
      $('rr-side').close();
      const target=hit && [...chatWin.querySelectorAll('.msg.user')].find(n=>n._rawText===hit.q);
      if (target) target.scrollIntoView({block:'start'});
      else chatWin.scrollTop=chatWin.scrollHeight;
      return;
    }
    if (!ready()) return;
    ReadingRoom.resetChat();
    const mode=row.turns.at(-1)?.mode==='chat'?'chat':'teach';
    if (currentMode!==mode) $('rr-mode-'+mode).click();
    failed=null;current=row;
    position(row.id);
    resetSearch();draw();
    if (row.turns.length) replay(row,hit);
    else box.focus();
  }
  async function session(who,account,scoped) {
    const prev=owner, stamp=++generation;
    owner=who; current=blank(); rows=[]; failed=editing=null;
    label.value='';editor.close();resetSearch();
    pendingSend=null;saving=true;available=scoped;loading=Boolean(who && scoped);
    draw();
    if (prev && prev!==who) {
      position(null);
      channel?.postMessage({owner:prev,action:'exit'});
      store().then(db=>transaction(db,t=>drop(t,prev))).catch(()=>{});
    }
    if (!who) { if (account==='guest') position(null); return; }
    if (!scoped) return;
    panel.setAttribute('aria-busy','true');
    try {
      const db=await store();
      if(stamp!==generation) return;
      const entries=await transaction(db,t=>{
        const old=t.index('expires').openKeyCursor(IDBKeyRange.upperBound(Date.now()));
        old.onsuccess=()=>{const c=old.result;if(c){t.delete(c.primaryKey);c.continue();}};
        return t.index('owner').getAll(who);
      });
      if(stamp!==generation) return;
      saving=!entries.some(r=>r.id==='off' && r.expires>Date.now());
      rows=saving?entries.filter(r=>r.expires>Date.now() && r.id!=='off' && r.turns?.length &&
        r.turns.every(t=>typeof t.q==='string' && typeof t.a==='string'))
        .sort((a,b)=>b.at-a.at).slice(0,limit):[];
      const pointer=position();
      const row=pointer ? rows.find(x=>x.id===pointer) :
        performance.getEntriesByType('navigation')[0]?.type==='reload' ? rows[0] : null;
      if(row && !box.value && !window._genAbort && !chatWin.querySelector('.msg')) {
        current=row;
        if(row.turns.at(-1).mode==='chat') $('rr-mode-chat').click();
        replay(row);
      }
      position(current.id);
    } catch { if(stamp===generation) available=false; }
    finally {
      if(stamp===generation) {
        loading=false;panel.removeAttribute('aria-busy');draw();
        const send=pendingSend;
        pendingSend=null;
        if (send && send.text===box.value && send.mode===currentMode) $('ask-btn').click();
      }
    }
  }
  function retry(q,mode) {
    if (!failed || failed.note!==chatWin.lastElementChild || failed.turn.q!==q || failed.turn.mode!==mode) return false;
    failed.note.remove();
    current.turns.pop();
    failed=null;
    return true;
  }
  function begin(q,mode,image) {
    if (!owner || image || !['teach','chat'].includes(mode) || loading) return;
    if (window.PAEG_NO_STORAGE?.test(q)) {
      notice.textContent='依照本轮要求，这次问答不写入历史会话。';
      return;
    }
    const turn={q,a:'',mode,choice:subjectSelect.value,grade:$('grade-select').value}, stamp=generation, row=current;
    failed=null;
    row.turns.push(turn);
    commit(false); // Save the student's words even when no answer reaches the browser.
    const active=()=>stamp===generation && current===row && row.turns.at(-1)===turn;
    return {
      complete(text,result,bubble,context) {
        if (!active()) return;
        Object.assign(turn,{a:text,subject:result.subject_detected||context.subject,
          grade:context.grade_level, intent:result.learning_intent,social:ReadingRoom.isConversation(result),
          receipt:[...bubble.querySelectorAll('.study-sources p,.conversation-note')].map(n=>n.textContent)});
        return commit();
      },
      fail(reason) {
        if (!active()) return;
        const message=reason.includes('证据复核') ?
          '这份答复未通过核对，未显示草稿。你的问题仍在，可以补充条件或重新提问。' : reason;
        failed={turn,note:interruption(turn,message)};
        commit();
      }
    };
  }
  function edit(row) {
    if (loading || window._genAbort) return alert('请先等待本轮结束。');
    editing=row;
    $('shelf-title').textContent=row?'管理会话':'管理历史会话';
    $('shelf-name-wrap').hidden=!row;
    $('shelf-policy').hidden=!!row;
    $('shelf-delete').textContent=row?'删除会话':'清空全部会话';
    label.value=row?title(row):'';
    keep.checked=saving;
    editor.showModal();
    if(row) label.select();
  }
  async function clearAll(enabled) {
    const who=owner;
    try {
      const db=await store();
      await transaction(db,t=>drop(t,who,!enabled));
    } catch {available=false;alert('浏览器未能确认清除。请在浏览器设置中清除此网站的数据。');}
    if (who!==owner) return;
    channel?.postMessage({owner,action:'clear',enabled});
    resetAll(enabled);
  }
  function resetAll(enabled) {
    saving=enabled; current=blank();failed=null;rows=[];
    position(current.id);resetSearch();ReadingRoom.resetChat();draw();
  }
  $('shelf-search').onclick=()=>{
    find.hidden=!find.hidden;
    $('shelf-search').setAttribute('aria-expanded', String(!find.hidden));
    if (find.hidden) {find.value='';draw();} else find.focus();
  };
  find.oninput=draw;
  $('shelf-settings').onclick=()=>edit(null);
  $('shelf-form').onsubmit=async e=>{
    e.preventDefault();
    if (editing) {
      editing.name=label.value.trim();
      await save(editing);draw();
    } else if (saving!==keep.checked) {
      if (!keep.checked && !confirm('关闭保存会清除此浏览器中的课堂记录和当前对话。继续吗？')) return;
      if (!keep.checked) await clearAll(false);
      else {
        if (rows.length && !confirm('重新开启后将从新会话开始保存，当前页面的临时记录会清除。继续吗？')) return;
        await clearAll(true);
      }
    }
    editor.close();
  };
  $('shelf-delete').onclick=async()=>{
    if (!confirm(editing?'删除这次会话？学习摘要仍会保留。':'清空此浏览器中的所有课堂对话？学习摘要仍会保留。')) return;
    if (!editing) await clearAll(saving);
    else {
      const id=editing.id;
      rows=rows.filter(r=>r.id!==id);
      await save(null,[id]);
      if (current.id===id) {
        current=blank();failed=null;position(current.id);ReadingRoom.resetChat();
      }
      resetSearch();draw();
      channel?.postMessage({owner,action:'delete',id});
    }
    editor.close();
  };
  if(channel) channel.onmessage=({data})=>{
    if(!owner || owner!==data?.owner) return;
    if(data.action==='changed' && saving && available) {
      const stamp=generation;
      store().then(db=>transaction(db,t=>t.get([data.owner,data.id]))).then(row=>{
        if(!row || stamp!==generation || !saving) return;
        rows=rows.filter(r=>r.id!==row.id && !data.expired.includes(r.id));
        if(current.id===row.id && !window._genAbort && !box.value && $('image-review').hidden && !editor.open
            && !chatWin.querySelector('.shelf-interrupted') && currentMode==='teach'
            && chatWin.querySelectorAll('.msg.user').length===current.turns.length) {
          // Synchronize a clean tab, without sending a second request.
          const top=chatWin.scrollTop;
          ReadingRoom.resetChat();
          current=row;failed=null;replay(row);
          chatWin.scrollTop=top;
        } else if(current.id===row.id && !window._genAbort) {
          // A different tab continued this lesson. Preserve the visible reading
          // position and fork on the next send instead of overwriting its work.
          current.id=crypto.randomUUID();
          position(row.id);
        }
        rows=[row,...rows].sort((a,b)=>b.at-a.at).slice(0,limit);draw();
      }).catch(()=>{});
    }
    if(data.action==='exit') {ReadingRoom.setSession({accounts:true,learner_session:'web_guest'});return;}
    if(data.action==='clear') {editor.close();resetAll(data.enabled);}
    if(data.action==='delete') {
      editor.close();rows=rows.filter(r=>r.id!==data.id);
      if(current.id===data.id){current=blank();failed=null;position(current.id);ReadingRoom.resetChat();}
      draw();
    }
  };
  return {get lesson(){return current.id;}, get loading(){return loading;},
    whenReady(){pendingSend={text:box.value,mode:currentMode};},
    matches:who=>!who || who===owner,
    session, begin, retry, create(){openRow(blank());}};
})();
