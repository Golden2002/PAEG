// Exercises the built Worker and its exact D1 queries without networking.
const {test, before, after}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'), os=require('node:os'), path=require('node:path'), vm=require('node:vm');
const {execFileSync}=require('node:child_process');
const {DatabaseSync}=require('node:sqlite');
const root=path.resolve(__dirname,'../..');
const tmp=fs.mkdtempSync(path.join(os.tmpdir(),'paeg-topics-'));
const ctx=vm.createContext({Headers,Response,Request,TextEncoder,TextDecoder,ReadableStream,URL,crypto:globalThis.crypto});
before(()=>{
  const out=path.join(tmp,'build');
  execFileSync('python',['-B','deploy/public_trial/build.py',out,'--live'],{cwd:root});
  vm.runInContext(fs.readFileSync(path.join(out,'_worker.js'),'utf8').replace('export default {','const worker = {'),ctx);
});
after(()=>fs.rmSync(tmp,{recursive:true,force:true}));
function setup() {
  const db=new DatabaseSync(':memory:');
  db.exec(fs.readFileSync(path.join(root,'deploy/public_trial/schema.sql'),'utf8'));
  db.exec(fs.readFileSync(path.join(root,'deploy/public_trial/history.sql'),'utf8'));
  const now=Math.floor(Date.now()/1000);
  db.exec(`PRAGMA foreign_keys=ON;
    INSERT INTO accounts(uid,identifier_tag,password_tag,nickname,created,touched)
    VALUES('alice','a','a','A',1,1),('bob','b','b','B',1,1);
    INSERT INTO sessions VALUES('school','alice',${now+1000}),('home','alice',${now+1000}),('other','bob',${now+1000});`);
  const stmt=(sql,...args)=>({
    first:async()=>db.prepare(sql).get(...args),all:async()=>({results:db.prepare(sql).all(...args)}),
    run:async()=>/RETURNING|^SELECT/.test(sql)?{results:db.prepare(sql).all(...args)}:{meta:db.prepare(sql).run(...args)}
  });
  const lesson=crypto.randomUUID();
  const call=async(data,session='school',path='/api/history')=>{
    const user={uid:session==='other'?'bob':'alice',answers:'{}'};
    return ctx.liveRequest({path,session,method:'POST',user,now,data:{learner_id:user.uid,...data},
      req:new Request('https://site.invalid'+path),env:{PAEG_GATEWAY_KEY:'fixture'},tag:async(k,v)=>k+v,
      stmt,db:{batch:async items=>Promise.all(items.map(item=>item.run()))}});
  };
  const list=async(session,query='')=>(await call({action:'list',query},session)).json();
  const read=async(epoch,session)=>(await call({action:'read',epoch,id:lesson},session)).json();
  const send=(epoch,base='',session='school',extra={})=>call({subject:'math',concept:'抽球概率题',lesson,
    history:{epoch,base},attempt_token:crypto.randomUUID(),...extra},session,'/api/teach/stream');
  const line=(name,data)=>'event: '+name+'\ndata: '+JSON.stringify(data)+'\n\n';
  const result={status:'completed',learning_intent:'explain',subject_detected:'math',_move:'probe',_thread:'c'.repeat(32)};
  const stream=(body='分母为 17。',done=result)=>new Response(line('presentation',{content:body})+
    line('done',done),{headers:{'Content-Type':'text/event-stream'}});
  ctx.fetch=async()=>stream();
  return {db,call,list,read,send,lesson,stream,result};
}

