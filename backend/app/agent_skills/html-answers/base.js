(function(){
var framed=parent!==window;
function post(m){try{if(framed)parent.postMessage(m,"*")}catch(e){}}
function copy(t){try{navigator.clipboard.writeText(t).then(function(){alert("Copied: paste it as your reply to the agent.")},function(){prompt("Copy this as your reply to the agent:",t)})}catch(e){prompt("Copy this as your reply to the agent:",t)}}
window.waw={prompt:function(t){t=String(t==null?"":t).slice(0,20000);if(framed)post({waw:"prompt",text:t});else copy(t)}};
document.addEventListener("click",function(e){var a=e.target&&e.target.closest?e.target.closest("a[href]"):null;if(!a)return;
var h=a.getAttribute("href")||"";if(!h||h.charAt(0)==="#"||/^(data|blob|javascript):/i.test(h))return;
var web=/^(https?|mailto):/i.test(h);
if(!framed){if(web){a.target="_blank";a.rel="noopener noreferrer"}return}
e.preventDefault();post({waw:web?"link":"open",href:h})});
function size(){var d=document.documentElement;post({waw:"height",height:Math.ceil(Math.max(d.getBoundingClientRect().height,d.offsetHeight,document.body?document.body.scrollHeight:0))})}
// the app sizes the frame to the page ("fit"): no scroll bar of its own, which would narrow the page and change its height, again and again
addEventListener("message",function(e){var m=e.data;if(framed&&e.source===parent&&m&&m.waw==="fit")document.documentElement.style.overflowY=m.on?"hidden":""});
function tab(b){var bar=b.closest(".tabs")||b.parentNode,all=[].slice.call(bar.querySelectorAll("[data-tab]")),
names=all.map(function(x){return x.getAttribute("data-tab")}),on=b.getAttribute("data-tab");
all.forEach(function(x){x.classList.toggle("active",x===b)});
[].forEach.call(document.querySelectorAll("[data-panel]"),function(p){var n=p.getAttribute("data-panel");if(names.indexOf(n)>=0)p.hidden=n!==on})}
document.addEventListener("click",function(e){var b=e.target&&e.target.closest?e.target.closest("[data-tab]"):null;if(b)tab(b)});
var said="";
function sel(){var s=getSelection(),t=s&&!s.isCollapsed&&s.rangeCount?String(s).trim():"";
if(!t){if(said){said="";post({waw:"select",text:""})}return}
var r=s.getRangeAt(0).getBoundingClientRect();said=t;post({waw:"select",text:t.slice(0,20000),left:r.left,right:r.right,top:r.top,bottom:r.bottom})}
["mouseup","keyup","touchend"].forEach(function(n){document.addEventListener(n,function(){setTimeout(sel,10)})});
function player(p){
var parts=[].slice.call(p.querySelectorAll("[data-step]")),n=0;
parts.forEach(function(x){n=Math.max(n,parseInt(x.getAttribute("data-step"),10)||0)});if(!n||p.querySelector(".player-bar"))return;
var at=1,timer=null,ms=Math.max(200,parseInt(p.getAttribute("data-interval"),10)||1500),loop=p.hasAttribute("data-loop");
var bar=document.createElement("div");bar.className="player-bar";
bar.innerHTML='<button type="button" data-a="first" title="First step" aria-label="First step">⏮</button><button type="button" data-a="prev" title="Step back" aria-label="Step back">◀</button>'
+'<button type="button" data-a="play" title="Play" aria-label="Play">▶</button><button type="button" data-a="next" title="Step forward" aria-label="Step forward">▶❙</button>'
+'<input type="range" min="1" max="'+n+'" value="1" aria-label="Step"><span class="player-at"></span>';
p.appendChild(bar);
var range=bar.querySelector("input"),play=bar.querySelector('[data-a="play"]'),lab=bar.querySelector(".player-at");
function go(k){at=Math.max(1,Math.min(n,k));p.setAttribute("data-at",at);
parts.forEach(function(x){var s=parseInt(x.getAttribute("data-step"),10)||0;x.classList.toggle("on",s<=at);x.classList.toggle("now",s===at)});
range.value=at;lab.textContent=at+" / "+n;try{p.dispatchEvent(new CustomEvent("step",{detail:{step:at,steps:n}}))}catch(e){}}
function stop(){if(timer){clearInterval(timer);timer=null}play.textContent="▶";play.title="Play";play.setAttribute("aria-label","Play")}
function start(){stop();if(at>=n)go(1);play.textContent="⏸";play.title="Pause";play.setAttribute("aria-label","Pause");
timer=setInterval(function(){if(at<n)go(at+1);else if(loop)go(1);else stop()},ms)}
bar.addEventListener("click",function(e){var b=e.target.closest("button");if(!b)return;var a=b.getAttribute("data-a");
if(a==="play"){if(timer)stop();else start()}else{stop();go(a==="first"?1:a==="prev"?at-1:at+1)}});
range.addEventListener("input",function(){stop();go(+range.value)});
p.waw={go:go,play:start,pause:stop};go(1);
var calm=window.matchMedia&&matchMedia("(prefers-reduced-motion: reduce)").matches;
if(calm||p.hasAttribute("data-manual"))return;
if(window.IntersectionObserver){var io=new IntersectionObserver(function(es){if(es[0].isIntersecting){io.disconnect();start()}});io.observe(p)}else start()}
document.addEventListener("DOMContentLoaded",function(){
[].forEach.call(document.querySelectorAll(".tabs"),function(bar){var b=bar.querySelector("[data-tab].active")||bar.querySelector("[data-tab]");if(b)tab(b)});
[].forEach.call(document.querySelectorAll(".player"),player);
size();if(window.ResizeObserver)new ResizeObserver(size).observe(document.documentElement)});
addEventListener("load",size);
})();
