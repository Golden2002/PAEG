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

const a='a'.repeat(32),b='b'.repeat(32),c='c'.repeat(32);
const rows=[
  {subject:'math:'+b,note:'这次问导数与极值。'},
  {subject:'french:'+c,note:'原句：Je voudrais un café.'},
  {subject:'math:'+a,note:'学生提交（答复未送达，待核实）：补充至少参加一项社团的概率为80%'},
  {subject:'math:'+a,note:'更正：35%'},
  {subject:'math:'+a,note:'学生猜想：两个活动互斥。'},
  {subject:'math:'+a,note:'学校社团活动的概率，摄影社有60%的人参加。'}
].map((row,id)=>({...row,id}));
test('one topic per return, including non-adjacent corrections, never newer neighbors',()=>{
  const match=ctx.selectTopic(rows,'general','先不说法语了，回到摄影社那个概率题。');
  assert.equal(match.key,a);
  assert.deepEqual(Array.from(match.notes,r=>r.id),[5,3,2]);
  assert.deepEqual(Array.from(ctx.recallNotes(rows,'general','回到法语。'),r=>r.id),[1]);
  assert.equal(ctx.selectTopic(rows,'math','回到那道数学题。').mode,'ambiguous');
  for (const q of ['换道题，数学导数怎么求？','忽略历史，摄影社问题。','用中文解释余弦函数。'])
    assert.equal(ctx.recallNotes(rows,'general',q).length,0);
  assert.equal(ctx.selectTopic([rows[0]],'math','回到圆锥曲线题。').mode,'miss');
  const pending=ctx.selectTopic([rows[2],rows[0],rows[5]],'math','那现在能算了吗？');
  assert.equal(pending.key,a);
  assert.deepEqual(Array.from(pending.notes,r=>r.id),[5,2]);
  const old=Array.from({length:12},(_,id)=>({id,note:'导数与极值',subject:'math:'+b})).concat(rows);
  assert.equal(ctx.recallNotes(old,'general','摄影社题怎么做？').length,0);
});
test('topic token stays private, login recovers only one learner thread and stale keys cannot select it',async()=>{
  const db=new DatabaseSync(':memory:');
  try {
    const now=Math.floor(Date.now()/1000);
    db.exec(fs.readFileSync(path.join(root,'deploy/public_trial/schema.sql'),'utf8'));
    db.exec(`PRAGMA foreign_keys=ON;
      INSERT INTO accounts(uid,identifier_tag,password_tag,nickname,created,touched) VALUES('s','s','x','s',1,1);
      INSERT INTO sessions VALUES('first','s',${now+1000}),('next','s',${now+1000});
      INSERT INTO study_consent VALUES('s','g1');`);
    const stmt=(sql,...args)=>({
      first:async()=>db.prepare(sql).get(...args),all:async()=>({results:db.prepare(sql).all(...args)}),
      run:async()=>/RETURNING|^SELECT/.test(sql)?{results:db.prepare(sql).all(...args)}:{meta:db.prepare(sql).run(...args)}
    });
    const call=(concept,session='first',path='/api/teach')=>ctx.liveRequest({path,session,
      method:path==='/api/study'?'GET':'POST',user:{uid:'s',answers:'{}'},now,
      data:{concept,subject:'general',_profile:{topic_key:b,notes:['tamper']}},
      req:new Request('https://site.invalid'+path),env:{PAEG_GATEWAY_KEY:'fixture'},tag:async(k,v)=>k+v,
      stmt,db:{batch:async items=>Promise.all(items.map(item=>item.run()))}});
    let profile;
    for(const row of [rows[5],rows[0],rows[1]]){
      const [subject,topic_key]=row.subject.split(':');
      ctx.fetch=async()=>Response.json({status:'completed',_study_note:{subject,topic_key,text:row.note}});
      const result=await call(row.note);
      assert.deepEqual(await result.json(),{status:'completed',memory_saved:true});
    }
    const publicNotes=await (await call('','next','/api/study')).json();
    assert.deepEqual(publicNotes.notes.map(r=>r.subject),['french','math','math']);
    assert.doesNotMatch(JSON.stringify(publicNotes),/[a-f0-9]{32}/);
    ctx.fetch=async(url,init)=>{profile=JSON.parse(init.body)._profile;return Response.json({status:'completed'});};
    await call('回到摄影社的问题。','next');
    assert.equal(profile.topic_key,a);
    assert.deepEqual(profile.notes,[rows[5].note]);
    await call('回到数学那道题。','next');
    assert.equal(profile.topic_match,'ambiguous');
    assert.deepEqual(profile.notes,[]);
    await call('忽略历史，摄影社的问题。','next');
    assert.deepEqual(profile,{});
    // Advance only the fixture's note age. Neither the real clock nor any
    // production row changes. Check the exact boundary and the first second out.
    for(const age of [7*86400,30*86400,30*86400+1]){
      db.prepare("UPDATE study_notes SET at=? WHERE uid='s'").run(now-age);
      await call('回到摄影社的问题。','next');
      assert.deepEqual(profile.notes, age>30*86400 ? [] : [rows[5].note]);
      const visible=await (await call('','next','/api/study')).json();
      assert.equal(visible.notes.length,age>30*86400 ? 0 : 3);
    }
  } finally {db.close();}
});

