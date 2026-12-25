"""Task-aware repository retrieval and impact analysis using the Python stdlib.

The index deliberately keeps relationship types separate: imports/calls are
directed, test links are explicit, and the undirected ``graph`` is only used
for retrieval expansion. Parsers are conservative and never execute project
code.
"""
import ast
import math
import os
import posixpath
from pathlib import Path
import re
from collections import Counter, defaultdict, deque

IGNORE={'benchdeps','.pytest_cache','.git','.venv','venv','__pycache__','node_modules','build','dist','target','.tox','.mypy_cache'}
TEXT_SUFFIXES={'.py','.c','.h','.cc','.cpp','.hpp','.cxx','.hxx','.js','.jsx','.mjs','.cjs','.ts','.tsx','.go','.rs','.java',
               '.sh','.md','.toml','.yaml','.yml','.json','.ini','.cfg','.cmake'}
TEST_DIRS={'test','tests','__tests__','spec','specs'}
IDENT=re.compile(r'[A-Za-z_$][A-Za-z0-9_$]*')
CAMEL_BOUNDARY=re.compile(r'(?<=[a-z0-9])(?=[A-Z])')
PATH_IN_TEXT=re.compile(r'(?:(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+\.[A-Za-z0-9]+)')
JS_SUFFIXES=('.ts','.tsx','.js','.jsx','.mjs','.cjs','.json')


def tokens(text):
    """Return both complete identifiers and their snake/camel-case parts."""
    result=[]
    for word in IDENT.findall(text):
        result.append(word.lower())
        split=CAMEL_BOUNDARY.sub(' ',word).replace('_',' ').replace('$',' ')
        result.extend(part.lower() for part in re.findall(r'[A-Za-z]+|[0-9]+',split))
    return result


def _is_test(path):
    p=Path(path)
    return any(part.lower() in TEST_DIRS for part in p.parts) or bool(re.search(r'(^|[._-])(test|spec)([._-]|$)',p.name,re.I))


def _symbols(path,text):
    """Extract likely declarations; this is a retrieval hint, not a parser."""
    found=set(); suffix=Path(path).suffix.lower()
    if suffix=='.py':
        try:
            tree=ast.parse(text)
            for node in ast.walk(tree):
                if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)):
                    found.add(node.name.lower())
        except (SyntaxError,ValueError): pass
    else:
        patterns={
            '.c':r'^\s*(?:[\w:*&]+\s+)+([A-Za-z_]\w*)\s*\([^;]*\)\s*\{',
            '.h':r'^\s*(?:class|struct|enum|union|using|typedef)\s+([A-Za-z_]\w*)|^\s*(?:[\w:*&]+\s+)+([A-Za-z_]\w*)\s*\([^;]*\)\s*;',
            '.cc':r'^\s*(?:[\w:<>*&]+\s+)+([A-Za-z_]\w*)\s*\([^;]*\)\s*(?:const\s*)?\{',
            '.cpp':r'^\s*(?:[\w:<>*&]+\s+)+([A-Za-z_]\w*)\s*\([^;]*\)\s*(?:const\s*)?\{',
            '.hpp':r'^\s*(?:class|struct|enum|union|using|typedef)\s+([A-Za-z_]\w*)|^\s*(?:[\w:<>*&]+\s+)+([A-Za-z_]\w*)\s*\([^;]*\)\s*;',
            '.cxx':r'^\s*(?:[\w:<>*&]+\s+)+([A-Za-z_]\w*)\s*\([^;]*\)\s*(?:const\s*)?\{',
            '.hxx':r'^\s*(?:class|struct|enum|union|using|typedef)\s+([A-Za-z_]\w*)|^\s*(?:[\w:<>*&]+\s+)+([A-Za-z_]\w*)\s*\([^;]*\)\s*;',
            '.js':r'^\s*(?:export\s+)?(?:async\s+)?(?:function|class)\s+([A-Za-z_$][\w$]*)|^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=',
            '.jsx':r'^\s*(?:export\s+)?(?:async\s+)?(?:function|class)\s+([A-Za-z_$][\w$]*)|^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=',
            '.mjs':r'^\s*(?:export\s+)?(?:async\s+)?(?:function|class)\s+([A-Za-z_$][\w$]*)|^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=',
            '.cjs':r'^\s*(?:exports\.)?([A-Za-z_$][\w$]*)\s*=?\s*(?:async\s+)?function\b|^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=',
            '.ts':r'^\s*(?:export\s+)?(?:declare\s+)?(?:async\s+)?(?:function|class|interface|type|enum)\s+([A-Za-z_$][\w$]*)|^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=',
            '.tsx':r'^\s*(?:export\s+)?(?:declare\s+)?(?:async\s+)?(?:function|class|interface|type|enum)\s+([A-Za-z_$][\w$]*)|^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=',
            '.go':r'^\s*(?:func|type|var|const)\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)',
            '.rs':r'^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?:fn|struct|enum|trait|type|const|static|mod)\s+([A-Za-z_]\w*)',
            '.java':r'^\s*(?:(?:public|protected|private|static|final|abstract|synchronized)\s+)*(?:class|interface|enum|record)\s+([A-Za-z_]\w*)|^\s*(?:(?:public|protected|private|static|final|abstract|synchronized)\s+)+[\w<>\[\].,?]+\s+([A-Za-z_]\w*)\s*\([^;]*\)\s*(?:\{|;)',
        }
        pattern=patterns.get(suffix)
        if pattern:
            for line in text.splitlines():
                m=re.search(pattern,line)
                if m:
                    found.update(x.lower() for x in m.groups() if x)
    return found


