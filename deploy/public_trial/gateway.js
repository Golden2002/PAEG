// Bundled into the account worker only for --live. Do not accept an origin,
// service identity, policy or classroom history from a browser.
const classroomOrigin = 'https://golden2002-emile-novis.ms.show';
const methods = new Set(['/api/diagram','/api/ocr','/api/teach','/api/teach/stream','/api/teach/quiz/next','/api/teach/quiz/answer',
  '/api/chat','/api/chat/stream','/api/answer','/api/method','/api/knowledge','/api/affection',
  '/api/lesson_prep/generate','/api/lesson_prep/draft','/api/lesson_prep/export']);
const basic = new Set(['/api/quote','/api/subject-tree','/api/courses']);
const originOptions = {redirect:'error',headers:{'User-Agent':'PAEG-service','Cache-Control':'no-cache'}};

async function classroomStatus() {
  try {
    const r=await fetch(classroomOrigin+'/api/health',originOptions);
    if (!r.ok || !r.headers.get('content-type')?.includes('application/json')) return {connected:false,upstream:r.status};
    const h=await r.json();
    return {connected:r.ok && h.status==='ok' && !!h.classroom && !!h.configured,
            backend_version:h.version,provider:h.classroom ? h.llm_provider : null,model:h.classroom ? h.llm_model : null};
  } catch { return {connected:false}; }
}

// A private random thread identifier follows the subject in storage. Older
// rows have no suffix. Never expose the suffix to the page or the model.
function splitTopic(row) {
  const [subject,token]=row.subject.split(':');
  return {subject,key:/^[a-f0-9]{32}$/.test(token||'')?token:''};
}
function topicWords(value) {
  const result=new Set();
  const text=value.toLowerCase().replace(/学生|题设|本人|上次|这次|之前|这道|那个|上回|刚才|还是|继续|什么|怎么|是不是|我的|自己|判断|数学|生物|法语|英语|物理|化学|原来|那道|一个|请问|题目|问题|回到|一下|帮我|应该|可以|需要|多少|我们|这样|因为|所以|不变|同学|发现|没有|学习|核实|解释|求出|等于|如何|比例/gu,' ');
  for(const word of text.match(/[a-zà-ɏ]{3,}|[\u3400-\u9fff]{2,}/gu)||[]) {
    if(/^[a-zà-ɏ]/u.test(word)) {
      if(!/^(?:the|are|and|how|what|this|that|from|les|des|une|est)$/.test(word)) result.add(word);
    } else for(let i=1;i<word.length;i++) result.add(word.slice(i-1,i+1));
  }
  return result;
}
// Build a read-only view for a request explicitly referring to the corrected
// record. Keep the stored originals available for comparisons and user edits.
function currentPremises(notes, question) {
  if (notes.length<2 || !/(?:最后|最新|重新|更正后|订正后|改正后|修正后|核实后|核对后)/u.test(question)
      || /最初|原先|改前|订正前|更正前|新旧|对照|比较|前后分别/u.test(question)) return notes;
  const latest=notes.at(-1);
  const premise=s=>s.split(/(?:学生判断|学生提问|本人尝试：|待核实：|待解决：)/u)[0].split('题设：').at(-1);
  const current=premise(latest.note);
  if (!/(?:有误|核对|订正|记错|修正|更正|读错|抄错|记录错误)/u.test(latest.note)) return notes;
  if (!latest.note.includes('题设：') || /学生提交|假如|假设|如果|可能|也许|不确定/u.test(current)) return notes;
  // Require the learner's new record to supply a complete set of measured
  // inputs, not just an answer with a matching number or unit.
  const units=s=>Array.from(s.matchAll(/[-+−]?\d+(?:\.\d+)?\s*(千米每小时|米每秒|平方米|平方厘米|立方米|毫升|千克|毫克|千米|厘米|毫米|小时|分钟|秒|摄氏度|焦耳|牛顿|千瓦|瓦特|伏特|欧姆|安培|伏|欧|安|瓦|米|克|升|元|Ω|℃|kg|cm|mm|km|m\/s|V|A|N|J|W|s|m|g|%)/gu),m=>m[1]);
  const active=units(current);
  if (active.length<2) return notes;
  const replaced=notes.slice(0,-1).every(row=>{
    if(!row.note.includes('题设：')||row.note.startsWith('学生提交')) return false;
    const prior=premise(row.note), inventory=active.slice(), old=units(prior);
    if (!old.length || ![...topicWords(current)].some(term=>topicWords(prior).has(term))) return false;
    for(const unit of old) {
      const i=inventory.indexOf(unit);
      if(i<0) return false;
      inventory.splice(i,1);
    }
    return true;
  });
  return replaced ? [latest] : notes;
}

