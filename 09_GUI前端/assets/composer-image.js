// The page holds only a transient preview. The send button selects one route:
// a single multimodal turn, or transcription followed by review and text chat.
(() => {
  'use strict';
  const id = name => document.getElementById(name);
  const root = document.documentElement;
  const question = id('question-input'), send = id('ask-btn');
  const area = question.closest('.chat-area'), bar = question.closest('.input-bar');
  const pick = id('image-pick'), input = id('image-input'), panel = id('image-review');
  const status = id('image-status'), editor = id('image-text'), thumb = id('image-thumb');
  const options = id('image-options'), action = id('image-action');
  const consent = id('image-consent'), policy = id('image-policy');
  const zoom = id('image-zoom'), view = id('image-view'), full = view.querySelector('img');
  const live = () => currentMode === 'teach' && root.dataset.classroom === 'live' && root.dataset.account === 'member';
  const local = () => currentMode === 'teach' && root.dataset.account === 'full' && !window.PAEG_EDGE && !window.PAEG_PREVIEW &&
    String(STATE.learnerId || '').startsWith('u');
  const active = () => live() || (local() && action.options.length > 0 && identity === STATE.learnerId);
  const busy = () => send.dataset.generating === '1';
  const labels = {loading:'处理图片中', invalid:'重新选图', direct:'带图提问', ocr:'提取文字',
    diagram:'图文转录', reading:'正在识别', review:'确认发送'};
  const providers = {local:'本地模型',deepseek:'DeepSeek',openai:'OpenAI',custom:'已配置的模型服务'};
  let phase = '', serial = 0, pending = null;
  let diagramText = false, identity = null, recipient = '', generation = 0;

  function describe() {
    if (action.value === 'direct') return '图片与问题将交给 DeepSeek，使用一次教学额度。原图仅在本轮使用，不进入历史记录。';
    if (action.value === 'ocr') return live()
      ? '课堂服务提取文字，不扣对话额度。核对后再发送。'
      : '本站会提取图片中的文字，核对后再发送。';
    return live() ? '压缩图片将发给 DeepSeek，使用 1 次试用额度。确认发送问题时另计教学额度。'
      : '压缩图片将发给' + recipient + '转录，核对后再发送。';
  }

  async function refresh() {
    const next = live() ? 'live' : local() ? STATE.learnerId : null;
    if (identity === next && (next !== null || action.options.length === 0 && pick.hidden)) return;
    const token = ++generation;
    identity = next;
    action.replaceChildren();
    clear();
    policy.hidden = !live();
    if (!next) return;
    const add = key => action.add(new Option(labels[key], key));
    if (live()) {
      add('direct'); add('ocr'); add('diagram');
      recipient = 'DeepSeek';
    } else {
      try {
        const response = await fetch('/api/image-capabilities', {
          cache:'no-store', credentials:'same-origin', redirect:'error'
        });
        if (!response.ok) return;
        const capabilities = await response.json();
        if (generation !== token || !local() || STATE.learnerId !== identity) return;
        if (capabilities.ocr === true) add('ocr');
        if (capabilities.diagram === true && Object.hasOwn(providers,capabilities.provider)) {
          add('diagram');
          recipient = providers[capabilities.provider];
        }
      } catch { return; } // A text-only installation can still use the regular composer.
    }
    controls();
  }

  function controls() {
    pick.hidden = !active() || !!phase && phase !== 'invalid';
    pick.disabled = busy();
    options.hidden = phase !== 'ready' || !active() || busy();
    action.hidden = action.options.length < 2;
    if (!options.hidden) consent.textContent = describe() + '请先遮住个人信息。';
    if (!busy() && (phase || send.dataset.imageAction)) {
      send.textContent = labels[phase === 'ready' ? action.value : phase] || '发送';
      if (phase) send.dataset.imageAction = phase;
      else delete send.dataset.imageAction;
    }
    panel.setAttribute('aria-busy', String(phase === 'reading' || phase === 'loading'));
  }

  function notice(message, failed = false) {
    panel.hidden = false;
    status.toggleAttribute('data-error', failed);
    status.textContent = message;
  }

  function clear() {
    ++serial;  // Invalidate every asynchronous callback, including local image decoding.
    pending?.abort();
    pending = null;
    phase = '';
    diagramText = false;
    if (action.options.length) action.selectedIndex = 0;
    view.close();
    full.removeAttribute('src');
    thumb.removeAttribute('src');
    input.value = editor.value = status.textContent = '';
    panel.hidden = editor.hidden = zoom.hidden = true;
    delete bar.dataset.dragImage;
    controls();
  }

  // Reject oversized PNGs before decoding pixels. The remaining formats are
  // checked again using the browser's decoded dimensions below.
  function checkSize(width, height) {
    if (!width || !height || width * height > 50000000) {
      throw Error('图片尺寸过大或无法读取。请裁剪出题目后重新选择。');
    }
  }

  // Native image decoding applies EXIF orientation. Drawing the visible pixels onto
  // an opaque canvas removes camera metadata and preserves ink on transparent PNGs.
  async function compress(file) {
    if (file.size > 16 * 1024 * 1024 || file.size === 0) {
      throw Error('请选择大小不超过 16 MB 的有效图片。');
    }
    const bytes = new Uint8Array(await file.slice(0, 24).arrayBuffer());
    const matches = (start, ...values) => values.every((v,i) => bytes[i + start] === v);
    if (matches(0,137,80,78,71,13,10,26,10) && bytes.length === 24) {
      const header = new DataView(bytes.buffer);
      checkSize(header.getUint32(16), header.getUint32(20));
    } else if (!matches(0,255,216,255) && !(matches(0,82,73,70,70) && matches(8,87,69,66,80))) {
      throw Error('请选择 JPG、PNG 或 WebP 图片。其他格式可以先截屏。');
    }
    const source = new Image(), url = URL.createObjectURL(file);
    const canvas = document.createElement('canvas');
    try {
      source.src = url;
      await source.decode();
      const w = source.naturalWidth, h = source.naturalHeight;
      checkSize(w,h);
      const context = canvas.getContext('2d', {alpha:false});
      let scale = Math.min(1, 1800 / Math.max(w,h));
      for (const quality of [0.91,0.82,0.75,0.72]) {
        canvas.width = Math.max(1, Math.round(w*scale));
        canvas.height = Math.max(1, Math.round(h*scale));
        context.fillStyle = '#fff';
        context.fillRect(0,0,canvas.width,canvas.height);
        context.drawImage(source,0,0,canvas.width,canvas.height);
        const jpeg = canvas.toDataURL('image/jpeg',quality);
        if (jpeg.startsWith('data:image/jpeg;base64,') && jpeg.length <= 1228800) return jpeg;
        scale *= 0.84;
      }
      throw Error();
    } catch {
      throw Error('图片过大或无法打开。请裁剪出题目，或换一张清晰的图片。');
    } finally {
      URL.revokeObjectURL(url);
      canvas.width = canvas.height = 0;
    }
  }

  async function choose(files) {
    if (!active() || busy() || !files.length) return;
    if (phase && phase !== 'invalid') return notice('请先核对或移除当前图片，再选择下一张。', true);
    clear();
    if (files.length !== 1) {
      phase = 'invalid';
      controls();
      return notice('请一次选择一张图片。', true);
    }
    const ticket = serial;
    phase = 'loading';
    controls();
    notice('正在本机处理图片…');
    try {
      const jpeg = await compress(files[0]);
      if (serial !== ticket || !active()) return;
      thumb.src = jpeg;
      zoom.hidden = false;
      phase = 'ready';
      notice('');
    } catch (error) {
      if (serial !== ticket) return;
      phase = 'invalid';
      notice(error instanceof DOMException ? '无法读取图片，请重新选择。' : error.message, true);
    }
    controls();
  }

  const errors = {
    400:'无法读取图片，请移除后重新选择。',
    401:'请重新登录后再识别。', 403:'暂时无法识别图片，请确认登录状态。',
    413:'图片过大或文字过多，请裁剪后重新选择。', 429:'图片识别服务繁忙，请稍后再试。',
    422:'未识别出清晰的文字。请换一张图片，或移除图片后手动输入。'
  };
  async function recognize(withDiagram = false) {
    if (phase !== 'ready' || !active() || busy()) return;
    const ticket = serial, controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), withDiagram ? 65000 : 45000);
    pending = controller;
    phase = 'reading';
    controls();
    notice((withDiagram ? recipient + '正在转录图文。' : '正在提取图片中的文字。') +
      '可以继续写问题，或移除图片以停止等待。');
    function failed(message) {
      phase = 'ready';
      const fallback = withDiagram && action.querySelector('option[value="ocr"]');
      if (fallback) action.value = 'ocr';
      notice(message + (fallback ? '也可以改用“提取文字”。' : ''), true);
    }
    try {
      const response = await fetch(withDiagram ? '/api/diagram' : '/api/ocr', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body:JSON.stringify({image:thumb.src}), signal:controller.signal,
        credentials:'same-origin', cache:'no-store', redirect:'error'
      });
      const result = await response.json().catch(() => null);
      if (serial !== ticket || !active()) return;
      if (!response.ok || result?.error) {
        const limit = live() && response.status === 429 && result?.error === '今天的图片识别次数已用完。';
        failed(limit ? '今天的图片识别次数已用完。可移除图片后手动输入。'
          : errors[response.status] || '识别服务暂时不可用。请稍后再试，或移除图片后手动输入。');
      } else if (typeof result?.text !== 'string' || !result.text.trim()) {
        failed(withDiagram ? '未能识别图文。请检查图片是否清晰。' : errors[422]);
      } else {
        phase = 'review';
        diagramText = withDiagram;
        editor.value = result.text.trim();
        editor.hidden = false;
        notice(withDiagram ? '请核对文字、公式和图形描述。确认后只发送文字' + (live() ? '，另计教学额度。' : '。')
          : '请核对文字和公式，另行描述图形。确认后只发送文字。');
        if (document.activeElement !== question) editor.focus();
      }
    } catch {
      if (serial !== ticket) return;
      failed('未能完成识别。请稍后再试，或移除图片后手动输入。');
    } finally {
      clearTimeout(timer);
      if (serial === ticket) {
        pending = null;
        controls();
      }
    }
  }

  // Read the preview only after the ordinary composer has validated the question.
  // Never attach it to STATE, the lesson context, checkpoints or history.
  function direct() { return live() && phase === 'ready' && action.value === 'direct'; }
  window.ComposerImage = Object.freeze({
    direct,
    take() {
      if (!direct()) return null;
      const jpeg = thumb.src;
      clear();
      return jpeg;
    }
  });

  // The same button handles Enter and clicks. Transcriptions require review.
  send.addEventListener('click', event => {
    if (busy() || !phase) return;
    if (direct() && event.detail < 2) return;
    if (phase === 'review' && active() && event.detail < 2) {
      const text = editor.value.trim(), draft = question.value.trim();
      const combined = (diagramText ? '【图片图文】\n' : '【图片文字】\n') + text +
        (draft ? '\n\n【我的问题】\n' + draft : '');
      if (text && combined.length <= 4000) {
        clear();
        question.value = combined;
        question.dispatchEvent(new Event('input', {bubbles:true}));
        return;
      }
      notice(text ? '发送内容超过 4000 字，请保留与问题有关的部分。'
                  : '请补充识别文字，或移除图片后单独发送问题。', true);
      editor.focus();
    }
    event.preventDefault();
    event.stopImmediatePropagation();
    if (phase === 'invalid' && active()) input.click();
    if (phase === 'ready' && active() && event.detail < 2 && ['ocr','diagram'].includes(action.value)) {
      recognize(action.value === 'diagram');
    }
  }, true);

  pick.addEventListener('click', () => input.click());
  action.addEventListener('change', controls);
  input.addEventListener('change', () => {
    const files = Array.from(input.files);
    input.value = '';
    choose(files);
  });
  id('image-remove').addEventListener('click', () => { clear(); question.focus(); });
  zoom.addEventListener('click', () => { full.src = thumb.src; view.showModal(); });
  id('image-close').addEventListener('click', () => view.close());
  view.addEventListener('close', () => full.removeAttribute('src'));

  document.addEventListener('paste', event => {
    if (!active() || busy() || (event.target !== document.body && !bar.contains(event.target))) return;
    const files = Array.from(event.clipboardData?.files || []);
    if (files.length) { event.preventDefault(); choose(files); }
  });
  area.addEventListener('dragover', event => {
    if (!active() || !event.dataTransfer?.types.includes('Files')) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = busy() ? 'none' : 'copy';
    if (!busy()) bar.dataset.dragImage = 'true';
  });
  area.addEventListener('dragleave', event => {
    if (!area.contains(event.relatedTarget)) delete bar.dataset.dragImage;
  });
  area.addEventListener('drop', event => {
    delete bar.dataset.dragImage;
    if (!active() || !event.dataTransfer?.files.length) return;
    event.preventDefault();
    choose(Array.from(event.dataTransfer.files));
  });

  document.addEventListener('paeg:reset-composer', () => {
    clear();
    queueMicrotask(refresh);  // Login/logout replace STATE.learnerId after resetting the shared page.
  });
  window.addEventListener('pagehide', clear);
  new MutationObserver(refresh).observe(root, {attributes:true,attributeFilter:['data-account','data-classroom','data-mode']});
  new MutationObserver(controls).observe(send, {attributes:true,attributeFilter:['data-generating']});
  refresh();
})();
