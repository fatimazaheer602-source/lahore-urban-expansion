#!/bin/bash
# prints section heights (mm) and column free space, for layout balancing
P="$(cd "$(dirname "$0")/.." && pwd)"
sed 's#</body>#<script>window.onload=()=>{const mm=v=>Math.round(v*25.4/96);let o=[];document.querySelectorAll(".col").forEach((c,i)=>{o.push("col"+(i+1)+" h="+mm(c.clientHeight)+" content="+mm(c.scrollHeight));c.querySelectorAll(":scope>.sec").forEach(s=>o.push("   "+(s.querySelector(".bar")?s.querySelector(".bar").textContent:"?")+" "+mm(s.offsetHeight)))});document.title=o.join(" | ");const d=document.createElement("pre");d.id="m";d.textContent=o.join("\\n");document.body.prepend(d)}</script></body>#' "$P/poster.html" > "$P/.measure.html"
(cd "$P" && timeout 120 google-chrome --headless=new --no-sandbox --disable-gpu --virtual-time-budget=5000 --dump-dom "file://$P/.measure.html" 2>/dev/null | sed -n '/<pre id="m">/,/<\/pre>/p' | sed 's/<[^>]*>//g')
rm -f "$P/.measure.html"