function selectTopic(rows,selected,question) {
  const empty=(mode='none')=>({mode,key:'',notes:[]});
  if(!rows.length||isolateHistory.test(question)) return empty();
  // Negative references before a return instruction are not search terms.
  const focus=question.split(/回到|说回|接回|接着谈|继续谈|继续说|重新看|回头看|重提/u).pop();
  const recall=focus!==question||/上次|上节|上回|之前|那道|那句|那段|那个问题|原句|原题|原计划|还记得|不变|刚才|最后补充|先前|原来那|继续|上一个|最初|刚刚/u.test(focus);
  if(!recall&&/换(?:一|个|道|一道|一个)?(?:话题|问题|题|科目|[^。！？?，,]{1,6}题)|另(?:一|个|道|一道|一个)?(?:话题|问题|题)|新(?:的|一道)?(?:题|话题|问题)|重新开始|从头开始/u.test(focus)) return empty();
  if(selected==='general'){
    const subjects={数学:'math',物理:'physics',生物:'biology',化学:'chemistry',地理:'geography',法语:'french',
      英语:'english',日语:'japanese',德语:'german',语文:'chinese',高数:'math',历史课:'history'};
    const named=focus.match(/数学|物理|生物|化学|地理|法语|英语|日语|德语|语文|高数|历史课/u);
    if(named) selected=subjects[named[0]];
  }
  const words=topicWords(focus.slice(0,600));
  // Same bounded, clause-local reference as services.topic_memory.
  const ref=recall && focus.match(/[这那]([袋盒箱组堆排筐瓶罐杯包套批串束篮盘])([一-鿿]{1,4})(?=[，。！？、,?\s]|$)/u);
  const object=ref && new RegExp(ref[1]+'[^，。！？、,?；;\\n]{0,12}'+ref[2],'u');
  const topics=new Map();
  for(const row of rows.slice(0,12)) {
    const {subject,key}=splitTopic(row);
    if(selected!=='general' && subject!==selected && subject!=='general') continue;
    // Each persisted legacy summary has a row ID but no topic metadata.
    // Keep these rows separate, even when their subjects match.
    const bucket=key||('legacy:'+subject+':'+(row.id??''));
    if(!topics.has(bucket))topics.set(bucket,{key,subject,score:0,rows:[]});
    const item=topics.get(bucket);
    if(subject!==item.subject) continue;
    const score=object ? Number(object.test(row.note)) : [...topicWords(row.note)].filter(t=>words.has(t)).length;
    item.rows.push({row,score});
    item.score=Math.max(item.score,score);
  }
  const groups=[...topics.values()].sort((a,b)=>b.score-a.score);
  if(!groups.length) return empty();
  const best=groups[0];
  const follow=/^(?:那|这|所以|因此|因为|如果|还有|接着|我算|我写|我改|补充|更正|改成|刚才|还是|然后呢|下一步)|调整|安排|重新|现在呢/u.test(focus);
  // A blocked turn produces no teacher history. The newest authenticated
  // submission is eligible for a direct follow-up, subject to the model
  // host's same-thread check. Never use this for an ambiguous old reference.
  const pending=!best.score && follow && !recall && best.key && best.rows[0].row===rows[0] &&
    best.rows[0].row.note.startsWith('学生提交（答复未送达，待核实）：');
  if(groups.length>1 && groups[1].score===best.score && !pending) {
    return empty(recall||follow?'ambiguous':'none');
  }
  if(!best.score&&!recall&&!follow&&best.key) return empty();
  if(!best.score&&!best.key&&best.rows[0].row.id!=null&&!recall&&!follow) return empty();
  if(!best.score && focus!==question) {
    const target=focus.replace(/数学|物理|生物|化学|法语|英语|地理|历史|高数|那道|一下|继续|刚才|之前|上次|上回|那个|第一|一道|那一|[的那道题了呢吧，。？、\s]/gu,'');
    if(target.length>=2 && topicWords(target).size) return empty('miss');
  }
  // Select evidence before serializing it. Reserve room for the latest
  // explicit correction and an anchor, even after several intervening turns.
  // Preserve chronological order and never promote a guess to a fact.
  const group=best.rows;
  const update=group.find(v=>/更正|本人订正|修正[：:]|改为|改成|读错|抄错/u.test(v.row.note));
  const pendingFact=group.find(v=>v.row.note.startsWith('学生提交（答复未送达，待核实）：'));
  const anchor=[...group].reverse().sort((a,b)=>b.score-a.score)[0];
  const reserved=new Set([group[0],update,pendingFact,anchor,...group].filter(Boolean));
  const chosen=new Set([...reserved].slice(0,3));
  const notes=group.filter(v=>chosen.has(v)).reverse().map(x=>x.row);
  return {mode:best.score||recall?'match':'latest',key:best.key,notes:currentPremises(notes,question)};
}
function recallNotes(rows,selected,question) {
  return selectTopic(rows,selected,question).notes;
}

