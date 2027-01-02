/* Émile Novis · 观察手记。使用同源工具和本地插图，不向第三方传输对话。 */
'use strict';
const ReadingRoom = (() => {
  const byId = id => document.getElementById(id);
  const root = document.documentElement;
  const grade = byId('grade-select');
  const opening = byId('opening');
  const note = byId('rr-toolbar-note');
  const material = byId('rr-material');
  const menu = byId('rr-side');
  const workbench = byId('workbench');
  const consent = byId('rr-consent');
  const form = byId('rr-transfer-form');
  const transfer = byId('studio-transfer');
  const status = byId('rr-status');
  const scope = byId('rr-scope');
  const links = {studio: '教师工作台', materials: '编排与导出课件', review: '课程审校'};
  const importKey = 'paeg.materials.transfer.v1';
  const topics = [
    ['biology', '细胞呼吸', '白天，植物也会呼吸吗？', '晴天的树叶在释放氧气。仅凭这一点，能否判断叶片里的细胞呼吸停止了？'],
    ['biology', '光合作用', '树木增重，土壤减轻吗？', '一棵树长大了，树干多出的碳从哪里来？试着用光合作用追踪一个碳原子的去向。'],
    ['biology', '渗透作用', '黄瓜撒盐，水从哪里来？', '同样的黄瓜，浸在清水和浓盐水中会有何不同？从渗透作用说说你的猜想。'],
    ['math', '函数导数', '一瞬间的速度怎么测？', '当观测的时间间隔越来越短，路程曲线上的割线会怎样变化？试用函数导数解释。'],
    ['physics', '牛顿第二定律', '推满载的车，为什么更费力？', '如果空车和满载的车受到相同的合力，哪辆车更快提速？试用牛顿第二定律解释。'],
    ['math', '条件概率', '知道是红牌，机会变了吗？', '从一副去掉大小王的扑克牌中抽一张，已知它是红色。抽中红桃的条件概率是多少？']
  ];
  const modes = {
    chat: ['闲聊', '今天，你在想什么？', '可以从一件小事说起，也可以谈谈最近读到的一句话。', '我们聊聊好奇心是怎样产生的吧。'],
    answer: ['找答案', '哪道题让你停了下来？', '写下题目、已知条件和你试过的步骤，看看哪些推理需要核对。', '一条直线的斜率为 2，经过点 (1, 3)，请给出方程和推导过程。'],
    method: ['学习方法', '下一次，想学得怎样？', '说说你已有的基础、希望达到的目标，以及每周能用来学习的时间。', '每周有三小时，怎样用四周复习高中生物的细胞代谢？'],
    knowledge: ['知识库', '想找哪一份资料？', '输入课题、概念或文件关键词，查找已有的学习资料。', '查找关于细胞呼吸的学习资料。'],
    affection: ['倾诉', '慢慢说，我在听。', '从你愿意分享的部分开始。请保护好自己和他人的隐私。', '最近我学习时很难集中注意力，想聊一聊。']
  };
  const commands = {
    lesson: '我要备课：', handout: '生成讲义：', ppt: '生成PPT：',
    video: '生成教学视频：', manim: '生成数学动画：', kmap: '生成思维导图：'
  };
  const cmdValue = Object.values(commands);
  const isCommand = text => cmdValue.find(prefix => text.startsWith(prefix));
  const el = (type, text, className) => {
    const node = document.createElement(type);
    if (text != null) node.textContent = text;
    if (className) node.className = className;
    return node;
  };
  function button(text, click) {
    const btn = el('button', text, 'rr-btn');
    btn.type = 'button';
    btn.addEventListener('click', click);
    return btn;
  }
  function fill(value) {
    questionInput.value = value;
    questionInput.dispatchEvent(new Event('input'));
    questionInput.focus();
    questionInput.setSelectionRange(value.length, value.length);
  }

  // 对话允许 Markdown 结构。仅重建列出的元素，移除事件、表单、样式及外部媒体。
  const tags = new Set('p h1 h2 h3 h4 h5 h6 a em strong i b br hr code pre ul ol li blockquote table thead tbody th tr td div span small sub sup del s details summary mark'.split(' '));
  function markdown(source) {
    const template = document.createElement('template');
    template.innerHTML = marked.parse(String(source));
    const out = el('div');
    function append(target, node, depth) {
      if (node.nodeType === Node.TEXT_NODE) { target.append(node.data); return; }
      if (node.nodeType !== Node.ELEMENT_NODE || depth > 50) return;
      const tag = node.localName;
      if (tag === 'video' || tag === 'img') {
        try {
          const url = new URL(node.getAttribute('src') || '', location.href);
          if (url.origin !== location.origin || !/^https?:$/.test(url.protocol)) return;
          const media = el(tag);
          if (tag === 'video') media.controls = true;
          else media.alt = node.getAttribute('alt') || '';
          media.src = url.href;
          target.append(media);
        } catch { /* 忽略无效地址。 */ }
        return;
      }
      if (!tags.has(tag)) return;
      const copy = el(tag);
      if (tag === 'a') {
        try {
          const link = new URL(node.getAttribute('href') || '', location.href);
          if (link.protocol === 'https:' || (link.protocol === 'http:' && link.origin === location.origin)) {
            copy.href = link.href;
            copy.rel = 'noopener noreferrer';
            copy.target = '_blank';
            if (link.origin === location.origin && node.hasAttribute('download')) copy.download = '';
          }
        } catch { /* 无效链接仅显示文本。 */ }
      }
      for (const child of node.childNodes) append(copy, child, depth + 1);
      target.append(copy);
    }
    for (const child of template.content.childNodes) append(out, child, 0);
    return out.innerHTML;
  }

  // 以银杏扇形轮廓和叶脉、割线、力矢量绘制三幅课题插图。
  function plate(subject) {
    const lines = (count, fn) => Array.from({length: count}, (_, i) => fn(i)).join('');
    const strokes = lines(75, i => `<path d="M${i * 4 - 100} 215l130 -224"/>`);
    const sun = `<defs><clipPath id="sun"><circle cx="104" cy="108" r="91"/></clipPath></defs>
      <circle cx="104" cy="108" r="91" fill="var(--sun)" stroke="none"/>
      <g stroke="var(--clay)" stroke-width=".65" opacity=".5" clip-path="url(#sun)">${strokes}</g>
      <g opacity=".45" stroke-width=".8"><path stroke-dasharray="3 4" d="M18 244h290M28 259V15"/>
      <path d="M21 34h14M28 27v14M280 244h14M287 237v14"/></g>`;
    let figure;
    if (subject === 'book') {
      const leaves = lines(17, i => `<path d="M49 ${72+i*8}q56 -12 121 18q65 -30 121 -18"/>`);
      figure = `<g transform="rotate(-9 170 150)">
        <path d="M23 73q72 -22 147 17q75 -39 147 -17v161q-72 -21 -147 13q-75 -34 -147 -13Z" stroke-width="2" fill="var(--ink-wash)"/>
        <path d="M37 56q67 -20 133 16q66 -36 133 -16v162q-67 -19 -133 15q-66 -34 -133 -15Z" fill="var(--surface)" stroke-width="1.6"/>
        <g stroke-width=".85">${leaves}</g>
        <path d="M170 72v161M25 238q65 -20 145 15q80 -35 145 -15" stroke-width="1.5"/>
        <path d="M225 51v94l10 -11l10 8V47Z" fill="var(--clay)" stroke="none"/></g>`;
    } else if (subject === 'biology') {
      function vein(i) {
        const t = i / 112;
        const a = (t - .5) * 2.81;
        const r = 150 + 23 * Math.sin(t * Math.PI) - 32 * Math.exp(-((i - 52) ** 2) / 6)
          + 4.3 * Math.sin(29 * t) + 2.4 * Math.sin(i * 1.42) + 1.65 * Math.cos(i * .77);
        const x = Math.round(170 + r * Math.sin(a));
        const y = Math.round(201 - r * Math.cos(a));
        return [x, y, `C${173 + Math.round(76 * Math.sin(a))} ${144 + Math.round(28 * a * a)} ${x - Math.round(16 * Math.sin(a))} ${y + 36} ${x} ${y}`];
      }
      figure = `<g transform="translate(9 -2) rotate(-16 170 170)">
        <path d="M206 267Q167 225 170 200Q173 225 209 265Z" fill="currentColor"/>
        <path d="M170 201${vein(0)[2]}${lines(113,i => 'L'+vein(i).slice(0,2).join(' '))}Q330 218 170 201Z" fill="var(--ink-wash)" stroke-width="1.3"/>
        <g>${lines(113, i => `<path stroke-width="${i % 5 ? '.89' : '1.64'}" d="M170 201${vein(i)[2]}"/>`)}</g>
        </g>
        <path d="M204 83l38-54h77" stroke="var(--clay)" stroke-width=".9"/>
        <text x="242" y="23" style="font:italic 12px Georgia,serif" fill="var(--clay)" stroke="none">Ginkgo biloba</text>
        <circle cx="204" cy="83" r="3" fill="var(--clay)" stroke="none"/>`;
    } else if (subject === 'math') {
      figure = `<path d="M44 202Q159 234 284 25" stroke-width="3"/>
        <path stroke-dasharray="4 4" d="M160 243v-70h87v70M247 243V81"/>
        <path d="M106 225L285 43" stroke-width="2" stroke="var(--clay)"/>
        <path d="M80 231l191 -131" stroke-width="1.7"/>
        <g fill="currentColor"><circle cx="160" cy="171" r="5"/><circle cx="247" cy="82" r="5"/></g>`;
    } else {
      figure = `<g stroke-width="2">
        <path d="M40 195h177v14H40zM55 195v-85h81v85m0-39h68v39m-149-85 81 85M55 195l81-85" fill="var(--ink-wash)"/>
        <circle cx="72" cy="226" r="17"/><circle cx="188" cy="226" r="17"/>
        <path d="M164 134h133l-16 -7m16 7-16 7" stroke="var(--clay)" stroke-width="3"/></g>`;
    }
    return `<svg viewBox="0 0 340 290" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round">${sun}${figure}</svg>`;
  }
  const greetings = {
    french: 'Bonjour ! Comment allez-vous ?',
    english: 'What did you do yesterday?',
    college_english: 'What did you do yesterday?',
    japanese: 'こんにちは。今日は何をしましたか。',
    german: 'Guten Tag! Wie geht es Ihnen?'
  };
  function selectedExample() {
    const key = subjectSelect.value;
    if (!key || currentMode !== 'teach' || window.PAEG_PREVIEW) return null;
    const subject = SUBJECT_LABELS[key] || subjectSelect.selectedOptions[0].text;
    const greeting = greetings[key];
    if (greeting) return [subject, greeting,
      '你可以直接对话，也可以写下自己的句子，请老师解释语法或帮你修改。',
      greeting, 'book'];
    const sample = topics.find(t => t[0] === key);
    if (sample) return [subject + '　/　' + sample[1],sample[2],sample[3],sample[2] + '\n' + sample[3],key];
    return [subject,'你想先讨论哪个问题？','你可以直接提问，也可以写下自己对某个概念的理解。','请先问我一个问题，了解我的' + subject + '基础。','book'];
  }
  let page = 0;
  let browsing = false;
  let continuing = false;
  function hasNotes(value) {
    if (continuing === value) return;
    continuing = value;
    if (opening.hasAttribute('data-welcome')) renderOpening();
  }
  const welcome = ['我是爱弥儿', '今天你想从什么问题开始学习？',
    '你可以直接提问。如果你还没有明确的学习目标，我们也可以一起商量。'];
  const topicButtons = topics.map(([subject, topic], i) => {
    const pick = () => {
      if (menu.open) menu.close();
      if (chatWin.querySelector('.msg')) {
        if (setPrompt(i)) {
          page = i;
          topicButtons.forEach((pair, n) => pair.forEach(b => b.setAttribute('aria-current', String(n === page))));
        }
        return;
      }
      browsing = true;
      page = i;
      if (selectedExample()) {
        subjectSelect.value = '';
        subjectSelect.dispatchEvent(new Event('change'));
      }
      changeMode();
    };
    const dot = button(String(i+1).padStart(2, '0'), pick);
    dot.setAttribute('aria-label', '查看问题 · ' + topic);
    byId('rr-dots').append(dot);
    const item = button(topic, pick);
    item.append(el('span', SUBJECT_LABELS[subject]));
    document.querySelector('.topic-index').append(item);
    return [dot, item];
  });
  function setPrompt(i) {
    const [subject, topic, title, clue] = topics[i ?? page];
    const selected = i === null && selectedExample();
    const value = selected?.[3] || modes[currentMode]?.[3] || topic + ' · ' + title + '\n' + clue;
    if (questionInput.value.trim() && !confirm('将输入框里的草稿替换为示例问题？')) return;
    if (!selected && currentMode === 'teach') {
      subjectSelect.value = subject;
      subjectSelect.dispatchEvent(new Event('change'));
    }
    fill(value);
    return true;
  }
  function renderOpening() {
    const selected = selectedExample();
    const home = window.PAEG_EDGE && currentMode === 'teach' && !selected && !browsing;
    const mode = selected || modes[currentMode] || (home ? welcome : null);
    opening.toggleAttribute('data-welcome', Boolean(home));
    opening.toggleAttribute('data-subject',!!selected);
    const [subject, topic, title, clue] = topics[page];
    root.dataset.mode = currentMode;
    chatWin.setAttribute('role','tabpanel');
    chatWin.setAttribute('aria-labelledby','rr-mode-' + currentMode);
    byId('rr-kicker').textContent = mode?.[0] || (SUBJECT_LABELS[subject] + '　/　' + topic);
    byId('rr-question').textContent = mode?.[1] || title;
    byId('rr-context').textContent = home && continuing
      ? '可以接着上次的问题问。想从头开始时，直接说“本轮忽略历史”。'
      : mode?.[2] || clue;
    byId('rr-name').textContent = 'Émile Novis';
    byId('rr-start').firstChild.data = home ? '浏览例题 ' : mode ? '写入示例 ' : '使用这个问题 ';
    byId('rr-drawing').innerHTML = plate(selected?.[4] || (mode ? 'biology' : subject));
    byId('rr-count').textContent = '选读';
    topicButtons.forEach((pair, i) => pair.forEach(b => b.setAttribute('aria-current', String(!home && i === page))));
  }
  function changeMode() {
    if (window.PAEG_EDGE) {
      for (const key of ['answer', 'chat']) byId('rr-mode-' + key).hidden = key !== currentMode;
    }
    renderOpening();
    document.querySelectorAll('.mode-btn').forEach(b => b.tabIndex = b.dataset.mode === currentMode ? 0 : -1);
    setResourcesMode(false);
    setDeepThink(false);
    note.textContent = '';
  }
  for (const tab of document.querySelectorAll('.mode-btn')) {
    tab.id = 'rr-mode-' + tab.dataset.mode;
    tab.setAttribute('aria-controls','chat-window');
  }
  if (window.PAEG_EDGE) {
    byId('rr-mode-teach').textContent = '课堂对话';
    byId('rr-mode-method').remove();
    for (const item of document.querySelectorAll('[data-aux]')) {
      item.hidden = false;
      item.onclick = () => {
        byId('tools-btn').click();
        byId('rr-mode-' + item.dataset.aux).click();
        questionInput.focus();
      };
    }
  }
  byId('rr-start').onclick = () => {
    if (!opening.hasAttribute('data-welcome')) return setPrompt(null);
    browsing = true;
    page = 0;
    renderOpening();
  };
  byId('rr-next').onclick = () => { page = (page + 1) % topics.length; changeMode(); };
  document.querySelector('.mode-switch').addEventListener('keydown', e => {
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) return;
    e.preventDefault();
    const tabs = [...e.currentTarget.children].filter(b => b.offsetWidth);
    const next = e.key === 'Home' ? 0 : e.key === 'End' ? tabs.length - 1
      : (tabs.indexOf(e.target) + (e.key === 'ArrowLeft' ? -1 : 1) + tabs.length) % tabs.length;
    tabs[next]?.click();
    tabs[next]?.focus();
  });
  // Keep the index in memory only. A new session or identity removes all
  // references. It indexes academic questions, never support conversations.
  const index = byId('rr-index');
  const questions = index.querySelector('ol');
  function indexQuestion(message, text) {
    const item = el('li');
    const go = button('', () => {
      if (!message.isConnected) { item.remove(); return; }
      if (menu.open) menu.close();
      message.tabIndex = -1;
      message.focus({preventScroll:true});
      message.scrollIntoView({block:'start'});
    });
    go.append(el('span', String(questions.childElementCount+1).padStart(2, '0')),
              el('span', String(text).trim().slice(0,120)));
    item.append(go);
    questions.append(item);
    index.hidden = false;
    questions.scrollTop = questions.scrollHeight;
  }
  const mobile = matchMedia('(max-width: 850px)');
  const sidebar = document.querySelector('.sidebar');
  function moveSidebar() {
    if (menu.open) menu.close();
    if (mobile.matches) menu.append(sidebar);
    else document.querySelector('.main').prepend(sidebar);
  }
  mobile.addEventListener('change', moveSidebar);
  moveSidebar();
  function showSidebar() {
    if (!menu.open) menu.showModal();
    byId('profile-menu').setAttribute('aria-expanded', 'true');
    menu.scrollTop = 0;
  }
  byId('profile-menu').onclick = showSidebar;
  menu.addEventListener('close', () => {
    byId('profile-menu').setAttribute('aria-expanded', String(menu.open));
  });
  byId('questionnaire-status-btn').addEventListener('click', () => menu.close(), {capture:true});
  document.querySelectorAll('[data-dismiss]').forEach(b => b.onclick = () => b.closest('dialog').close());
  byId('rr-make').onclick = () => material.showModal();
  byId('rr-search').onclick = () => { setResourcesMode(!window._resourcesModeActive()); questionInput.focus(); };
  byId('cmd-trigger-deepthink').onclick = () => setDeepThink(!STATE.deepThinkNext);
  for (const [key, prefix] of Object.entries(commands)) {
    byId('cmd-trigger-' + key).onclick = () => {
      material.close();
      const old = questionInput.value.trim();
      const current = isCommand(old);
      const draft = current ? old.slice(current.length) : old;
      setResourcesMode(false);
      fill((current === prefix ? '' : prefix) + draft);
    };
  }
  questionInput.addEventListener('input', () => {
    const active = isCommand(questionInput.value.trim());
    for (const [key, prefix] of Object.entries(commands)) {
      byId('cmd-trigger-' + key).classList.toggle('active', active === prefix);
    }
    byId('material-details-wrap').style.display = !window.PAEG_PREVIEW && active === commands.manim ? 'block' : 'none';
    note.textContent = active ? '补充主题，删除前缀可取消' : '';
    questionInput.setCustomValidity('');
  });
  function validate(q) {
    let error = '';
    if (root.dataset.access === 'pending') error = '尚未连接到教学服务，请稍后重试。';
    else if (!q) error = '请先写下问题。';
    else if (window.PAEG_EDGE && q.length > 4000) error = '请将本轮提问控制在 4000 字以内。';
    else if (!window.PAEG_PREVIEW && cmdValue.includes(q)) error = '请在冒号后补充课题。';
    if (error) {
      questionInput.setCustomValidity(error);
      questionInput.reportValidity();
      return false;
    }
    window._kmapNext = !window.PAEG_PREVIEW && !STATE.checkpoint && q.startsWith(commands.kmap);
    return true;
  }
  // 预设课程和账户是两项独立能力。公开站只以同源会话为准。
  function canEditProfile() {
    return ['full', 'member'].includes(root.dataset.account);
  }
  function canSignIn() {
    return ['full', 'guest'].includes(root.dataset.account);
  }
  let messageTimeout;
  function profileMessage(message, failed = false) {
    clearTimeout(messageTimeout);
    if (message && !failed && !message.endsWith('…'))
      messageTimeout = setTimeout(() => profileMessage(''), 3600);
    byId('profile-status').textContent = message;
    byId('profile-status').classList.toggle('err', failed);
  }
  function clearProfile() {
    window.PaegPractice?.clear();
    closeAccount();
    closeQuestionnaire();
    byId('questionnaire-form').reset();
    byId('questionnaire-modal').removeAttribute('data-learner-id');
    byId('questionnaire-msg').textContent = '';
    byId('user-badge').textContent = '';
    setProfileEditing(false);
    byId('desc-textarea').value = '';
    byId('profile-nickname').value = '';
    byId('profile-grade').value = '';
    byId('learner-meta').textContent = '可设置学习目标';
    byId('mastery-list').replaceChildren();
    STATE.questionnaireAnswers = null;
    STATE.avatarUrl = '';
    renderQuestionnaireStatus(null);
    profileMessage('');
  }
  function populateProfile(p) {
    if (!canEditProfile()) return;
    const nickname = p.nickname || STATE.nickname || '学习者';
    byId('profile-nickname').value = nickname;
    byId('profile-grade').value = p.grade_level || '';
    byId('desc-textarea').value = p.self_description || '';
    byId('learner-meta').textContent = byId('profile-grade').value
      ? byId('profile-grade').selectedOptions[0].textContent + ' · 体验账号'
      : '体验账号';
    byId('learner-name').textContent = nickname;
    byId('user-badge').textContent = nickname;
    STATE.nickname = nickname;
    renderAvatar();
  }
  function setSession(h) {
    const id = h.learner_session;
    const account = h.accounts !== true ? 'offline'
      : typeof id === 'string' && id.startsWith('u') ? 'member' : 'guest';
    if (root.dataset.account === account && (account !== 'member' || id === STATE.learnerId)) return;
    const member = account === 'member';
    if (root.dataset.account !== 'pending') resetChat(true);
    clearProfile();
    root.dataset.account = account;
    if (id) STATE.learnerId = id;
    STATE.nickname = member ? h.nickname || '学习者' : '访客';
    byId('learner-name').textContent = STATE.nickname;
    byId('user-btn').textContent = member ? '退出' : '登录/注册';
    byId('user-badge').style.display = member ? '' : 'none';
    byId('desc-textarea').maxLength = 800;
    byId('auth-identifier').placeholder = '化名账号（3 至 80 位）';
    byId('auth-identifier').setAttribute('aria-label','化名账号');
    byId('auth-password').placeholder = '专用测试密码（8 至 128 位）';
    byId('auth-nickname').placeholder = '昵称（可选，最多 30 字）';
    byId('learner-avatar').removeAttribute('title');
    byId('account-notice').textContent = account === 'offline'
      ? '当前页面尚未连接账户服务。请打开在线版登录、注册或保存画像。此页的草稿和对话不会随链接传递。'
      : '建议使用化名和专用测试密码。请勿填写真实学生信息。';
    byId('profile-login').textContent = account === 'offline' ? '查看账户说明' : '登录/注册';
    byId('learner-meta').textContent = account === 'offline' ? '此版本未连接账户服务' : '登录后可编辑画像和学习偏好';
    renderAvatar();
    if (member) {
      populateProfile({nickname: h.nickname});
      loadProfile();
    }
  }
  byId('profile-login').onclick = () => {
    if (menu.open) menu.close();
    byId('user-btn').click();
  };
  byId('profile-entry').onclick = () => {
    if (mobile.matches) showSidebar();
    const card = byId('student-profile');
    if (canEditProfile()) setProfileEditing(true);
    card.focus({preventScroll:true});
    menu.scrollTop = 0;
    sidebar.scrollTop = 0;
    card.scrollIntoView({block:'nearest'});
  };
  byId('delete-account').onclick = () => {
    if (root.dataset.account !== 'member') return;
    byId('delete-feedback').textContent = '';
    byId('account-deletion').showModal();
  };
  byId('confirm-delete').onclick = async e => {
    if (root.dataset.account !== 'member') return;
    const btn = e.currentTarget;
    const learner = STATE.learnerId;
    btn.disabled = true;
    try {
      const result = await api('/api/profile/' + encodeURIComponent(learner), {
        method:'DELETE', headers:{'Content-Type':'application/json'}, body: JSON.stringify({confirm:true})
      });
      if (!result.ok || !String(result.learner_session).startsWith('web_')) throw new Error('未能确认删除，请重试。');
      if (STATE.learnerId !== learner) return;
      STATE.authEpoch = (STATE.authEpoch || 0) + 1;
      byId('account-deletion').close();
      setSession({accounts:true, learner_session:result.learner_session});
      profileMessage('体验账号已删除');
    } catch (error) {
      byId('delete-feedback').textContent = error.message || '删除失败，请稍后重试。';
    } finally {
      btn.disabled = false;
    }
  };
  function setPreview() {
    byId('conn-status').textContent = '公开体验';
    byId('interactive').checked = false;
    questionInput.placeholder = '试问“细胞呼吸”或从体验课题中选择…';
  }
  function setCheckpoint(context) {
    STATE.checkpoint = context;
    root.toggleAttribute('data-pending-answer', !!context);
    byId('end-interaction').hidden = !context;
    if (context) byId('interactive').checked = true;
    for (const control of [grade, subjectSelect, byId('interactive')]) control.disabled = !!context;
    if (context) {
      subfieldSelect.disabled = true;
      questionInput.placeholder = '写下你的回答，或说说卡在哪一步…';
    } else {
      refreshSubfields();
      if (currentMode === 'teach') questionInput.placeholder = window.PAEG_PREVIEW
        ? '试问“细胞呼吸”或从体验课题中选择…' : '请写下你的问题、猜想或推理过程。';
      subjectHint();
    }
  }
  byId('end-interaction').onclick = () => {
    if (window._genAbort) return;
    byId('interactive').checked = false;
    setCheckpoint(null);
    chatWin.querySelectorAll('.checkpoint-hint .rr-btn').forEach(btn => btn.remove());
    questionInput.focus();
  };
  function showCheckpoint(bubble, question) {
    const hint = el('div', '', 'checkpoint-hint');
    hint.append(el('strong', '检查理解'), el('p', question),
      button('写下回答', () => questionInput.focus()),
      button('换种方式讲', () => quickAnswer('这一步还不太清楚，能换个方式讲吗？')),
      button('继续', () => quickAnswer('继续')));
    bubble.querySelector('.checkpoint-hint')?.remove();
    bubble.querySelector('.msg-bubble').append(hint);
  }

  let selectedScope = null;
  function isConversation(result) {
    return ['introduction', 'capability', 'conversation'].includes(result?.conversation);
  }
  function enableTransfer(bubble, context, result) {
    if (window.PAEG_PREVIEW || ['support','pause'].includes(result.learning_intent)) return;
    const bar = bubble.querySelector('.msg-actions');
    if (!bar || bar.querySelector('.rr-prepare')) return;
    if (window.PAEG_EDGE && ['explain','feedback','review','language'].includes(result.learning_intent)) {
      const question = STATE.lastConcept;
      const quiz = button('随堂小测', async () => {
        if (window._genAbort || !bubble.isConnected || context.learner_id !== STATE.learnerId) return;
        quiz.disabled = true;
        try { await fetchQuiz(question, result.subject_detected || context.subject, context.grade_level); }
        finally { quiz.disabled = false; }
      });
      quiz.classList.add('rr-quiz');
      bar.append(quiz);
    }
    if (window.PAEG_EDGE && result.learning_intent === 'clarify') return;
    const prepare = button('用于备课', () => {
      if (!bubble.isConnected || context.learner_id !== STATE.learnerId || pending) return;
      // Show the response alone. Never infer a title from the student's
      // potentially identifying question. No frame is loaded before consent.
      selectedScope = {grade:context.grade_level || '',subject:result.subject_detected || context.subject || ''};
      const gradeName = [...grade.options].find(o => o.value===selectedScope.grade)?.text || selectedScope.grade;
      scope.textContent = [gradeName, SUBJECT_LABELS[selectedScope.subject] || selectedScope.subject]
        .filter(Boolean).join(' · ');
      byId('rr-use-input').hidden = true;
      form.elements.topic.value = '';
      const draft = bubble._rawText || '';
      form.elements.draft.value = draft.slice(0,4000);
      if (draft.length>4000) scope.textContent += '　原文较长，仅带入前 4000 字，请核对。';
      consent.showModal();
      form.elements.topic.focus();
    });
    prepare.classList.add('rr-prepare');
    prepare.setAttribute('aria-haspopup','dialog');
    bar.append(prepare);
  }

  let activeFrame = null;
  let pending = null;
  let wait;
  const frames = new Map();
  function clearImport() {
    try { sessionStorage.removeItem(importKey); } catch { /* 浏览器存储已禁用。 */ }
  }
  function clearPending() {
    clearTimeout(wait);
    pending = null;
    transfer.disabled = false;
    status.textContent = '';
    form.reset();
  }
  function dispatch() {
    if (!pending || pending.sent || !activeFrame?.ready || !workbench.open) return;
    pending.sent = true;
    activeFrame.contentWindow.postMessage(pending.data, location.origin);
  }
  window.addEventListener('message', e => {
    if (e.origin !== location.origin || e.data?.version !== 1) return;
    const from = [...frames.values()].find(f => f.contentWindow === e.source);
    if (!from) return;
    if (e.data.type === 'paeg:studio-ready' && from === frames.get('studio')) {
      from.ready = true;
      if (from === activeFrame) dispatch();
    }
    if (from !== activeFrame || !workbench.open) return;
    if (e.data.type === 'paeg:studio-close' && !consent.open) workbench.close();
    if (e.data.type === 'paeg:studio-received' && pending?.sent &&
        e.data.requestId === pending.data.requestId && from === frames.get('studio')) {
      clearPending();
      status.textContent = '已送达，请在工作台核对并保存。';
    }
  });
  function openTool(key, classroom) {
    if (!Object.hasOwn(links, key)) return;
    if (material.open) material.close();
    if (byId('tools-dock').classList.contains('open')) byId('tools-btn').click();
    if (classroom) {
      if (frames.has('materials') && !confirm('将替换编辑器中的当前草案。请确认已导出需要保留的修改。')) return;
      try { sessionStorage.setItem(importKey, JSON.stringify(classroom)); }
      catch { alert('浏览器无法暂存草案，请在编排页手动输入课题。'); return; }
      frames.get('materials')?.remove();
      frames.delete('materials');
    }
    if (!frames.has(key)) {
      const iframe = el('iframe');
      iframe.title = links[key];
      iframe.referrerPolicy = 'no-referrer';
      iframe.src = '/' + key + '/' + (classroom ? '?import=1' : '');
      if (classroom) iframe.addEventListener('load', clearImport, {once: true});
      frames.set(key, iframe);
      byId('rr-frames').append(iframe);
    }
    activeFrame = frames.get(key);
    for (const frame of frames.values()) frame.hidden = frame !== activeFrame;
    transfer.hidden = key !== 'studio';
    byId('rr-heading').textContent = links[key];
    workbench.showModal();
  }
  document.querySelectorAll('[data-tool]').forEach(link => link.onclick = e => {
    e.preventDefault();
    openTool(link.dataset.tool);
  });
  workbench.addEventListener('close', () => {
    clearPending();
    clearImport();
    activeFrame = null;
  });
  transfer.onclick = () => {
    selectedScope = null;
    const canCopy = currentMode === 'teach';
    form.elements.topic.value = canCopy ? (STATE.lastConcept || '').split('\n')[0].slice(0, 120) : '';
    byId('rr-use-input').hidden = !canCopy || !questionInput.value.trim();
    scope.textContent = [grade.selectedOptions[0]?.text, subjectSelect.selectedOptions[0]?.text].filter(Boolean).join(' · ');
    consent.showModal();
    form.elements.topic.select();
  };
  consent.addEventListener('close', () => { selectedScope=null; form.reset(); });
  byId('rr-use-input').onclick = () => {
    if (currentMode !== 'teach') return;
    if (questionInput.value.length > 4000) {
      alert('草稿超过 4000 字，请先精简或手动粘贴需要的部分。');
      return;
    }
    form.elements.draft.value = questionInput.value;
  };
  form.onsubmit = e => {
    e.preventDefault();
    const topic = form.elements.topic.value.trim();
    if (!topic || pending) { form.elements.topic.focus(); return; }
    pending = {sent:false, data:{
      type:'paeg:lesson-draft', version:1,
      requestId:Array.from(crypto.getRandomValues(new Uint32Array(4))).join('-'),
      topic, draft:form.elements.draft.value.trim(),
      subject:selectedScope?.subject ?? subjectSelect.value, grade:selectedScope?.grade ?? grade.value
    }};
    transfer.disabled = true;
    consent.close();
    if (selectedScope) openTool('studio');
    status.textContent = '等待工作台接收…';
    wait = setTimeout(() => {
      clearPending();
      status.textContent = '未确认送达，请完成工作台当前操作后重试。';
    }, 8000);
    dispatch();
  };

  const assetNames = {
    lesson_plan: '教案', handout: '讲义', script: '讲稿', ppt_outline: '幻灯片大纲',
    video_script: '视频脚本', mindmap: '思维导图', quality_report: '质量报告'
  };
  const captions = {
    title: '标题', content: '内容', text: '正文', topic: '课题', slides: '幻灯片', objectives: '目标',
    goals: '目标', duration_min: '时长（分钟）', activities: '课堂活动', sections: '环节',
    points: '要点', warnings: '待核对', summary: '摘要', notes: '备注', script: '讲稿', plan: '教案'
  };
  function describe(value, depth = 0) {
    if (value == null || depth > 8) return '';
    if (typeof value !== 'object') return String(value);
    if (Array.isArray(value)) return value.map(item => describe(item, depth + 1)).join('\n');
    return Object.entries(value).filter(([key]) => key !== 'classroom').map(([key, part]) =>
      (captions[key] || key) + '　' + describe(part, depth + 1)).join('\n');
  }
  async function download(btn, classroom, format, info) {
    btn.disabled = true;
    info.textContent = '正在准备文件…';
    try {
      const res = await fetch('/api/lesson_prep/export', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({classroom, format})
      });
      if (!res.ok) throw await friendlyHttpError(res);
      const file = await res.blob();
      const link = el('a');
      link.href = URL.createObjectURL(file);
      link.download = (classroom.topic || '备课') + '-' + btn.textContent + '.' +
                      ({bundle:'zip', pptx:'pptx', html:'html', worksheet:'html'})[format];
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 30000);
      info.textContent = '已请求下载，请在浏览器中查看。';
    } catch (error) {
      info.textContent = '导出失败。' + (error.friendly || error.message);
    } finally {
      btn.disabled = false;
    }
  }
  function showAsset(kind, payload) {
    const lesson = payload?.classroom;
    const bubble = addMsg('paeg', '');
    const card = el('div', '', 'rr-asset');
    const fragment = el('details');
    card.append(fragment);
    fragment.append(el('summary', assetNames[kind]));
    if (lesson) {
      if (lesson.topic) STATE.lastConcept = lesson.topic;
      fragment.open = true;
      fragment.append(el('h3', lesson.topic + ' · ' + lesson.duration_min + ' 分钟'),
        el('p', '备课草案，待教师核对', 'rr-warning'));
      for (const goal of lesson.goals || []) fragment.append(el('p', goal.text));
      for (const step of lesson.activities || []) {
        const block = el('details');
        block.append(el('summary', step.title + ' · ' + step.minutes + ' 分钟'));
        for (const [label, value] of [['任务', step.task], ['检查', step.check], ['标准', step.criterion], ['补救', step.repair]]) {
          if (value) block.append(el('p', label + '　' + value));
        }
        fragment.append(block);
      }
      for (const warning of lesson.warnings || []) fragment.append(el('p', warning, 'rr-warning'));
      const toolbar = el('div', '', 'rr-export');
      const info = el('p');
      info.setAttribute('role', 'status');
      toolbar.append(button('修订草案', () => openTool('materials', lesson)));
      if (!window.PAEG_PREVIEW) {
        for (const [format, caption] of Object.entries({bundle:'整套下载',pptx:'课件',html:'教案',worksheet:'学习单'})) {
          toolbar.append(button(caption, e => download(e.currentTarget, lesson, format, info)));
        }
      }
      fragment.append(toolbar, info);
    } else {
      fragment.append(el('div', describe(payload), 'rr-payload'));
    }
    bubble.querySelector('.md-content')?.remove();
    bubble.querySelector('.msg-bubble').prepend(card);
    bubble._rawText = describe(lesson || payload);
    chatWin.scrollTop = chatWin.scrollHeight;
  }
  function resetChat(identityChanged = false) {
    document.dispatchEvent(new Event("paeg:reset-composer"));
    window._genAbort?.abort();
    if (menu.open) menu.close();
    if (consent.open) consent.close();
    selectedScope = null;
    browsing = false;
    page = 0;
    questions.replaceChildren();
    index.hidden = true;
    chatWin.replaceChildren(opening);
    if (window.PAEG_EDGE) {
      subjectSelect.value = '';
      STATE.subject = '';
      refreshSubfields();
    }
    STATE.lastConcept = '';
    setCheckpoint(null);
    clearSelection();
    if (identityChanged) {
      if (window.PAEG_EDGE) {
        grade.value = 'high_school';
        refreshSubjectOptions();
        byId('study-book').close();
      }
      if (workbench.open) workbench.close();
      clearPending();
      clearImport();
      for (const frame of frames.values()) frame.remove();
      frames.clear();
      fill('');
      STATE.masteries = {};
      STATE.sessions = STATE.reflections = STATE.versions = 0;
      STATE.questionnaireAnswers = null;
      renderMastery({});
      renderLogs([]);
      updateStats();
    }
  }
  changeMode();
  return {canEditProfile, canSignIn, profileMessage, clearProfile, populateProfile, setSession,
    hasNotes, renderOpening, changeMode, resetChat, isConversation, enableTransfer, indexQuestion, isCommand, markdown, setPreview, setCheckpoint, showCheckpoint, showAsset, validate};
})();
