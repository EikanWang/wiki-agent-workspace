'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const {run,check}=require('../app/expr.js');

test('one API in a browser global and in CommonJS',()=>{
  const ctx=vm.createContext({});
  vm.runInContext(fs.readFileSync(require.resolve('../app/expr.js'),'utf8'),ctx);
  assert.equal(ctx.Expr.run('numbers[1] + 1',{numbers:[5,8]}),9);
  assert.equal(ctx.Expr.check('n',['n']),true);
  assert.equal(globalThis.Expr.run,run);
});

test('precedence, left associativity and signed values',()=>{
  const raw={'2+3*4':14, '(2+3)*4':20, '4-3-2':-1, '24/4/2':3, '7%5':2,
    '-3*-3':9, '1e2 + -2.5':97.5, '3 >= 2 && 8 < 10':true,
    'false || !false && 4-3===1':true,'true ? 1 : 2':1,
    'false ? 1 : true ? 2 : 3':2,'(2+4<=6)?[1,2][1]:0':2};
  for(const [src,result] of Object.entries(raw))assert.equal(run(src,{}),result,src);
});

test('nested JSON values and selected fields stay within their data port',()=>{
  const input={left:{scores:[4,6]},right:{'metric key':2},i:0};
  const expected={a:6,b:[true,null,2]};
  const result=run('{a:left.scores[i]+right["metric key"], b:[true,null, 2]}',input);
  assert.deepEqual(result,expected);
  assert.equal(run('{"one":true}.one',{}),true);
  assert.equal(run('port("true") + 1',{true:3}),4);
  assert.equal(run('len + len(list)',{len:1,list:[10,20,30]}),4);
  assert.equal(run('r.toString',{r:{toString:'field'}}),'field');
});

test('string escapes, Unicode and concatenation',()=>{
  assert.equal(run("concat('item ', 3, ' of ', 7)",{}),'item 3 of 7');
  assert.equal(run('upper("blue") + lower("MOON")',{}),'BLUEmoon');
  assert.equal(run('len("上海 🟢")',{}),4);
  assert.equal(run('"a\\n\\t\\u0062"',{}),'a\n\tb');
  assert.equal(run("'can\\'t'",{}),"can't");
  assert.equal(run('contains("grid","ri")',{}),true);
  assert.equal(run('contains({label:null},"label")',{}),true);
  assert.equal(run('contains({label:0},"toString")',{}),false);
});

test('numeric functions and list operations',()=>{
  assert.equal(run('min(9, 10, max([3,4]))',{}),4);
  assert.equal(run('round(abs(-2.456),2)',{}),2.46);
  assert.equal(run('round(-2.5)',{}),-2);
  assert.equal(run('sum([])',{}),0);
  assert.equal(run('sum(concat([1,2], [3,4]))',{}),10);
  assert.deepEqual(run('concat([[1]],[[2]])',{}),[[1],[2]]);
  assert.equal(run('len({a:[1,2],b:1})',{}),2);
});

test('equality has no implicit conversions and compares records independent of field order',()=>{
  for(const expr of ['"3"!==3','"3"!=3','null===null','0==-0',
    '{a:1,b:[true]}==={b:[true],a:1}', '[2,3] != [3,2]',
    'contains([{x:[3]}],{x:[3]})'])assert.equal(run(expr,{}),true,expr);
});

test('short circuit evaluation can guard optional fields, unknown names always fail',()=>{
  assert.equal(run('contains(r,"id") && r.id>0',{r:{}}), false);
  assert.equal(run('true || 1/0>1',{}), true);
  assert.equal(run('false ? 1/0 : "empty"',{}),'empty');
  assert.throws(()=>check('false ? privateValue : 1',[]),/Unknown port/);
  assert.throws(()=>check('port("id")',['name']),/Unknown port/);
  assert.throws(()=>run('privateValue',{publicValue:1}),/Unknown port/);
});

test('no ambient globals, executable code, methods, or inherited fields',()=>{
  for(const expr of ['window', 'process', 'Math.random()', 'new Date()', 'x.__proto__',
    'x["prototype"]','x.constructor','constructor()', '{__proto__:1}', 'obj.method()',
    'x=1','x=>1','x; 2','1/*comment*/','eval("0")','port(x)','this.secret']){
    assert.throws(()=>check(expr,['x','obj']),/Expression/,expr);
  }
  for (const expr of ['x.toString','x[k]','x["con"+"structor"]','x[0]']){
    assert.throws(()=>run(expr,{x:{},k:'prototype'}),/Expression/,expr);
  }
  assert.throws(()=>run('q',{q:JSON.parse('{"__proto__":{}}')}),/reserved/);
});

test('invalid types never coerce into decisions and arithmetic',()=>{
  for(const expr of ['1/0','9%0','1e300*1e300','1e999','"2"+1',
    '"3"<"7"','!1','true && 1','0 || false','1 ? 1 : 0','-null',
    'false+1','sum([2,null])','max([])','min([2,3],1)','sum(1)','round(5,-1)',
    'round(2,99)','len(5)','lower(null)','concat([],"a")','concat({x:1})',
    'contains(3,1)','"a"[0]','[1].length','[1]["0"]','[1][1]','[1][-1]','null.x']){
    assert.throws(()=>run(expr,{}),/Expression/,expr);
  }
});

test('malformed expressions report a parse failure',()=>{
  for(const expr of ['', ' ', '1 2', '(', ')', '[]]', 'x[', '[,1]', '[1,]', '{a:1,a:2}',
    '{a:1', '1?', 'x : y', '0xff', '1e', '01', 'abs()', 'sum(1,2)', 'foo(1)',
    '"', '"bad\\q"', '"\\udfff"', '"\\u123z"', '0 | 1', '1&0', 'len([1])()']){
    assert.throws(()=>check(expr,['x','y']),/Expression/,expr);
  }
  for (const names of [['x','x'], ['11x'], ['__proto__'], ['prototype'], ['constructor']])
    assert.throws(()=>check('1',names),/Expression/);
});

test('results are detached, repeated port reads cannot mutate one another',()=>{
  const item={list:[{count:4}]};
  const out=run('[item,item]',{item});
  out[0].list[0].count=10;
  assert.equal(item.list[0].count,4);
  assert.equal(out[1].list[0].count,4);
});

test('inputs must be data, and expression execution never triggers a getter',()=>{
  let calls=0;
  const withGetter={get x(){calls++;return 1}};
  assert.throws(()=>run('x',withGetter),/JSON/);
  assert.equal(calls,0);
  const circular={};circular.self=circular;
  for(const x of [Infinity,NaN,undefined,12n,()=>1,circular,new Date(),[,,],String.fromCharCode(0xd800)])
    assert.throws(()=>run('x',{x}),/Expression/);
});

test('size, expansion, nesting and work budgets are enforced',()=>{
  assert.throws(()=>check('1+'.repeat(3000)+'1',[]),/4096/);
  assert.throws(()=>check('('.repeat(79)+'1'+')'.repeat(79),[]),/nesting/);
  assert.throws(()=>run('list',{list:Array(32769).fill(0)}),/container|shape/);
  assert.throws(()=>run('x+x',{x:'a'.repeat(150000)}),/size limit/);
  assert.throws(()=>run('['+Array(8).fill('x').join(',')+']',{x:Array(5000).fill(1)}),/shape/);
  const costly=Array(20).fill('len(x)').join('+');
  assert.throws(()=>run(costly,{x:'a'.repeat(125000)}),/work limit/);
});