// Last check before storage, shared by synchronous and streamed replies.
// Use the current message only for classification. Never copy raw chat to D1.
// Preserve the explicit order of noun phrases already approved by the
// extractor. Do not add a person, address or any new lexical material.
function bindOrdinal(question, text) {
  if (!text || !text.includes("原句：") || /假如|如果|可能|不确定|是否|不是|还是|记错/u.test(question)) return text;
  // A subsequent correction to a student's sentence does not change a
  // separately stated list. Never bind a position being reassigned.
  const context=question.replace(/把(?:去|到|从|写|前往)第[一二三四五六七八九十1-9](?:站|项|处|种|组|幅|个|段|句)(?:改成|改为|换成|换为)\s*(?=[A-Za-zÀ-ɏ])/gu,"");
  if (/第[一二三四五六七八九十1-9](?:站|项|处|种|组|幅|个|段|句)[^，。；！？]{0,12}(?:改成|改为|换成|换为)/u.test(context)) return text;
  const pairs=[...question.matchAll(/(第[一二三四五六七八九十1-9](?:站|项|处|种|组|幅|个|段|句))(?:是|为|[：:])[^，。；？！()（）]{0,12}[（(]((?:la|le|les|une?|the|die|der|das) [a-zà-ɏ]{2,20}(?: [a-zà-ɏ]{2,20}){0,2})[)）]/gu)];
  if(new Set(pairs.map(m=>m[1])).size!==pairs.length) return text;
  let result=text;
  for(const [,slot,phrase] of pairs){
    if(!text.split("；").includes("原句："+phrase)) continue;
    const next=result.replace("原句："+phrase,"原句："+slot+"是"+phrase);
    if(next.length<=180) result=next;
  }
  return result;
}

function reviewSummary(question, text) {
  const value=text.trim();
  // A change of delivery style is not a new problem, finding or correction.
  if (/^(?:题设|学生请求)[：:]\s*(?:要求|请求|请|希望|需要)(?:从|完整|详细|直接|讲解|解释|简要|只用)/u.test(value)
      && !/(?:学生判断|本人尝试|本人改写|更正|原句|修正)[：:]|[0-9=]/u.test(value)) return '';
  // A single tentative question must not certify the proposition it asks about.
  const line=question.trim().replace(/[。？?！!]+$/u,'');
  // Separate a first-person attempt from a leading return cue. An earlier
  // independent statement of the problem must keep its own provenance.
  const claim=line.replace(/^(?:先)?(?:回到|说回|接着谈|继续谈|重新看)[^，,。！？；;\n]{1,24}[，,。；;]\s*/u,'');
  if (/^(?:我|我的)(?:把|用|选|写|猜|认为|觉得|算|试|推|想用|打算|答案|思路|算法|理解)/u.test(claim)
      && /(?:行|对|可以|正确|合理|成立|严谨|妥当|有道理)吗$|对不对$|是不是|是否/u.test(claim)
      && !/[。？！?!；;\n]|题[设干目]|已知|给定|抄错|更正|补充条件|读错/u.test(claim)
      && /^(?:本人[^·]{1,16}·\s*)?题设[：:]/u.test(value)) {
    const attempt=value.replace(/题设[：:]/u,'试答（待核实）：');
    return attempt.length<=180 ? attempt : value.replace(/题设[：:]/u,'试答：');
  }
  if (!/[。？！?!；;\n]/u.test(line) && /是不是|是否|会不会|能不能|对吗|对不对|难道/u.test(line)
      && /^题设[：:]/u.test(value)) {
    return value.replace(/^题设[：:]/u,'待确认的问题：').replace(/学生判断[：:]/gu,'学生提问：');
  }
  return value;
}

