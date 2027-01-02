// Account login uses the original site's verifier. Teaching is never simulated.
(() => {
  'use strict';
  window.PAEG_EDGE = true;
  document.documentElement.dataset.classroom='live';
  const net = window.fetch.bind(window);
  let lesson=crypto.randomUUID();
  const json = (body, status)=>Response.json(body,{status});
  window.fetch = async (input,init={})=>{
    const url=new URL(input instanceof Request?input.url:input, location.href);
    if (url.origin!==location.origin) throw Error('只允许同源服务。');
    const path=url.pathname;
    if (path.startsWith('/api/')) {
      if (path==='/api/register' || path==='/api/login') {
        const data = JSON.parse(init.body || '{}');
        const name = String(data.identifier || '').trim().normalize('NFKC').toLowerCase();
        if (!/^[\p{L}\d_@.+-]{3,80}$/u.test(name)) return json({error:'化名应为 3 至 80 位，可用中英文、数字及 ._@+-'},400);
        if (!data.password || data.password.length<8 || data.password.length>128)
          return json({error:'请使用 8 至 128 位的专用测试密码。'},400);
        // The derived value is password-equivalent. Never persist it or log it.
        const encode = s => new TextEncoder().encode(s);
        const key = await crypto.subtle.importKey('raw', encode(data.password), 'PBKDF2', false, ['deriveBits']);
        const bits = await crypto.subtle.deriveBits({name:'PBKDF2',hash:'SHA-256', iterations:600000,
          salt:encode('paeg-accounts-v1\\0'+location.origin+'\\0'+name)},key,256);
        const verifier = Array.from(new Uint8Array(bits), b => b.toString(16).padStart(2,'0')).join('');
        init = {...init, body:JSON.stringify({identifier:name,nickname:data.nickname,verifier})};
      }
      if ((path.startsWith('/api/teach') || path==='/api/affection') && typeof init.body==='string') {
        init={...init,body:JSON.stringify({...JSON.parse(init.body),lesson:window.LessonShelf?.lesson || lesson})};
      }
      return net(input,{...init,credentials:'same-origin',cache:'no-store',redirect:'error'});
    }
    return net(input,init);
  };
  let epoch=0, active='', seq=0, citations;
  const intents={explain:'知识讲解',plan:'学习规划',language:'语言练习',review:'复习诊断',
    feedback:'作答反馈',clarify:'澄清条件',support:'倾听支持',pause:'暂停'};
  const layers={dialogue:'对话衔接',intent:'学习意图',teaching_language:'教学语言规范',current_request:'本轮要求',continuity:'跨会话摘要',feedback:'根据上一轮回答调整',
    preferences:'个人偏好',approved:'已审核的教学策略',response_check:'输出格式检查'};
  // 只显示本地表述，不展示模型的判断原文、历史对话或复盘数据。
  const signals={
    unknown:'仅凭这次发言，还看不出你的思路',
    assent:'你表示听懂了，还没有说明理由',
    attempt:'你已经给出了自己的尝试',
    reason:'你说明了自己的理由',
    revision:'你调整了原来的想法',
    transfer:'你尝试把先前的思路用于新情境',
    stuck:'你提到还有一处不清楚',
    pause:'你希望先停一下'
  };
  const actions={
    normal:'按你当前的需求回应',
    probe:'只问一个问题，听听你的想法',
    bridge:'先补充理解这一步所需的知识',
    release:'减少提示，把下一步留给你',
    wait:'暂停讲解，等你准备好再继续',
    clarify:'先确认你想解决的问题'
  };
  function explainDecision(meta, decision) {
    const {signal,move,previous,reflection}=decision||{};
    if (typeof signal!=='string' || !Object.hasOwn(signals,signal) ||
        typeof move!=='string' || !Object.hasOwn(actions,move)) return;
    if (move==='normal' && signal==='unknown') return;
    const paragraph=document.createElement('p');
    let basis=signals[signal], action=actions[move];
    if (['bridge','probe'].includes(previous)) {
      if (signal==='stuck' && move==='bridge' && reflection==='retry_with_example') {
        basis='上一次提示后，你仍有疑问';
        action='换一种方式解释关键的一步';
      } else if (move==='release' && signal==='reason' && reflection==='reduce_support') {
        basis='经过上一次提示，你说明了自己的理由';
      }
    }
    paragraph.textContent=basis+'。这一次，我会'+action+'。这些线索只用于调整讲法，不能据此判断你是否已经掌握。';
    meta.append(paragraph);
  }
  async function excerpt(item,ref) {
    if (!/^K[0-9a-f]{20}$/.test(item.id)) return;
    try {
      citations ||= await (await window.fetch('/references.json',{cache:'no-cache'})).json();
      const text=citations[item.id];
      if (typeof text==='string' && ref.isConnected) {
        const quote=document.createElement('blockquote');
        quote.textContent=text;
        ref.after(quote);
      }
    } catch { /* The exact locator remains available if the release index is offline. */ }
  }
  const id = k=>document.getElementById(k);
  let snapshot=null, writing=false, refreshPending=false;
  const switches=()=>[id('study-toggle'),id('study-consent')];
  const book=()=>id('study-book');
  const editing=()=>id('study-list').querySelector('textarea');
  function controls(){
    for(const input of switches()){
      input.checked=!!snapshot?.enabled;
      input.disabled=!snapshot || writing || !!editing();
    }
    for(const control of book().querySelectorAll('.study-actions button,#study-clear,#study-find,textarea'))
      control.disabled=writing || (!!editing() && !control.closest('.editing'));
  }
  function render(info) {
    snapshot=info;
    const notes=info?.enabled ? info.notes : [];
    if (typeof ReadingRoom!=='undefined') ReadingRoom.hasNotes?.(notes.length>0);
    const find=id('study-find'),list=id('study-list');
    id('study-state').textContent=!info?'等待读取':info.enabled?'已开启 · '+notes.length+' 条':'未开启';
    id('study-clear').hidden=find.hidden=!notes.length;
    if(!notes.length) find.value='';
    const query=find.value.trim().toLocaleLowerCase();
    list.replaceChildren();
    let count=0;
    for(const record of notes) {
      const subject=SUBJECT_LABELS[record.subject] || '综合学习';
      if(query && !(subject+' '+record.note).toLocaleLowerCase().includes(query)) continue;
      count++;
      const row=document.createElement('article'), heading=document.createElement('header');
      const date=document.createElement('time');
      date.textContent=new Date(record.at*1000).toLocaleDateString('zh-CN');
      heading.append(subject,date);
      const item=document.createElement('p');
      item.textContent=record.note;
      const actions=document.createElement('div');
      actions.className='study-actions';
      const edit=document.createElement('button'), remove=document.createElement('button');
      edit.type=remove.type='button';
      edit.textContent='更正';remove.textContent='删除此条';
      actions.append(edit,remove);row.append(heading,item,actions);list.append(row);
      const identity={noteId:record.id,at:record.at,before:record.note};
      const field=document.createElement('textarea');
      field.setAttribute('aria-label','更正这条学习摘要，最多 180 字');
      field.maxLength=180;field.rows=4;
      const notice=id('study-notice');
      edit.onclick=()=>{
        notice.textContent='';
        if (!field.isConnected) {
          field.value=record.note;
          row.classList.add('editing');
          item.after(field);item.hidden=true;edit.textContent='保存';remove.textContent='取消';
          controls();field.focus();return;
        }
        if (!field.value.trim()) {notice.textContent='请填写更正后的内容。';field.focus();return;}
        study('PATCH',{...identity,after:field.value});
      };
      remove.onclick=()=>{
        if (field.isConnected) {
          field.remove();item.hidden=false;edit.textContent='更正';remove.textContent='删除此条';
          row.classList.remove('editing');notice.textContent='';controls();edit.focus();
          if(refreshPending) study();
          return;
        }
        if(confirm('删除这一条摘要？其他记录会保留。')) study('PATCH',{...identity,after:null,confirm:true});
      };
    }
    id('study-total').textContent='我的摘要'+(notes.length?' · '+(query ? count+' / ' : '')+notes.length:'');
    if(!count) list.textContent=!info?'正在读取学习摘要。':!info.enabled?'当前未开启跨会话摘要。':
      query?'没有找到相关记录，请更换关键词。':'完成教学对话后，你可以在这里查看和更正摘要。';
    controls();
  }
  async function study(method='GET',payload) {
    if (!active) return;
    if (method==='GET' && (writing || editing())) {refreshPending=true;return;}
    if (writing) return;
    const key=epoch,op=++seq;
    refreshPending=false;
    writing=method!=='GET';
    const notice=id('study-notice');
    notice.textContent='';controls();
    try {
      const r=await window.fetch('/api/study',{method,headers:{'Content-Type':'application/json'},
        body:payload?JSON.stringify({...payload,learner_id:active}):undefined});
      const info=await r.json();
      if(!r.ok || typeof info.enabled!=='boolean' || !Array.isArray(info.notes)) throw Error(info.error||'');
      if (key!==epoch || op!==seq) return;
      if (!writing && editing()) {refreshPending=true;return;}
      render(info);
      if(writing) notice.textContent=method==='PATCH'?(payload.after===null?'已删除这条摘要。':'已保存更正。'):
        method==='DELETE'?'已清空记录，仍会保存新的摘要。':info.enabled?'已开启跨会话摘要。':'已关闭并清空摘要。';
    } catch (err) {
      if(key===epoch && op===seq) {
        if(!snapshot) id('study-list').textContent='';
        id('study-state').textContent='请重新核对';
        notice.textContent=method==='PATCH' && err.message ? err.message : '未能确认摘要状态，请重新打开管理面板。';
        if(!book().open) ReadingRoom.profileMessage(notice.textContent,true);
      }
    } finally {
      if(key===epoch&&op===seq) {
        writing=false;controls();
        if(refreshPending && !editing()) study();
      }
    }
  }
  function clearStudy(){
    epoch++;active='';writing=refreshPending=false;
    book().close();id('study-notice').textContent='';render(null);
  }
  function receiptNotes(result, social) {
    const countNotes=Number.isInteger(result.memory_count)&&result.memory_count>=1&&result.memory_count<=3;
    const details=[];
    if (social) {
      if (result.profile_used) details.push('参考了你的学习偏好。');
      if (result.memory_used) details.push(countNotes?'参考了 '+result.memory_count+' 条学习摘要。':'参考了学习摘要。');
    } else {
      details.push(result.profile_used?'模型收到了画像信息或据此选用的教学要求。':'本轮未提供画像偏好。',
        result.memory_used?(countNotes?'已向模型提供 '+result.memory_count+' 条学习摘要。':'已向模型提供学习摘要。'):'本轮未提供跨会话摘要。');
    }
    const topic={resume:'已回到本次课堂中先前的问题。',recall:'本轮根据学习摘要续接先前的话题。',
      clarify:'有多个可能的话题，尚未选用旧记录。',isolated:'本轮只参考了你这次提供的信息。'};
    if (!social && Object.hasOwn(topic,result.topic_route)) details.unshift(topic[result.topic_route]);
    if (result.image_used===true) details.push('本轮回答与复核参考了图片。继续讨论具体标注时，请重新附图或写出相关条件。');
    if (result.memory_saved===false) details.push(social?'本轮对话未保存学习摘要。':'本次摘要未保存。');
    if (result.memory_saved===true) { details.push('已保存本次摘要。'); study(); }
    else if (result.memory_saved!==false && (!social || result.memory_used)) details.push('本轮没有保存摘要的回执。');
    if (Array.isArray(result.warnings) && result.warnings.length) {
      const tasks={prior_feedback:'前次作答分析',evaluator:'本轮评价',adapter:'教学调整',
        reflection:'课后反思',history:'本轮对话记录',sources:'依据核对',summary:'学习摘要'};
      const missing=[...new Set(result.warnings.map(k=>Object.hasOwn(tasks,k)?tasks[k]:'辅助处理'))];
      details.push(missing.join('、')+'未完成。');
    }
    return details;
  }
  window.PaegPractice={
    clear:clearStudy,
    profile(uid,p) {
      if(active!==uid) clearStudy();
      active=uid;
      if(p.grade_level && id('grade-select').querySelector('option[value="'+CSS.escape(p.grade_level)+'"]'))
        id('grade-select').value=p.grade_level;
      refreshSubjectOptions();
      study();
    },
    update(){},
    recover(uid) {
      if (uid && uid===active) study();
    },
    finish(result,bubble) {
      if(!bubble || !bubble.isConnected) return;
      if (ReadingRoom.isConversation(result)) {
        // 只用本次回执判断。回复到达前，学生可能已切换其他模式。
        const notes=receiptNotes(result, true);
        if (notes.length) {
          const message=document.createElement('div');
          message.className='conversation-note';
          message.setAttribute('role','status');
          if (result.warnings?.length) message.dataset.warning='';
          message.textContent=notes.join('');
          bubble.append(message);
        }
        return;
      }
      if (!result.model) return;
      const meta=document.createElement('details'),title=document.createElement('summary');
      meta.className='study-sources';
      title.textContent='本轮教学依据 · '+result.model;
      meta.append(title);
      meta.addEventListener('toggle',()=>{
        if (meta.open) meta.scrollIntoView({block:'nearest'});
      });
      const intent=intents[result.learning_intent];
      if (typeof intent==='string') {
        const task=document.createElement('p');
        task.textContent='本轮任务为'+intent+'。';
        meta.append(task);
      }
      const grounds = {
        self_report:'你表示已经听懂了。是否能够独立解释，还要看你自己的思路。',
        reproduction:'这段表述与先前的示范相近。仅凭复述，我还无法判断你能否独立运用这个方法。',
        conflict:'我需要分别核对你给出的结论和理由。你可以指出我理解有误的地方。',
        reasoned:'我只核对你在这一步给出的理由，其他情形还需要分别判断。',
        transfer_candidate:'你尝试在新的情境中运用先前的思路。我会核对条件的变化是否影响原来的判断。'
      };
      const finding=result.educator?.judgment;
      if (typeof finding==='string' && Object.hasOwn(grounds,finding) &&
          result.teaching_decision?.move==='normal') {
        const paragraph=document.createElement('p');
        paragraph.textContent=grounds[finding];
        meta.append(paragraph);
      } else explainDecision(meta,result.teaching_decision);
      const control=result.language_control;
      if (control?.checked===true) {
        const language=document.createElement('p');
        language.textContent=control.revised===true ? '已校阅并修订教学用语。' : '已校阅教学用语。';
        if (control.protected===true) language.textContent+='校阅时已保护外语、引文或公式。';
        meta.append(language);
      }
      const moves={hint:'只给一条提示，留出独立推导的机会',one_change:'一次只修改一处，留给你自己重说',
        sketch:'结合图上的位置和方向，分步说明',step:'每次先解决一个问题'};
      if((!result.teaching_decision || result.teaching_decision.move==='normal') &&
         Object.hasOwn(moves,result.scaffold)) {
        const strategy=document.createElement('p');
        strategy.textContent='本轮按画像选择的讲法是'+moves[result.scaffold]+'。你可以直接说“这次请完整讲解”。';
        meta.append(strategy);
      }
      const details=receiptNotes(result, false);
      const p=document.createElement('p');
      p.textContent=details.join('');meta.append(p);
      const activeLayers=(result.prompt_layers||[]).map(name=>layers[name]).filter(Boolean);
      if (activeLayers.length) {
        const span=document.createElement('p');
        span.textContent='本轮采用了'+activeLayers.join('、')+'。';
        meta.append(span);
      }
      if (result.inference_calls) {
        const count=document.createElement('p');
        count.textContent='本轮模型调用 '+result.inference_calls+' 次。过程记录不代表学习成绩。';
        meta.append(count);
      }
      for(const r of result.sources||[]) {
        const ref=document.createElement('p');
        ref.textContent=r.title+' · '+r.locator;meta.append(ref);
        meta.addEventListener('toggle',()=>{ if (meta.open) excerpt(r,ref); },{once:true});
      }
      if (!result.sources?.length) meta.append('本轮没有可定位的本地知识条目，请核实模型生成的结论。');
      (bubble.querySelector('.msg-bubble')||bubble).append(meta);
    }
  };
  addEventListener('DOMContentLoaded',()=>{
    id('new-lesson').onclick=()=>{
      if (window.LessonShelf) return window.LessonShelf.create();
      if (window._genAbort) {alert('请等待本轮回答完成，或先停止生成。');return;}
      if ((id('question-input').value.trim() || id('chat-window').querySelector('.msg')) && !confirm('开始新会话后，将清空当前页面的对话。只会保留已保存的画像和你同意保存的学习摘要。')) return;
      lesson=crypto.randomUUID();
      ReadingRoom.resetChat();
      if (document.documentElement.dataset.mode!=='teach')
        document.querySelector('.mode-btn[data-mode="teach"]').click();
      id('question-input').value='';
      id('question-input').dispatchEvent(new Event('input'));
      id('question-input').focus();
    };
    id('study-manage').onclick=()=>{
      book().showModal();study();
    };
    id('study-close').onclick=()=>book().close();
    book().onclose=()=>{
      id('study-find').value='';
      render(snapshot);
      if(refreshPending) study();
    };
    id('study-find').oninput=()=>render(snapshot);
    for (const input of switches()) input.onchange=()=>{
      const enabled=input.checked;
      if(!enabled && !confirm('关闭后将清除所有跨会话学习摘要。确认关闭吗？')) {
        controls();return;
      }
      study('PUT',{enabled});
    };
    id('study-clear').onclick=()=>{
      if(confirm('清空已有学习摘要？以后仍会保存新的摘要。')) study('DELETE',{confirm:true});
    };
    id('interactive').checked=false;
    subjectHint();
  });
})();
