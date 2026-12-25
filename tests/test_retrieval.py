import tempfile
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from retrieval import analyze_impact, build_index, rank_files


class RetrievalTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.repo=Path(self.temp.name)
        (self.repo/'src').mkdir(); (self.repo/'tests').mkdir()
        (self.repo/'src'/'cache.py').write_text('''class CacheFactory:\n    def choose_cache_policy(self, name):\n        return name\n''')
        (self.repo/'src'/'consumer.py').write_text('''from src.cache import CacheFactory\nfactory = CacheFactory()\n''')
        (self.repo/'src'/'unrelated.py').write_text('''def parse_csv(row):\n    return row.split(",")\n''')
        (self.repo/'tests'/'test_cache.py').write_text('''from src.cache import CacheFactory\ndef test_choose_cache_policy():\n    assert CacheFactory().choose_cache_policy("lru") == "lru"\n''')
        self.index=build_index(self.repo)

    def test_hybrid_retrieval_ranks_symbol_dependencies_and_tests(self):
        result=rank_files(self.index,'add choose_cache_policy support for cache factory')
        paths=[item['path'] for item in result['files']]
        self.assertEqual(paths[0],'src/cache.py')
        self.assertIn('tests/test_cache.py',paths)
        self.assertGreater(result['metrics']['query_tokens'],0)
        self.assertLessEqual(result['metrics']['retrieved_tokens_estimate'],6000)
        self.assertGreater(result['files'][0]['views']['symbol'],0)

    def test_error_feedback_changes_ranking_and_is_metered(self):
        plain=rank_files(self.index,'fix incorrect behavior in cache factory')
        feedback=rank_files(self.index,'fix incorrect behavior in cache factory',
                            'FAILED tests/test_cache.py::test_choose_cache_policy AssertionError')
        self.assertEqual(feedback['files'][0]['path'],'tests/test_cache.py')
        plain_test=next(item for item in plain['files'] if item['path']=='tests/test_cache.py')
        feedback_test=next(item for item in feedback['files'] if item['path']=='tests/test_cache.py')
        self.assertGreater(feedback_test['views']['error'],plain_test['views']['error'])
        self.assertGreater(feedback_test['score'],plain_test['score'])
        self.assertGreater(feedback['metrics']['feedback_tokens'],0)

    def test_impact_analysis_maps_changed_code_to_callers_and_tests(self):
        result=analyze_impact(self.index,['src/cache.py'])
        self.assertIn('src/consumer.py',result['affected_files'])
        self.assertIn('tests/test_cache.py',result['related_tests'])

    def test_dependency_view_tracks_relevant_neighbors_not_edge_existence(self):
        result=rank_files(self.index,'consumer CacheFactory')
        by_path={item['path']:item for item in result['files']}
        self.assertGreater(by_path['src/cache.py']['views']['dependency'],0)
        unrelated=rank_files(self.index,'parse csv')
        item=next(item for item in unrelated['files'] if item['path']=='src/unrelated.py')
        self.assertEqual(item['views']['dependency'],0)

    def test_camel_case_symbol_matching_and_snippet_budget(self):
        result=rank_files(self.index,'improve CacheFactory policy selection',max_tokens=450)
        first=result['files'][0]
        self.assertEqual(first['path'],'src/cache.py')
        self.assertIn('cachefactory',first['matched_symbols'])
        self.assertLessEqual(result['metrics']['retrieved_tokens_estimate'],450)

    def test_js_imports_and_transitive_impact_reach_related_tests(self):
        (self.repo/'src'/'cache.ts').write_text('''export class CacheFactory {\n  createCache() { return {}; }\n}\n''')
        (self.repo/'src'/'service.ts').write_text('''import { CacheFactory } from './cache';\nexport function makeService() { return new CacheFactory(); }\n''')
        (self.repo/'src'/'routes.ts').write_text('''import { makeService } from './service';\nexport const routes = makeService();\n''')
        (self.repo/'tests'/'cache.test.ts').write_text('''import { CacheFactory } from '../src/cache';\ntest('cache factory', () => new CacheFactory());\n''')
        index=build_index(self.repo)
        self.assertIn('src/cache.ts',index['dependencies']['src/service.ts'])
        self.assertIn('src/service.ts',index['dependencies']['src/routes.ts'])
        result=analyze_impact(index,['src/cache.ts'])
        self.assertIn('src/service.ts',result['affected_files'])
        self.assertIn('src/routes.ts',result['affected_files'])
        self.assertIn('tests/cache.test.ts',result['related_tests'])
        self.assertEqual(result['impact_chains']['src/routes.ts'],
                         ['src/cache.ts','src/service.ts','src/routes.ts'])

    def test_js_import_resolution_ignores_comments_and_string_examples(self):
        (self.repo/'src'/'real.ts').write_text('export function loadReal() { return 1; }\n')
        (self.repo/'src'/'caller.ts').write_text('''// import './ghost-line';
/*
import { Ghost } from './ghost-block';
*/
const documentation = "import('./ghost-string')";
export const load = () => import('./real');
''')
        index=build_index(self.repo)
        deps=index['dependencies']['src/caller.ts']
        self.assertEqual(deps,{'src/real.ts'})

    def test_cpp_import_resolution_ignores_block_comment_directives(self):
        (self.repo/'include').mkdir()
        (self.repo/'include'/'real.hpp').write_text('struct RealType {};\n')
        (self.repo/'include'/'ghost.hpp').write_text('struct GhostType {};\n')
        (self.repo/'src'/'consumer.cpp').write_text('''/*
#include "../include/ghost.hpp"
*/
#include "../include/real.hpp"
''')
        index=build_index(self.repo)
        self.assertEqual(index['dependencies']['src/consumer.cpp'],{'include/real.hpp'})

    def test_go_module_imports_and_filename_test_association(self):
        (self.repo/'go.mod').write_text('module example.com/store\n\ngo 1.22\n')
        (self.repo/'cache').mkdir(); (self.repo/'service').mkdir()
        (self.repo/'cache'/'cache.go').write_text('package cache\ntype CacheFactory struct{}\n')
        (self.repo/'service'/'service.go').write_text('package service\nimport "example.com/store/cache"\nvar _ = cache.CacheFactory{}\n')
        (self.repo/'cache'/'cache_test.go').write_text('package cache\nfunc TestCacheFactory() {}\n')
        index=build_index(self.repo)
        self.assertIn('cache/cache.go',index['dependencies']['service/service.go'])
        self.assertIn('cache/cache_test.go',index['tests_by_source']['cache/cache.go'])
        result=analyze_impact(index,['cache/cache.go'])
        self.assertIn('service/service.go',result['affected_files'])
        self.assertIn('cache/cache_test.go',result['related_tests'])

    def test_cpp_local_header_include_is_a_dependency(self):
        (self.repo/'include').mkdir()
        (self.repo/'include'/'cache.hpp').write_text('struct CacheFactory {};\n')
        (self.repo/'src'/'consumer.cpp').write_text('#include "../include/cache.hpp"\nCacheFactory factory;\n')
        index=build_index(self.repo)
        self.assertIn('include/cache.hpp',index['dependencies']['src/consumer.cpp'])
        result=analyze_impact(index,['include/cache.hpp'])
        self.assertIn('src/consumer.cpp',result['affected_files'])

    def test_rust_mod_and_crate_use_resolution(self):
        (self.repo/'src').mkdir(exist_ok=True)
        (self.repo/'src'/'lib.rs').write_text('pub mod cache;\n')
        (self.repo/'src'/'cache.rs').write_text('pub struct CacheFactory;\n')
        (self.repo/'src'/'service.rs').write_text('use crate::cache::CacheFactory;\npub fn make() -> CacheFactory { CacheFactory }\n')
        index=build_index(self.repo)
        self.assertIn('src/cache.rs',index['dependencies']['src/lib.rs'])
        self.assertIn('src/cache.rs',index['dependencies']['src/service.rs'])
        result=analyze_impact(index,['src/cache.rs'])
        self.assertIn('src/service.rs',result['affected_files'])

    def test_java_package_import_and_related_test_resolution(self):
        package=self.repo/'src'/'demo'; package.mkdir(parents=True)
        (package/'CacheFactory.java').write_text('package demo;\npublic class CacheFactory {}\n')
        (package/'Service.java').write_text('package demo;\nimport demo.CacheFactory;\npublic class Service { CacheFactory factory; }\n')
        test_package=self.repo/'tests'/'demo'; test_package.mkdir(parents=True)
        (test_package/'CacheFactoryTest.java').write_text('package demo;\nimport demo.CacheFactory;\npublic class CacheFactoryTest {}\n')
        index=build_index(self.repo)
        self.assertIn('src/demo/CacheFactory.java',index['dependencies']['src/demo/Service.java'])
        self.assertIn('src/demo/CacheFactory.java',index['dependencies']['tests/demo/CacheFactoryTest.java'])
        result=analyze_impact(index,['src/demo/CacheFactory.java'])
        self.assertIn('src/demo/Service.java',result['affected_files'])
        self.assertIn('tests/demo/CacheFactoryTest.java',result['related_tests'])


if __name__=='__main__': unittest.main()