// A failed presentation can carry only a separate learner submission.
// Reconstruct it from complete clauses of the current request. A model's
// paraphrase, a reordered condition or a proposed mark cannot be committed.
function reviewSubmission(question,note,delivered=false) {
  if (isolateHistory.test(question)||noStorage.test(question)||sensitiveNote.test(question)||
      privateInput.test(question)||!Array.isArray(note.excerpts)||!note.excerpts.length||
      note.excerpts.length>4||new Set(note.excerpts).size!==note.excerpts.length) return '';
  const phrases=question.trim().replace(/\s+/gu,' ').split(splitInput)
      .map(v=>v.replace(/^[ ，,]+|[ ，,]+$/gu,''));
  let start=0;
  for (const part of note.excerpts) {
    if (typeof part!=='string'||part.length<4||part.length>140||controlInput.test(part)) return '';
    const index=phrases.indexOf(part,start);
    if(index<0) return '';
    start=index+1;
  }
  const text=note.excerpts.join('。');
  return text.length<=150 ? (delivered?'学生原话（待核实）：':'学生提交（答复未送达，待核实）：')+text : '';
}

async function liveRequest({req,env,db,stmt,user,session,method,path,data,now,tag}) {
  if (path==='/api/health' && method==='GET') {
    const status=await classroomStatus();
    return response({status:status.connected?'ok':'degraded',...status,accounts:true,
      ...(user ? {history_api:1,shelf_scope:await tag('browser-history',session)} : {}),
      live:true,acceptance_quota:1,version:'1.5.3',preview:false,learner_session:user?.uid || 'web_guest'});
  }
  if (basic.has(path) && method==='GET') {
    try {
      const r=await fetch(classroomOrigin+path,originOptions);
      if (r.ok && r.headers.get('content-type')?.includes('application/json')) return response(await r.json());
    } catch {}
    return fail('暂时无法读取教学资源。',503);
  }
  if(path==='/api/history') return historyRequest({user,data,stmt,db,method,session,now});
  if (path!=='/api/study' && !methods.has(path)) return null;
  if (!user) return fail('请先登录或注册，再进入真实课堂。',401);
  if (data.learner_id && data.learner_id!==user.uid) return fail('登录账号已变更，请刷新页面。',403);
  const consent=()=>stmt('SELECT generation FROM study_consent WHERE uid=?',user.uid).first();
  const recent=async()=> (await stmt('SELECT id,subject,note,at,lesson,move,feedback FROM study_notes LEFT JOIN study_effects ON note_id=id WHERE uid=? AND at>=? ORDER BY at DESC,id DESC LIMIT 12',
      user.uid,now-30*day).all()).results;
  if (path==='/api/study') {
    if (method==='PUT' && typeof data.enabled==='boolean') {
      await (data.enabled?stmt('INSERT OR IGNORE INTO study_consent VALUES(?,?)',user.uid,uid()):
        stmt('DELETE FROM study_consent WHERE uid=?',user.uid)).run();
    } else if (method==='PATCH') {
      // Compare both original text and creation time. A stale open tab must
      // never replace an edit made later, or a row reusing a deleted row ID.
      const {noteId,at,before,after}=data;
      const remove=after===null && data.confirm===true;
      if (!Number.isSafeInteger(noteId)||!Number.isSafeInteger(at)||!plain(before,180)||
          (!remove && (!plain(after,180)||!after.trim()||/@|https?:\/\/|\d{7,}/i.test(after))))
        return fail('请使用 1 至 180 字，不要填写联系方式、链接或身份信息。',400);
      const args=[user.uid,noteId,at,before,now-30*day];
      const scope=' WHERE uid=? AND id=? AND at=? AND note=? AND at>=?';
      // Revoke in-flight writes that may have used the old value. The
      // generation change and the compare-and-set are one D1 transaction.
      const [,,result]=await db.batch([
        stmt('UPDATE study_consent SET generation=? WHERE uid=? AND EXISTS (SELECT 1 FROM study_notes'+scope+')',
          uid(),user.uid,...args),
        stmt('DELETE FROM study_effects WHERE note_id IN (SELECT id FROM study_notes'+scope+')',...args),
        remove ? stmt('DELETE FROM study_notes'+scope,...args) :
          stmt('UPDATE study_notes SET note=?'+scope,after.trim(),...args)
      ]);
      if(result.meta.changes!==1) return fail('摘要已经变化，请刷新后重新核对。',409);
    } else if (method==='DELETE' && data.confirm===true) {
      await db.batch([stmt('UPDATE study_consent SET generation=? WHERE uid=?',uid(),user.uid),
        stmt('DELETE FROM study_notes WHERE uid=?',user.uid)]);
    } else if (method!=='GET') return fail('请确认是否清除。',400);
    const active=!!(await consent());
    return response({ok:true,enabled:active,notes:active ?
      (await recent()).map(row=>({id:row.id,note:row.note,at:row.at,subject:splitTopic(row).subject})):[]});
  }
  if (method!=='POST' || !env.PAEG_GATEWAY_KEY) return fail('课堂服务暂不可用。',503);
  const teaching=path==='/api/teach/stream'||path==='/api/teach';
  const listening=path==='/api/affection';
  const material=path.startsWith('/api/lesson_prep/');
  // This header requests a separate budget, never authorization. Only a D1
  // administrator can issue a grant, bound to the signed-in UID and this turn.
  const vision=path==='/api/diagram';
  const budget=req.headers.get('X-PAEG-Quota');
  if (budget!==null && (budget!=='acceptance' || (!teaching && !vision && !listening) || !data.attempt_token))
    return fail('该请求不能使用验收额度。',403);
  // A dedicated vision request consumes an inference grant. CPU OCR does not.
  // Neither image is part of a teaching turn, profile, D1 row or chat history.
  const ocr=path==='/api/ocr';
  if (teaching && Object.hasOwn(data,'image') && (typeof data.image!=='string' ||
      !data.image.startsWith('data:image/jpeg;base64,/9j/') || data.image.length>23+1200*1024))
    return fail('请重新选择清晰的图片。',400);
  if (ocr || vision) {
    if (Object.keys(data).some(k=>k!=='image'&&k!=='learner_id'&&!(vision && k==='attempt_token')) ||
        typeof data.image!=='string' || !data.image.startsWith('data:image/jpeg;base64,'))
      return fail('请选择一张图片。',400);
    if (data.image.length > 23+1200*1024) return fail('图片过大，请裁剪后重试。',413);
  }
  if (ocr) {
    const bucket=Math.floor((now+8*3600)/day);
    const count=k=>stmt('INSERT INTO inference_usage VALUES(?,?,1) ON CONFLICT(bucket) DO UPDATE SET hits=hits+1 RETURNING hits',
      bucket+':ocr:'+k,now+day);
    const ip=await tag('ocr',req.headers.get('cf-connecting-ip')||'unknown');
    const usage=await db.batch([count(user.uid),count(ip)]);
    if (usage[0].results[0].hits>30 || usage[1].results[0].hits>90 || (await count('all').first()).hits>300)
      return fail('今天的图片识别次数已用完。',429);
  }
  if (teaching && (typeof data.concept!=='string' || !data.concept.trim() || data.concept.length>4000))
    return fail('请将本轮问题控制在 1 至 4000 字。',400);
  // A fresh classroom can discard short-term history without changing D1 consent.
  const lesson=(path.startsWith('/api/teach') || path==='/api/affection') && typeof data.lesson==='string'
    && /^[0-9a-f-]{36}$/.test(data.lesson) ? data.lesson : '';
  const key='web_'+(await tag('class',session+'|'+lesson)).slice(0,48);
  const input={...data};
  delete input.lesson;
  delete input.history;
  for (const k of ['learner_id','user_id','_profile','topic_key','topic_match','topic_memory','memory_scope','nickname','self_description','questionnaire_answers','system','messages'])
    delete input[k];
  if (listening && (typeof (data.text||data.concept)!=='string'||!(data.text||data.concept).trim()||(data.text||data.concept).length>4000))
    return fail('请将本轮发言控制在 1 至 4000 字。',400);
  const isolated=teaching && isolateHistory.test(data.concept);
  const active=teaching && !isolated && await consent();
  if (teaching) {
    const selected=String(input.subject||'general');
    const match=selectTopic(active?await recent():[],selected,data.concept);
    // Only this worker supplies identity, profile, generation and topic
    // metadata. Never accept a client-selected key or history.
    // One opaque key per account and class, stable across logins. No
    // classroom ID or effect record is exposed to the model or browser.
    const source=active && lesson ? await tag('study-lesson',user.uid+'|'+lesson) : '';
    input._profile=isolated ? {} : {grade:user.grade,description:user.description,answers:JSON.parse(user.answers),
                    remember:!!active,topic_memory:true,topic_key:match.key,topic_match:match.mode,
                    memory_scope:active?await tag('memory',session+'|'+active.generation):'off',
                    ...(source ? {study_lesson:source,study_now:now,note_meta:match.notes.map(({lesson,at,move,feedback})=>
                      lesson ? {lesson,at,move,feedback} : {})} : {}),
                    notes:match.notes.map(v=>v.note),note_subjects:match.notes.map(v=>splitTopic(v).subject)};
  }
  const pendingHistory=teaching && data.history && !data.image && !isolated && !noStorage.test(data.concept)
    ? await reserveHistory({stmt,user,data,session,now},lesson):null;
  if(pendingHistory?.error) return pendingHistory.error;
  if (!ocr && (!material || path==='/api/lesson_prep/generate') && path!=='/api/teach/quiz/answer') {
    // Account, source and site-wide limits also apply to throwaway accounts.
    // A single account-scoped claim covers sync, stream, multiple workers and
    // a restarted model host. Neither the token nor the question enters D1.
    let claim=null;
    const duplicate=()=>fail('本轮问题已提交。请查看原会话，若需重新生成，请再次发送。',409);
    if ((teaching || vision || listening) && data.attempt_token) {
      if (typeof data.attempt_token!=='string' || !/^[a-zA-Z0-9._:-]{1,128}$/.test(data.attempt_token))
        return fail('本轮请求标识无效。',400);
      claim='turn:'+await tag('attempt',user.uid+'|'+data.attempt_token);
      if (await stmt('SELECT 1 FROM inference_usage WHERE bucket=? AND until_time>?',claim,now).first())
        return duplicate();
    }
    if (budget==='acceptance') {
      const ticket='qa:'+hex(await crypto.subtle.digest('SHA-256',text.encode(user.uid+'|'+data.attempt_token)));
      const spent=await stmt('UPDATE inference_usage SET hits=0 WHERE bucket=? AND until_time>? AND hits=1 RETURNING hits',
        ticket,now).first();
      if (!spent) return fail('验收额度不存在、已过期或已使用。',403);
    } else if (!await stmt('UPDATE inference_usage SET hits=hits-1 WHERE bucket=? AND until_time>? AND hits>0 RETURNING hits',
        'extra:'+user.uid,now).first()) {
      // Admin-funded finite allowances are bound to an existing UID. A zero
      // balance or an expired row falls through to the usual daily budget.
      const bucket=Math.floor((now+8*3600)/day);
      const increment=key=>stmt('INSERT INTO inference_usage VALUES(?,?,1) ON CONFLICT(bucket) DO UPDATE SET hits=hits+1 RETURNING hits',
        bucket+':'+key,now+day);
      const ip=await tag('usage',req.headers.get('cf-connecting-ip')||'unknown');
      const counts=await db.batch([increment(user.uid),increment(ip)]);
      if (counts[0].results[0].hits>20 || counts[1].results[0].hits>60)
        return fail('今天的试用次数已用完，请明天继续。',429);
      if ((await increment('all').first()).hits>160) return fail('今天的站点试用额度已用完。',429);
    }
    if (claim) {
      // The early read avoids charging sequential retries. This conditional
      // insert is the concurrency boundary, before any upstream side effect.
      const won=await stmt('INSERT INTO inference_usage(bucket,until_time,hits) VALUES(?,?,1) ON CONFLICT(bucket) DO UPDATE SET until_time=excluded.until_time WHERE until_time<=? RETURNING hits',
        claim,now+day,now).first();
      if (!won) return duplicate();
    }
  }
  let archive=null;
  let archiveScope='';
  if(pendingHistory) {
    archive=await pendingHistory.claim();
    if(archive.error) return archive.error;
    archiveScope=await tag('class-context',user.uid+'|'+archive.token+'|'+(active?.generation||'off'));
    // Only the authenticated, selected conversation is eligible. Profile and
    // optional study notes are re-read independently on each new question.
    input._profile.class_context=archive.previous.filter(t=>t.scope===archiveScope && t.thread && t.a && !t.social)
      .map(t=>({q:t.q.slice(0,1200),a:t.a.slice(0,1500),thread:t.thread,move:t.move,subject:t.subject,intent:t.intent}));
  }
  const closeArchive=async(result,answer)=>{
    if (archive) result.history=await archive.finish(result,answer,archiveScope);
    delete result._thread;
    delete result._move;
  };
  let upstream;
  try {
    upstream=await fetch(classroomOrigin+path,{...originOptions,method:'POST',
      headers:{...originOptions.headers,'Content-Type':'application/json','X-Paeg-Service':env.PAEG_GATEWAY_KEY,
        'X-Paeg-Session':key, 'Accept':path.endsWith('/stream')?'text/event-stream':'application/json'},
      body:JSON.stringify(ocr||vision?{image:data.image}:input)});
  } catch {await archive?.finish();return fail('魔搭课堂服务暂时无法连接，请稍后重试。',503);}
  const type=upstream.headers.get('content-type')||'';
  const rejected=path==='/api/teach' && upstream.status===502 && type.includes('application/json');
  if (!upstream.ok && !rejected) {
    await archive?.finish();
    if ([400,409,410,413,422,429].includes(upstream.status) && type.includes('application/json'))
      return response(await upstream.json(),upstream.status);
    return fail('模型或课堂服务暂时无法响应，请稍后重试。',503);
  }
  const headers={'Content-Type':type,'Cache-Control':'private, no-store','X-Content-Type-Options':'nosniff'};
  if (material && path.endsWith('/export')) {
    headers['Content-Disposition']=upstream.headers.get('content-disposition')||'attachment';
    return new Response(upstream.body,{headers});
  }
  const save=async note=>{
    if (!active || typeof note?.subject!=='string'||!/^[a-z_]{2,50}$/.test(note.subject)||noStorage.test(data.concept)) return false;
    let reviewed=note.source==='student_only' ? reviewSubmission(data.concept,note) :
      plain(note.text,180) ? bindOrdinal(data.concept,reviewSummary(data.concept,note.text)) : '';
    let fallback=false;
    if (!reviewed && !note.source && note.fallback) {
      reviewed=reviewSubmission(data.concept,{excerpts:note.fallback},true);
      fallback=!!reviewed;
    }
    if (!reviewed || !plain(reviewed,180)) return false;
    // Repeating identical evidence under a fresh token must not displace
    // previous learning records. Read back the existing record under the
    // same consent generation, without extending its retention period.
    const guard=' FROM study_consent WHERE uid=? AND generation=? AND EXISTS (SELECT 1 FROM sessions WHERE tag=? AND uid=? AND expires>?)';
    const holds='EXISTS (SELECT 1 FROM study_notes WHERE uid=? AND subject=? AND note=? AND at>=?)';
    const scope=[user.uid,active.generation,session,user.uid,Math.floor(Date.now()/1000)];
    const storedSubject=typeof note.topic_key==='string'&&/^[a-f0-9]{32}$/.test(note.topic_key) ?
      note.subject+':'+note.topic_key : note.subject;
    const key=[user.uid,storedSubject,reviewed,now-30*day];
    const observation=note.effect;
    const origin=input._profile.study_lesson;
    const linked=origin && !note.source && ['normal','probe','bridge','release'].includes(observation?.move)
      && ['none','observed','counter'].includes(observation?.feedback);
    const writes=await db.batch([
      stmt('INSERT INTO study_notes(uid,subject,note,at) SELECT uid,?,?,?'+guard+' AND NOT '+holds,
        storedSubject,reviewed,Math.floor(Date.now()/1000),...scope,...key),
      // changes() refers to the immediately preceding statement in this
      // transaction. Deduplicated or revoked notes must never gain evidence.
      ...(linked ? [stmt('INSERT INTO study_effects(note_id,lesson,move,feedback) SELECT last_insert_rowid(),?,?,? WHERE changes()=1',
        origin,observation.move,observation.feedback)] : []),
      stmt('DELETE FROM study_notes WHERE uid=? AND id NOT IN (SELECT id FROM study_notes WHERE uid=? ORDER BY at DESC,id DESC LIMIT 12)',user.uid,user.uid),
      stmt('SELECT 1'+guard+' AND '+holds,...scope,...key)
    ]);
    if (writes.at(-1)?.results?.length!==1) return false;
    if (note.source || !note.effect) return true;
    const inserted=linked && writes.length===4 && writes[1].meta?.changes===1;
    return {saved:true, fallback, feedback:inserted ? observation.feedback : 'none'};
  };
  if (!path.endsWith('/stream')) {
    if (!type.includes('application/json')) {await archive?.finish();return fail('课堂服务尚未就绪。',503);}
    if (!teaching) return new Response(upstream.body,{headers});
    const result=await upstream.json().catch(()=>null);
    if (!result || typeof result!=='object' || (rejected && !isRejection(result))) {
      await archive?.finish();return fail('模型或课堂服务暂时无法响应，请稍后重试。',503);
    }
    const note=rejected ? result._student_input : result._study_note;
    await finishStudy(result,note,active ? save : null);
    await closeArchive(result,Array.isArray(result.presentations)?result.presentations.map(p=>p.content||'').join(''):'');
    return response(result,upstream.status);
  }
  if (!type.includes('text/event-stream')) {await archive?.finish();return fail('未收到教学流，请稍后重试。',503);}
  if (!teaching) return new Response(upstream.body,{headers});
  return new Response(classroomStream(upstream.body,active ? save : null,closeArchive),{headers});
}

