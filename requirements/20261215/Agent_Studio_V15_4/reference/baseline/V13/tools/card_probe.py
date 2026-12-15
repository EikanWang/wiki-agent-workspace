"""Version-one fixture doubles. No production handlers or network calls."""
if __package__:
    from .fixture_checks import strict_json
else:
    from fixture_checks import strict_json
from pathlib import Path
import json,sys,re
def load(card):
    if not re.fullmatch(r'W[0-9]{2}',card):raise ValueError('invalid card')
    obj=strict_json((Path(__file__).resolve().parents[1]/'fixtures/cards'/(card+'.json')).read_text(encoding='utf8'))
    if type(obj) is not dict or set(obj)!={'card','version','operation','examples'}:
        raise ValueError('invalid card shape')
    if not isinstance(obj['operation'],str) or not obj['operation'].strip():
        raise ValueError('invalid card operation')
    examples=obj['examples']
    if not isinstance(examples,list) or len(examples)!=2:
        raise ValueError('expected exactly two examples')
    for example in examples:
        if (not isinstance(example,dict) or set(example)!={'request','response'} or
            any(not isinstance(item,dict) or not item for item in example.values())):
            raise ValueError('invalid card example')
    failure=examples[1]['response']
    if ('error' in examples[0]['response'] or set(failure)!={'error'} or
        not isinstance(failure['error'],str) or not failure['error'].strip()):
        raise ValueError('expected one success followed by one explicit error')
    if obj['card']!=card or type(obj['version']) is not int or obj['version']!=1:
        raise ValueError('invalid card identity or version')
    if len({canonical(e['request']) for e in obj['examples']})!=2:
        raise ValueError('expected two distinct examples')
    return obj
def canonical(x):
    # json.dumps implicitly turns tuples into arrays and int keys into text.
    # These adapters must return the same JSON types as the public fixtures.
    def check(value):
        if type(value) is list:
            for item in value: check(item)
        elif type(value) is dict:
            for key,item in value.items():
                if type(key) is not str:raise ValueError('expected string key')
                check(item)
        elif value is not None and type(value) not in (int,float,bool,str):
            raise ValueError('expected JSON value')
    check(x)
    return json.dumps(x,sort_keys=True,allow_nan=False,ensure_ascii=False).encode('utf8')
def reply(card,request,version=1):
    item=load(card)
    if type(version) is not int or item['version']!=version:raise ValueError('unsupported version')
    for e in item['examples']:
        if canonical(request)==canonical(e['request']):return e['response']
    raise ValueError('unscripted request')
def verify(card,adapter):
    for e in load(card)['examples']:
        result=adapter(e['request'])
        if canonical(result)!=canonical(e['response']):raise ValueError((card,result,e['response']))
if __name__=='__main__':
    for name in sys.argv[1:] or [f'W{i:02}' for i in range(1,23)]:
        verify(name,lambda req:reply(name,req))
        for args in [({},1),({},2)]:
            try:reply(name,*args)
            except ValueError:continue
            raise ValueError('unexpectedly accepted')
        print(name,load(name)['operation'],'fixture OK')
