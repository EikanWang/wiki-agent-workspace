from pathlib import Path
import re,sys,json,subprocess
here=Path(__file__).resolve().parent
s=here/'app'
dest=here/'examples';dest.mkdir(exist_ok=True)
for k in ['eligibility','rewired','moderation','nested']:
 a=subprocess.check_output(['node','tests/composition.test.cjs','--export',k],cwd=here).decode()
 assert json.loads(a)['format']=='graph-lab/1'
 (dest/(k+'.json')).write_text(a,encoding='utf-8')
examples={k:json.loads((dest/(k+'.json')).read_text(encoding='utf-8')) for k in ['eligibility','rewired','moderation','nested']}
(s/'examples.js').write_text("globalThis.WorkbenchExamples="+json.dumps(examples,ensure_ascii=True).replace('<',r'\u003c')+";\n",encoding='utf-8')
text=(s/'index.html').read_text(encoding='utf-8')
text=text.replace('<link rel="stylesheet" href="style.css">','<style>'+ (s/'style.css').read_text(encoding='utf-8')+'</style>')
for k in ['expr','flow','edit','model','examples','ui']:
 code=(s/(k+'.js')).read_text(encoding='utf-8')
 assert '</script' not in code.lower()
 text=text.replace('<script src="'+k+'.js"></script>','<script>'+code+'</script>')
assert text.count('</script>')==6 and 'script src=' not in text
(here/'index.html').write_text(text,encoding='utf-8')
print('Built standalone workbench and four importable examples.')
