import test from 'node:test';
import assert from 'node:assert/strict';
import {readingHintsHtml} from '../studio/static/recording-guide.js';

test('pronunciation guidance is visible and kept outside the script with escaped content',()=>{
 const E=s=>String(s).replaceAll('<','&lt;').replaceAll('>','&gt;');
 const html=readingHintsHtml(E,{category:'pronunciation',readings:[{written:'银行',spoken:'háng <script>'}]});
 assert.match(html,/<details open>/);
 assert.match(html,/不读出/);assert.match(html,/回听/);
 assert.match(html,/háng &lt;script&gt;/);assert.doesNotMatch(html,/<script>/);
 assert.doesNotMatch(html,/recording-script/);
 assert.equal(readingHintsHtml(E,{category:'common'}),'');
});
