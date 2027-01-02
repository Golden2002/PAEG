/* 编辑历史只使用内存。恢复课堂时由已选会话的学生原话重新构造。 */
window.ComposerHistory = (() => {
  'use strict';
  const input = document.getElementById('question-input');
  const nav = document.getElementById('history-nav');
  const older = document.getElementById('history-older');
  const newer = document.getElementById('history-newer');
  const status = document.getElementById('history-status');
  const hint = document.getElementById('rr-keys');
  const initialHint = hint.textContent;
  const entries = [];
  const limit = 30;
  let position = -1, draft = null, pending = null, composing = false;
  let applying = false;
  const privateMode = () => currentMode === 'affection';

  function message(text = '', visible = '') {
    if (visible) status.dataset.visible = visible;
    else delete status.dataset.visible;
    status.textContent = text;
  }
  function update() {
    nav.hidden = !entries.length || privateMode();
    older.disabled = position + 1 >= entries.length;
    newer.disabled = !draft;
    nav.dataset.label = position < 0 ? '回看' : (entries.length - position) + '/' + entries.length;
    hint.textContent = draft ? 'Esc 恢复草稿' : initialHint;
    const back = draft && position <= 0;
    newer.title = back ? '恢复草稿（Esc）' : '下一条提问（↓）';
    newer.setAttribute('aria-label', back ? '恢复草稿' : '下一条提问');
  }
  function write(value, start = value.length, end = start, direction = 'none') {
    applying = true;
    try {
      input.value = value;
      // 复用输入框自身的高度、指令标签与有效性检查。
      input.dispatchEvent(new Event('input', {bubbles:true}));
      input.setSelectionRange(start, end, direction);
    } finally {
      applying = false;
    }
  }
  function move(to) {
    if (composing || nav.hidden || to < -1 || to >= entries.length || (to === -1 && !draft)) return;
    pending = null;
    if (position === -1 && to !== -1) {
      draft = [input.value, input.selectionStart, input.selectionEnd, input.selectionDirection];
    }
    position = to;
    input.focus({preventScroll:true});
    if (position === -1) {
      write(...draft);
      draft = null;
      message('已回到编辑中的草稿。');
    } else {
      write(entries[position]);
      message('本次会话第 ' + (entries.length - position) + ' 条提问。按 Esc 恢复草稿。');
    }
    update();
  }

  // 只在首、末视觉行翻阅历史。硬换行可以直接判断，软换行按当前布局测量，
  // 不能以字符数推断中西文、公式或变宽字体所占的行数。
  function atBoundary(up) {
    const {value, selectionStart: caret} = input;
    const edge = up ? 0 : value.length;
    if (caret === edge) return true;
    if ((up ? value.slice(0, caret) : value.slice(caret)).includes('\n')) return false;
    const style = getComputedStyle(input);
    const mirror = document.createElement('div');
    mirror.setAttribute('aria-hidden', 'true');
    mirror.style.cssText = 'position:fixed;left:0;top:0;visibility:hidden;pointer-events:none;box-sizing:content-box;padding:0;border:0;';
    for (const key of ['font','lineHeight','letterSpacing','wordSpacing','textIndent','textTransform',
      'whiteSpace','wordBreak','overflowWrap','tabSize','direction','lineBreak']) {
      mirror.style[key] = style[key];
    }
    mirror.style.width = (input.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight)) + 'px';
    mirror.textContent = value + '\u200b';
    document.body.append(mirror);
    try {
      const range = document.createRange();
      function rect(offset) {
        range.setStart(mirror.firstChild, offset);
        range.setEnd(mirror.firstChild, offset + 1);
        return range.getClientRects()[0];
      }
      const first = rect(edge), here = rect(caret);
      if (!first || !here || Math.abs(first.top - here.top) > 1) return false;
      // 换行交界处的光标可能实际位于前一行末端，保留原生上下移动。
      if (caret && value[caret - 1] !== '\n') {
        const before = rect(caret - 1);
        if (!before || Math.abs(before.top - here.top) > 1) return false;
      }
      return true;
    } finally {
      mirror.remove();
    }
  }

  input.addEventListener('compositionstart', () => { composing = true; });
  input.addEventListener('compositionend', () => { composing = false; });
  input.addEventListener('blur', () => { composing = false; });
  input.addEventListener('input', event => {
    if (applying) return;
    // 在旧问题上输入时转为新草稿，不修改原条目。延迟到达的错误不得覆盖它。
    pending = null;
    position = -1;
    // 直接编辑刚调出的旧问题后仍可取消。发送、登录等外部替换结束本次翻阅。
    if (!event.isTrusted) draft = null;
    message();
    update();
  });
  input.addEventListener('keydown', event => {
    if (nav.hidden || event.defaultPrevented || composing || event.isComposing || event.keyCode === 229 ||
        event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return;
    if (event.key === 'Escape' && draft) {
      event.preventDefault();
      move(-1);
      return;
    }
    const up = event.key === 'ArrowUp';
    if ((!up && event.key !== 'ArrowDown') || input.selectionStart !== input.selectionEnd) return;
    const next = position + (up ? 1 : -1);
    if (next < -1 || next >= entries.length || !atBoundary(up)) return;
    event.preventDefault();
    move(next);
  });
  older.onclick = () => move(position + 1);
  newer.onclick = () => move(Math.max(-1, position - 1));
  for (const tab of document.querySelectorAll('.mode-btn')) {
    tab.addEventListener('click', () => {
      if (position !== -1) move(-1);
      draft = null;
      pending = null;
      message();
      update();
    });
  }
  function reset() {
    entries.length = 0;
    position = -1;
    pending = draft = null;
    composing = false;
    message();
    write('');
    update();
  }
  document.addEventListener('paeg:reset-composer', reset);
  window.addEventListener('pagehide', reset);
  update();
  return {
    restore(questions) {
      entries.length=0;
      for (const q of questions.slice(-limit)) if (q && q!==entries[0]) entries.unshift(q);
      position=-1;draft=pending=null;update();
    },
    composing: () => composing,
    busy() {
      message('上一条回复尚未完成。你可以继续编辑，完成后再发送。', 'busy');
    },
    // 仅在通过校验、登录并实际发起请求后记录。一次失败不自动重发。
    sent(value, controller) {
      if (!value.trim()) return;
      pending = controller ? {value, controller} : null;
      if (!privateMode() && value !== entries[0]) {
        entries.unshift(value);
        if (entries.length > limit) entries.pop();
        update();
      }
    },
    failed(controller) {
      if (controller !== pending?.controller || controller !== window._genAbort ||
          controller.signal.aborted || composing || input.value) return;
      write(pending.value);
      message('未收到完整回复，原文已恢复至输入框。', 'restored');
      pending = null;
    },
    finish() {
      if (status.dataset.visible === 'busy') message();
      pending = null;
    }
  };
})();