// Private proposals are never sent to the browser. Only a successful D1
// transaction during an active consent generation is a saved summary.
function isRejection(result) {
  return result.status==='failed' && ['format','evidence'].includes(result.rejection);
}

async function finishStudy(result,note,save) {
  delete result._study_note;
  delete result._student_input;
  delete result.memory_source;
  delete result.effect_saved;
  delete result.effect_feedback;
  if (result.strategy_review && result.status==='completed') {
    result.effect_saved=false;
    result.effect_feedback='none';
  }
  if ('memory_saved' in result) result.memory_saved=false;
  const blocked=isRejection(result);
  if (blocked) {
    // Use only public error codes. Do not echo the rejected answer, student
    // excerpts, scores or provider exception text from a failed response.
    for (const key of Object.keys(result))
      if (!['status','rejection','build'].includes(key)) delete result[key];
    result.error=result.rejection==='evidence' ?
      '本轮回答未能通过证据复核，已停止发送。请稍后重试。' :
      '未能按本轮要求生成完整回答，请简化问题或调整限制。';
    result.memory_saved=false;
  }
  const learnerOnly=note?.source==='student_only';
  if (note && save && (blocked ? learnerOnly : !learnerOnly && result.status==='completed' && !result.error)) {
    try {
      const saved=await save(note);
      result.memory_saved=saved===true || saved?.saved===true;
      if (!blocked && saved?.saved) {
        result.effect_saved=['observed','counter'].includes(saved.feedback);
        result.effect_feedback=result.effect_saved ? saved.feedback : 'none';
        if (saved.fallback) result.memory_source='learner_clauses';
      }
    }
    catch {result.memory_saved=false;}
    if (blocked) {
      if (result.memory_saved) {
        result.memory_source='student_only';
        result.error+='已按你的设置保留本轮提交的学习资料，可在学习摘要中查看或修改。';
      } else {
        result.error+='本轮学习摘要未保存。';
      }
    }
  }
}

