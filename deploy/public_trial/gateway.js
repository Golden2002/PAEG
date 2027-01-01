// Bundled into the account worker only for --live. Do not accept an origin,
// service identity, policy or classroom history from a browser.
const classroomOrigin = 'https://golden2002-emile-novis.ms.show';
const methods = new Set(['/api/teach','/api/teach/stream','/api/teach/quiz/next','/api/teach/quiz/answer',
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

// Search only the signed-in student's unexpired records on the edge. The
// model still receives at most three notes in chronological order. Keep the
// newest correction alongside an older matching problem, never as a policy.
function recallNotes(rows, selected, question) {
  const terms = text => {
    const set = new Set();
    for (const word of text.toLowerCase().match(/[a-zà-ɏ]{3,}|[\u3400-\u9fff]{2,}/gu) || []) {
      if (/^[a-zà-ɏ]/u.test(word)) set.add(word);
      else for (let i=1;i<word.length;i++) set.add(word.slice(i-1,i+1));
    }
    return set;
  };
  const words = terms(question.slice(0,600));
  for (const w of ['上次','之前','这次','这道','那个','上回','刚才','还是','继续','什么','怎么','是不是','我的','自己','学生','判断']) words.delete(w);
  const scored = rows.slice(0,12).map((row,index)=>{
    const shared=[...terms(row.note)].filter(w=>words.has(w));
    return {row,index,score:shared.length};
  });
  let subject=selected;
  if (selected==='general') {
    const highest=Math.max(0,...scored.map(x=>x.score));
    const best=new Set(scored.filter(x=>x.score===highest).map(x=>x.row.subject));
    if (highest>0 && best.size===1 && !best.has('general')) subject=[...best][0];
  }
  const pool=scored.filter(x=>subject==='general'||x.row.subject===subject||x.row.subject==='general');
  const recent=pool.slice(0,2);
  const older=pool.slice(2).sort((a,b)=>b.score-a.score||a.index-b.index);
  return recent.concat(older.slice(0,1)).reverse().map(x=>x.row);
}

// Last check before storage, shared by synchronous and streamed replies.
// Use the current message only for classification. Never copy raw chat to D1.
function reviewSummary(question, text) {
  const value=text.trim();
  // A change of delivery style is not a new problem, finding or correction.
  if (/^(?:题设|学生请求)[：:]\s*(?:要求|请求|请|希望|需要)(?:从|完整|详细|直接|讲解|解释|简要|只用)/u.test(value)
      && !/(?:学生判断|本人尝试|本人改写|更正|原句|修正)[：:]|[0-9=]/u.test(value)) return '';
  // A single tentative question must not certify the proposition it asks about.
  const line=question.trim().replace(/[。？?！!]+$/u,'');
  if (!/[。？！?!；;\n]/u.test(line) && /是不是|是否|会不会|能不能|对吗|对不对|难道/u.test(line)
      && /^题设[：:]/u.test(value)) {
    return value.replace(/^题设[：:]/u,'待确认的问题：').replace(/学生判断[：:]/gu,'学生提问：');
  }
  return value;
}

async function liveRequest({req,env,db,stmt,user,session,method,path,data,now,tag}) {
  if (path==='/api/health' && method==='GET') {
    const status=await classroomStatus();
    return response({status:status.connected?'ok':'degraded',...status,accounts:true,
      live:true,acceptance_quota:1,version:'1.5.0',preview:false,learner_session:user?.uid || 'web_guest'});
  }
  if (basic.has(path) && method==='GET') {
    try {
      const r=await fetch(classroomOrigin+path,originOptions);
      if (r.ok && r.headers.get('content-type')?.includes('application/json')) return response(await r.json());
    } catch {}
    return fail('暂时无法读取教学资源。',503);
  }
  if (path!=='/api/study' && !methods.has(path)) return null;
  if (!user) return fail('请先登录或注册，再进入真实课堂。',401);
  if (data.learner_id && data.learner_id!==user.uid) return fail('登录账号已变更，请刷新页面。',403);
  const consent=()=>stmt('SELECT generation FROM study_consent WHERE uid=?',user.uid).first();
  const recent=async()=> (await stmt('SELECT id,subject,note,at FROM study_notes WHERE uid=? AND at>=? ORDER BY at DESC,id DESC LIMIT 12',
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
      const result=await (remove ? stmt('DELETE FROM study_notes'+scope,...args) :
        stmt('UPDATE study_notes SET note=?'+scope,after.trim(),...args)).run();
      if(result.meta.changes!==1) return fail('摘要已经变化，请刷新后重新核对。',409);
    } else if (method==='DELETE' && data.confirm===true) {
      await db.batch([stmt('UPDATE study_consent SET generation=? WHERE uid=?',uid(),user.uid),
        stmt('DELETE FROM study_notes WHERE uid=?',user.uid)]);
    } else if (method!=='GET') return fail('请确认是否清除。',400);
    const active=!!(await consent());
    return response({ok:true,enabled:active,notes:active ? await recent():[]});
  }
  if (method!=='POST' || !env.PAEG_GATEWAY_KEY) return fail('课堂服务暂不可用。',503);
  const teaching=path==='/api/teach/stream'||path==='/api/teach';
  const material=path.startsWith('/api/lesson_prep/');
  // This header requests a separate budget, never authorization. Only a D1
  // administrator can issue a grant, bound to the signed-in UID and this turn.
  const budget=req.headers.get('X-PAEG-Quota');
  if (budget!==null && (budget!=='acceptance' || !teaching || !data.attempt_token))
    return fail('该请求不能使用验收额度。',403);
  if (teaching && (typeof data.concept!=='string' || !data.concept.trim() || data.concept.length>4000))
    return fail('请将本轮问题控制在 1 至 4000 字。',400);
  // A fresh classroom can discard short-term history without changing D1 consent.
  const lesson=path.startsWith('/api/teach') && typeof data.lesson==='string'
    && /^[0-9a-f-]{36}$/.test(data.lesson) ? data.lesson : '';
  const key='web_'+(await tag('class',session+'|'+lesson)).slice(0,48);
  const input={...data};
  delete input.lesson;
  for (const k of ['learner_id','user_id','_profile','nickname','self_description','questionnaire_answers','system','messages'])
    delete input[k];
  const isolated=teaching && isolateHistory.test(data.concept);
  const active=teaching && !isolated && await consent();
  if (teaching) {
    const selected=String(input.subject||'general');
    const notes=active?recallNotes(await recent(),selected,data.concept):[];
    input._profile=isolated ? {} : {grade:user.grade,description:user.description,answers:JSON.parse(user.answers),
                    remember:!!active,notes:notes.map(v=>v.note),note_subjects:notes.map(v=>v.subject)};
  }
  if ((!material || path==='/api/lesson_prep/generate') && path!=='/api/teach/quiz/answer') {
    // Account, source and site-wide limits also apply to throwaway accounts.
    // A single account-scoped claim covers sync, stream, multiple workers and
    // a restarted model host. Neither the token nor the question enters D1.
    let claim=null;
    const duplicate=()=>fail('本轮问题已提交。请查看原会话，若需重新生成，请再次发送。',409);
    if (teaching && data.attempt_token) {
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
    } else {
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
  let upstream;
  try {
    upstream=await fetch(classroomOrigin+path,{...originOptions,method:'POST',
      headers:{...originOptions.headers,'Content-Type':'application/json','X-Paeg-Service':env.PAEG_GATEWAY_KEY,
        'X-Paeg-Session':key, 'Accept':path.endsWith('/stream')?'text/event-stream':'application/json'},
      body:JSON.stringify(input)});
  } catch {return fail('魔搭课堂服务暂时无法连接，请稍后重试。',503);}
  const type=upstream.headers.get('content-type')||'';
  if (!upstream.ok) {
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
    if (!active || !plain(note?.text,180)||!note.text.trim()||!/^[a-z_]{2,50}$/.test(note.subject)) return false;
    const reviewed=reviewSummary(data.concept,note.text);
    if (!reviewed || !plain(reviewed,180)) return false;
    const writes=await db.batch([
      stmt('INSERT INTO study_notes(uid,subject,note,at) SELECT uid,?,?,? FROM study_consent WHERE uid=? AND generation=? AND EXISTS (SELECT 1 FROM sessions WHERE tag=? AND uid=? AND expires>?)',
        note.subject,reviewed,now,user.uid,active.generation,session,user.uid,Math.floor(Date.now()/1000)),
      stmt('DELETE FROM study_notes WHERE uid=? AND id NOT IN (SELECT id FROM study_notes WHERE uid=? ORDER BY at DESC,id DESC LIMIT 12)',user.uid,user.uid)]);
    return writes[0].meta.changes===1;
  };
  if (!path.endsWith('/stream')) {
    if (!type.includes('application/json')) return fail('课堂服务尚未就绪。',503);
    if (!teaching) return new Response(upstream.body,{headers});
    const result=await upstream.json();
    const note=result._study_note;
    delete result._study_note;
    await finishStudy(result,note,active ? save : null);
    return response(result);
  }
  if (!type.includes('text/event-stream')) return fail('未收到教学流，请稍后重试。',503);
  if (!teaching) return new Response(upstream.body,{headers});
  return new Response(classroomStream(upstream.body,active ? save : null),{headers});
}

// Private proposals are never sent to the browser. Only a successful D1
// transaction during an active consent generation is a saved summary.
async function finishStudy(result,note,save) {
  if ('memory_saved' in result) result.memory_saved=false;
  if (result.status==='completed' && !result.error && note && save) {
    try {result.memory_saved=await save(note)===true;}
    catch {result.memory_saved=false;}
  }
}

function classroomStream(body,save) {
  const reader=body.getReader(), decoder=new TextDecoder();
  let pending='', note=null;
  return new ReadableStream({
    async pull(controller) {
      for (;;) {
        const i=pending.indexOf('\n\n');
        if (i<0) {
          const part=await reader.read();
          if (part.done) {controller.close();return;}
          pending+=decoder.decode(part.value,{stream:true});
          if (pending.length>131072) throw Error('invalid stream');
          continue;
        }
        let block=pending.slice(0,i);
        pending=pending.slice(i+2);
        if (block.startsWith('event: study_note\n')) {
          note=JSON.parse(block.slice(block.indexOf('data: ')+6));continue;
        }
        if (block.startsWith('event: done\n')) {
          const result=JSON.parse(block.slice(block.indexOf('data: ')+6));
          await finishStudy(result,note,save);
          note=null;
          block='event: done\ndata: '+JSON.stringify(result);
        }
        controller.enqueue(text.encode(block+'\n\n'));return;
      }
    },
    cancel(reason) {return reader.cancel(reason);}
  });
}