test('relogin, restart, selection, archive search, pin and two competing devices',async()=>{
  const {db,call,list,read,send,lesson,stream}=setup();
  const {epoch}=await list();
  const body=await (await send(epoch)).text();
  assert.doesNotMatch(body,/_thread|_move|cccccccc/);
  const {row}=await read(epoch,'home');
  assert.equal(row.turns[0].a,'分母为 17。');
  assert(!row.turns[0].move && !row.turns[0].thread && !row.turns[0].scope);
  const edit={action:'edit',epoch,id:lesson,version:row.version,name:'概率',archived:false,pinned:true};
  const race=await Promise.all([call(edit),call({...edit,name:'stale'},'home')]);
  assert.deepEqual(race.map(r=>r.status).sort(),[200,409]);
  const pinned=(await list('home')).rows[0];
  assert.equal(pinned.pinned,1);
  assert.equal((await call({...edit,version:pinned.version,archived:true})).status,200);
  const found=await list('home','分母');
  assert.equal(found.rows[0].archived,1);assert.equal(found.rows[0].pinned,0);
  assert.equal((await list('other')).rows.length,0);
  const other=await list('other');
  assert.equal((await call({action:'read',id:lesson,epoch:other.epoch},'other')).status,404);
  assert.equal((await call({...edit,learner_id:'alice'},'other')).status,403);
  let profile;
  ctx.fetch=async(url,init)=>{profile=JSON.parse(init.body)._profile;return stream();};
  const next=await send(epoch,found.rows[0].version,'home',{concept:'刚才的题？',_profile:{class_context:['unsafe']}});
  await next.text();
  assert.equal(profile.class_context[0].q,'抽球概率题');
  assert.equal(profile.class_context[0].move,'probe');
  assert(!profile.remember);
  assert.equal((await read(epoch)).row.count,2);
  assert.equal((await send(epoch,row.version)).status,409);
  db.exec("DELETE FROM accounts WHERE uid='alice'");
  assert.equal(db.prepare('SELECT COUNT(*) n FROM classrooms').get().n,0);
});

test('deleted, cleared, revoked and logged out classrooms reject late writes',async()=>{
  for(const action of ['delete','clear','policy','logout']){
    const {call,send,list,read,lesson,db}=setup();
    const {epoch}=await list();
    const response=await send(epoch);
    const {row}=await read(epoch);
    assert.equal(row.turns[0].a,'');
    if(action==='logout')db.exec("DELETE FROM sessions WHERE tag='school'");
    else assert.equal((await call({action,id:lesson,epoch,version:row.version,confirm:true,enabled:false},'home')).status,200);
    assert.match(await response.text(),/"history":null/);
    const current=await list('home');
    if(['delete','clear'].includes(action))assert.equal(current.rows.length,0);
    else assert.equal((await read(current.epoch,'home')).row.turns[0].a,'');
    assert.equal((await send(epoch,row.version,'home')).status,409);
  }
});

test('rejection stores only the question; retry replaces it; opt-out is independent',async()=>{
  const {send,list,read,stream}=setup();
  const {epoch}=await list();
  ctx.fetch=async()=>stream('bad',{status:'failed',rejection:'evidence'});
  await (await send(epoch)).text();
  const {row}=await read(epoch);
  assert.equal(row.turns[0].a,'');
  ctx.fetch=async()=>stream();
  await (await send(epoch,row.version)).text();
  assert.equal((await read(epoch)).row.count,1);
  await (await send(epoch,'','home',{concept:'请不要保存',lesson:crypto.randomUUID()})).text();
  assert.equal((await list()).rows.length,1);
});

test('synchronous and stream transports share the writer and isolate new classrooms',async()=>{
  const {list,read,call,result,lesson}=setup();
  const {epoch}=await list();
  ctx.fetch=async(url,init)=>{
    assert.equal(JSON.parse(init.body)._profile.class_context.length,0);
    return Response.json({...result,presentations:[{content:'第一次'}]});
  };
  const ask=id=>call({concept:'数学',subject:'math',lesson:id,history:{epoch,base:''}},'home','/api/teach');
  const r=await (await ask(lesson)).json();
  assert(!r._thread && r.history.complete);
  assert.equal((await read(epoch)).row.turns[0].a,'第一次');
  await ask(crypto.randomUUID());
  assert.equal((await list()).rows.length,2);
});