def _module_path(rel):
    p=Path(rel).with_suffix('')
    parts=list(p.parts)
    if parts and parts[-1] in ('__init__','mod','lib','main'): parts.pop()
    return '.'.join(parts)


def _resolve_file(spec, importer, by_path, suffixes=()):
    """Resolve a source-like path against indexed files, including index files."""
    candidate=posixpath.normpath((Path(importer).parent/Path(spec)).as_posix())
    candidates=[candidate]
    path=Path(candidate)
    if path.suffix:
        if path.suffix in suffixes:
            candidates.extend(path.with_suffix(s).as_posix() for s in suffixes)
        candidates.append((path/'index').as_posix())
    else:
        candidates.extend(candidate+s for s in suffixes)
        candidates.extend((Path(candidate)/('index'+s)).as_posix() for s in suffixes)
    for item in candidates:
        if item in by_path: return item
    return None


def _strip_comments(text):
    """Blank C-like comments while preserving strings, offsets, and newlines."""
    out=list(text); i=0; quote=None
    while i<len(text):
        if quote:
            if text[i]=='\\':
                i+=2; continue
            if quote=='"""' and text.startswith('"""',i):
                i+=3; quote=None; continue
            if quote!='"""' and text[i]==quote:
                i+=1; quote=None; continue
            i+=1; continue
        if text.startswith('//',i):
            end=text.find('\n',i)
            if end<0: end=len(text)
            for pos in range(i,end): out[pos]=' '
            i=end; continue
        if text.startswith('/*',i):
            end=text.find('*/',i+2)
            end=len(text) if end<0 else end+2
            for pos in range(i,end):
                if text[pos]!='\n': out[pos]=' '
            i=end; continue
        if text.startswith('"""',i): quote='"""'; i+=3; continue
        if text[i] in ('"',"'",'`'): quote=text[i]
        i+=1
    return ''.join(out)


def _js_import_specs(text):
    """Extract local JS/TS module specifiers without matching comments or strings."""
    tokens_found=[]; i=0; n=len(text)
    while i<n:
        if text[i].isspace(): i+=1; continue
        if text.startswith('//',i):
            end=text.find('\n',i); i=n if end<0 else end+1; continue
        if text.startswith('/*',i):
            end=text.find('*/',i+2); i=n if end<0 else end+2; continue
        ch=text[i]
        if ch in ('"',"'",'`'):
            quote=ch; i+=1; start=i; value=[]
            while i<n and text[i]!=quote:
                if text[i]=='\\' and i+1<n:
                    value.append(text[i+1]); i+=2
                else:
                    value.append(text[i]); i+=1
            tokens_found.append(('string',''.join(value)))
            i=min(n,i+1); continue
        if ch.isalpha() or ch in '_$':
            start=i; i+=1
            while i<n and (text[i].isalnum() or text[i] in '_$'): i+=1
            tokens_found.append(('id',text[start:i])); continue
        tokens_found.append(('punc',ch)); i+=1
    specs=[]
    for pos,(kind,value) in enumerate(tokens_found):
        if kind!='id' or value not in ('import','export','require'): continue
        if pos and tokens_found[pos-1][1] in ('.','?'): continue
        nxt=tokens_found[pos+1:pos+3]
        if value in ('import','require') and len(nxt)>=2 and nxt[0]==('punc','(') and nxt[1][0]=='string':
            specs.append(nxt[1][1]); continue
        if value=='import' and nxt and nxt[0][0]=='string':
            specs.append(nxt[0][1]); continue
        if value not in ('import','export'): continue
        limit=min(len(tokens_found),pos+100)
        for j in range(pos+1,limit-1):
            k,v=tokens_found[j]
            if k=='punc' and v==';': break
            if j>pos+1 and k=='id' and v in ('import','export','const','let','var','function','class'):
                break
            if k=='id' and v=='from' and tokens_found[j+1][0]=='string':
                specs.append(tokens_found[j+1][1]); break
    return specs


