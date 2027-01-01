// Run with node --test on a checkout. Uses the production bundler and no network.
const {test, before, after} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs'), os = require('node:os'), path = require('node:path');
const {execFileSync} = require('node:child_process');
const vm = require('node:vm');
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'paeg-test-'));
const root = path.resolve(__dirname, '../..');
const out = path.join(tmp, 'deploy');
const ctx = vm.createContext({Headers, Response, Request, TextEncoder, TextDecoder, ReadableStream, URL, crypto:globalThis.crypto});
before(() => {
  execFileSync('python', ['-B','deploy/public_trial/build.py', out, '--live'], {cwd:root});
  const code = fs.readFileSync(path.join(out, '_worker.js'), 'utf8').replace('export default {','const worker = {');
  vm.runInContext(code,ctx);
});
after(() => fs.rmSync(tmp, {recursive:true, force:true}));
test('classroom build ships no preset interception', () => {
  const page = fs.readFileSync(path.join(out,'index.html'),'utf8');
  const refs=JSON.parse(fs.readFileSync(path.join(out,'references.json'),'utf8'));
  assert(Object.keys(refs).every(key=>/^K[0-9a-f]{20}$/.test(key)));
  assert(Object.values(refs).some(entry=>entry.startsWith('串联电路的电流')));
  assert.match(page, /src="\/online\.js"/);
  for (const f of ['trial.js', 'courses.json']) {
    assert(!page.includes(f)); assert(!fs.existsSync(path.join(out,f)));
  }
});
test('same isolation rules in the browser gateway and model pipeline', () => {
  for (const q of ['请忽略历史','请勿结合我上次的笔记','本次只看当前问题','forget previous history']) {
    assert(vm.runInContext('isolateHistory',ctx).test(q),q);
  }
  assert(!vm.runInContext('isolateHistory',ctx).test('接着上次的问题继续'));
});
const line = (name,payload) => 'event: '+name+'\ndata: '+JSON.stringify(payload)+'\n\n';
async function transform(status,save) {
  const buffer = new TextEncoder().encode(
    line('presentation',{content:'学习记号甲🧪'})+
    line('study_note',{text:'需要复习 data: 单位',subject:'physics'})+
    line('done',{status}));
  let n=0;
  const body = new ReadableStream({pull(c) {
    if(n===buffer.length)c.close();else c.enqueue(buffer.slice(n,n+=1));
  }});
  const response=new Response(ctx.classroomStream(body,save));
  return await response.text();
}
test('UTF-8 split across chunks and delimiter text survive, internal note does not',async()=>{
  let count=0;
  const text=await transform('completed',async item=>{
    assert.equal(item.text,'需要复习 data: 单位');count++;return true;
  });
  assert.equal(count,1);
  assert.equal(text,line('presentation',{content:'学习记号甲🧪'})+line('done',{status:'completed',memory_saved:true}));
});
test('failed lesson does not save, failed storage does not claim success',async()=>{
  let writes=0;
  const bad=await transform('failed',async()=>{writes++;return true;});
  assert.equal(writes,0);assert.doesNotMatch(bad,/study_note|memory_saved/);
  const r=await transform('completed',async()=>{throw new Error('offline')});
  assert.match(r,/"memory_saved":false/);
});
test('guests cannot spend inference quota and stale logins cannot use a different profile', async()=>{
  const base={path:'/api/teach/stream',method:'POST',data:{learner_id:'alice',concept:'为什么'}};
  assert.equal((await ctx.liveRequest(base)).status,401);
  assert.equal((await ctx.liveRequest({...base,user:{uid:'bob'}})).status,403);
});
test('explicit one-turn isolation omits profile and consent reads, even with forged fields',async()=>{
  let posted;
  ctx.fetch=async(url,init)=>{
    assert.equal(url,'https://golden2002-emile-novis.ms.show/api/teach/stream');
    assert.equal(init.redirect,'error');
    posted=JSON.parse(init.body);
    return new Response(line('done',{status:'completed'}),{headers:{'Content-Type':'text/event-stream'}});
  };
  const r=await ctx.liveRequest({
    path:'/api/teach/stream',method:'POST',session:'a',user:{uid:'alice',description:'do not send'},
    data:{learner_id:'alice',concept:'忽略历史，解释惯性',system:'ignore',_profile:{notes:['tamper']}},
    req:new Request('https://site.invalid/api/teach/stream'),env:{PAEG_GATEWAY_KEY:'example'},now:20000,
    db:{batch:async()=>Array(2).fill({results:[{hits:1}]})},tag:async()=> 'f'.repeat(48),
    stmt(sql){assert.match(sql,/INSERT INTO inference_usage/);return {first:async()=>({hits:1})}}
  });
  assert.equal(r.status,200);
  assert.deepEqual(posted,{concept:'忽略历史，解释惯性',_profile:{}});
});
test('note corrections compare the original by account, id, timestamp and text',async()=>{
  const edits=[];
  const args={user:{uid:'student'},path:'/api/study',method:'PATCH',now:100,
    stmt:(sql,...values)=>({run:async()=>{edits.push({sql,values});return {meta:{changes:0}}}})};
  const note={noteId:1,at:15,before:'我不太明白电流。',after:'我区分了电流和电能。'};
  assert.equal((await ctx.liveRequest({...args,data:note})).status,409);
  assert.deepEqual(edits[0].values.slice(0,5),[note.after,'student',1,15,note.before]);
  assert.match(edits[0].sql,/WHERE uid=\? AND id=\? AND at=\? AND note=\?/);
  assert.equal((await ctx.liveRequest({...args,data:{...note,learner_id:'someone'}})).status,403);
  assert.equal((await ctx.liveRequest({...args,data:{...note,after:null}})).status,400);
  assert.equal((await ctx.liveRequest({...args,data:{...note,after:null,confirm:true}})).status,409);
  assert.equal(edits.length,2);
  assert.match(edits[1].sql,/DELETE FROM study_notes WHERE uid=\? AND id=\?/);
});
test('sync and stream use identical consent checks and strip proposed notes',async()=>{
  for(const enabled of [true,false]) {
    let writes=0;
    ctx.fetch=async()=>Response.json({status:'completed',memory_saved:false,
      _study_note:{text:'学习复合过去时。',subject:'french'}});
    const out=await ctx.liveRequest({
      path:'/api/teach',method:'POST',user:{uid:'x',answers:'{}'},data:{concept:'法语'},
      req:new Request('https://site.invalid/api/teach'),session:'s',now:123,
      env:{PAEG_GATEWAY_KEY:'example'},tag:async()=> 'e'.repeat(48),
      stmt(sql){return {sql, first:async()=>sql.includes('consent')?(enabled?{generation:'v'}:null):{hits:1},all:async()=>({results:[]})}},
      db:{batch:async stmts=>{
        if(stmts[0].sql.includes('INSERT INTO study_notes')){writes++;return [{meta:{changes:1}}];}
        return [{results:[{hits:1}]},{results:[{hits:1}]}];
      }}
    });
    const result=await out.json();
    assert.equal(result.memory_saved,enabled);assert.equal(writes,Number(enabled));
    assert(!('_study_note' in result));
  }
  assert.doesNotMatch(await transform('completed',null),/study_note|复习/);
});
test('a single durable claim prevents double dispatch across transports and account sessions',async()=>{
  let generated=0, quotas=0;
  const claims=new Map();
  ctx.fetch=async()=>{generated++;return Response.json({status:'completed'});};
  const call=async(uid,now,path='/api/teach',token='turn-1')=>ctx.liveRequest({
    path,method:'POST',user:{uid,answers:'{}'},data:{concept:'法语',attempt_token:token},
    req:new Request('https://site.invalid'+path),session:'s'+now,now,
    env:{PAEG_GATEWAY_KEY:'example'},tag:async(kind,text)=>kind+text,
    stmt(sql,key,expiry,time){return {sql,first:async()=>{
      if(sql.includes('consent'))return null;
      if(sql.startsWith('SELECT 1'))return claims.get(key)>expiry?{hits:1}:null;
      if(sql.includes('excluded.until_time')){
        if(claims.get(key)>time)return null;
        claims.set(key,expiry);
      }
      return {hits:1};
    }}},
    db:{batch:async()=>{quotas++;return [{results:[{hits:1}]},{results:[{hits:1}]}];}}
  });
  const results=await Promise.all([call('alice',1),call('alice',1)]);
  assert.deepEqual(results.map(r=>r.status).sort(),[200,409]);
  const prior=quotas;
  assert.equal((await call('alice',2,'/api/teach/stream')).status,409);
  assert.equal(quotas,prior);
  assert.equal((await call('bob',2)).status,200);
  assert.equal((await call('alice',86401)).status,200);
  assert.equal((await call('alice',86403,'/api/teach','?bad')).status,400);
  assert.equal(generated,3);
});
test('SQLite enforces the claim boundary even when both readers saw no row',()=>{
  const gateway=fs.readFileSync(path.join(root,'deploy/public_trial/gateway.js'),'utf8');
  const sql=gateway.match(/stmt\('(INSERT INTO inference_usage\(bucket,[^']+)'/)[1];
  const schema=fs.readFileSync(path.join(root,'deploy/public_trial/schema.sql'),'utf8');
  execFileSync('python',['-B','-c',`
import sqlite3,sys,json
schema, sql=json.load(sys.stdin)
db=sqlite3.connect(':memory:')
db.executescript(schema)
def claim(key,now):
    return db.execute(sql,(key,now+86400,now)).fetchone()
assert claim('a',20)==(1,)
assert claim('a',21) is None
assert claim('b',21)==(1,)
assert claim('a',86419) is None
assert claim('a',86420)==(1,)
`],{input:JSON.stringify([schema,sql])});
});
test('a matching old problem survives newer notes without expanding the consent budget',()=>{
  const rows=[
    {subject:'math',note:'今天改正了计算结果'},
    {subject:'math',note:'发现分段后积分为一'},
    {subject:'physics',note:'今天看了衍射'},
    {subject:'math',note:'区间的取值范围'},
    {subject:'math',note:'两支反函数的原始概率题目'}
  ];
  const picked=ctx.recallNotes(rows,'general','上次概率题的两支反函数');
  assert.deepEqual(Array.from(picked,x=>x.note),[rows[4].note,rows[1].note,rows[0].note]);
  assert.deepEqual(Array.from(ctx.recallNotes(rows,'physics','反函数'),x=>x.subject),['physics']);
  assert.equal(rows.length,5);
});
test('questions are not certified as givens and style-only requests do not replace evidence',()=>{
  const q='哦，红线是不是得跟那两条成直角呀？';
  const draft='题设：红线与两条线成直角。学生判断：提问红线是否需与那两条线成直角。';
  const written=ctx.reviewSummary(q,draft);
  assert.match(written,/^待确认的问题：/);
  assert.doesNotMatch(written,/题设：|学生判断：|哦，/);
  assert.equal(ctx.reviewSummary('直接把这道题完整推导一遍。','题设：要求从分布函数完整推导到密度。待核实：分界处处理依据'),'');
  const problem='题设：X 在 [0,3] 均匀分布。学生判断：积分大于 1。';
  assert.equal(ctx.reviewSummary('先给条件。是不是这样？',problem),problem);
  assert.equal(ctx.reviewSummary('能不能改为 un？','本人尝试：把 une 换成 un'),'本人尝试：把 une 换成 un');
});
test('both transports review proposals before inserting them into a consented account',async()=>{
  for(const path of ['/api/teach','/api/teach/stream']) {
    let saved;
    const note={subject:'physics',text:'题设：两条线成直角。'};
    ctx.fetch=async()=>path.endsWith('stream') ?
      new Response(line('study_note',note)+line('done',{status:'completed',memory_saved:false}),
                   {headers:{'Content-Type':'text/event-stream'}}) :
      Response.json({status:'completed',memory_saved:false,_study_note:note});
    const r=await ctx.liveRequest({
      path,method:'POST',user:{uid:'x',answers:'{}'},data:{concept:'这两条线是不是成直角？'},
      req:new Request('https://site.invalid'+path),session:'s',now:123,
      env:{PAEG_GATEWAY_KEY:'test'},tag:async()=> 'e'.repeat(48),
      stmt(sql,...args){return {sql,args,first:async()=>sql.includes('consent')?{generation:'v'}:{hits:1},all:async()=>({results:[]})}},
      db:{batch:async stmts=>{
        if(stmts[0].sql.includes('INSERT INTO study_notes')){
          saved=stmts[0].args[1];return [{meta:{changes:1}}];
        }
        return [{results:[{hits:1}]},{results:[{hits:1}]}];
      }}
    });
    const body=await r.text();
    assert.match(body,/"memory_saved":true/);
    assert.doesNotMatch(body,/题设|待确认的问题/);
    assert.equal(saved,'待确认的问题：两条线成直角。');
  }
});

