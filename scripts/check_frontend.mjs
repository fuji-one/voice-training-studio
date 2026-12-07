// Discover checks so new test files/modules cannot silently fall out of CI.
import {readdirSync} from 'node:fs';
import {fileURLToPath} from 'node:url';
import {join} from 'node:path';
import {spawnSync} from 'node:child_process';

const root=fileURLToPath(new URL('../',import.meta.url));
const tests=readdirSync(join(root,'tests')).filter(name=>/^test_.*\.mjs$/.test(name)).sort();
const run=args=>{const result=spawnSync(process.execPath,args,{cwd:root,stdio:'inherit'});if(result.error)throw result.error;if(result.status!==0)process.exit(result.status||1)};
run(['--test','--test-isolation=none',...tests.map(name=>join('tests',name))]);
for(const name of readdirSync(join(root,'studio','static')).filter(name=>name.endsWith('.js')).sort())run(['--check',join('studio','static',name)]);
console.log(`Frontend checks passed (${tests.length} test files, all JavaScript modules).`);
