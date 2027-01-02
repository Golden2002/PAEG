// Account transcripts belong to the authenticated principal. Only the classroom
// transport may append turns. Never accept client-supplied messages or answers.
const historyConflict = () => fail('这次会话已在别处更新或删除。请重新打开会话，核对后再发送。',409);
const historyId = v => typeof v==='string' && /^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/.test(v);
const historyFields = 'id,version,name,pinned,archived,updated AS at,count,complete,busy';
const historyMax = 100;
const accountPolicy = async (stmt,user) => {
  const read=()=>stmt('SELECT epoch,enabled FROM history_policy WHERE uid=?',user.uid).first();
  let policy=await read();
  if(!policy) {
    await stmt('INSERT OR IGNORE INTO history_policy(uid,epoch) VALUES(?,?)',user.uid,uid()).run();
    policy=await read();
  }
  return policy;
};
const publicTurn = ({scope,thread,move,...turn})=>turn;

async function historyRequest({user,data,stmt,db,method,session,now}) {
  if(method!=='POST'||!user||data.learner_id!==user.uid) return fail('请重新登录并刷新页面。',403);
  const who=user.uid, policy=await accountPolicy(stmt,user);
  const {id,action,version,epoch}=data;
  const bound=' AND EXISTS (SELECT 1 FROM sessions WHERE uid=? AND tag=? AND expires>unixepoch())';
  const access=[who,session];
  const revised=' AND EXISTS (SELECT 1 FROM history_policy WHERE uid=? AND epoch=?)'+bound;
  const scope=[who,epoch,...access];
  if(action==='list') {
    const q=data.query??'';
    if(typeof q!=='string'||q.length>100) return fail('请缩短搜索词。');
    // Search q/a text, never internal receipt data, topic IDs or raw SQL patterns.
    const search=q?` AND (instr(lower(name),lower(?)) OR EXISTS (SELECT 1 FROM json_each(body)
        WHERE instr(lower(json_extract(value,'$.q')),lower(?)) OR instr(lower(json_extract(value,'$.a')),lower(?))))`:'';
    const rows=await stmt('SELECT '+historyFields+' FROM classrooms WHERE uid=?'+search+
      ' ORDER BY pinned DESC,updated DESC,id LIMIT 100',who,...(q?[q,q,q]:[])).all();
    return response({ok:true,...policy,rows:rows.results});
  }
  if(epoch!==policy.epoch) return historyConflict();
  if(action==='clear'||action==='policy') {
    if((action==='clear' && data.confirm!==true)||(action==='policy'&&typeof data.enabled!=='boolean'))
      return fail('请确认操作。');
    const next=uid();
    const changes=[stmt('UPDATE history_policy SET epoch=?,enabled=? WHERE uid=? AND epoch=?'+bound,
      next,action==='clear'?policy.enabled:Number(data.enabled),who,epoch,...access)];
    if(action==='clear') changes.push(stmt('DELETE FROM classrooms WHERE uid=?'+revised,who,who,next,...access));
    const [result]=await db.batch(changes);
    return result.meta.changes===1?response({ok:true,epoch:next}):historyConflict();
  }
  if(!historyId(id)) return fail('会话编号无效。');
  if(action==='read') {
    const row=await stmt('SELECT '+historyFields+',body FROM classrooms WHERE uid=? AND id=?',who,id).first();
    if(!row) return fail('这次会话已不存在。',404);
    const {body,...meta}=row;
    return response({ok:true,row:{...meta,turns:JSON.parse(body).map(publicTurn)}});
  }
  if(typeof version!=='string') return historyConflict();
  const where=' WHERE uid=? AND id=? AND version=?'+revised;
  const args=[who,id,version,...scope];
  let result;
  if(action==='delete' && data.confirm===true) {
    result=await stmt('DELETE FROM classrooms'+where,...args).run();
  } else if(action==='edit' && typeof data.name==='string' && data.name.trim() && data.name.length<=60
        && typeof data.pinned==='boolean' && typeof data.archived==='boolean') {
    result=await stmt('UPDATE classrooms SET name=?,pinned=?,archived=?,version=?'+where+' AND busy<=?',
      data.name.trim(),Number(data.pinned&&!data.archived),Number(data.archived),uid(),...args,now).run();
  } else return fail('请检查会话标题和操作。');
  return result.meta.changes===1 ? response({ok:true}) : historyConflict();
}

