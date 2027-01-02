// Cloudflare Pages Advanced Mode, production deployment only.
// Static activities never send questions, answers or teaching notes to this worker.
const text = new TextEncoder();
const fields = new Set(['grade_level','cognitive_style','motivation','depth_pref','learning_rhythm',
  'time_preference','personality_pref','weak_subjects','strong_subjects','study_goal','extra_pref']);
const grades = new Map([['初中','middle_school'],['高中','high_school'],['大学本科','undergraduate'],
  ['考研','graduate_exam'],['通识素养','all_grades']]);
const day = 86400;
const uid = () => crypto.randomUUID().replaceAll('-', '');
const hex = bytes => Array.from(new Uint8Array(bytes), n => n.toString(16).padStart(2,'0')).join('');
const guest = () => 'web_' + uid();
const response = (body, status=200, cookie) => {
  const headers = new Headers({'Cache-Control':'private, no-store', 'X-Content-Type-Options':'nosniff',
    'Referrer-Policy':'no-referrer', 'Content-Security-Policy':"default-src 'none'; frame-ancestors 'none'"});
  if (cookie !== undefined) headers.set('Set-Cookie',
    '__Host-paeg=' + cookie + '; HttpOnly; Secure; SameSite=Lax; Path=/; Max-Age=' + (cookie ? 7*day : 0));
  return Response.json(body, {status, headers});
};
const fail = (error, status=400) => response({ok:false,error},status);
const plain = (s,n) => typeof s === 'string' && s.length <= n && !/[<>\u0000-\u0008]/.test(s);
const object = v => v && typeof v === 'object' && !Array.isArray(v);
const signedOut = () => response({ok:true,learner_session:guest()},200,'');