def _extract_python_imports(rel,text,modules):
    result=set()
    try: tree=ast.parse(text)
    except (SyntaxError,ValueError): return result
    package=list(Path(rel).parent.parts)
    for node in ast.walk(tree):
        if isinstance(node,ast.Import):
            for alias in node.names:
                if alias.name in modules: result.add(modules[alias.name])
        elif isinstance(node,ast.ImportFrom):
            parts=package[:] if node.level else []
            if node.level:
                parts=parts[:max(0,len(parts)-node.level+1)]
            if node.module: parts.extend(node.module.split('.'))
            base='.'.join(parts)
            if base in modules: result.add(modules[base])
            for alias in node.names:
                expanded=(base+'.' if base else '')+alias.name
                if expanded in modules: result.add(modules[expanded])
    result.discard(rel)
    return result


def _extract_js_imports(rel,text,by_path):
    result=set()
    # Covers static imports/exports, require(), and dynamic import(); package
    # aliases are intentionally left unresolved without tsconfig/package maps.
    for spec in _js_import_specs(text):
        if spec.startswith('.'):
            target=_resolve_file(spec,rel,by_path,JS_SUFFIXES)
            if target and target!=rel: result.add(target)
    return result


def _extract_go_imports(rel,text,by_path,module_prefix):
    result=set()
    text=_strip_comments(text)
    blocks=re.findall(r'^\s*import\s*(?:\((.*?)\)|"([^"]+)")',text,re.M|re.S)
    specs=[]
    for group,single in blocks:
        specs.extend([single] if single else re.findall(r'"([^"]+)"',group))
    for spec in specs:
        if module_prefix and spec.startswith(module_prefix):
            sub=spec[len(module_prefix):].lstrip('/')
            directory=(Path(sub).as_posix() if sub else '.')
            candidates=[p for p in by_path if p.endswith('.go') and Path(p).parent.as_posix()==directory and p!=rel]
            candidates=[p for p in candidates if not _is_test(p)] or candidates
            result.update(candidates)
    return result


def _extract_rust_imports(rel,text,by_path):
    result=set(); p=Path(rel)
    text=_strip_comments(text)
    if p.name in ('mod.rs','lib.rs','main.rs'):
        module_dir=p.parent
    else:
        module_dir=p.parent/p.stem
    for module in re.findall(r'^\s*(?:pub(?:\([^)]*\))?\s+)?mod\s+([A-Za-z_]\w*)\s*;',text,re.M):
        for candidate in (module_dir/(module+'.rs'),module_dir/module/'mod.rs'):
            if candidate.as_posix() in by_path: result.add(candidate.as_posix())
    for spec in re.findall(r'^\s*(?:pub\s+)?use\s+([^;]+);',text,re.M):
        spec=re.sub(r'::\s*\{.*','',spec).strip()
        if spec.startswith('crate::'): parts=['src']+spec[len('crate::'):].split('::')
        elif spec.startswith('self::'): parts=list(module_dir.parts)+spec[len('self::'):].split('::')
        elif spec.startswith('super::'): parts=list(module_dir.parent.parts)+spec[len('super::'):].split('::')
        else: continue
        # A use path may finish in a symbol; resolve the longest module prefix.
        while parts:
            base=Path(*parts)
            for candidate in (base.with_suffix('.rs'),base/'mod.rs'):
                if candidate.as_posix() in by_path and candidate.as_posix()!=rel:
                    result.add(candidate.as_posix()); parts=[]; break
            if parts: parts.pop()
    return result


