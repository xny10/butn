const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const code = fs.readFileSync(require('node:path').join(__dirname, '../lite/load_more.js'), 'utf8');
function check(options, expected) {
  let clicks = 0;
  const getLinkAttr = name => name === 'href' ? options.href : name === 'target' ? options.linkTarget : null;
  const el = {
    innerText: options.label || 'See more', tagName: options.tag || 'BUTTON',
    disabled: options.disabled || false, parentElement: null,
    closest: selector => options.article ? {} : selector === 'a[href]' && options.href !== undefined &&
      (options.tag === 'A' || options.nestedLink) ? {getAttribute:getLinkAttr} : null,
    getAttribute: name => name === 'aria-label' ? options.ariaLabel : getLinkAttr(name),
    getBoundingClientRect: () => ({left:0, top:options.top || 850, bottom:(options.top || 850) + 60, height:60, width:options.width || 1500}),
    contains: () => false, click: () => clicks++
  };
  if (options.card) el.parentElement = {innerText:'ID Iklan: 123456', getBoundingClientRect:()=>({width:1600,height:200})};
  const document = {documentElement:{clientWidth:1600}, querySelectorAll:()=>[el], elementFromPoint:(x, y)=>options.overlay || (options.missProbe && y === 950) ? {} : el};
  document.querySelector = () => null;
  document.baseURI = options.baseURI || 'https://example.com/library';
  const panel = {isConnected:true, contains:()=>true, getBoundingClientRect:()=>({top:0,bottom:660,width:500})};
  const window = {__adradarScrollTarget:options.panel ? panel : null, location:{href:'https://example.com/library'}};
  const fn = vm.runInNewContext(code, {document, window, URL, innerHeight:1000, getComputedStyle:()=>({})});
  assert.equal(fn(), expected);
  assert.equal(clicks, expected ? 1 : 0);
}
check({}, true);
check({label:'Lihat lainnya'}, true);
check({width:90}, false);
check({article:true}, false);
check({disabled:true}, false);
check({overlay:true}, false);
check({tag:'A',href:'https://shop.example'}, false);
check({label:'Shop now'}, false);
check({label:'Lihat  selengkapnya…',top:540,width:440,panel:true,missProbe:true}, true);
check({label:'▼',ariaLabel:'See more',top:540,width:440,panel:true}, true);
check({top:660,width:440,panel:true}, false);
check({card:true}, false);
check({nestedLink:true,href:'/other'}, false);
check({tag:'A',href:''}, false);
check({tag:'A',href:'#',linkTarget:'_blank'}, false);
check({tag:'A',href:'#',baseURI:'https://example.com/other'}, false);
check({tag:'A',href:'#'}, true);
console.log('17 footer selection cases passed');