// A reservation is durable before the first provider call. Only this version
// may finish this question. Deleting a conversation revokes outstanding writes.
async function reserveHistory({stmt,user,data,session,now},id) {
  const spec=data.history;
  if(!historyId(id)||!object(spec)||typeof spec.base!=='string'||typeof spec.epoch!=='string'
    || data.learner_id!==user.uid) return {error:historyConflict()};
  const who=user.uid;
  const guard=' EXISTS (SELECT 1 FROM history_policy WHERE uid=? AND enabled=1 AND epoch=?)'+
    ' AND EXISTS (SELECT 1 FROM sessions WHERE uid=? AND tag=? AND expires>unixepoch())';
  const auth=[who,spec.epoch,who,session];
  const row=await stmt('SELECT * FROM classrooms WHERE uid=? AND id=?',who,id).first();
  if((row?.version||'')!==spec.base || row?.busy>now) return {error:historyConflict()};
  const turns=row?JSON.parse(row.body):[];
  const q=data.concept.trim(), mode=data.mode==='chat'?'chat':'teach';
  if(turns.length && !turns.at(-1).a && turns.at(-1).q===q && turns.at(-1).mode===mode) turns.pop();
  if(turns.length>=100 || text.encode(row?.body||'').length>640000)
    return {error:fail('这次会话已满，请新建会话。已有记录将继续保留。',409)};
  const previous=turns.slice(-8);
  const turn={q,a:'',mode,grade:String(data.grade_level||'').slice(0,24),
    choice:data.subject==='general'?'':String(data.subject||'').slice(0,48)};
  turns.push(turn);
  const revision=uid(), token=row?.incarnation||uid(), stamp=Date.now();
  const payload=JSON.stringify(turns);
  if (!row) {
    const size=await stmt('SELECT count(*) AS n FROM classrooms WHERE uid=?',who).first();
    if(size.n>=historyMax)return {error:fail('账号会话已达上限，请先删除不需要的会话。',409)};
  }
  const policy=await stmt('SELECT enabled,epoch FROM history_policy WHERE uid=?',who).first();
  if(!policy?.enabled||policy.epoch!==spec.epoch)return {error:historyConflict()};
  // Resolve stale versions before spending a grant, then recheck atomically
  // immediately before inference to cover another device writing in between.
  return {async claim() {
    const won=row?
      await stmt('UPDATE classrooms SET version=?,updated=?,busy=?,count=?,complete=0,body=? WHERE uid=? AND id=? AND version=? AND'+guard,
        revision,stamp,now+180,turns.length,payload,who,id,spec.base,...auth).run():
      await stmt('INSERT OR IGNORE INTO classrooms(uid,id,version,incarnation,name,updated,busy,count,complete,body) '+
        'SELECT ?,?,?,?,?,?,?,1,0,? WHERE'+guard+' AND (SELECT count(*) FROM classrooms WHERE uid=?)<?',
        who,id,revision,token,q.replace(/\s+/g,' ').slice(0,52),stamp,now+180,payload,...auth,who,historyMax).run();
    if(!won.meta.changes) return {error:historyConflict()};
    let sealed=false;
    return {token,previous,revision,async finish(result={},answer='',scope='') {
      if(sealed) return;
      sealed=true;
      const version=uid();
      const ok=result.status==='completed' && !result.error && typeof answer==='string' && answer.trim() && answer.length<=48000;
      if(ok) Object.assign(turn,{a:answer,subject:result.subject_detected||turn.choice||'general',
        intent:result.learning_intent||'',social:!!result.conversation,scope,thread:result._thread||'',move:result._move,
        receipt:[result.memory_used?'当时参考了学习摘要。':'当时未使用学习摘要。',
          result.profile_used?'当时参考了个人画像。':'当时未使用个人画像。']});
      try {
        const done=await stmt('UPDATE classrooms SET version=?,updated=?,busy=0,body=?,complete=? WHERE uid=? AND id=? AND version=? AND'+guard,
          version,Date.now(),JSON.stringify(turns),ok?1:0,who,id,revision,...auth).run();
        if(done.meta.changes===1) return {version,complete:!!ok};
      } catch { /* reading and teaching remain available if the archive is unavailable */ }
      return null;
    }};
  }};
}