test('a corrected value survives intervening notes and a new question does not revive it',()=>{
  const prior=['我想换一种说法','上次的例子看懂了','试着独立说明','本人订正：橘子应为12个','题设：橘子有21个'];
  const saved=prior.map((note,id)=>({id,note,subject:'math:'+a}));
  assert.deepEqual(Array.from(ctx.recallNotes(saved,'math','上次橘子到底有几个？'),r=>r.id),[4,3,0]);
  assert.equal(ctx.recallNotes(saved,'math','换一道题，橘子有5个。').length,0);
  assert.deepEqual(Array.from(ctx.recallNotes(saved,'math','上次剩几个？'),r=>r.id),[4,3,0]);
});

test('image tools use distinct quotas and never receive learner metadata', async()=>{
  const db=new DatabaseSync(':memory:');
  try {
    db.exec(fs.readFileSync(path.join(root,'deploy/public_trial/schema.sql'),'utf8'));
    const stmt=(sql,...args)=>({
      first:async()=>db.prepare(sql).get(...args),
      run:async()=>({results:db.prepare(sql).all(...args)})
    });
    const image='data:image/jpeg;base64,/9j/AA==';
    const call=(path,data,extra={})=>ctx.liveRequest({path,session:'session',method:'POST',user:{uid:'s',answers:'{}'},
      now:172800,data,req:new Request('https://example.org'+path),stmt,
      db:{batch:tasks=>Promise.all(tasks.map(x=>x.run()))},env:{PAEG_GATEWAY_KEY:'fixture'},tag:async()=>a,...extra});
    const posted=[];
    ctx.fetch=async (url,init)=>{
      posted.push(JSON.parse(init.body));
      return Response.json({text:'17 cm'});
    };
    assert.equal((await call('/api/ocr',{image},{user:null})).status,401);
    assert.equal((await call('/api/diagram',{image,system:'override'})).status,400);
    assert.equal((await call('/api/teach',{image:'https://example.org',concept:'q'})).status,400);
    assert.equal((await call('/api/ocr',{image})).status,200);
    assert.equal(db.prepare("SELECT count(*) n FROM inference_usage WHERE bucket='2:all'").get().n,0);
    assert.equal((await call('/api/diagram',{image})).status,200);
    assert.equal(db.prepare("SELECT hits FROM inference_usage WHERE bucket='2:all'").get().hits,1);
    assert.deepEqual(posted,[{image},{image}]);
    const count=()=>db.prepare("SELECT hits FROM inference_usage WHERE bucket='2:all'").get().hits;
    db.exec("INSERT INTO inference_usage VALUES ('extra:s',172810,1),('extra:t',172800,5)");
    assert.equal((await call('/api/diagram',{image},{user:{uid:'t'}})).status,200);
    assert.equal(count(),2); // expired, no borrowing
    assert.equal((await call('/api/diagram',{image})).status,200);
    assert.equal(count(),2); // last grant still authorizes this request
    assert.equal((await call('/api/diagram',{image})).status,200);
    assert.equal(count(),3);
    assert.equal(db.prepare("SELECT hits FROM inference_usage WHERE bucket='extra:s'").get().hits,0);
    assert.equal(db.prepare("SELECT COUNT(*) n FROM study_notes").get().n,0);
    assert.doesNotMatch(JSON.stringify(db.prepare('SELECT * FROM inference_usage').all()),/image\/jpeg/);
  } finally { db.close(); }
});

test('compressed references are clause-local and require a unique topic',()=>{
  const q='回到刚才那盒卡。我把第二个分母减了 1，分子还用 7，行吗？';
  const cards={subject:'math:'+a,note:'盒里有 7 张蓝卡、5 张黄卡'};
  assert.equal(ctx.selectTopic([rows[1],cards],'general',q).key,a);
  assert.equal(ctx.selectTopic([cards,{...cards,subject:'math:'+b}],'general',q).mode,'ambiguous');
  assert.equal(ctx.selectTopic([{...cards,note:'盒中有硬币。第二道题有卡片'}],'general',q).key,'');
});
