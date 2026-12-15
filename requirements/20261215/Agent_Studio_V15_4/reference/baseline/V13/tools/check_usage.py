"""Reference calculations on deduplicated observations. Counts are exact nonnegative integers."""
if __package__:
    from .fixture_checks import strict_json
else:
    from fixture_checks import strict_json
from pathlib import Path
import json

def calculate(scope,calls):
    if scope not in ('host','request') or not isinstance(calls,list) or not calls:
        raise ValueError('expected a usage scope and nonempty attempt list')
    known=[x for x in calls if x is not None]
    if any(type(x) is not int or x<0 for x in known):
        raise ValueError('invalid token count')
    if scope=='host':
        return [None]*4
    subtotal=sum(known) if known else None
    return [subtotal,len(known),len(calls),subtotal if len(known)==len(calls) else None]

def verify(rows):
    required={'opaque','mixed','retry','explicit zero','missing','complete'}
    if len(rows)!=len(required) or {row['case'] for row in rows}!=required:
        raise ValueError('usage fixture inventory')
    for case in rows:
        result=calculate(case['scope'],case['calls'])
        known,covered,total,exact=result
        labels={'opaque':case['scope']=='host',
                'mixed':covered is not None and 0<covered<total and total>2,
                'retry':case['scope']=='request' and case['calls'][0] is None and covered==1 and total==2,
                'explicit zero':exact==0,
                'missing':covered==0,
                'complete':exact is not None and exact>0}
        if not labels[case['case']]:
            raise ValueError('incorrect usage case '+case['case'])
        if json.dumps(result)!=json.dumps(case['expected']):
            raise ValueError((case['case'],result))
        print(case['case'],result)

if __name__=='__main__':
    path=Path(__file__).resolve().parents[1]/'fixtures/usage.json'
    verify(strict_json(path.read_text(encoding='utf8')))