function classroomStream(body,save,finish) {
  const reader=body.getReader(), decoder=new TextDecoder();
  let pending='', note=null, answer='', lastStep=null;
  return new ReadableStream({
    async pull(controller) {
      try { for (;;) {
        const i=pending.indexOf('\n\n');
        if (i<0) {
          const part=await reader.read();
          if (part.done) {await finish?.({},'');controller.close();return;}
          pending=(pending+decoder.decode(part.value,{stream:true})).replace(/\r\n/g,'\n');
          if (pending.length>131072) throw Error('invalid stream');
          continue;
        }
        let block=pending.slice(0,i);
        pending=pending.slice(i+2);
        const frame=/^event: *([a-z_]+)\ndata: *([^\n]+)$/.exec(block);
        if (!frame) throw Error('invalid classroom event');
        if (frame[1]==='study_note') {
          if (note!==null) throw Error('duplicate private proposal');
          note=JSON.parse(frame[2]);continue;
        }
        if (frame[1]==='presentation' && finish) {
          const part=JSON.parse(frame[2]);
          if (lastStep && lastStep!==part.step_id && !answer.endsWith('\n\n')) answer+='\n\n';
          lastStep=part.step_id;
          if (answer.length<=48000) answer+=part.content||'';
        }
        if (frame[1]==='done') {
          const result=JSON.parse(frame[2]);
          await finishStudy(result,note,save);
          await finish?.(result,answer);
          controller.enqueue(text.encode('event: done\ndata: '+JSON.stringify(result)+'\n\n'));
          controller.close();
          reader.cancel().catch(()=>{});
          return;
        }
        controller.enqueue(text.encode(block+'\n\n'));return;
      }} catch (error) {await finish?.({},'');throw error;}
    },
    async cancel(reason) {await finish?.({},'');return reader.cancel(reason);}
  });
}