async function account(req, env) {
  const url = new URL(req.url), path = url.pathname, method = req.method;
  const db = env.PAEG_DB;
  if (!db || !env.PAEG_AUTH) {
    if (path === '/api/health') return response({preview:true,accounts:false});
    return fail('当前站点未启用体验账户。',503);
  }
  let data = {};
  if (method !== 'GET') {
    if (req.headers.get('Origin') !== url.origin || req.headers.get('Sec-Fetch-Site') === 'cross-site')
      return fail('请从当前站点提交。',403);
    if (!/^application\/json(?:;|$)/i.test(req.headers.get('Content-Type')||'')) return fail('需要 JSON。',415);
    const teaching=path==='/api/teach' || path==='/api/teach/stream';
    const media=path==='/api/ocr'||path==='/api/diagram'||teaching;
    const bytes=Number(req.headers.get('Content-Length') || Infinity);
    if (bytes > (media ? 1280*1024 : path.startsWith('/api/lesson_prep/') ? 192*1024 : 16384))
      return fail('请缩短内容或裁剪图片。',413);
    try { data = await req.json(); } catch { return fail('格式有误。'); }
    if (!object(data)) return fail('格式有误。');
    if (teaching && bytes>16384) {
      const {image,...rest}=data;
      if (!image || text.encode(JSON.stringify(rest)).length>16384) return fail('请缩短内容。',413);
    }
  }
  const secret = await crypto.subtle.importKey('raw',text.encode(env.PAEG_AUTH),{name:'HMAC',hash:'SHA-256'},false,['sign']);
  const tag = async (kind, value) => hex(await crypto.subtle.sign('HMAC',secret,text.encode(kind+'\0'+value)));
  const now = Math.floor(Date.now()/1000);
  const cookie = (req.headers.get('Cookie') || '').match(/(?:^|;\s*)__Host-paeg=([0-9a-f]{64})(?:;|$)/)?.[1];
  const session = cookie ? await tag('session',cookie) : null;
  const stmt = (sql,...args) => db.prepare(sql).bind(...args);
  if (path === '/api/logout' && method === 'POST') {
    if (session) await stmt('DELETE FROM sessions WHERE tag=?',session).run();
    return signedOut();
  }
  if (method === 'POST' && (path === '/api/register' || path === '/api/login')) {
    if (typeof data.identifier !== 'string' || !/^[\p{L}\d_@.+-]{3,80}$/u.test(data.identifier)
      || typeof data.verifier !== 'string' || !/^[0-9a-f]{64}$/.test(data.verifier))
      return fail('请使用 3 至 80 位化名，并通过本页登录。');
    const signup = path === '/api/register';
    const nick = String(data.nickname||'').trim() || '学习者';
    if (signup && !plain(nick,30)) return fail('昵称最多 30 个字符，请勿输入标签。');
    const id = await tag('name',data.identifier.normalize('NFKC').toLowerCase());
    const network = await tag('network',req.headers.get('cf-connecting-ip') || 'test');
    const rate = await stmt('INSERT INTO attempts VALUES(?,?,1) ON CONFLICT(network_tag) DO UPDATE SET '+
      'hits=CASE WHEN until_time<=? THEN 1 ELSE hits+1 END, '+
      'until_time=CASE WHEN until_time<=? THEN excluded.until_time ELSE until_time END RETURNING hits',
      network,now+600,now,now).first();
    if (rate.hits>30) return fail('操作频繁，请十分钟后再试。',429);
    // Bound retained records. A foreign key cascades account deletion to every session.
    await db.batch([
      stmt('DELETE FROM attempts WHERE until_time<=?',now),
      stmt('DELETE FROM sessions WHERE expires<=?',now),
      stmt('DELETE FROM practice WHERE at<?',now-30*day),
      stmt('DELETE FROM study_notes WHERE at<?',now-30*day),
      stmt('DELETE FROM inference_usage WHERE until_time<=?',now),
      stmt('DELETE FROM accounts WHERE touched<?',now-90*day)
    ]);
    const password = await tag('password',id+'\0'+data.verifier);
    const token = uid()+uid();
    const tokenTag = await tag('session',token);
    const current = signup ? {uid:'u'+uid(),nickname:nick} :
      await stmt('SELECT uid,nickname FROM accounts WHERE identifier_tag=? AND password_tag=?',id,password).first();
    if (!current) return fail('账号或密码不正确。',401);
    const changes = [];
    if (signup) changes.push(stmt('INSERT INTO accounts(uid,identifier_tag,password_tag,nickname,created,touched) VALUES(?,?,?,?,?,?)',
      current.uid,id,password,nick,now,now));
    else changes.push(stmt('UPDATE accounts SET touched=? WHERE uid=?',now,current.uid));
    if (session) changes.push(stmt('DELETE FROM sessions WHERE tag=?',session));
    changes.push(stmt('INSERT INTO sessions VALUES(?,?,?)',tokenTag,current.uid,now+7*day));
    try { await db.batch(changes); }
    catch (e) {
      if (signup && /UNIQUE constraint failed: accounts\.identifier_tag/.test(String(e))) return fail('该化名已注册，请登录或换一个。',409);
      throw e;
    }
    const shelf = typeof liveRequest==='function' ? {history_api:1,shelf_scope:await tag('browser-history',tokenTag)} : {};
    return response({ok:true,user_id:current.uid,nickname:current.nickname,...shelf},200,token);
  }
  const user = session && await stmt('SELECT a.uid,a.nickname,a.grade,a.description,a.answers FROM accounts a '+
    'JOIN sessions s ON s.uid=a.uid WHERE s.tag=? AND s.expires>?',session,now).first();
  if (typeof liveRequest==='function') {
    const live=await liveRequest({req,env,db,stmt,user,session,method,path,data,now,tag});
    if (live) return live;
  }
  if (path === '/api/health' && method === 'GET') return response({
    status:'ok',version:'1.4.0',preview:true,accounts:true,learner_session:user?.uid || 'web_guest'});
  const match = path.match(/^\/api\/profile\/(u[a-f0-9]{32})(\/(?:questionnaire|practice|memory))?$/);
  if (!user || !match || match[1]!==user.uid) return fail('请先登录当前账号。',403);
  const progress = async () => {
    const enabled = await stmt('SELECT uid FROM remember WHERE uid=?', user.uid).first();
    const recent = enabled ? await stmt('SELECT course,outcome,at FROM practice WHERE uid=? AND at>=? ORDER BY at DESC LIMIT 6',
      user.uid,now-30*day).all() : null;
    return {remember:!!enabled,practice:recent?.results || []};
  };
  if (match[2]==='/memory') {
    if (method==='PUT' && typeof data.remember==='boolean') {
      await stmt(data.remember ? 'INSERT OR IGNORE INTO remember VALUES(?)' : 'DELETE FROM remember WHERE uid=?', user.uid).run();
    } else if (method==='DELETE' && data.confirm===true) {
      await stmt('DELETE FROM practice WHERE uid=?',user.uid).run();
    } else return fail('请确认记忆设置。');
    return response({ok:true,...await progress()});
  }
  if (match[2]==='/practice') {
    if (method!=='POST' || !['bio.resp','bio.photo','bio.osmosis','math.slope','math.cond','physics.force'].includes(data.course)
      || !['retry','transfer'].includes(data.outcome)) return fail('练习范围无效。');
    const result = await stmt('INSERT OR REPLACE INTO practice(uid,course,outcome,at) SELECT uid,?,?,? FROM remember WHERE uid=?',
      data.course,data.outcome,now,user.uid).run();
    if (!result.meta.changes) return fail('记忆未开启。',409);
    return response({ok:true,...await progress()});
  }
  if (match[2]) {
    const a=data.answers;
    if (!['POST','PUT'].includes(method) || !object(a) || Object.keys(a).length===0 ||
        !Object.entries(a).every(([k,v])=>fields.has(k) && (['weak_subjects','strong_subjects'].includes(k)
          ? Array.isArray(v) && v.length<=30 && v.every(x=>plain(x,60))
          : plain(v,k==='extra_pref'?500:80)))) return fail('请核对问卷内容。');
    await stmt('UPDATE accounts SET answers=?,grade=?,touched=? WHERE uid=?',JSON.stringify(a),grades.get(a.grade_level)||user.grade,now,user.uid).run();
  } else if (method==='GET') {
    return response({nickname:user.nickname,self_description:user.description,grade_level:user.grade,
      questionnaire_answers:JSON.parse(user.answers),subjects_mastery:{},...await progress()});
  } else if (method==='PUT') {
    const desc=data.self_description ?? user.description, grade=data.grade_level ?? user.grade;
    if (!plain(desc,800) || !plain(grade,60)) return fail('个人描述最多 800 字，不支持标签。');
    const nickname = data.nickname ?? user.nickname;
    if (!plain(nickname,30) || !nickname.trim()) return fail('请使用 1 至 30 个字符的昵称。');
    await stmt('UPDATE accounts SET description=COALESCE(?,description),grade=COALESCE(?,grade),'+
      'nickname=COALESCE(?,nickname),touched=? WHERE uid=?',
      data.self_description ?? null,data.grade_level ?? null,data.nickname?.trim() ?? null,now,user.uid).run();
  } else if (method==='DELETE' && data.confirm===true) {
    await db.batch([stmt('DELETE FROM inference_usage WHERE bucket=?','extra:'+user.uid),
      stmt('DELETE FROM accounts WHERE uid=?',user.uid)]);
    return signedOut();
  } else return fail('请求未执行。',405);
  return response({ok:true});
}

export default {
  async fetch(request,env) {
    if (!new URL(request.url).pathname.startsWith('/api/')) return env.ASSETS.fetch(request);
    try { return await account(request,env); }
    catch { return fail('账号服务暂不可用，请稍后重试。',503); }
  }
};
