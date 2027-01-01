// Run under Node 20+ without credentials, storage or outbound requests.
const assert = require('node:assert/strict');
const {test} = require('node:test');
const courses = require('../../05_实现原型/config/curriculum/pilot.json').courses;
const elements = new Map();
globalThis.document = {
  querySelector: () => true,
  addEventListener: () => {},
  getElementById(id) {
    if (!elements.has(id)) elements.set(id, {});
    return elements.get(id);
  }
};
globalThis.location = new URL('https://example.invalid/');
globalThis.window = {fetch:async path => {
  assert.equal(path,'/courses.json');
  return Response.json(courses);
}};
require('../../deploy/public_trial/trial.js');
const state = window.PaegPractice;
async function teach(concept) {
  const r = await window.fetch('/api/teach/stream',{method:'POST',body:JSON.stringify({concept})});
  assert.equal(r.status,200);
  return r.text();
}

test('同一问题按画像提供不同的起点，允许学生临时覆盖', async () => {
  state.profile('u1',{questionnaire_answers:{depth_pref:'基础入门'}});
  assert.match(await teach('细胞呼吸'),/你选择了基础入门/);
  state.update({depth_pref:'深入钻研', cognitive_style:'视觉型'});
  const advanced = await teach('细胞呼吸');
  assert.match(advanced,/请先画两列/);
  assert.match(advanced,/甲叶片/);
  assert.doesNotMatch(await teach('完整讲解'),/本次安排|甲叶片/);
  state.clear();
});

test('跨课建议只影响本人同课，关闭或退出后清除', async () => {
  for (const c of courses) {
    const profile = {remember:true,practice:[{course:c.id,outcome:'retry'}]};
    state.profile('u1',profile);
    assert.match(await teach(c.title),/上次同课练习需要再核对条件/);
    assert.doesNotMatch(await teach(courses.find(x=>x.id!==c.id).title),/上次同课/);
    state.profile('u1',{remember:true,practice:[{course:c.id,outcome:'transfer'}]});
    assert.match(await teach(c.title),/上次同课练习答对了/);
    assert.doesNotMatch(await teach('不参考记录'),/上次同课/);
    state.profile('u1',{...profile,remember:false});
    assert.doesNotMatch(await teach(c.title),/上次同课/);
    state.clear();
    state.profile('u2',{remember:true,practice:[]});
    assert.doesNotMatch(await teach(c.title),/本次安排/);
    state.clear();
  }
});