def _java_maps(entries):
    class_map={}; package_map=defaultdict(set)
    for e in entries:
        if not e['path'].endswith('.java'): continue
        match=re.search(r'^\s*package\s+([\w.]+)\s*;',e['text'],re.M)
        package=match.group(1) if match else ''
        package_map[package].add(e['path'])
        for symbol in e['symbols']: class_map[(package,symbol)]=e['path']
    return class_map,package_map


def _extract_java_imports(text,class_map,package_map):
    result=set()
    text=_strip_comments(text)
    for full in re.findall(r'^\s*import\s+(?:static\s+)?([\w.]+)(\.\*)?\s*;',text,re.M):
        name,wildcard=full; parts=name.split('.')
        if wildcard:
            result.update(package_map.get(name,set()))
        elif len(parts)>1:
            target=class_map.get(('.'.join(parts[:-1]),parts[-1].lower()))
            if target: result.add(target)
    return result


def build_index(repo, max_files=6000, max_file_bytes=1_000_000):
    root=Path(repo).resolve(); entries=[]
    for folder,dirs,names in os.walk(root,followlinks=False):
        dirs[:]=sorted(d for d in dirs if d not in IGNORE and not (Path(folder)/d).is_symlink())
        for name in sorted(names):
            path=Path(folder)/name
            try:
                if path.is_symlink() or path.suffix.lower() not in TEXT_SUFFIXES or path.stat().st_size>max_file_bytes: continue
                text=path.read_text(encoding='utf-8')
            except (UnicodeError,OSError): continue
            rel=path.relative_to(root).as_posix(); term_list=tokens(rel+' '+text)
            entries.append({'path':rel,'text':text,'terms':Counter(term_list),'length':len(term_list),
                            'symbols':_symbols(rel,text),'test':_is_test(rel),'imports':set()})
            if len(entries)>=max_files: break
        if len(entries)>=max_files: break

    by_path={e['path']:e for e in entries}; modules={}
    for e in entries:
        if e['path'].endswith('.py'):
            name=_module_path(e['path'])
            if name: modules[name]=e['path']
    go_module=''
    go_mod=root/'go.mod'
    try:
        match=re.search(r'^\s*module\s+([^\s]+)',go_mod.read_text(encoding='utf-8'),re.M)
        if match: go_module=match.group(1)
    except (OSError,UnicodeError): pass
    java_classes,java_packages=_java_maps(entries)
    dependencies=defaultdict(set)
    c_suffixes=('.h','.hpp','.hh','.hxx','.inc')
    for e in entries:
        rel=e['path']; suffix=Path(rel).suffix.lower(); text=e['text']; imports=set()
        if suffix=='.py': imports=_extract_python_imports(rel,text,modules)
        elif suffix in JS_SUFFIXES: imports=_extract_js_imports(rel,text,by_path)
        elif suffix=='.go': imports=_extract_go_imports(rel,text,by_path,go_module)
        elif suffix=='.rs': imports=_extract_rust_imports(rel,text,by_path)
        elif suffix=='.java': imports=_extract_java_imports(text,java_classes,java_packages)
        elif suffix in ('.c','.h','.cc','.cpp','.hpp','.cxx','.hxx'):
            for spec in re.findall(r'^\s*#\s*include\s*["<]([^">]+)[">]',_strip_comments(text),re.M):
                target=_resolve_file(spec,rel,by_path,c_suffixes)
                if target and target!=rel: imports.add(target)
        e['imports']=imports
        dependencies[rel].update(imports)

    # Build a bounded symbol-reference graph through an inverted identifier map.
    symbol_owners=defaultdict(set)
    for e in entries:
        for symbol in e['symbols']: symbol_owners[symbol].add(e['path'])
    dependents=defaultdict(set); graph=defaultdict(set); symbol_references=defaultdict(set)
    for source,targets in dependencies.items():
        for target in targets:
            dependents[target].add(source); graph[source].add(target); graph[target].add(source)
    for e in entries:
        for term in e['terms']:
            owners=symbol_owners.get(term,())
            if len(term)<4 or len(owners)>32: continue
            for owner in owners:
                if owner!=e['path']:
                    symbol_references[e['path']].add(owner)
                    graph[e['path']].add(owner); graph[owner].add(e['path'])

    tests_by_source=defaultdict(set)
    source_by_stem=defaultdict(set)
    for e in entries:
        if not e['test']: source_by_stem[Path(e['path']).stem.lower()].add(e['path'])
    for e in entries:
        if not e['test']: continue
        # Imported production files are the strongest test association.
        targets={p for p in dependencies.get(e['path'],()) if not by_path[p]['test']}
        raw=Path(e['path']).stem.lower()
        stripped=re.sub(r'^(?:test|spec)[._-]*','',raw)
        stripped=re.sub(r'[._-]*(?:test|spec)$','',stripped)
        for alias in {raw,stripped}:
            targets.update(source_by_stem.get(alias,set()))
        # Path suffixes such as test/cache_test.py should link to cache.py.
        for target in targets:
            tests_by_source[target].add(e['path'])
            graph[target].add(e['path']); graph[e['path']].add(target)
    avg=sum(e['length'] for e in entries)/max(1,len(entries))
    return {'root':str(root),'entries':entries,'by_path':by_path,'graph':graph,
            'dependencies':dependencies,'dependents':dependents,'tests_by_source':tests_by_source,
            'symbol_references':symbol_references,'symbol_owners':symbol_owners,'avg_length':avg,
            'module_resolution':{'python_modules':len(modules),'go_module_configured':bool(go_module),
                                 'java_classes':len(java_classes)}}


