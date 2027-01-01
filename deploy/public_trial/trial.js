/* Public edition: local activities only. Only explicit account routes may contact a same-origin D1-backed service. */
(() => {
  'use strict';
  const accounts = !!globalThis.document?.querySelector('meta[name="paeg-accounts"]');
  const net = window.fetch.bind(window);
  const catalogue = net('/courses.json').then(r => r.json());
  const json = (data, status=200) => new Response(JSON.stringify(data), {
    status, headers:{'Content-Type':'application/json; charset=utf-8'}
  });
  const hooks = {
    'bio.resp': ['晴天的叶片也在进行细胞呼吸。', '把放氧与耗氧看作同时发生的两笔收支。'],
    'bio.photo': ['树干增加的碳主要来自空气中的二氧化碳。', '考虑树干的干重。若排除水分，碳原子会从哪里进入植物体？'],
    'bio.osmosis': ['撒盐后，黄瓜表面的盐溶于水，细胞外溶液变浓。部分水从细胞内移出，黄瓜逐渐变软。', '先只看具有完整细胞膜的细胞，并比较处理前后的外界溶液。'],
    'math.slope': ['从平均速度入手，逐渐缩短时间间隔。在位移对时间可导时，平均速度的极限就是瞬时速度。', '用两次测量得到平均速度。现在让第二次测量越来越接近第一次。'],
    'physics.force': ['在相同合力下，空车质量较小，加速度较大。让满载的车获得相同加速度，需要更大的合力。', '把质量改为原来的两倍，合力保持不变，再比较两车的加速度。'],
    'math.cond': ['红色牌共有 26 张，其中红桃 13 张。已知抽到红色牌，抽到红桃的概率为 13/26，即 1/2。', '先移走所有黑色的牌。现在有多少张牌仍有可能被抽到？']
  };
  const contrasts = {
    'bio.resp':'甲叶片每小时光合放氧和呼吸耗氧分别为 10、4 毫升，乙叶片分别为 7、1 毫升。两者的净放氧量都是 6 毫升。只看传感器读数，能分辨哪片叶的呼吸更旺盛吗？',
    'bio.photo':'若给根部供应充足的水和矿质元素，却降低空气中二氧化碳的浓度，叶片能否持续以原来的速率合成糖？请指明受到限制的原料。',
    'bio.osmosis':'把两块大小相近的马铃薯条分别浸入清水和浓蔗糖溶液中。若只允许水通过细胞膜，你会怎样用称量结果判断水的净移动方向？',
    'math.slope':'若位移 s(t)=3t²，在 t=1 到 t=1+h 之间，平均速度为 6+3h。把 h 依次换成 0.1 和 0.01，你预计 t=1 时的瞬时速度是多少？',
    'physics.force':'两辆质量分别为 1 千克、3 千克的小车都受到向右 6 牛的合力。先算出它们的加速度，再判断仅凭这些条件能否比较它们此刻的速度。',
    'math.cond':'袋中有三枚红色圆片、两枚蓝色圆片和一枚红色方片。每枚等可能被抽到。已知抽到的是红色，取到圆片的概率是多少？若先知道是圆片，问题又会怎样变化？'
  };
  let last;
  const assigned = new Map(), count = new Map();
  // One authenticated learner per page. Only a six-topic code and a teaching
  // move can be written with the learner's consent, never the answer or score.
  let owner = '', remember = false, practice = [], prefs = {}, revision = 0;
  const titles = new Map();
  catalogue.then(list => list.forEach(c => titles.set(c.id,c.title)));
  function showMemory(summary) {
    remember = summary.remember === true;
    practice = remember && Array.isArray(summary.practice) ? summary.practice : [];
    const toggle = document.getElementById('practice-remember');
    toggle.checked = remember;
    document.getElementById('practice-remove').hidden = !practice.length;
    document.getElementById('practice-list').textContent = practice.length
      ? practice.map(p=>(titles.get(p.course)||'课题')+' · '+(p.outcome==='retry'?'下次先复习':'下次换个情境')).join('\n')
      : remember ? '完成一次随堂小测后，可在此查看下次建议。' : '当前不保存跨课练习建议。';
  }
  async function editMemory(method, data) {
    const before = revision, toggle = document.getElementById('practice-remember');
    toggle.disabled = true;
    try {
      const r = await net('/api/profile/'+owner+'/memory', {method,headers:{'Content-Type':'application/json'},
        body:JSON.stringify(data),redirect:'error'});
      if (!r.ok) throw Error();
      const result = await r.json();
      if (before===revision) { revision++; showMemory(result); }
    } catch {
      if (before===revision) {
        toggle.checked = remember;
        document.getElementById('practice-list').textContent='设置未保存，请刷新后重试。';
      }
    } finally { toggle.disabled = false; }
  }
  if (accounts) {
    window.PaegPractice = {
      clear() {
        revision++; owner=''; prefs={}; last=null; count.clear(); assigned.clear();
        showMemory({});
      },
      profile(id, profile) {
        revision++; owner=id; prefs=profile.questionnaire_answers || {};
        showMemory(profile);
      },
      update(answers) { prefs=answers || {}; }
    };
    document.addEventListener('DOMContentLoaded', () => {
      document.getElementById('practice-remember').onchange = e => {
        if (!e.target.checked && practice.length && !confirm('关闭后会清空全部跨课建议，是否继续？')) {
          e.target.checked = true; return;
        }
        editMemory('PUT',{remember:e.target.checked});
      };
      document.getElementById('practice-remove').onclick = () => {
        if (confirm('清除所有练习建议？账号和问卷将保留。')) editMemory('DELETE',{confirm:true});
      };
    });
  }
  async function noteOutcome(course, correct) {
    if (!owner || !remember || !course) return '';
    const before = revision;
    try {
      const res = await net('/api/profile/'+owner+'/practice', {method:'POST',redirect:'error',
        headers:{'Content-Type':'application/json'},body:JSON.stringify({course,outcome:correct?'transfer':'retry'})});
      if (!res.ok) throw Error();
      const result = await res.json();
      if (before!==revision) return '';
      showMemory(result);
      return correct?' 下次先尝试新情境。':' 下次先从关键条件开始复习。';
    } catch { return ' 本次建议未保存。'; }
  }
  function adapt(c, input) {
    const prior = practice.find(x=>x.course===c.id);
    const start = '### '+c.title+'\n\n';
    const hint = c.scaffold;
    const challenge = contrasts[c.id];
    const help = '可输入“提示”“举例”或“完整讲解”，也可进入随堂小测。';
    if (/完整讲解|从头讲|不参考记录/.test(input)) return null;
    if (/提示|举例|例子/.test(input)) return [start+(/提示/.test(input)?hint:c.example),help];
    const reason = [];
    let task = c.ask;
    if (prior?.outcome==='retry') {
      reason.push('上次同课练习需要再核对条件');
      task = c.misconception+'\n\n'+hint;
    } else if (prior?.outcome==='transfer') {
      reason.push('上次同课练习答对了，先换一个情境');
      task = challenge;
    } else if (prefs.depth_pref==='深入钻研') {
      reason.push('你选择了深入钻研');
      task = challenge+'\n\n改变哪一个条件会使你的结论不再成立？';
    } else if (prefs.depth_pref==='基础入门') {
      reason.push('你选择了基础入门');
      task = hint+'\n\n'+c.ask;
    }
    const style = {
      '视觉型':'请先画两列，分别写出已知条件和需要推断的量，再用箭头连接它们。',
      '动觉型':'请先写下预测，再改变一个条件，比较两次判断。',
      '阅读型':'请用自己的话改写题意，指出哪一句话给出了关键条件。',
      '听觉型':'请把你的推理说给同学听，特别说明从哪一步得到了结论。'
    }[prefs.cognitive_style];
    if (style) reason.push('参考你选择的表达方式');
    if (prefs.learning_rhythm==='短') reason.push('本次先解决一个问题');
    if (!reason.length) return null;
    return [start+task,style || '请先独立作出判断，再对照解释。','**本次安排**　'+reason.join('，')+'。'+help];
  }

  function choose(courses, input) {
    const text = String(input || '').replace(/\s+/g,'');
    const direct = courses.find(c => text.startsWith(c.title+'·'));
    if (direct) return direct;
    const matched = courses.filter(c => c.aliases.some(a=>text.includes(a)));
    if (matched.length===1) return matched[0];
    if (/黄瓜|撒盐/.test(text)) return courses.find(c=>c.id==='bio.osmosis');
    if (/扑克牌|红桃/.test(text)) return courses.find(c=>c.id==='math.cond');
    if (/满载|空车/.test(text)) return courses.find(c=>c.id==='physics.force');
    if (/树木增重|树干/.test(text)) return courses.find(c=>c.id==='bio.photo');
    if (/瞬时速度|割线/.test(text)) return courses.find(c=>c.id==='math.slope');
    if (/白天.*呼吸|净放氧/.test(text)) return courses.find(c=>c.id==='bio.resp');
    return null;
  }
  const event = (name, data) => 'event: '+name+'\ndata: '+JSON.stringify(data)+'\n\n';
  function teach(courses, text) {
    const c = choose(courses,text) || (/完整讲解|从头讲|不参考记录/.test(text) ? last : null);
    const sections = [];
    if (c) {
      last=c;
      const tailored = owner && adapt(c,text);
      if (tailored) sections.push(...tailored);
      else sections.push('### '+c.title+'\n\n'+c.ask, hooks[c.id][0]+' '+c.explain,
        '**换一个情境**　'+c.example+'\n\n'+c.misconception,
        '**请你试一试**　'+c.transfer+'\n\n可选择“随堂小测”作答，也可以输入“提示”或“举例”。');
    } else if (last && /提示|不理解|没懂|不明白|换种|再讲/.test(text)) {
      sections.push('**'+last.title+' · 提示**　'+hooks[last.id][1]+'\n\n'+last.scaffold);
    } else if (last && /例子|举例|再来一个/.test(text)) {
      sections.push('**变式练习**　'+contrasts[last.id], last.scaffold);
    } else {
      sections.push('本页提供六节预设体验课，不能自动判断开放式回答。请从下列课题中选择一项，或在教师工作台中整理自己的材料。', courses.map(x=>x.title).join('、')+'。');
    }
    const body = sections.map((content,i)=>event('presentation',{step_id:i+1,content})).join('')
      + event('done',{status:'completed',preview:true});
    return new Response(body,{headers:{'Content-Type':'text/event-stream; charset=utf-8'}});
  }
  window.fetch = async (input, init={}) => {
    const url = new URL(input instanceof Request ? input.url : input, location.href);
    if (url.origin !== location.origin) throw new TypeError('公开试用不连接外部服务');
    const path = url.pathname;
    if (!path.startsWith('/api/') && !path.startsWith('/agent/')) return net(input,init);
    if (init.signal?.aborted) throw new DOMException('已停止','AbortError');
    if (accounts && (['/api/health','/api/login','/api/register','/api/logout'].includes(path) || path.startsWith('/api/profile/'))) {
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
      return net(input,{...init,credentials:'same-origin',cache:'no-store',redirect:'error'});
    }
    if (path==='/api/health') return json({status:'ok',preview:true});
    if (path==='/api/quote') return json({text:'先说说你观察到了什么，再解释它为何发生。',author:'课堂提示'});
    if (path==='/api/subject-tree') return json({subjects:{biology:{label:'生物学'},math:{label:'数学'},physics:{label:'物理'}}});
    const courses = await catalogue;
    if (path==='/api/courses') return json({courses,preview:true});
    const data = JSON.parse(init.body || '{}');
    if (path==='/api/teach/stream') return teach(courses,String(data.concept || ''));
    if (path==='/api/teach/quiz/next') {
      const c = choose(courses,data.concept) || last || courses[0];
      const n = count.get(c.id)||0;
      const item = c.items[n % c.items.length];
      const quiz_id = crypto.randomUUID();
      if (assigned.size>=32) assigned.delete(assigned.keys().next().value);
      assigned.set(quiz_id,{...item,course:c.id});
      count.set(c.id,n+1);
      return json({quiz_id,kind:'objective',concept:c.title,stem:item.stem,options:item.options});
    }
    if (path==='/api/teach/quiz/answer') {
      const item = assigned.get(data.quiz_id);
      if (!item) return json({error:'expired'},410);
      if (!Number.isInteger(data.selected_idx) || data.selected_idx<0 || data.selected_idx>3)
        return json({error:'请选择一个答案。'},400);
      assigned.delete(data.quiz_id);
      const next = await noteOutcome(item.course,item.answer===data.selected_idx);
      return json({kind:'objective',correct:item.answer===data.selected_idx,explanation:item.why,
        feedback_zh:'参考选项 '+('ABCD'[item.answer])+'。体验题待教师审校，本次作答不计入掌握度。'+next});
    }
    return json({error:'此功能需要部署完整服务。'},403);
  };
})();
