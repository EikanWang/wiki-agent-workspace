/* A bounded expression language for the local graph runtime. No JavaScript evaluation. */
(() => {
  'use strict';
  const own = (o, k) => Object.prototype.hasOwnProperty.call(o, k);
  const reserved = new Set(['__proto__', 'constructor', 'prototype']);
  const validName = k => typeof k === 'string' && /^[A-Za-z_][A-Za-z0-9_]*$/.test(k) && !reserved.has(k);
  const isRecord = x => typeof x === 'object' && x !== null && !Array.isArray(x);
  const error = (msg, pos) => { throw new Error('Expression' + (pos == null ? '' : ' at character ' + (pos + 1)) + ' — ' + msg); };
  const finite = n => {
    if (!Number.isFinite(n)) error('Expected a finite number');
    return n;
  };
  const bool = x => {
    if (typeof x !== 'boolean') error('Expected true or false');
    return x;
  };
  const validString = s => {
    if (/[\uD800-\uDFFF]/u.test(s)) error('Invalid Unicode string');
    return s;
  };
  const key = k => {
    if (typeof k !== 'string' || reserved.has(k)) error('Invalid or reserved field name');
    return validString(k);
  };
  const precedence = new Map([
    ['||',1], ['&&',2], ['==',3], ['===',3], ['!=',3], ['!==',3],
    ['<',4], ['<=',4], ['>',4], ['>=',4], ['+',5], ['-',5],
    ['*',6], ['/',6], ['%',6]
  ]);
  const arity = new Map([
    ['min',[1,Infinity]], ['max',[1,Infinity]], ['len',[1,1]], ['round',[1,2]],
    ['lower',[1,1]], ['upper',[1,1]], ['contains',[2,2]], ['sum',[1,1]],
    ['abs',[1,1]], ['concat',[1,Infinity]], ['port',[1,1]]
  ]);

  function lex(s) {
    if (typeof s !== 'string' || !s.trim()) error('Enter an expression');
    if (s.length > 4096) error('Expression exceeds 4096 characters');
    const tokens = [];
    const pattern = /\s+|[A-Za-z_][A-Za-z0-9_]*|(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?|===|!==|==|!=|<=|>=|&&|\|\||[()\[\]{}.,?:+\-*\/%!<>]/y;
    let p = 0;
    while (p < s.length) {
      const at = p;
      if (tokens.length >= 1024) error('Too many tokens', at);
      if (s[p] === '"' || s[p] === "'") {
        const q = s[p++];
        let out = '';
        while (p < s.length && s[p] !== q) {
          const c = s[p++];
          if (c.charCodeAt(0) < 32) error('Use escaped control characters', p-1);
          if (c !== '\\') { out += c; continue; }
          const escape = s[p++];
          if (escape === 'u') {
            const code = s.slice(p, p+4);
            if (!/^[0-9a-fA-F]{4}$/.test(code)) error('Invalid Unicode escape', p-2);
            out += String.fromCharCode(parseInt(code,16)); p += 4;
          } else {
            const escapes = {'"':'"',"'":"'","\\":"\\",'/':'/',n:'\n',b:'\b',r:'\r',t:'\t',f:'\f'};
            if (!own(escapes, escape)) error('Invalid string escape', p-2);
            out += escapes[escape];
          }
        }
        if (s[p++] !== q) error('Unclosed string', at);
        tokens.push({type:'string',value:validString(out),at});
        continue;
      }
      pattern.lastIndex = p;
      const match = pattern.exec(s);
      if (!match) error('Unexpected character',p);
      const t = match[0]; p = pattern.lastIndex;
      if (/^\s/.test(t)) continue;
      if (/^[A-Za-z_]/.test(t)) tokens.push({type:'id',value:t,at});
      else if (/^\d/.test(t)) tokens.push({type:'number',value:finite(Number(t)),at});
      else tokens.push({type:t,at});
    }
    tokens.push({type:'eof',at:s.length});
    return tokens;
  }

  function parse(s,names) {
    if (!Array.isArray(names) || names.some(name=>!validName(name))) error('Invalid parameter name');
    const scope = new Set(names);
    if (scope.size !== names.length) error('Duplicate parameter name');
    const tokens = lex(s);
    let i = 0;
    const take = t => tokens[i].type === t && tokens[i++];
    function expect(t) {
      return take(t) || error(t==='eof'?'Unexpected token':'Expected '+t,tokens[i].at);
    }
    function binding(t) {
      if (!scope.has(t.value)) error('Unknown port '+String(t.value).slice(0,80),t.at);
      return {k:'var',v:t.value};
    }
    function expression(min,depth) {
      if (depth > 64) error('Expression nesting exceeds 64',tokens[i].at);
      const nested = (level=0) => expression(level,depth+1);
      function series(close,read) {
        const values = [];
        if (!take(close)) {
          do { values.push(read()); } while (take(','));
          expect(close);
        }
        return values;
      }
      const first = tokens[i++];
      let left;
      if (first.type === '(') { left=nested(); expect(')'); }
      else if (first.type==='!' || first.type==='-' || first.type==='+') left={k:'unary',op:first.type,r:nested(7)};
      else if (first.type==='string' || first.type==='number') left={k:'lit',v:first.value};
      else if (first.type==='[') left={k:'array',items:series(']',nested)};
      else if (first.type==='{') {
        const fields = new Set();
        left={k:'record',items:series('}',()=>{
          const name = key((take('id') || expect('string')).value);
          if (fields.has(name)) error('Duplicate object field',tokens[i-1].at);
          fields.add(name); expect(':'); return [name,nested()];
        })};
      } else if (first.type==='id') {
        if (take('(')) {
          if (!arity.has(first.value)) error('Unknown function '+first.value.slice(0,80),first.at);
          if (first.value==='port') {
            left=binding(expect('string')); expect(')');
          } else {
            const args=series(')',nested);
            const [low,high]=arity.get(first.value);
            if (args.length < low || args.length > high) error('Wrong argument count for '+first.value,first.at);
            left={k:'call',name:first.value,args};
          }
        } else if (['true','false','null'].includes(first.value)) left={k:'lit',v:JSON.parse(first.value)};
        else left=binding(first);
      } else error('Expected an expression',first.at);

      for (;;) {
        if (take('.')) { left={k:'read',l:left,r:{k:'lit',v:key(expect('id').value)}}; continue; }
        if (take('[')) {
          const index=nested(); expect(']');
          if (index.k==='lit' && typeof index.v==='string') key(index.v);
          left={k:'read',l:left,r:index};continue;
        }
        const op=tokens[i].type, level=precedence.get(op);
        if (level === undefined || level < min) break;
        i++; left={k:'binary',l:left,op,r:nested(level+1)};
      }
      if (!min && take('?')) {
        const yes=nested();expect(':');
        left={k:'select',test:left,yes,no:nested()};
      }
      return left;
    }
    const tree=expression(0,0); expect('eof');
    return tree;
  }

  function run(source,env) {
    if (!isRecord(env)) error('Expected an object of bound ports');
    const tree=parse(source,Object.keys(env));
    let budget=2000000;
    function spend(n=1) { if ((budget-=n)<0) error('Expression exceeded its work limit'); }
    function text(s) {
      if (typeof s!=='string') error('Expected text');
      if (s.length>262144) error('Text exceeds the local size limit');
      spend(s.length);return s;
    }
    function clone(value) {
      let nodes=0,units=0;
      function charge(s) {
        if ((units+=s.length)>262144) error('JSON text exceeds the local size limit');
        return validString(text(s));
      }
      function walk(v,d) {
        spend();
        if (++nodes>32768 || d>64) error('JSON exceeds the local shape limit');
        if (typeof v==='string') return charge(v);
        if (v===null || typeof v==='boolean') return v;
        if (typeof v==='number') return finite(v);
        if (!Array.isArray(v) && !isRecord(v)) error('Only JSON data is supported');
        const list=Array.isArray(v), keys=Object.keys(v);
        const proto=Object.getPrototypeOf(v);
        if (!list && proto!==null && Object.getPrototypeOf(proto)!==null) error('Only JSON objects are supported');
        if (keys.length>32768 || (list && keys.length!==v.length)) error('Invalid JSON container');
        const result=list?[]:{};
        for (const [index,k] of keys.entries()) {
          if (list && String(index)!==k) error('Expected dense JSON array');
          const desc=Object.getOwnPropertyDescriptor(v,k);
          if (!own(desc,'value')) error('Expected plain JSON fields');
          result[key(charge(k))]=walk(desc.value,d+1);
        }
        return result;
      }
      return walk(value,0);
    }
    const inputs=clone(env);
    function equal(a,b) {
      spend();
      if (typeof a==='string' && typeof b==='string') spend(Math.min(a.length,b.length));
      if (a===b) return true;
      if (a===null || b===null || typeof a!=='object' || typeof b!=='object' || Array.isArray(a)!==Array.isArray(b)) return false;
      const ks=Object.keys(a), bs=Object.keys(b);
      spend(ks.length+bs.length);
      return ks.length===bs.length && ks.every(k=>own(b,k) && equal(a[k],b[k]));
    }
    function invoke(name,a) {
      const x=a[0], y=a[1];
      switch (name) {
        case 'len':
          if (Array.isArray(x)) return x.length;
          if (typeof x==='string') return Array.from(text(x)).length;
          if (isRecord(x)) { const ks=Object.keys(x); spend(ks.length); return ks.length; }
          error('len expects text, a list or a record'); break;
        case 'upper': return text(text(x).toUpperCase());
        case 'lower': return text(text(x).toLowerCase());
        case 'contains':
          if (typeof x==='string') return text(x).includes(text(y));
          if (Array.isArray(x)) return x.some(v=>equal(v,y));
          if (isRecord(x)) return own(x,key(text(y)));
          error('contains expects text, a list or a record'); break;
        case 'min': case 'max': case 'sum': {
          const nums=a.length===1 && Array.isArray(x)?x:name==='sum'?null:a;
          if (!nums || (name!=='sum' && !nums.length)) error('Expected a numeric list');
          spend(nums.length);
          if (name==='sum') return nums.reduce((total,v)=>finite(total+finite(v)),0);
          const op=name==='max'?Math.max:Math.min;
          return nums.reduce((v,n)=>op(v,finite(n)),finite(nums[0]));
        }
        case 'abs': return Math.abs(finite(x));
        case 'round': {
          const digits=a.length===1?0:y;
          if (!Number.isInteger(digits) || digits<0 || digits>12) error('round precision must be 0 to 12');
          const scale=10**digits;
          return Math.round(finite(finite(x)*scale))/scale;
        }
        case 'concat': {
          if (Array.isArray(x)) {
            let n=0;
            for (const v of a) {
              if (!Array.isArray(v)) error('concat requires all lists or all scalar values');
              n+=v.length;
            }
            if (n>32767) error('List exceeds the local size limit');
            spend(n);
            return a.flat(1);
          }
          const chunks=a.map(v=>{
            if (v!==null && typeof v==='object') error('concat expects scalars or lists');
            return text(String(v));
          });
          return text(chunks.join(''));
        }
      }
      error('Unsupported function');
    }
    function evaluate(node,depth=0) {
      spend();
      if (depth>128) error('Expression tree exceeds 128 levels');
      const val=child=>evaluate(child,depth+1);
      switch(node.k) {
        case 'lit':return node.v;
        case 'var': return inputs[node.v];
        case 'array':return node.items.map(val);
        case 'record':return Object.fromEntries(node.items.map(([k,v])=>[k,val(v)]));
        case 'call':return invoke(node.name,node.args.map(val));
        case 'unary': {
          const v=val(node.r);
          return node.op==='!'?!bool(v):node.op==='-'?-finite(v):finite(v);
        }
        case 'select':return bool(val(node.test))?val(node.yes):val(node.no);
        case 'read': {
          const obj=val(node.l),field=val(node.r);
          if (Array.isArray(obj)) {
            if (!Number.isSafeInteger(field) || field<0 || field>=obj.length) error('List index is out of bounds');
          } else {
            if (!isRecord(obj)) error('Field selection requires a record or a list');
            if (!own(obj,key(text(field)))) error('Missing field. Check the input binding');
          }
          return obj[field];
        }
        case 'binary': {
          const x=val(node.l),op=node.op;
          if (op==='&&') return bool(x) && bool(val(node.r));
          if (op==='||') return bool(x) || bool(val(node.r));
          const y=val(node.r);
          if (op==='==' || op==='===') return equal(x,y);
          if (op==='!=' || op==='!==') return !equal(x,y);
          if (op==='+' && typeof x==='string' && typeof y==='string') return text(x+y);
          finite(x); finite(y);
          switch(op) {
            case '+':return finite(x+y);
            case '-':return finite(x-y);
            case '*':return finite(x*y);
            case '/':case '%':
              if (y===0) error('Division by zero');
              return finite(op==='/'?x/y:x%y);
            case '<':return x<y;
            case '>':return x>y;
            case '<=':return x<=y;
            case '>=':return x>=y;
          }
        }
      }
      error('Invalid expression');
    }
    return clone(evaluate(tree));
  }
  function check(source,names) { parse(source,names);return true; }
  const api=Object.freeze({run,check});
  globalThis.Expr=api;
  if (typeof module!=='undefined' && module.exports) module.exports=api;
})();