def _matched_symbols(entry, query_terms):
    matched=[]
    for symbol in entry['symbols']:
        pieces=set(tokens(symbol))
        if symbol in query_terms or pieces & query_terms:
            matched.append(symbol)
    return sorted(set(matched))


def _snippet(text, query_terms, feedback_terms, max_chars=5000):
    lines=text.splitlines()
    if not lines: return ''
    matches=[]
    for i,line in enumerate(lines):
        overlap=set(tokens(line)) & (query_terms|feedback_terms)
        if overlap: matches.append((len(overlap),i))
    if not matches: matches=[(0,i) for i in range(min(24,len(lines)))]
    windows=[]
    for score,line in matches:
        lo=max(0,line-6); hi=min(len(lines),line+15)
        windows.append((lo,hi,score))
    windows.sort()
    merged=[]
    for lo,hi,score in windows:
        if merged and lo<=merged[-1][1]+2:
            old=merged[-1]; merged[-1]=(old[0],max(old[1],hi),old[2]+score)
        else: merged.append((lo,hi,score))
    chosen=[]; size=0
    for lo,hi,score in sorted(merged,key=lambda item:(item[2],-(item[1]-item[0])),reverse=True):
        block='\n'.join(f'{i+1}: {lines[i]}' for i in range(lo,hi))
        extra=len(block)+(2 if chosen else 0)
        if chosen and size+extra>max_chars: continue
        if not chosen and extra>max_chars: block=block[:max_chars]; extra=len(block)
        chosen.append((lo,block)); size+=extra
    return '\n\n'.join(block for _,block in sorted(chosen))


