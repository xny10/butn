const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
class Element {constructor(){this.isConnected=true;this.parentElement=null;}}
const body=new Element();body.scrollHeight=10000;
let visited=0;
const document={body,documentElement:{scrollHeight:10000},createTreeWalker:()=>{let i=0;return {nextNode(){visited++;return i++<18000?{textContent:'ordinary card content'}:null;}}},elementFromPoint:()=>null};
const window={scrollY:0};
const fn=vm.runInNewContext(fs.readFileSync(require('node:path').join(__dirname,'../lite/extract_meta.js'),'utf8'),{document,window,Element,Node:{TEXT_NODE:3},NodeFilter:{SHOW_TEXT:4},IntersectionObserver:class{observe(){}},MutationObserver:class{observe(){}},performance:{now:()=>0},innerHeight:800,innerWidth:1200,URL});
let result=fn();assert.equal(visited,2500);assert.equal(result.pending,1);
for(let i=0;i<8 && result.pending;i++)result=fn();
assert.equal(visited,18001);assert.equal(result.pending,0);
console.log('18,000 text nodes drained over bounded polls without truncation');
