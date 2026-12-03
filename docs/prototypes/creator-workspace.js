(() => {
  "use strict";
  const media = {
    tofu: "media/tomato-tofu.jpg",
    market: "media/vegetable-market.jpg",
    desk: "media/research-desk.jpg"
  };
  const digestDate = "2026-11-30";
  const monday = "2026-11-30";
  const kitchen = {
    id: "kitchen", name: "周末家常菜", mark: "食", audience: "工作日自己下厨的两人家庭", columns: "两人晚饭、一锅菜",
    voice: "厨房手记 v2", rules: ["先交代两人份的用量，再按下锅顺序写。", "说清火候和时间，最后给可替换的食材。"],
    samples: ["下班后的十分钟番茄面", "一锅香菇鸡饭", "家常红烧豆腐的做法", "两个人的周六晚饭"],
    sources: "自己试做的菜谱", team: "个人创作",
    accounts: [
      {id:"A-021",platform:"wechat",name:"周末家常菜",auth:"connected",checked:"2026-11-30T09:12"},
      {id:"T-018",platform:"toutiao",name:"小厨房手记",auth:"connected",checked:"2026-11-30T09:12"},
      {id:"Z-031",platform:"zhihu",name:"厨房试做笔记",auth:"expired",checked:"2026-11-30T09:12"}
    ],
    records: [
      {id:"K-107",account:"T-018",title:"一锅香菇鸡饭",time:"2026-11-28T18:00",receipt:"DEMO-118",result:"已公开",metrics:[218,1064,"未到采集时间"]},
      {id:"K-106",account:"Z-031",title:"手撕豆腐怎么入味",time:"2026-11-27T19:30",receipt:"",result:"待人工核对",detail:"提交后没有收到作品 ID。请先到该账号的创作台核对，自动重投已暂停。"}
    ],
    drafts: [
      {id:"tofu",title:"两个人的番茄豆腐煲",image:"tofu",channel:"wechat",rev:2,updated:"2026-11-30T10:24",
        original:"今天做了番茄豆腐煲。两只番茄一块豆腐，两人份。番茄先炒一下，软了加半碗水。豆腐放进去五分钟，拌饭可以提早一分钟关火。",
        body:"两人份。准备两只番茄、一块豆腐，想省事的话，番茄也可以不去皮。\n\n把番茄炒软，加半碗水，再放入切块的豆腐。小火煮五分钟，想多留点汤拌饭，就提前一分钟关火。",
        suggestion:"两个人吃，用两只番茄和一块豆腐正好。番茄可以带皮，切小块，下锅炒到出汁。\n\n加半碗水，放入豆腐，小火煮五分钟。打算拿汤拌饭的话，第四分钟就关火。"},
      {id:"market",title:"周五买菜清单",image:"market",channel:"toutiao",rev:1,updated:"2026-11-29T18:07",
        original:"这周五想用一篮菜做两顿饭。买番茄、豆腐和一小把青菜。",body:"周五下班去菜市场，我的清单只有三样。两只番茄，一块豆腐，一小把青菜。\n\n第一顿煮番茄豆腐，第二天把剩下的汤和青菜拿来下面。"},
      {id:"cut",title:"豆腐的三种切法",image:"",channel:"wechat",rev:0,updated:"2026-11-28T09:41",
        original:"方块适合炖，小片适合煎，用手掰开的豆腐更容易挂住汤。",body:"方块适合炖，小片适合煎，用手掰开的豆腐更容易挂住汤。"}
    ], plans: [
      {id:"k-review",article:"tofu",account:"A-021",time:"2026-12-03T18:00",status:"pending",edition:1},
      {id:"k-scheduled",article:"market",account:"T-018",time:"2026-12-03T20:30",status:"scheduled",edition:1}
    ]
  };
  const research = {
    id:"research",name:"AI 商业本体论",mark:"研",audience:"关注技术如何改变业务决策的读者",columns:"实测、商业拆解、快讯",
    voice:"实测随笔 v1",rules:["从亲自做过的一件事写起，交代测试条件。","区分看到的结果与仍待验证的判断。"],
    samples:["给客服助手做一次盲测","把一周的报表交给模型","十条工单的分流实验"],
    sources:"本项目的科技订阅",team:"选题、研究、核验、主笔",
    accounts:[
      {id:"B-043",platform:"wechat",name:"AI 商业本体论",auth:"connected",checked:"2026-11-30T08:45"},
      {id:"Z-012",platform:"zhihu",name:"商业实测笔记",auth:"connected",checked:"2026-11-30T08:45"}
    ],
    records:[{id:"R-203",account:"Z-012",title:"十条工单的分流实验",time:"2026-11-22T09:00",receipt:"DEMO-207",result:"已公开",metrics:[0,86,"平台缺少读数"]}],
    drafts:[
      {id:"tickets",title:"一次客服工作流实测",image:"desk",channel:"wechat",rev:1,updated:"2026-11-30T09:18",
        original:"这次跑了十条旧工单。八条分对了，两条既有退款也有换货。成本现在看不出来。",
        body:"我把十条旧工单交给同一套分类提示，八条进入预期队列。剩下两条同时提到退款和换货。\n\n我的下一步是重写这条分类边界，再用另一组工单核对。十条记录还回答不了整月的人力成本问题。",
        suggestion:"十条旧工单，我用同一套提示从头跑了一次。八条进了预期队列，两条例外都同时提到了退款和换货。\n\n先把两类请求撞在一起时的判断依据写清，再用下一批工单复核。至于一整月能省几个人时，还得再测。"}
    ],plans:[{id:"r-review",article:"tickets",account:"B-043",time:"2026-12-04T09:00",status:"pending",edition:2}]
  };
  const projects = [kitchen,research];
  // The catalog describes this offline scenario. The real accounts UI resolves the installed adapter.
  const platforms = {
    wechat: {name:"微信公众号", icon:"messages", mode:"browser", method:"本机扫码", capability:"排版导出、草稿箱", note:"在本机打开公众号后台，用有管理权限的微信扫码并核对公众号。浏览器通道仅用于草稿，公开发布需另行核验权限和通道。"},
    zhihu: {name:"知乎", icon:"penline", mode:"browser", method:"本机登录", capability:"文章交付、实验性提交", note:"用目标知乎账号登录。精确送审依赖另外配置的通道和可核验的账号身份。"},
    xiaohongshu: {name:"小红书", icon:"book", mode:"manual", method:"创作台交付", capability:"图卡、笔记素材包", note:"此演示按创作台手工上传展示。正式后台装有可交互的登录适配器时，会另外显示本机登录。"},
    wechat_video: {name:"微信视频号", icon:"video", mode:"manual", method:"创作台交付", capability:"视频素材包", note:"在视频号助手扫码后手工上传。仓库另有默认关闭的视频浏览器适配器，是否可用取决于部署和真机验证。"},
    toutiao: {name:"头条号", icon:"lines", mode:"browser", method:"本机登录", capability:"图文、实验性提交", note:"在本机登录目标头条号。精确发布默认关闭，须单独配置并核验平台回执。"},
    douyin: {name:"抖音", icon:"video", mode:"setup", method:"需配置通道", capability:"视频投稿（实验性）", note:"仓库有开放平台、浏览器和外部上传工具适配器。应先核对部署选中的通道及该账号的权限。"},
    bilibili: {name:"B 站", icon:"video", mode:"setup", method:"需配置通道", capability:"投稿包、工具投稿待验证", note:"已有视频投稿打包与试运行工具。仓库记录过平台拒绝工具投稿，登录成功也需单独核验投稿结果。"},
    kuaishou: {name:"快手", icon:"video", mode:"setup", method:"需配置通道", capability:"视频投稿（实验性）", note:"根据部署配置使用开放平台或外部上传工具，开放平台路径需要相应应用权限。"},
    youtube: {name:"YouTube", icon:"video", mode:"setup", method:"终端 OAuth", capability:"视频上传（实验性）", note:"使用本机配置的上传工具和对应频道的 OAuth 凭证，首次授权须在可信终端处理。"},
    github_pages: {name:"GitHub Pages", icon:"code", mode:"setup", method:"本机仓库配置", capability:"静态博客构建与部署", note:"配置目标仓库、分支和本机 Git 身份。提交源码、站点部署与公网内容核验分别留痕。"},
    tiktok: {name:"TikTok", icon:"video", mode:"unavailable", method:"未接入", capability:"尚无发布适配器", note:"当前仓库没有为 TikTok 注册发布适配器。"},
    baijiahao: {name:"百家号", icon:"file", mode:"setup", method:"默认关闭", capability:"实验适配器待校准", note:"浏览器适配器默认关闭，选择器和真实账号投稿仍待验收。"},
    sohuhao: {name:"搜狐号", icon:"file", mode:"setup", method:"默认关闭", capability:"实验适配器待校准", note:"浏览器适配器默认关闭，选择器和真实账号投稿仍待验收。"}
  };
  const channelNames = Object.fromEntries(Object.entries(platforms).map(([key,p])=>[key,p.name]));
  const accountStates = {connected:"已连接", expired:"登录已过期", pending:"待授权", rejected:"授权未通过", registered:"仅登记", setup:"待配置"};
  const canPlanArticle = a => a?.auth==="connected" && ["wechat","zhihu","toutiao"].includes(a.platform);
  const quickChannels = ["wechat","zhihu","xiaohongshu","wechat_video"];
  const labels = {draft:"草稿",final:"已定稿",pending:"待审核",approved:"已批准",scheduled:"已排程",returned:"已退回",stale:"需重审"};
  const paths = {
    accounts:'<rect x="2.5" y="4.5" width="19" height="15" rx="2.5"/><circle cx="8.5" cy="10" r="2"/><path d="M5.5 16c0-3.5 6-3.5 6 0m3-6h3.5m-3.5 4h3.5"/>',
    layers:'<path d="m3 7 9-4.5L21 7l-9 4.5zM3 12l9 4.5 9-4.5M3 17l9 4.5 9-4.5"/>',
    receipt:'<path d="M5 3h14v18l-3-2-4 2-4-2-3 2zM8 7h8m-8 4h8m-8 4h4"/>',
    pulse:'<path d="M2 12h5l3-7 4 14 3-7h5"/>',
    video:'<rect x="2" y="5" width="14" height="14" rx="3"/><path d="m16 9 6-3v12l-6-3z"/>',
    book:'<path d="M3 5c3-.8 6-.5 9 1.8C15 4.5 18 4.2 21 5v14c-3-.8-6-.5-9 1.8-3-2.3-6-2.6-9-1.8zM12 7v13"/>',
    code:'<path d="m8 7-5 5 5 5m8-10 5 5-5 5m-3.2-14-2 18"/>',
    key:'<circle cx="8" cy="9" r="4"/><path d="m11 12 8 8h2v-3l-2-2h-2v-2l-3-3"/>',
    inbox:'<path d="m3 13 3-9h12l3 9v6H3zM3 13h5l1 3h6l1-3h5"/>',
    home:'<path d="m3 10 9-7 9 7v10a1 1 0 0 1-1 1h-5v-7H9v7H4a1 1 0 0 1-1-1z"/>',
    file:'<path d="M6 3h8l5 5v12a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1Z"/><path d="M14 3v6h5M9 13h6m-6 4h5"/>',
    calendar:'<rect x="3" y="5" width="18" height="16" rx="3"/><path d="M7 3v4m10-4v4M3 11h18"/>',
    review:'<rect x="3" y="3" width="18" height="18" rx="3"/><path d="m7.5 12 3 3 6-6"/>',
    settings:'<path d="m9.5 3-.7 2.1-2 .9-2-.4-2 3.5 1.4 1.7v2.4L2.8 15l2 3.4 2.1-.4 2 .9.6 2.1h4.9l.7-2.1 2-.9 2 .4 2-3.5-1.4-1.7v-2.4l1.4-1.7-2-3.5-2.1.4-2-.9-.6-2.1z"/><circle cx="12" cy="12" r="3"/>',
    pencil:'<path d="m15 5 4 4M4 20l4.8-1.2L20 7.5a1.7 1.7 0 0 0-3.5-3.5L5.2 15.2z"/>',
    plus:'<path d="M12 5v14M5 12h14"/>', search:'<circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 5 5"/>',
    left:'<path d="m14.5 6-6 6 6 6"/>',right:'<path d="m9.5 6 6 6-6 6"/>', arrow:'<path d="M4 12h15m-6-6 6 6-6 6"/>',
    chevrons:'<path d="m8 9 4-4 4 4m-8 6 4 4 4-4"/>', x:'<path d="m6 6 12 12M18 6 6 18"/>',
    monitor:'<rect x="3" y="4" width="18" height="13" rx="2"/><path d="M12 17v3m-4 1h8"/>',
    menu:'<path d="M3 6h18M3 12h18M3 18h18"/>', lines:'<path d="M4 5h16M4 10h10M4 15h14M4 20h8"/>',
    messages:'<path d="M15 12a6.2 6.2 0 0 1-5.7 3.3c-.7 0-1.4-.1-2-.2L4 16l.9-2.6A5.8 5.8 0 0 1 2 8.8c0-3 3-5.3 6.8-5.3 3.4 0 6.2 1.8 6.8 4.2"/><path d="M21.5 13.3c0 1.5-.8 2.9-2.2 3.8l.5 2-2.5-1c-.5.2-1.1.2-1.7.2-3.2 0-5.8-2.1-5.8-4.8s2.6-4.8 5.8-4.8 5.9 2 5.9 4.6Z"/>',
    penline:'<path d="M4 19h5l11-11-5-5L4 14v5Zm8-13 5 5M13 21h8"/>',
    voice:'<path d="M3 10v4m4-8v12m5-15v18m5-14v10m4-7v4"/>', corner:'<path d="M20 5v7H5m5-5-5 5 5 5"/>'
  };
  const ico = key => `<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths[key]||""}</svg>`;
  const $ = id => document.getElementById(id);
  const html = value => String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"})[c]);
  const nav = [
    ["home","工作台","home"],["accounts","账号管理","accounts"],["library","内容库","file"],
    ["calendar","发布日历","calendar"],["review","发布审核","review"],["records","发布记录","receipt"],
    ["tools","运营工具","layers"],["settings","项目设置","settings"]
  ];
  const fmtDate = value => `${Number(value.slice(5,7))}月${Number(value.slice(8,10))}日`;
  const fmtTime = value => `${fmtDate(value)} ${value.slice(11,16)}`;
  function shiftDate(value,days) {
    const date = new Date(value+"T12:00:00Z"); date.setUTCDate(date.getUTCDate()+days);
    return date.toISOString().slice(0,10);
  }
  function startOfWeek(value) {
    const weekday = new Date(value+"T12:00:00Z").getUTCDay();
    return shiftDate(value,-((weekday+6)%7));
  }
  function snapshot(article) {
    return {title:article.title,body:article.body,image:article.image,rev:article.rev};
  }
  for (const p of projects) for (const plan of p.plans) plan.copy=snapshot(p.drafts.find(d=>d.id===plan.article));
  research.plans[0].copy.title="十条工单里，哪一步还需要人判断";
  let project=kitchen, view="home", articleId="tofu", selectedPlan="k-review", selectedDay="2026-12-03", week=monday;
  let filter="all", accountFilter="all", editTab="body", serial=1, lastNotice=0, submitDialog=null;
  const article = () => project?.drafts.find(d=>d.id===articleId);
  const plan = () => project?.plans.find(entry=>entry.id===selectedPlan);
  const acc = accountId => project?.accounts.find(a=>a.id===accountId);
  function statusOf(draft) {
    const active=project.plans.filter(p=>p.article===draft.id && p.copy.rev===draft.rev);
    for (const status of ["pending","scheduled","approved","returned"]) if(active.some(p=>p.status===status)) return status;
    return draft.rev ? "final" : "draft";
  }
  const statusTag = (status,extra="") => `<span class="status ${status} ${extra}">${labels[status]}</span>`;
  const channelSymbol = key => `<span class="channel-symbol ${key}">${ico(platforms[key]?.icon||"file")}</span>`;
  const channel = key => key ? `<span class="channel">${channelSymbol(key)}${channelNames[key]}</span>` : '<span class="meta">未选择</span>';
  const btn=(action,label,{icon="",primary=false,cls=""}={})=>`<button type="button" class="btn ${primary?"primary":""} ${cls}" data-action="${action}">${icon?ico(icon):""}${html(label)}</button>`;
  function heading(title,subtitle="",action="") {
    return `<div class="page-heading"><div><h1>${html(title)}</h1>${subtitle?`<p class="subtitle">${html(subtitle)}</p>`:""}</div>${action}</div>`;
  }
  function announce(message) {
    $("notice").textContent=message;
    clearTimeout(lastNotice); lastNotice=setTimeout(()=>{$("notice").textContent="";},2600);
  }

  function weekPanel(full=false) {
    const end=shiftDate(week,6), weekDays=["一","二","三","四","五","六","日"];
    const month=`${Number(selectedDay.slice(0,4))}年${Number(selectedDay.slice(5,7))}月`;
    const active=project.plans.filter(p=>!["returned","stale"].includes(p.status));
    const days=weekDays.map((label,i)=>{
      const day=shiftDate(week,i), hasPlan=active.some(p=>p.time.startsWith(day));
      return `<button class="day ${hasPlan?"has-event":""}" data-day="${day}" aria-label="${fmtDate(day)}，星期${label}${hasPlan?"，有计划":""}" aria-pressed="${day===selectedDay}"><small>${label}</small><b>${Number(day.slice(-2))}</b></button>`;
    }).join("");
    const events=active.filter(p=>p.time.startsWith(selectedDay)).sort((a,b)=>a.time.localeCompare(b.time)).map(p=>{
      const target=acc(p.account);
      return `<button class="event" data-plan="${p.id}"><time>${p.time.slice(11)}</time><span class="event-body"><small>${html(channelNames[target.platform])}</small><strong>${html(p.copy.title)}</strong></span>${statusTag(p.status)}</button>`;
    }).join("");
    return `<section class="panel calendar-card ${full?"full-calendar":""}"><div class="panel-heading"><h2>${full?`${fmtDate(week)}至${fmtDate(end)}`:"发布日历"}</h2><div class="calendar-controls"><button class="icon-button" data-action="week-prev" aria-label="上一周">${ico("left")}</button><span>${month}</span><button class="icon-button" data-action="week-next" aria-label="下一周">${ico("right")}</button></div></div>
    <div class="week-strip">${days}</div><div class="agenda">${events||'<p class="empty">这一天没有发布计划。</p>'}</div></section>`;
  }
  function thumb(key) {
    return media[key]?`<img class="thumb" alt="" src="${media[key]}">`:`<span class="thumb placeholder">${ico("file")}</span>`;
  }
  function table(drafts) {
    if(!drafts.length) return '<p class="empty">当前没有符合条件的稿件。</p>';
    return `<div class="table-wrap"><table aria-label="项目稿件"><thead><tr><th scope="col">稿件</th><th scope="col">状态</th><th scope="col">平台</th><th scope="col">最近更新</th></tr></thead><tbody>${drafts.map(d=>`<tr><td><button class="article-link" data-article="${d.id}">${thumb(d.image)}<span>${html(d.title)}</span></button></td><td>${statusTag(statusOf(d))}</td><td>${channel(d.channel)}</td><td>${fmtTime(d.updated)}</td></tr>`).join("")}</tbody></table></div>`;
  }
  function home() {
    const featured=project.drafts[0];
    const feature=featured?`<section class="cover ${featured.image?"has-photo":""}">${featured.image?`<img class="cover-photo" src="${media[featured.image]}" alt="">`:""}<div class="cover-copy"><span class="cover-caption">${ico("pencil")}继续创作</span><h2>${html(featured.title)}</h2><button class="btn" data-article="${featured.id}">打开稿件 ${ico("arrow")}</button></div></section>`
      :`<section class="cover"><div class="cover-copy"><h2>写下第一篇稿</h2>${btn("new-draft","新建稿件",{icon:"plus"})}</div></section>`;
    const accountShortcut=`<button class="btn" data-view="accounts">${ico("accounts")}账号管理</button>`;
    const actions=`<div class="actions">${accountShortcut}${featured?btn("new-draft","新建稿件",{icon:"plus",primary:true}):""}</div>`;
    return `${heading("工作台",fmtDate(digestDate)+" · 星期一",actions)}<div class="featured-grid">${feature}${weekPanel()}</div>
    <section class="panel recent-panel"><div class="panel-heading"><h2>最近稿件</h2><button class="link-button" data-view="library">查看全部 ${ico("right")}</button></div>${table(project.drafts.slice(0,4))}</section>`;
  }
  function library() {
    const states=[["all","全部"],["draft","草稿"],["final","已定稿"],["pending","待审核"],["scheduled","已排程"]];
    const hits=project.drafts.filter(d=>filter==="all"||statusOf(d)===filter);
    return `${heading("内容库",project.name+" · "+project.drafts.length+" 篇稿件",btn("new-draft","新建稿件",{icon:"plus",primary:true}))}<section class="panel"><div class="filters">${states.map(([key,name])=>`<button class="tab" data-filter="${key}" aria-pressed="${filter===key}">${name}</button>`).join("")}</div>${table(hits)}</section>`;
  }
  function editing() {
    const d=article(),working=d.working||d;
    const original=`<h3 class="small-heading">保留的原稿</h3><div class="compare-block">${html(d.original)}</div>`;
    const suggestion=`<h3 class="small-heading">文风建议稿</h3><div class="compare-block suggestion">${html(d.suggestion||working.body)}</div>${d.suggestion?`<div class="actions spaced">${btn("adopt","采用建议，继续编辑",{icon:"pencil"})}</div>`:""}`;
    const tabs=[["body","正文"],["compare","对照原稿"]];
    return `${heading("稿件编辑",project.name+" · "+(d.rev?"母稿 v"+d.rev:"原稿"),btn("save-final","保存定稿",{primary:true}))}
    <div class="editing-grid"><section class="panel"><div class="editor-tabs">${tabs.map(([key,name])=>`<button class="tab" data-edit-tab="${key}" aria-pressed="${editTab===key}">${name}</button>`).join("")}</div><div class="paper-pad">
    ${editTab==="body"?`<input class="text-title" aria-label="稿件标题" id="edit-title" value="${html(working.title)}" maxlength="150" placeholder="填写稿件标题">${d.image?`<img class="article-banner" src="${media[d.image]}" alt="当前稿件封面">`:""}<textarea class="body-input" id="edit-body" aria-label="稿件正文" placeholder="从第一段开始写">${html(working.body)}</textarea>`
      :`<h2>${html(working.title)}</h2>${original}${editTab==="suggest"?suggestion:`<h3 class="small-heading">当前版本</h3><div class="compare-block suggestion">${html(working.body)}</div>`}`}
    </div></section>
    <aside class="panel inspector"><h2>项目文风</h2><div class="voice-name">${ico("voice")}${html(project.voice||"尚未设置")}</div>
    ${project.samples.length?`<h3>${project.samples.length} 篇代表作</h3><ul class="sample-list">${project.samples.map(s=>`<li>${html(s)}</li>`).join("")}</ul>`:""}
    <div class="divider"></div><h3>编辑规则</h3>${project.rules.length?`<ul class="rules">${project.rules.map(s=>`<li>${html(s)}</li>`).join("")}</ul>`:'<p class="meta">可在项目设置中添加。</p>'}
    <div class="stack spaced">${d.suggestion?btn("suggest","预览润色建议",{icon:"pencil"}):""}${btn("plan","按定稿送审",{icon:"review"})}</div>
    </aside></div>`;
  }
  function review() {
    const p=plan();
    if(!p) return `${heading("发布审核",project.name)}<div class="panel empty">当前项目没有发布计划。保存定稿后，可以从稿件编辑页选择账号并送审。</div>`;
    const target=acc(p.account),copy=p.copy;
    const approvalControl=canPlanArticle(target)?btn("approve","模拟批准",{primary:true,icon:"review"}):btn("manage-project-accounts","处理账号授权",{icon:"accounts"});
    const picker=project.plans.length>1?`<select id="plan-select" class="select-control" aria-label="选择审核计划">${project.plans.map(entry=>`<option value="${entry.id}" ${entry===p?"selected":""}>${html(entry.copy.title)} · ${labels[entry.status]}</option>`).join("")}</select>`:"";
    return `${heading("发布审核",project.name,picker)}<div class="editing-grid">
    <section class="panel paper-pad review-paper"><span class="meta">${html(channelNames[target.platform])}预览</span><h2>${html(copy.title)}</h2>
    <div class="meta">${html(target.name)} · ${html(accountRef(target))}</div>${copy.image?`<img class="article-banner" src="${media[copy.image]}" alt="本次获审稿件封面">`:""}<div class="body-copy">${html(copy.body)}</div></section>
    <aside class="panel inspector"><div class="account-bar">${channelSymbol(target.platform)}<div><strong>${html(target.name)}</strong><small>${channelNames[target.platform]} · 演示号 ${html(accountRef(target))}</small></div></div><div class="divider"></div>
    ${statusTag(p.status,"review-status")}<dl class="facts"><dt>创作项目</dt><dd>${html(project.name)}</dd><dt>计划时间</dt><dd>${fmtTime(p.time)}（北京时间）</dd>
    <dt>稿件版本</dt><dd>母稿 v${copy.rev} · 平台稿 v${p.edition}</dd><dt>提交方式</dt><dd>${target.platform==="wechat"?"写入公众号草稿箱":"提交平台文章"}（模拟）</dd></dl>
    ${p.status==="pending"?`<div class="actions">${approvalControl}${btn("return","退回")}</div>`:`<p class="meta">${html(p.reason || ({approved:"已由模拟审核人批准，等待排程。",scheduled:"已加入此项目的演示排程。",stale:"母稿已修改，请从新定稿重新送审。",returned:"稿件已退回修改。"}[p.status]))}</p>`}</aside></div>`;
  }
  const accountRef = a => a.handle || a.id;
  function formalPage(route,label) {
    return document.body.hasAttribute("data-inline")
      ? `<span class="formal-location">${html(label)}</span>`
      : `<a class="formal-link" href="http://127.0.0.1:8000/admin/#/${route}" target="_blank" rel="noopener noreferrer">${html(label)} ↗</a>`;
  }
  function platformChoice(key, compact=false) {
    const p=platforms[key];
    return `<button type="button" class="platform-choice${compact?" compact":""}" data-platform="${key}">${channelSymbol(key)}<span><strong>${p.name}</strong><small>${p.method}</small></span>${ico("right")}</button>`;
  }
  function accounts() {
    const list=project.accounts;
    const attention=list.filter(a=>!["connected","registered"].includes(a.auth));
    const visible=accountFilter==="attention"?attention:list;
    const rows=visible.map(a=>{
      const p=platforms[a.platform];
      const action=p.mode==="browser"?(a.auth==="connected"||a.auth==="expired"?"重新授权":"去授权"):(p.mode==="manual"?"交付说明":"配置说明");
      return `<li class="account-item"><div class="account-identity">${channelSymbol(a.platform)}<div><strong>${html(a.name)}</strong><small>${p.name} · <bdi>${html(accountRef(a))}</bdi></small></div></div>
        <div class="account-details"><span class="auth-state ${a.auth}">${accountStates[a.auth]}</span><small>${a.checked?`上次检查 ${fmtTime(a.checked)}`:p.method}</small></div>
        <div class="account-capability"><small>当前通道</small><span>${p.capability}</span></div>
        <button class="link-button" data-manage-account="${a.id}" aria-label="${action} · ${html(a.name)}">${action}</button></li>`;
    }).join("");
    const empty=list.length?"当前项目没有需要处理的账号。":"这个项目还没有平台账号。可以先写稿，也可以现在连接第一个账号。";
    return `${heading("账号管理",project.name+" · 平台授权与账号状态",btn("connect-account","连接平台账号",{icon:"plus",primary:true}))}
      <div class="accounts-grid"><section class="panel account-panel"><div class="panel-heading"><h2>项目账号</h2>${list.length?btn("check-accounts","检查账号状态",{icon:"pulse"}):""}</div>
      <div class="filters account-filters"><button class="tab" data-account-filter="all" aria-pressed="${accountFilter==="all"}">全部 ${list.length}</button><button class="tab" data-account-filter="attention" aria-pressed="${accountFilter==="attention"}">需处理 ${attention.length}</button></div>
      ${rows?`<ul class="account-list">${rows}</ul>`:`<div class="account-empty">${ico("accounts")}<p>${empty}</p>${list.length?"":btn("connect-account","连接第一个账号",{icon:"plus"})}</div>`}
      <p class="panel-footnote">${ico("monitor")}示例账号 · 在原型中可演练授权和检查</p></section>
      <aside class="panel channel-panel"><div class="panel-heading"><h2>平台授权入口</h2></div><div class="quick-platforms">${quickChannels.map(k=>platformChoice(k,true)).join("")}</div>
      <button class="all-platforms" data-action="connect-account">查看全部 ${Object.keys(platforms).length} 个平台 ${ico("arrow")}</button></aside></div>
      <div class="formal-note">${ico("key")}<div><strong>要登录真实账号？</strong><p>启动本机后台，进入「账号 → 平台授权入口」。支持本机登录的通道会打开平台窗口。</p></div>${formalPage("accounts","正式后台 · 账号")}</div>`;
  }

  function choosePlatform() {
    modal("连接平台账号",`<p class="dialog-intro">选择要添加到「${html(project.name)}」的平台。</p><div class="platform-grid">${Object.keys(platforms).map(k=>platformChoice(k)).join("")}</div>`,null);
  }
  function registerPlatform(key) {
    const p=platforms[key];
    if(!p) return;
    const info=`<div class="connect-context">${channelSymbol(key)}<div><strong>${p.name}</strong><small>${html(project.name)} · ${p.method}</small></div></div><p class="connect-note">${html(p.note)}</p>`;
    if(p.mode==="unavailable") {
      modal(p.name+" · 未接入",`${info}<button type="button" class="btn spaced" data-action="connect-account">返回平台列表</button>`,null);
      return;
    }
    const browser=p.mode==="browser";
    modal("连接"+p.name,`${info}<label class="field">账号昵称<input name="nickname" maxlength="60" required placeholder="例如 周末家常菜 · 二号"></label>
      <label class="field">平台账号标识<input name="handle" maxlength="88" required placeholder="填写示例账号 ID 或唯一账号名" autocomplete="off"></label>
      <p class="meta">${browser?"登记后可演示授权结果。":"本步只登记账号，"+(p.mode==="manual"?"后续在创作台手工交付。":"本机还需单独配置通道。")}</p><p class="field-error" role="alert" id="account-error"></p>
      <div class="actions dialog-actions"><button type="button" class="btn" data-action="connect-account">返回选平台</button><button class="btn primary" type="submit">${browser?"登记并继续":"登记示例账号"}</button></div>`,values=>{
      const name=values.get("nickname").trim(), handle=values.get("handle").trim();
      if(!name||!handle) { $("account-error").textContent="请填写昵称和平台账号标识。";return; }
      const matches=a=>a.platform===key&&accountRef(a).toLowerCase()===handle.toLowerCase();
      if(projects.some(pr=>pr.accounts.some(matches))) { $("account-error").textContent="此平台标识已登记。请在所属项目管理已有账号。";return; }
      const a={id:"demo-account-"+serial++,name,handle,platform:key,auth:browser?"pending":(p.mode==="manual"?"registered":"setup")};
      project.accounts.push(a);accountFilter="all";go("accounts");
      if(browser) manageAccount(a.id);
      else { $("dialog").close();announce("已登记到当前项目"); }
    });
  }
  function manageAccount(id) {
    const a=acc(id); if(!a) return;
    const p=platforms[a.platform];
    const info=`<div class="connect-context">${channelSymbol(a.platform)}<div><strong>${html(a.name)}</strong><small>${p.name} · ${html(accountRef(a))}</small></div></div><dl class="facts"><dt>所属项目</dt><dd>${html(project.name)}</dd><dt>连接方式</dt><dd>${p.method}</dd></dl>`;
    if(p.mode!=="browser") {
      modal(p.mode==="manual"?"创作台交付说明":"本机配置说明",`${info}<p class="connect-note">${html(p.note)}</p><div class="actions dialog-actions"><button type="button" class="btn" data-action="close-dialog">关闭</button></div>`,null);
      return;
    }
    modal("模拟平台授权",`${info}<p class="connect-note">${html(p.note)}</p><label class="field">演练授权结果<select name="outcome"><option value="connected">身份核对成功</option><option value="rejected">平台未通过验证</option></select></label>
      <p class="meta">仅更新此示例账号。真实扫码请在本机后台完成。</p>${footer("确认演示结果")}`,values=>{
      a.auth=values.get("outcome")==="connected"?"connected":"rejected";a.checked=localTimestamp();
      $("dialog").close();render();announce(a.auth==="connected"?"示例账号已连接":"验证未通过，账号仍需处理");
    });
  }
  function checkAccounts() {
    const list=project.accounts, now=localTimestamp();
    const checked=list.filter(a=>["connected","expired","rejected"].includes(a.auth));
    checked.forEach(a=>{a.checked=now;}); render();
    const healthy=checked.filter(a=>a.auth==="connected").length;
    modal("账号状态检查",`<p class="dialog-intro">本次模拟只检查「${html(project.name)}」的账号。</p>
      <dl class="facts"><dt>连接正常</dt><dd>${healthy}</dd><dt>需要重新授权</dt><dd>${checked.length-healthy}</dd><dt>尚无可检验会话</dt><dd>${list.length-checked.length}</dd></dl>
      <div class="actions dialog-actions"><button type="button" class="btn primary" data-action="close-dialog">完成</button></div>`,null);
  }

  function records() {
    const entries=project.records||[];
    const rows=entries.map(r=>{
      const a=acc(r.account);
      return `<button type="button" class="record-item" data-record="${r.id}"><div>${channelSymbol(a.platform)}<span><strong>${html(r.title)}</strong><small>${html(a.name)} · ${fmtTime(r.time)}</small></span></div><span class="auth-state ${r.receipt?"connected":"expired"}">${r.result}</span>${ico("right")}</button>`;
    }).join("");
    return `${heading("发布记录",project.name+" · 平台回执和指标")}<section class="panel"><div class="panel-heading"><h2>发布结果</h2><span class="meta">${entries.length} 条演示记录</span></div>${rows?`<div class="record-list">${rows}</div>`:'<p class="empty">当前项目还没有提交记录。</p>'}</section>`;
  }
  function openRecord(id) {
    const r=project.records?.find(record=>record.id===id);
    if(!r) return;
    const a=acc(r.account);
    const windows=["1 小时","24 小时","7 天"];
    modal("核对与复盘",`<div class="record-title">${html(r.title)}</div><dl class="facts"><dt>平台账号</dt><dd>${channelNames[a.platform]} · ${html(a.name)} · ${html(accountRef(a))}</dd><dt>提交时间</dt><dd>${fmtTime(r.time)}</dd><dt>结果</dt><dd>${r.result}</dd><dt>演示作品 ID</dt><dd>${r.receipt||"未取得"}</dd></dl>
      ${r.receipt?`<h3 class="small-heading">阅读量</h3><dl class="metric-grid">${windows.map((w,i)=>`<div><dt>${w}</dt><dd>${r.metrics[i]}</dd></div>`).join("")}</dl>`:`<p class="connect-note">${r.detail}</p>`}`,null);
  }
  const toolGroups = [
    {title:"选题与内容制作", items:[
      {name:"专题、订阅与选题",entry:"现有页面",route:"news",label:"科技热点",extraRoute:"topics",extraLabel:"专题",text:"现有专题页管理专题与归属，科技热点页抓取订阅源、查看选题和稿包。订阅维护也有 news 命令。各项目自定义源和规则待接。"},
      {name:"文风、历史文章与素材",entry:"现有页面",route:"articles",label:"文章",text:"正式后台的文章列表和详情可导入、补录历史全文，维护代表作、个人文风与配图，生成知乎和头条文章版本。新版编辑页可先演练对照、采纳和手改定稿。"},
      {name:"编辑路线与团队交接",entry:"现有专用页",route:"line",label:"内容路线",extraRoute:"team",extraLabel:"AI 商业本体论",text:"正式后台有内容路线版本、路线审核、Orca 研究交接和 GitHub 快照。按创作项目选择模板、团队和仓库属于通用化需求。"},
      {name:"视频、短剧与播客",entry:"文章页 / Python",route:"articles",label:"文章",text:"讲解视频和素材包在文章详情。FunClip 切片、可灵短剧、ListenHub 播客等通过可选适配器和 Python 流水线运行，可选视频引擎以及 FFmpeg 投稿包另有工具，统一制作页待接。"},
      {name:"静态博客与 GitHub Pages",entry:"账号页 / Python",route:"accounts",label:"账号",text:"账号页显示现有 GitHub 运营绑定。Hexo 博客构建、提交和 Pages 部署核验使用独立发布通道，需先配置目标仓库。"}
    ]},
    {title:"发布与日常运营", items:[
      {name:"账号、分发策略与限流",entry:"页面 / 后端",route:"accounts",label:"账号",text:"正式后台可按专题查看账号，登记或登录、检查健康并查看日配额。分发预览与账号批量导入有接口。限流、内容查重与账号操作锁由后端执行。"},
      {name:"排程、发布回执与异常核对",entry:"现有页面",route:"jobs",label:"任务",text:"任务页查看执行、尝试次数和平台链接，在「核对与复盘」看证据或补录人工观察。结果未知时先人工核对。"},
      {name:"指标、对比与运营报告",entry:"任务页 / CLI",route:"jobs",label:"任务",text:"按作品查看 1 小时、24 小时、7 天指标。任务页可核对同口径的比较数据，运营日报、周报通过 report 命令生成。"},
      {name:"Agent 接口与审批权限",entry:"接口 / CLI / MCP",text:"Python、HTTP、ai-ops agent 和本机 ai-ops-mcp 可暂存、提请审批、排程和复盘。最终批准需要独立审核人。"},
      {name:"发布适配器、通知与运行诊断",entry:"CLI / 后台",text:"适配器注册、受控备用通道、worker 恢复与通知由后端处理。ai-ops doctor、ai-ops plugins 查看环境与插件，scripts 下有扫码、探测和试运行工具。"}
    ]}
  ];
  function operations() {
    const panels=toolGroups.map(group=>`<section class="panel tool-panel"><div class="panel-heading"><h2>${group.title}</h2></div>${group.items.map(t=>`<details class="tool-item"><summary><strong>${t.name}</strong><span class="tool-entry">${t.entry}</span>${ico("right")}</summary><div class="tool-description"><p>${t.text}</p>${t.route?`<div class="tool-links">${formalPage(t.route,"正式后台 · "+t.label)}${t.extraRoute?formalPage(t.extraRoute,"正式后台 · "+t.extraLabel):""}</div>`:""}</div></details>`).join("")}</section>`).join("");
    return `${heading("运营工具","展开功能可查看现有入口和接入进度")}<div class="tools-grid">${panels}</div><p class="tool-scope">正式后台沿用自身的专题筛选。此目录不把演示项目带入真实数据。</p>`;
  }
  function settings() {
    return `${heading("项目设置",project.name)}<div class="editing-grid"><form class="panel inspector" id="settings-form"><h2>内容设置</h2>
    <label class="field">项目名称<input name="name" required maxlength="50" value="${html(project.name)}"></label>
    <label class="field">目标读者<input name="audience" value="${html(project.audience)}"></label>
    <label class="field">栏目<input name="columns" value="${html(project.columns)}"></label>
    <label class="field">文风名称<input name="voice" value="${html(project.voice)}"></label>
    <label class="field">编辑规则<textarea name="rules">${html(project.rules.join("\n"))}</textarea></label><button class="btn primary">保存项目设置</button></form>
    <aside class="panel inspector"><div class="account-settings-head"><h2>项目账号</h2><button class="link-button" data-view="accounts">管理账号 ${ico("right")}</button></div>${project.accounts.length?project.accounts.map(a=>`<div class="account-bar spaced">${channelSymbol(a.platform)}<div><strong>${html(a.name)}</strong><small>${channelNames[a.platform]} · ${html(accountRef(a))}</small></div></div>`).join(""):'<p class="meta spaced">此项目暂未连接账号。可以先保存原稿。</p>'}
    <div class="divider"></div><dl class="facts"><dt>选题来源</dt><dd>${html(project.sources)}</dd><dt>协作方式</dt><dd>${html(project.team)}</dd></dl></aside></div>`;
  }
  function overview() {
    return heading("全部项目","选择一个项目查看稿件和发布安排",btn("new-project","新建项目",{icon:"plus",primary:true}))+`<section class="panel inspector">${projects.map(p=>`<button class="project-row" data-project="${p.id}"><span><strong>${html(p.name)}</strong><small>${p.drafts.length} 篇稿件 · ${p.accounts.length} 个账号</small></span>${ico("right")}</button>`).join("")}</section>`;
  }

  function render() {
    const projectLabel=project?.name||"全部项目";
    $("project-select").innerHTML=`<option value="all">全部项目</option>${projects.map(p=>`<option value="${p.id}">${html(p.name)}</option>`).join("")}<option value="create">＋ 新建项目</option>`;
    $("project-select").value=project?.id||"all";
    $("project-monogram").textContent=project?.mark||"全";
    $("project-monogram").className="monogram "+(project?.id||"blank");
    $("project-name").textContent=projectLabel; $("crumb-project").textContent=projectLabel;
    const active=view==="editor"?"library":view;
    const name=view==="editor"?"稿件编辑":(nav.find(item=>item[0]===view)?.[1]||"");
    $("crumb-page").textContent=project&&view!=="home"?" / "+name:"";
    $("navigation").innerHTML=nav.map(([key,label,icon])=>{
      const n=project?.plans.filter(p=>p.status==="pending").length||0;
      return `<button class="nav-item" data-view="${key}" ${!project?"disabled":""} ${project&&key===active?'aria-current="page"':""}>${ico(icon)}<span>${label}</span>${key==="review"&&n?`<span class="count">${n}</span>`:""}</button>`;
    }).join("");
    $("search-open").disabled=!project;
    const pages={home,accounts,library,editor:editing,review,records,tools:operations,settings,calendar:()=>heading("发布日历",project.name,btn("reset-week","回到本周",{icon:"calendar"}))+weekPanel(true)};
    $("main").innerHTML=project?pages[view]():overview();
    document.title=project?`${name} · ${project.name} · 创作工作台`:"全部项目 · 创作工作台";
  }
  function drawer(open) {
    $("sidebar").classList.toggle("open",open);
    $("nav-shade").hidden=!open;
    $("mobile-menu").setAttribute("aria-expanded",String(open));
  }
  function go(next) {
    view=next;
    if(!document.body.hasAttribute("data-inline") && location.hash.slice(1)!==next) location.hash=next;
    drawer(false); render();
    window.scrollTo(0,0);
  }
  function chooseProject(id) {
    const nextView=["accounts","records","tools","settings"].includes(view)?view:"home";
    project=projects.find(p=>p.id===id);
    articleId=project?.drafts[0]?.id;
    const entry=project?.plans.find(p=>p.status==="pending")||project?.plans[0];
    selectedPlan=entry?.id; selectedDay=entry?.time.slice(0,10)||digestDate;
    week=startOfWeek(selectedDay); filter="all"; accountFilter="all"; editTab="body"; go(project?nextView:"home");
  }
  function openArticle(id) {
    if (!project?.drafts.some(d=>d.id===id)) return;
    articleId=id; editTab="body"; go("editor");
  }
  function openPlan(id) {
    if (!project?.plans.some(p=>p.id===id)) return;
    selectedPlan=id; go("review");
  }
  function modal(title,content,handler) {
    submitDialog=handler;
    $("dialog-title").textContent=title;
    $("dialog-content").innerHTML=content;
    if(!$("dialog").open) $("dialog").showModal();
    $("dialog").scrollTop=0;
    $("dialog-content").querySelector("input,textarea,select,button")?.focus({preventScroll:true});
  }
  const footer=label=>`<div class="actions dialog-actions"><button type="button" class="btn" data-action="close-dialog">取消</button><button class="btn primary" type="submit">${label}</button></div>`;
  function newProject() {
    modal("新建创作项目",`<label class="field">项目名称<input name="name" maxlength="50" required placeholder="例如 我的旅行笔记"></label>${footer("从空白创建")}`,values=>{
      const name=values.get("name").trim();
      if (!name) { announce("请填写项目名称"); return; }
      const p={id:"own-"+serial++,name,mark:Array.from(name)[0],audience:"",columns:"",voice:"",rules:[],samples:[],sources:"手动选题",team:"个人创作",accounts:[],drafts:[],plans:[]};
      projects.push(p); $("dialog").close(); chooseProject(p.id);
    });
  }
  function localTimestamp() {
    const now=new Date(),pad=n=>String(n).padStart(2,"0");
    return `${now.getFullYear()}-${pad(now.getMonth()+1)}-${pad(now.getDate())}T${pad(now.getHours())}:${pad(now.getMinutes())}`;
  }
  function newDraft() {
    modal("新建稿件",`<p class="meta">${html(project.name)}</p><label class="field">稿件标题<input name="title" maxlength="150" required></label><label class="field">原稿正文<textarea name="body" required></textarea></label>${footer("保存原稿")}`,values=>{
      const title=values.get("title").trim(),body=values.get("body").trim();
      if (!title||!body) { announce("请填写标题和正文"); return; }
      const item={id:"draft-"+serial++,title,body,original:body,rev:0,image:"",channel:"",updated:localTimestamp()};
      project.drafts.unshift(item); $("dialog").close(); openArticle(item.id); announce("已保存到当前项目");
    });
  }
  function saveFinal() {
    const d=article(),working=d.working||d,title=working.title.trim(),body=working.body.trim();
    if (!title||!body) { announce("请补全稿件标题和正文"); return; }
    const changed=d.title!==title||d.body!==body;
    if (changed||!d.rev) {
      d.title=title; d.body=body; d.rev+=1; d.updated=localTimestamp();
      for(const p of project.plans) if(p.article===d.id&&["pending","approved","scheduled"].includes(p.status)) p.status="stale";
      project.drafts=[d,...project.drafts.filter(item=>item!==d)];
    }
    delete d.working; editTab="body"; render(); announce(`已保存母稿 v${d.rev}`);
  }
  function selectTargets() {
    const d=article();
    if (!d.rev||d.working&&(d.working.body!==d.body||d.working.title!==d.title)) { announce("请先保存当前定稿"); return; }
    if (!project.accounts.some(canPlanArticle)) {
      modal("当前没有可送审的文章账号",`<p class="dialog-intro">定稿已保留。请先在本项目连接公众号、知乎或头条号，或为已有账号重新授权。</p><div class="actions dialog-actions">${btn("manage-project-accounts","去账号管理",{primary:true,icon:"accounts"})}</div>`,null);
      return;
    }
    modal("按定稿送审",`<p class="meta">${html(project.name)} · ${html(d.title)} · v${d.rev}</p>
    <label class="field">发布账号<select name="account" required><option value="">选择具体账号</option>${project.accounts.map(a=>`<option value="${a.id}" ${canPlanArticle(a)?"":"disabled"}>${channelNames[a.platform]} · ${html(a.name)} · ${html(accountRef(a))}${canPlanArticle(a)?"":"（"+accountStates[a.auth]+"）"}</option>`).join("")}</select></label>
    <label class="field">计划时间（北京时间）<input type="datetime-local" name="time" required value="${selectedDay}T18:00"></label>${footer("创建演示审核计划")}`,values=>{
      const target=acc(values.get("account")),time=values.get("time");
      if (!canPlanArticle(target)||!time) return;
      const prior=project.plans.find(p=>p.article===d.id&&p.account===target.id&&p.copy.rev===d.rev&&p.time===time&&["pending","approved","scheduled"].includes(p.status));
      if(prior) { $("dialog").close(); openPlan(prior.id); announce("已打开相同计划"); return; }
      const related=project.plans.filter(p=>p.article===d.id&&p.account===target.id);
      for(const p of related) if(["pending","approved","scheduled"].includes(p.status)) p.status="stale";
      const next={id:"plan-"+serial++,article:d.id,account:target.id,time,status:"pending",edition:Math.max(0,...related.map(p=>p.edition))+1,copy:snapshot(d)};
      d.channel=target.platform; project.plans.unshift(next);
      selectedDay=time.slice(0,10); week=startOfWeek(selectedDay);
      $("dialog").close(); openPlan(next.id);
    });
  }
  function decide(approved) {
    const p=plan(); if (!p||p.status!=="pending") return;
    if (approved && !canPlanArticle(acc(p.account))) { go("accounts");return; }
    if (approved) { p.status="approved"; render(); announce("已模拟批准，等待排程"); return; }
    modal("退回修改",`<label class="field">退回原因<textarea name="reason" required placeholder="说明应修改的内容"></textarea></label>${footer("确认退回")}`,values=>{
      const reason=values.get("reason").trim(); if(!reason) { announce("请填写退回原因"); return; }
      p.status="returned";p.reason=reason; $("dialog").close(); render();
    });
  }
  function searchResults(term) {
    const query=term.toLocaleLowerCase().trim();
    const hits=project.drafts.filter(d=>(d.title+" "+d.body).toLocaleLowerCase().includes(query));
    $("results").innerHTML=hits.map(d=>`<button class="result" type="button" data-article="${d.id}"><span><strong>${html(d.title)}</strong><small>${html(project.name)} · ${labels[statusOf(d)]}</small></span>${ico("corner")}</button>`).join("")||'<p class="empty">这个项目里没有匹配的稿件。</p>';
  }
  function search() {
    if (!project||$("dialog").open) return;
    modal("搜索稿件",`<label class="field">搜索当前项目<input id="search-input" type="search" placeholder="输入稿件标题或正文"></label><div id="results"></div>`,null);
    searchResults("");
  }
  function runAction(key) {
    switch (key) {
      case "connect-account": choosePlatform(); break;
      case "check-accounts": checkAccounts(); break;
      case "manage-project-accounts": if($("dialog").open) $("dialog").close();go("accounts");break;
      case "new-project": newProject(); break;
      case "new-draft": newDraft(); break;
      case "close-dialog": $("dialog").close(); break;
      case "save-final": saveFinal(); break;
      case "suggest": editTab="suggest"; render(); break;
      case "adopt": {
        const d=article(); if(!d?.suggestion) return;
        d.working={title:(d.working||d).title,body:d.suggestion}; editTab="body";render();announce("已采用示例建议，可继续编辑");break;
      }
      case "plan": selectTargets(); break;
      case "approve": decide(true); break;
      case "return": decide(false); break;
      case "week-prev": case "week-next": {
        const offset=key==="week-prev"?-7:7;week=shiftDate(week,offset);selectedDay=shiftDate(selectedDay,offset);render();break;
      }
      case "reset-week": week=monday;selectedDay=digestDate;render();break;
    }
  }
  document.addEventListener("click",event=>{
    const button=event.target.closest("button");
    if (!button||button.disabled) return;
    if(document.body.hasAttribute("data-inline") && button.form && button.type==="submit") {
      event.preventDefault();
      if(button.form.reportValidity()) saveLocalForm(button.form);
      return;
    }
    const ds=button.dataset;
    if(ds.view) go(ds.view);
    else if(ds.platform) registerPlatform(ds.platform);
    else if(ds.manageAccount) manageAccount(ds.manageAccount);
    else if(ds.accountFilter) {accountFilter=ds.accountFilter;render();}
    else if(ds.record) openRecord(ds.record);
    else if(ds.article) { if($("dialog").open) $("dialog").close();openArticle(ds.article); }
    else if(ds.plan) openPlan(ds.plan);
    else if(ds.project) chooseProject(ds.project);
    else if(ds.day) { selectedDay=ds.day;render(); }
    else if(ds.filter) { filter=ds.filter;render(); }
    else if(ds.editTab) { editTab=ds.editTab;render(); }
    else if(ds.action) runAction(ds.action);
  });
  document.addEventListener("input",event=>{
    if(event.target.id==="search-input") searchResults(event.target.value);
    if(event.target.id==="edit-title"||event.target.id==="edit-body") {
      const d=article(); d.working={title:$("edit-title").value,body:$("edit-body").value};
    }
  });
  document.addEventListener("change",event=>{
    if(event.target.id==="plan-select") openPlan(event.target.value);
    if(event.target.id==="project-select") {
      const id=event.target.value;
      if(id==="create") { event.target.value=project?.id||"all"; drawer(false);newProject(); } else chooseProject(id);
    }
  });
  function saveLocalForm(form) {
    const fields=new FormData(form);
    if(form.id==="dialog-form") { if(submitDialog) submitDialog(fields);return; }
    if(form.id==="settings-form") {
      if(!fields.get("name").trim()) {announce("请填写项目名称");return;}
      for(const key of ["name","audience","columns","voice"]) project[key]=fields.get(key).trim();
      project.rules=fields.get("rules").split("\n").map(line=>line.trim()).filter(Boolean);render();announce("已保存项目设置");
    }
  }
  document.addEventListener("submit",event=>{
    if(!["dialog-form","settings-form"].includes(event.target.id)) return;
    event.preventDefault();
    saveLocalForm(event.target);
  });
  document.addEventListener("keydown",event=>{
    if((event.ctrlKey||event.metaKey)&&event.key.toLowerCase()==="k") { event.preventDefault(); search(); }
    if(event.key==="Escape") drawer(false);
  });
  $("search-open").onclick=search;
  $("crumb-project").onclick=()=>go("home");
  $("dialog-close").onclick=()=>$("dialog").close();
  $("dialog").addEventListener("close",()=>{
    if (!$("dialog").open) { $("dialog-content").replaceChildren(); submitDialog=null; }
  });
  $("mobile-menu").onclick=()=>drawer(!$("sidebar").classList.contains("open"));
  $("nav-shade").onclick=()=>drawer(false);
  document.querySelectorAll("[data-icon]").forEach(node=>{node.innerHTML=ico(node.dataset.icon);});
  function requestedView() {
    const key=location.hash.slice(1)||document.body.dataset.start||"home";
    if(key==="editor" && article()) return key;
    return nav.some(([v])=>v===key)?key:"home";
  }
  window.addEventListener("hashchange",()=>{
    const next=requestedView();
    if(project && view!==next) {
      if($("dialog").open) $("dialog").close();
      go(next);
    }
  });
  view=requestedView();
  render();

})();