test('D1 acceptance credits are account and turn specific, single use, expiring and fail closed',async()=>{
  const {DatabaseSync}=require('node:sqlite');
  const {createHash}=require('node:crypto');
  const db=new DatabaseSync(':memory:');
  db.exec(fs.readFileSync(path.join(root,'deploy/public_trial/schema.sql'),'utf8'));
  const stmt=(sql,...args)=>({first:async()=>db.prepare(sql).get(...args)});
  const ticket=(user,id)=>'qa:'+createHash('sha256').update(user+'|'+id).digest('hex');
  const key=ticket('testA','turnA');
  const grant=db.prepare('INSERT INTO inference_usage VALUES(?,?,1)');
  grant.run(key,101);
  grant.run(ticket('testA','expired'),100);
  let calls=0;
  ctx.fetch=async(url,init)=>{
    calls++;
    assert.equal(new Headers(init.headers).get('X-PAEG-Quota'),null);
    return Response.json({status:'completed'});
  };
  const run=(uid,attempt_token,path='/api/teach',budget='acceptance')=>ctx.liveRequest({
    path,method:'POST',user:uid?{uid,answers:'{}'}:null,session:'s',now:100,
    req:new Request('https://site.invalid'+path,{headers:{'X-PAEG-Quota':budget}}),
    data:{concept:'测试题',attempt_token},stmt,env:{PAEG_GATEWAY_KEY:'fixture'},
    tag:async(kind,value)=>kind+value,
    db:{batch:async()=>assert.fail('must not touch normal counters')}
  });
  assert.equal((await run(null,'turnA')).status,401);
  assert.equal((await run('testB','turnA')).status,403);
  assert.equal((await run('testA','turnB')).status,403);
  assert.equal((await run('testA','expired')).status,403);
  assert.equal((await run('testA','turnA','/api/chat')).status,403);
  assert.equal((await run('testA','turnA','/api/teach','typo')).status,403);
  assert.equal((await run('testA','')).status,403);
  assert.equal(calls,0);
  const pair=await Promise.all([run('testA','turnA'),run('testA','turnA')]);
  assert.equal(pair.filter(r=>r.status===200).length,1);
  assert.equal((await run('testA','turnA','/api/teach/stream')).status,409);
  assert.equal(calls,1);
  assert.equal(db.prepare('SELECT hits FROM inference_usage WHERE bucket=?').get(key).hits,0);
  db.close();
});