def rank_files(index, query, feedback='', max_files=8, max_tokens=6000):
    entries=index['entries']; q=Counter(tokens(query)); q_terms=set(q); n=len(entries)
    df=Counter(t for e in entries for t in e['terms'])
    err_paths=set(PATH_IN_TEXT.findall(feedback)); err_terms=set(tokens(feedback)); base_scores={}; views={}; matched={}
    for e in entries:
        lexical=0.0
        for term,fq in q.items():
            tf=e['terms'].get(term,0)
            if not tf: continue
            idf=math.log(1+(n-df[term]+0.5)/(df[term]+0.5))
            lexical+=idf*(tf*2.2)/(tf+1.2*(0.25+0.75*e['length']/max(1,index['avg_length'])))*min(fq,2)
        lexical=min(1.0,lexical/8)
        symbols=_matched_symbols(e,q_terms); symbol=min(1.0,len(symbols)/max(1,min(3,len(q_terms))))
        error=1.0 if e['path'] in err_paths else min(1.0,len(err_terms & e['terms'].keys())/max(1,min(8,len(err_terms))))
        linked_tests=index['tests_by_source'].get(e['path'],set())
        denominator=max(1,min(4,len(q_terms)))
        if e['test']:
            test=min(1.0,len(q_terms & e['terms'].keys())/denominator)
        else:
            test=max((len(q_terms & index['by_path'][p]['terms'].keys())/denominator
                      for p in linked_tests),default=0.0)
        if feedback:
            weights=(.32,.20,.10,.26)
        else:
            weights=(.42,.27,.16,0.0)
        exact_error_bonus=.20 if e['path'] in err_paths else 0.0
        base_scores[e['path']]=weights[0]*lexical+weights[1]*symbol+weights[2]*test+weights[3]*error+exact_error_bonus
        views[e['path']]={'lexical':round(lexical,4),'symbol':round(symbol,4),'dependency':0.0,
                          'test':round(test,4),'error':round(error,4)}
        matched[e['path']]=symbols
    # A dependency view should measure whether an importer/imported module is
    # relevant to the task, rather than merely reward files with any edge.
    for e in entries:
        path=e['path']
        neighbors=index['dependencies'].get(path,set()) | index['dependents'].get(path,set())
        dependency=max((base_scores.get(other,0.0) for other in neighbors),default=0.0)
        views[path]['dependency']=round(dependency,4)
        base_scores[path]+=(.12 if feedback else .15)*dependency
    scores={}
    for e in entries:
        graph=max((base_scores.get(p,0.0) for p in index['graph'].get(e['path'],())),default=0.0)
        views[e['path']]['graph']=round(graph,4)
        scores[e['path']]=base_scores[e['path']]+.12*graph
    ranked=sorted(entries,key=lambda e:(scores[e['path']],e['path']),reverse=True)
    selected=[]; used=0
    for e in ranked:
        if len(selected)>=max_files: break
        if scores[e['path']]<=0 and selected: break
        snippet=_snippet(e['text'],q_terms,err_terms)
        estimate=max(1,len(snippet)//3)
        if used+estimate>max_tokens:
            if selected: continue
            snippet=snippet[:max(300,max_tokens*3)]; estimate=max(1,len(snippet)//3)
        selected.append({'path':e['path'],'score':round(scores[e['path']],5),'views':views[e['path']],
                         'matched_symbols':matched[e['path']],'test_file':e['test'],
                         'token_estimate':estimate,'snippet':snippet})
        used+=estimate
    return {'files':selected,'metrics':{'indexed_files':n,'query_tokens':len(tokens(query)),
            'feedback_tokens':len(tokens(feedback)),'retrieved_files':len(selected),'retrieved_tokens_estimate':used,
            'top_score':selected[0]['score'] if selected else 0.0}}


def analyze_impact(index, changed_paths, failed_tests=(), feedback='', max_depth=4, max_files=200):
    """Find transitive importers/references, then attach impacted tests."""
    by_path=index['by_path']; dependents=index['dependents']; refs=index['symbol_references']
    affected=set(); tests=set(); reasons=defaultdict(set); chains={}; unresolved=[]
    queue=deque()
    for raw in changed_paths:
        path=Path(raw).as_posix()
        if path not in by_path:
            unresolved.append(path); continue
        affected.add(path); reasons[path].add('changed'); chains[path]=[path]
        queue.append((path,0))
        if by_path[path]['test']: tests.add(path)
    while queue and len(affected)<max_files:
        node,depth=queue.popleft()
        if depth>=max_depth: continue
        neighbors=set(dependents.get(node,())) | set(refs.get(node,()))
        for consumer in sorted(neighbors):
            if consumer in affected: continue
            affected.add(consumer); reasons[consumer].add('transitive_import_or_symbol_reference')
            chains[consumer]=chains[node]+[consumer]
            if by_path.get(consumer,{}).get('test'): tests.add(consumer)
            queue.append((consumer,depth+1))
    for source in list(affected):
        tests.update(index['tests_by_source'].get(source,()))
    for failed in failed_tests:
        failed_path=Path(str(failed)).as_posix()
        matches=[p for p in by_path if p==failed_path or Path(p).name==Path(failed_path).name or
                 (Path(failed_path).name and Path(failed_path).name in p)]
        for path in matches[:20]:
            tests.add(path); affected.add(path); reasons[path].add('recent_failure')
    for path in PATH_IN_TEXT.findall(feedback):
        if path in by_path:
            affected.add(path); reasons[path].add('error_stack')
            if by_path[path]['test']: tests.add(path)
    return {'changed_files':sorted(set(Path(p).as_posix() for p in changed_paths)),
            'affected_files':sorted(affected),'related_tests':sorted(tests),
            'impact_chains':chains,'unresolved_changed_paths':sorted(unresolved),
            'reasons':{k:sorted(v) for k,v in reasons.items()},
            'regression_command':'Run the frozen baseline command after targeted tests.'}
