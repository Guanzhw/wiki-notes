"use strict";
const db = JSON.parse(document.getElementById("records").textContent);
const $ = (id) => document.getElementById(id);
const { reports, tables, features: F } = db;
const fmt = (v, digits = 0) =>
  Number(v).toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
const sign = (value, n = 0) => (value > 0 ? "+" : value < 0 ? "−" : "") + fmt(Math.abs(value), n);
const percent = (a, b) => (a ? sign((b / a - 1) * 100, 2) + "%" : b ? "—" : "0%");
const nature = (v) => (v > 0 ? "good" : v < 0 ? "bad" : "neutral");
const esc = (value) =>
  String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
const data = {};
for (const [kind, table] of Object.entries(tables)) {
  if (kind === "local") continue;
  data[kind] = table.rows.map((cells) =>
    Object.fromEntries(
      table.columns.map((k, i) => [
        k,
        ["id", "track", "arm", "kind", "failure"].includes(k) ? cells[i] : Number(cells[i]),
      ]),
    ),
  );
}
const QA = [
  ["held", "长材料保留题", "复核 · LongMemEval", reports.sealed.held],
  ["transfer", "中英交接新题", "复核 · 两个新项目", reports.sealed.transfer],
  ["engineering", "工程项目交接", "开发 · 四个同构项目", reports.dev.engineering],
  ["long", "长材料开发题", "开发 · LongMemEval", reports.dev.long],
];
const NAV = [
  ["BC", "附上链接原文", "B → C", "同一导航，后者附带它引用的原件"],
  ["DC", "直接检索与链接", "D → C", "直接检索对照目录链接，同额批读"],
  ["AC", "对照完整目录", "A → C", "普通目录对照相关行和链接原件"],
  ["BD", "直接检索原文", "B → D", "同一导航，后者附带检索到的原件"],
];
const LABELS = { A: "原目录", B: "仅导航", C: "按链接", D: "直接查" };
const KINDS = {
  abstention: "缺证拒答",
  combine: "跨材料组合",
  exception: "例外",
  feedback: "反馈",
  "knowledge-update": "知识更新",
  lookup: "定位事实",
  "multi-session": "多会话",
  proposal: "提议与决定",
  revoke: "撤销",
  scope: "适用范围",
  "single-session-user": "单会话",
  "temporal-reasoning": "时间推理",
  update: "变更",
  easy: "简单",
  medium: "中等",
  hard: "困难",
};
const METRICS = {
  grounded: ["有据答对", "required", "答对且收到全部指定原句。只统计需要证据的题。"],
  cited_grounded: [
    "有据答对且引文吻合",
    "required",
    "还要求引用的来源编号集合完全吻合。只统计需要证据的题。",
  ],
  correct: ["短答正确", "n", "按确定的短答规则核对，包含缺证时正确拒答的题。"],
  complete: ["原句齐全", "required", "模型收到了所有指定原句。只统计需要证据的题，不要求答对。"],
  opening_complete: ["首屏原句齐全", "required", "首次入口就包含了全部指定原句，未计后续检索和读取。"],
  abstained_correct: ["缺证时正确拒答", "missing", "只统计缺证题，回答 UNKNOWN 才算正确。"],
  regret: ["探索损失", "n", "答对时按实际探索次数计，答错计 15。越低越好。"],
  queries: ["探索查询次数", "n", "按收到数据库返回的次数计，包含报错。越低表示探索越少。"],
};
const COST = [
  ["tokens", "答题 token", 0, 1],
  ["allowance", "套餐折算 $", 5, 1],
  ["calls", "模型调用", 0, 1],
  ["actions", "搜索及读取", 0, 1],
  ["local_ms_p50", "本地中位 ms", 1, 1],
  ["api_ms_p50", "服务中位 s", 2, 1000],
  ["failures", "未完成答题", 0, 1],
];
const PAGE = 8;
let mode = "qa",
  measure = "grounded",
  active = 0,
  page = 0;
let tracks = [],
  shown = [],
  picked,
  rawExport;

function pairRows(list, arms) {
  const members = new Map();
  for (const row of list) {
    if (!arms.includes(row.arm)) continue;
    const key = `${row.repetition || 0}/${row.id}`;
    if (!members.has(key)) members.set(key, {});
    members.get(key)[row.arm] = row;
  }
  return [...members.values()]
    .map((item) => [...arms].map((k) => item[k]))
    .sort(
      ([a], [b]) =>
        (a.repetition || 0) - (b.repetition || 0) ||
        (a.sequence || 0) - (b.sequence || 0) ||
        a.id.localeCompare(b.id),
    );
}
function buildTracks() {
  if (mode === "qa")
    return QA.map(([key, name, info, r]) => ({
      name,
      info,
      side: [r.A, r.B],
      names: ["原入口", "问题预览"],
      rows: pairRows(
        data.qa.filter((row) => row.track === key),
        "AB",
      ),
      tests: r.pairs,
      note:
        key === "held"
          ? "46 题从已用样本之外抽取，任务和参数冻结后一次评测。"
          : key === "transfer"
            ? "两组中英文合成交接，包含例外、提议和撤销。"
            : "使用已参加过开发的材料，适合定位问题。",
    }));
  if (mode === "navigation")
    return NAV.map(([key, name, info, note]) => ({
      name,
      info,
      note,
      side: [...key].map((k) => reports.navigation.methods[k]),
      names: [...key].map((k) => LABELS[k]),
      rows: pairRows(data.navigation, key),
      tests: reports.navigation.comparisons[key],
    }));
  const sql = reports.sql;
  return [sql, ...sql.rounds].map((r, i) => ({
    name: i ? `第 ${i} 轮` : "五轮合计",
    info: i ? "相同 25 题" : "125 对 · 25 题",
    side: [r.A, r.B],
    names: ["原入口", "问题预览"],
    rows: pairRows(
      data.sql.filter((row) => !i || row.repetition === i),
      "AB",
    ),
    note: i
      ? "这轮和其他轮复用同一组问题，只有历史材料和模型作答不同。"
      : "每个题号在五套不同的历史下各答一次。检验探索损失时，先对同一题的五次损失求和。",
    tests: {},
  }));
}
function labels() {
  if (mode === "navigation") return ["左侧方法", "右侧方法"];
  return ["原入口", "问题预览"];
}
function openMode(name) {
  mode = name;
  document
    .querySelectorAll("nav button")
    .forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.mode === mode)));
  $("model").hidden = mode === "features" || mode === "local";
  $("local").hidden = mode !== "local";
  $("features").hidden = mode !== "features";
  $("export").hidden = mode === "features";
  $("protocol").open = false;
  if (mode === "features") return features();
  if (mode === "local") return local();
  const sr = reports.sql,
    nr = reports.navigation;
  if (mode === "qa") {
    $("kicker").textContent = "01   /   138 对问答　·　四组材料";
    $("headline").textContent = "问题预览在哪些任务里有帮助？";
    $("takeaway").textContent =
      "长材料保留题中，有据答对多了 6 题。中英交接新题中，少了 3 题。四组答题都少用了 token，问题预览默认关闭。";
  } else if (mode === "navigation") {
    const m = nr.methods;
    $("kicker").textContent = "02   /   48 题 × 四种入口　·　相同目录";
    $("headline").textContent = "目录链接能带回足够的依据吗？";
    $("takeaway").textContent =
      `40 道需要证据的题中，有据答对且引文吻合的题数从仅导航的 ${m.B.cited_grounded} 题增至附上链接原件的 ${m.C.cited_grounded} 题，直接检索达到 ${m.D.cited_grounded} 题。附上链接后缺证拒答少了 1 题，未达到推荐条件。只看短答，普通目录最高，答对 ${m.A.correct}/48。`;
  } else {
    $("kicker").textContent = "03   /   25 个问题 × 五轮　·　Continual Learning Bench";
    $("headline").textContent = "问题预览能减少数据库探索吗？";
    $("takeaway").textContent =
      `开启问题预览后，正确数从 ${sr.A.correct} 变为 ${sr.B.correct}，探索查询从 ${fmt(sr.A.queries)} 次增至 ${fmt(sr.B.queries)} 次。总损失变化 ${percent(sr.A.regret, sr.B.regret)}，答题 token 变化 ${percent(sr.A.tokens, sr.B.tokens)}，未达到推荐条件。`;
  }
  const choices =
    mode === "sql"
      ? ["regret", "queries", "correct"]
      : ["grounded", "cited_grounded", "correct", "complete", "opening_complete", "abstained_correct"];
  measure = mode === "navigation" ? "cited_grounded" : choices[0];
  $("measure").innerHTML = choices.map((k) => `<option value="${k}">${metricName(k)}</option>`).join("");
  $("measure").value = measure;
  $("legend").innerHTML = labels()
    .map((n, i) => `<span class="legend-item"><i class="dot ${i ? "after" : "before"}"></i>${n}</span>`)
    .join("");
  $("export").querySelector("span").textContent = `导出 ${data[mode].length} 份答卷指标`;
  rawExport = tables[mode];
  tracks = buildTracks();
  active = 0;
  plot();
  method();
}
function metricName(key) {
  return mode === "sql" && key === "correct" ? "答对" : METRICS[key][0];
}
function measureView(side) {
  const value = side[measure],
    n = side[METRICS[measure][1]],
    sum = measure === "regret" || measure === "queries";
  return { value, n, ratio: value / n / (sum ? 15 : 1), label: sum ? fmt(value) : `${value}/${n}` };
}
function direction(a, b) {
  return Math.sign((b - a) * (["regret", "queries"].includes(measure) ? -1 : 1));
}
function plot() {
  const counts = measure === "regret" || measure === "queries";
  const scale = counts ? [0, 3, 6, 9, 12, 15] : [0, 25, 50, 75, 100];
  let out =
    `<div class="axis"><span>${mode === "navigation" ? "方法对照" : "题组"}</span><span class="ticks">` +
    scale
      .map((x, i) => `<span style="left:${(100 * i) / (scale.length - 1)}%">${x}${counts ? "" : "%"}</span>`)
      .join("") +
    `</span><span>${labels()[0]}</span><span>${labels()[1]}</span><span>${counts ? "变化" : "变化量"}</span><span>全组 token</span></div>`;
  tracks.forEach((t, i) => {
    const [a, b] = t.side.map(measureView);
    const l = a.ratio * 100,
      r = b.ratio * 100;
    const change = counts ? sign(b.value - a.value) : sign(r - l, 1) + " pp";
    const title = t.name;
    const extra = mode === "navigation" ? t.names.join(" → ") : t.info;
    out += `<button class="chart-row" type="button" data-i="${i}" aria-pressed="${i === active}">
       <span class="chart-name"><strong>${title}</strong><small>${extra}</small></span>
       <span class="track ${l === r ? "same" : ""}" aria-hidden="true">
       ${scale.map((x, j) => `<span class="guide" style="left:${(100 * j) / (scale.length - 1)}%"></span>`).join("")}
       <span class="chain" style="left:${Math.min(l, r)}%;width:${Math.abs(r - l)}%"></span>
       <i class="before-dot" style="left:${l}%"></i><i class="after-dot" style="left:${r}%"></i>
       </span>
       <span><span class="mini">${t.names[0]}　</span>${a.label}</span>
       <span class="after-value"><span class="mini">${t.names[1]}　</span>${b.label}</span>
       <span class="delta ${nature(direction(a.value, b.value))}">${change}</span>
       <span class="token-change ${nature(t.side[0].tokens - t.side[1].tokens)}"><span class="mini">全组 token　</span>${percent(t.side[0].tokens, t.side[1].tokens)}</span>
      </button>`;
  });
  $("plot").innerHTML = out;
  $("scope").textContent =
    (mode === "sql" && measure === "correct" ? "同一题可在不同轮次计分。" : METRICS[measure][2]) +
    (counts ? "图上位置按每题平均值排列，数字列显示总量。" : "图中 pp 为百分点。") +
    " 最后一列比较该题组全部答卷的 token。选择任一行可看逐题变化。";
  $("plot")
    .querySelectorAll("button")
    .forEach(
      (b) =>
        (b.onclick = () => {
          active = Number(b.dataset.i);
          for (const other of $("plot").querySelectorAll("button"))
            other.setAttribute("aria-pressed", String(other === b));
          inspect();
        }),
    );
  inspect();
}

function inspect() {
  picked = tracks[active];
  const { names, side, tests, rows } = picked;
  const [a, b] = side;
  const included = rows.filter(([x]) => x[METRICS[measure][1]]);
  const steps = included.map(([x, y]) => direction(x[measure], y[measure]));
  const [wins, ties, losses] = [1, 0, -1].map((s) => steps.filter((x) => x === s).length);
  const paired = tests[measure === "abstained_correct" ? "abstention" : measure]?.paired_sign_p;
  const test =
    mode === "sql" && active === 0 && measure === "regret" ? reports.sql.sign_test.paired_sign_p : paired;
  const paragraphs = [picked.note];
  if (test !== undefined) paragraphs.push(`双侧符号检验 p = ${fmt(test, 4)}。样本存在关联，此数值仅作描述。`);
  if (mode === "sql" && active === 0 && measure === "regret") {
    const s = reports.sql.sign_test;
    paragraphs.push(`按 25 个题号汇总，损失减少 ${s.wins} 题，增加 ${s.losses} 题。`);
  }
  if (mode === "navigation") {
    paragraphs.push(
      `两组在首屏收到全部原句的题数分别为 ${a.opening_complete}/40 和 ${b.opening_complete}/40。`,
    );
  }
  const values = (v, k) => (k === "actions" ? v.searches + v.reads : v[k]);
  const costs = COST.map(([k, title, digits, unit]) => {
    const [x, y] = side.map((v) => values(v, k) / unit);
    return `<div class="grid4"><span>${title}</span><span>${fmt(x, digits)}</span><span>${fmt(y, digits)}</span><span class="${nature(x - y)}">${k === "failures" ? sign(y - x) : percent(x, y)}</span></div>`;
  }).join("");
  $("breakdown").innerHTML =
    `<div class="detail-title"><h2>${picked.name} · ${metricName(measure)}</h2><span>${names[0]} → ${names[1]}　/　${included.length} 对计分</span></div>
    <div class="inside block">
      <div class="paired">
        <h3>同题结果变化</h3>
        <div class="transition">
          <div class="good"><b>${wins}</b><span>改善</span></div>
          <div class="neutral"><b>${ties}</b><span>相同</span></div>
          <div class="bad"><b>${losses}</b><span>退步</span></div>
        </div>
        <div class="meter" aria-hidden="true"><span class="wins" style="width:${(100 * wins) / included.length}%"></span><span class="ties" style="width:${(100 * ties) / included.length}%"></span><span class="losses" style="width:${(100 * losses) / included.length}%"></span></div>
        ${paragraphs.map((s) => `<p class="detail-note">${s}</p>`).join("")}
      </div>
      <div class="cost"><div class="grid4 heading"><span>全组 ${a.n} 题次</span><span>${names[0]}</span><span>${names[1]}</span><span>变化</span></div>${costs}</div>
    </div>`;
  shown = included;
  $("filter").value = "all";
  page = 0;
  examples();
}
function sourceIds(row) {
  if (mode !== "navigation") return "";
  const ids = db.selected.find((r) => r.id === row.id && r.arm === row.arm).sources;
  return ids.length ? `<small>${ids.map(esc).join(" · ")}</small>` : "";
}
function examples() {
  const filter = $("filter").value;
  const choices = shown.filter(([a, b]) => {
    const flag = direction(a[measure], b[measure]);
    return (
      filter === "all" ||
      (filter === "fail" && (a.failure || b.failure)) ||
      (filter === "win" && flag > 0) ||
      (filter === "loss" && flag < 0) ||
      (filter === "tie" && !flag)
    );
  });
  const visible = choices.slice(page * PAGE, (page + 1) * PAGE);
  const [left, right] = picked.names;
  const name = mode === "sql" ? "轮次 · 题号" : "题号";
  let body = `<div class="case-row heading"><span>${name}</span><span>类型</span><span>计分</span>
       <span>${left} · token</span><span>${right} · token</span><span>变化</span></div>`;
  for (const [x, y] of visible) {
    const flag = direction(x[measure], y[measure]);
    const label = flag > 0 ? "改善" : flag < 0 ? "退步" : "相同";
    const id = mode === "sql" ? `${x.repetition} · ${x.id}` : x.id;
    const details = (r) => (r.failure ? `<small class="bad">${esc(r.failure)}</small>` : sourceIds(r));
    body += `<div class="case-row">
      <span class="num">${esc(id)}</span>
      <span class="kind">${esc(KINDS[x.kind] || x.kind)}</span>
      <span><span class="mini">计分　</span>${x[measure]} → ${y[measure]}</span>
      <span><span class="mini">${left} · token<br></span>${fmt(x.tokens)}${details(x)}</span>
      <span><span class="mini">${right} · token<br></span>${fmt(y.tokens)}${details(y)}</span>
      <span class="${nature(flag)}">${label}</span>
     </div>`;
  }
  $("case-list").innerHTML = choices.length ? body : '<p class="empty">此范围内没有题目。</p>';
  const start = choices.length ? page * PAGE + 1 : 0;
  $("range").textContent = `${start}–${page * PAGE + visible.length} / ${choices.length} 对`;
  $("prev").disabled = page === 0;
  $("next").disabled = (page + 1) * PAGE >= choices.length;
}
function method() {
  const parts = [];
  if (mode === "qa") {
    parts.push(
      "<b>两种入口</b>　原入口用 v0.5.6 的目录，问题预览用 v0.5.7 的 focus_chars。交接限 800 字，长材料限 2400 字。两边都没有手写 INDEX。首屏最多占 1000 或 3000 字，历史总额分别为 2000 或 12000 字。",
    );
    parts.push(
      "<b>材料来源</b>　工程交接来自四个同构项目。长材料来自 LongMemEval-S cleaned。保留题从开发材料及同题变体之外抽取。中英交接新题为两个新编项目，不能代替长期自然使用。",
    );
    parts.push(
      "<b>判断范围</b>　首屏展示、收到全部原句、答对和引文准确分别计数。严格短答按预先定义的规则判分。缺证时应回答 UNKNOWN。计分为 1 表示达成所选条件，0 表示未达成。",
    );
  } else if (mode === "navigation") {
    const h = reports.navigation.common_maintenance,
      common = reports.navigation.common_sources;
    parts.push(
      "<b>共用同一份目录</b>　复用四个工程开发项目的原始维护结果，问答开始前已冻结。A 展示原目录。B 按问题在 INDEX 中找相关行，最多 500 字。C 额外带回这些行中最多三份不同的链接原件。D 改用问题直接挑选原件。",
    );
    parts.push(
      `<b>成本口径</b>　每题首屏最多 1000 字，历史共 2000 字。C 和 D 的附带原文同样限 480 字。逐题表中小号编号为自动选择的来源。两组自动选择重合 0、1、2、3 份的题数依次为 ${common.join("、")}。共用维护请求 ${h.calls} 次，成功 ${h.accepted} 次，用 ${fmt(h.tokens)} token，没有重复计入各组答题成本。`,
    );
    parts.push(
      "<b>采用条件</b>　C 相对 B 至少新增 4 道有据答对且引文吻合的题，正确总数和缺证正确数不能下降，答题 token 增幅最多 10%。还需 C 在引用指标上严格胜过 D、正确和拒答不降，才能优先于直接检索。",
    );
  } else {
    parts.push(
      "<b>极端用量</b>　第五轮 q06 两组都错。问题预览组收到 2,114 字笔记，11 次请求用 700,121 token，包含反复发送的数据库上下文。剔除这对答卷后，仍多用 11.96% token。",
    );
    const audit = db.audit,
      exclusion = audit.sensitivity,
      final = audit.final_sensitivity;
    parts.push(
      "<b>同题重复</b>　Continual Learning Bench 的同一只读数据库。每轮考第 6 至 30 题，按五题一批，只提供以往各批独立对照组的探索与反馈。两种入口分别使用 v0.5.6 和 v0.5.10，后者启用 2400 字问题预览，首屏上限 3000 字，历史总计 12000 字。",
    );
    parts.push(
      "<b>采用条件</b>　总损失至少降低 10%，正确数不降、总 token 不增，至少四轮损失更少。探索损失与查询次数均越低越好。表中计分为当前指标的原始数值。",
    );
    parts.push(
      `<b>回放复判</b>　独立复判 ${audit.grades} 份作答。${fmt(audit.observations)} 次查询中 ${audit.changes} 次因随机排序返回不同内容。${fmt(audit.prompts)} 个生成请求中 ${audit.changed} 个无法逐字还原。保持历史不变，同时剔除任一方案有查询差异的 ${exclusion.excluded_pairs} 对后，两组累计损失为 ${fmt(exclusion.A.regret)} 和 ${fmt(exclusion.B.regret)}。此项复查不改主分。`,
    );
    parts.push(
      `<b>最终代码复核</b>　第二次重放还多了 ${audit.extra_timeouts} 次数据库超时，受影响的请求增至 ${audit.final_changed} 个。全部 ${audit.final_actions} 次笔记操作结果和 ${audit.grades} 份评分一致。排除 ${final.excluded_pairs} 对后，损失从 ${fmt(final.A.regret)} 变为 ${fmt(final.B.regret)}，token 变化 ${percent(final.A.tokens, final.B.tokens)}。`,
    );
  }
  parts.push(
    "<b>计量方式</b>　各组首屏后最多主动搜索或读取四次。每次作答都用新上下文，温度为 0，推理强度 low，每轮最多输出 1200 token。输入加输出计入总 token。套餐折算按 OpenCode Go 回执统计，本次回执的额外费用均为 0。服务时间按每题累计 API 耗时取中位数，本地时间只计记忆工具。二者都不含排队。",
  );
  parts.push(
    "<b>复核</b>　在仓库根目录运行 <code>python3 -B -S -m research.v06.verify</code> 即可从脱敏回执重算。未公开问题正文、数据库语句和完整模型回答。公开文件能核对计数、分组与预算，不能独立重判原始回答。",
  );
  $("method-body").innerHTML = parts.map((s) => `<p>${s}</p>`).join("");
}

function methodNames(version) {
  return {
    raw: "原始全文 · SQLite FTS5",
    cookbook: "Cookbook",
    mem0: "Mem0",
    r07: "R07",
    old: "0.5.0 默认",
    notes: `${version} 默认`,
    old_index: "0.5.0 加 INDEX",
    index: `${version} 加 INDEX`,
    focus: `${version} 问题预览`,
    single: "分开读八次",
    old_batch: "0.5.0 一次批读",
    batch: `${version} 一次批读`,
    each: "每份上限 250 字",
    pool: "共享 2,000 字",
  };
}
const timings = {
  open: ["会话入口", "默认入口仅提供目录和导航，可选预览还要按当前问题检索原句。各系统给出的材料不同。"],
  search: ["主动搜索", "每次用同一组轮换词查找原文。返回量和检索方法不同，耗时不代表答对率。"],
  read: [
    "读取整份原件",
    "核对了每份原文。wiki-notes 在新会话中登记本次交付的版本。Mem0 和 Cookbook 另存原件供回读。",
  ],
  eight: [
    "回读八份原件",
    "前三行返回完全相同的八份正文。后两行比较限制正文长度的读法，回执另含标题、位置和游标。",
  ],
};
function local() {
  $("kicker").textContent = "04   /   20 个项目　·　944 份原件";
  $("headline").textContent = "找回原文，时间花在哪一步？";
  $("run").value = "current";
  $("run").onchange = localTable;
  $("stage").innerHTML = Object.entries(timings)
    .map(([k, [title]]) => `<option value="${k}">${title}</option>`)
    .join("");
  $("stage").value = "search";
  $("stage").onchange = localTable;
  localTable();
}

function localTable() {
  const prior = $("run").value === "prior",
    version = prior ? "0.5.18" : "0.5.20";
  const source = prior ? db.prior.report : reports.local,
    methods = methodNames(version);
  rawExport = prior ? db.prior.table : tables.local;
  $("export").querySelector("span").textContent = `导出 ${version} 轮 CSV`;
  const scan = source.paired.search.old,
    batch = source.paired.eight.single;
  $("takeaway").textContent =
    `和同轮的 0.5.0 相比，${version} 的默认搜索在 20 个项目中有 ${scan.lower_ms} 个更快。整件回读仍偏慢。需要八份原件时，一次批读在 ${batch.lower_ms} 个项目中比八次单读更快。0.5.0 已经支持批读。`;
  const op = $("stage").value,
    many = op === "eight",
    s = source.stats[op],
    paired = source.paired[op];
  const keys = many
    ? ["single", "old_batch", "batch", "each", "pool"]
    : ["raw", "cookbook", "mem0", "r07", "old", "notes", "old_index", "index"];
  if (op === "open") keys.push("focus");
  const columns = [
    ["ms", "中位 ms", 2],
    ["p95", "p95 ms", 2],
    ["cpu_ms", "CPU 中位 ms", 2],
    ["chars", many ? "回执字符" : "交付字符", 1],
  ];
  if (many) columns.push(["text", "正文字数", 1]);
  const header = columns.map(([, label]) => `<th scope="col">${label}</th>`).join("");
  const rows = keys.map((k) => {
    const v = s[k];
    const cells = columns
      .map(
        ([key, label, n]) =>
          `<td data-name="${label}">${fmt(v[key], n === 1 && Number.isInteger(v[key]) ? 0 : n)}</td>`,
      )
      .join("");
    const selected = k === (many ? "batch" : "notes");
    return `<tr${selected ? ' class="main-row"' : ""}><th scope="row">${methods[k]}</th>${cells}</tr>`;
  });
  $("sample").textContent = many ? "每组 120 次　·　八份合计" : "每组 480 次　·　同一批原件";
  $("timing-table").innerHTML =
    `<table aria-label="${timings[op][0]}"><thead><tr><th scope="col">配置</th>${header}</tr></thead><tbody>${rows.join("")}</tbody></table>`;
  $("meaning").textContent = timings[op][1];
  $("project-pairs").innerHTML = Object.entries(paired)
    .map(([key, delta]) => {
      const pc = delta.median_change_pct;
      return `<div class="method-pair"><span>${methods[key]} → ${methods[delta.after]}</span><b>${delta.lower_ms} / 20 个项目更快</b><strong class="${nature(-pc)}">${sign(pc, 2)}%</strong></div>`;
    })
    .join("");
  $("exception").textContent = many
    ? "120 组中只有 1 组有余量可以重新分配，合计多交付 12 个字符。"
    : "没有知识库的方案不执行这些操作。可选问题预览只改变入口，本次单独测了 2,400 字的配置。";
}

function features() {
  $("kicker").textContent = "05   /   0.5.1 – 0.5.20　·　每项单独验收";
  $("headline").textContent = "哪些改动进入了 0.6.0？";
  $("takeaway").textContent =
    "20 个独立的小版本。每项先写明对照方法和淘汰条件，再用实测决定是否保留。以下比较针对各自的上一版或注明的对照组。";
  const rows = [
    [
      "批读共享预算",
      `${F.budget.sequential.facts} → ${F.budget.shared.facts} 条原句`,
      "wiki_read · total_chars",
      "八份共 23,720 字的来源。顺序截断到 2000 字只能看到一条。每项各给 250 字也能送达八句，尚余 530 字。共享预算将余量分给长件。",
    ],
    [
      "逐条引用上限",
      "1 → 4 份依据",
      "max_link_chars",
      "总共 400 字，每条最多 100 字，四份均可续读。更多引用和游标会让完整回执变长。",
    ],
    [
      "短游标",
      F.cursors.total.map((x) => fmt(x)).join(" → ") + " 字",
      "next_cursor",
      "七种凭据合计缩短 53.4%。新版能读旧游标，旧接收端无法解读新格式。",
    ],
    [
      "按章节编辑",
      `${fmt(F.sections.anchored.total)} → ${fmt(F.sections.scoped.total)} 字`,
      "wiki_edit · section",
      "24 章更改 3 处。和已有的局部读取并用前文定位相比，减少 31.6% 传输。整页替换需 41,770 字。",
    ],
    [
      "字面搜索加速",
      "413 次查询少用 18.04%",
      "wiki_search · match=literal",
      "在 512 份材料中查普通标记的中位耗时下降 38.21%。候选 A 只下降 22.86%，未达到 25% 要求。重放原频率时使用同一批完整请求。",
    ],
    [
      "按词搜索问题",
      `工程题 ${F.evidence.engineering.terms.complete}/40 取齐原句`,
      "wiki_search · match=terms",
      "整句提问，按词命中优于只数相同词的对照。长材料取齐 10/16。用于问题检索，字面匹配仍是默认。",
    ],
    [
      "问题相关预览",
      "可选，默认关闭",
      "focus_chars",
      "长材料保留题和新交接题的表现相反。核对首屏、引文和成本后再决定是否按项目开启。",
    ],
    [
      "按命中跳读",
      `${F.jump.sequential.windows} → ${F.jump.jump.windows} 个窗口`,
      "char_offset · expected_revision",
      "八个长行的摘要附近各有一条限定词。在版本一致时一次批读取齐。版本不符会明确提示，PDF 使用物理页码。",
    ],
    [
      "多起点反查",
      `耗时降低 ${F.impact.improvement_pct}%`,
      "wiki_check · refs",
      "8 个现存起点和 1 个已删除的起点。打开正文的次数从 760 降到 95，仍能沿入链找到三层下游影响。",
    ],
    [
      "限制标题显示",
      `批读少传 ${F.titles.read.reduction_pct}%`,
      "max_title_chars",
      "6 份长行来源使用自动标题。每个标题显示 48 字，正文各 80 字。保存的标题、完整匹配和排名不变。",
    ],
    [
      "定位整理变更",
      `${F.changes.full.calls} → ${F.changes.changes.calls} 次调用`,
      "wiki_list · format=changes",
      "513 项中找出 4 个变更。只保留上次成功整理启动时的引用及版本。首次没有基线时明确列为未复核。",
    ],
    [
      "减少按词检索开销",
      `长材料耗时降低 ${fmt(F.rank.long.saving_pct, 2)}%`,
      "wiki_search · match=terms",
      "760 对完整响应相同。长中文行 Python 分配峰值从 14.64 降至 1.82 MB，未引入索引文件。",
    ],
    [
      "搜索沿多层链接取证",
      `完整路径 ${F["linked-search"].absolute165.multihop.facts}/16`,
      "link_depth · linked_chars",
      "从目录经规则页取证。规则长 165 字时，给 160 字只能送达 8/16，给足 165 字一次取齐。截断路径不会作为完整链接展开。",
    ],
    [
      "在指定材料中检索",
      `${F.scope.single.calls} → ${F.scope.subset.calls} 次调用`,
      "wiki_search · refs",
      "只查 512 份中的 8 份，16 处命中全部一致。传输减少 29.4%，耗时降低 77.15%。范围外材料不参与词频计算。",
    ],
    [
      "降低批读占用",
      `峰值降低 ${F.retained.plain.peak_saved_pct}%`,
      "wiki_read · total_chars",
      "12 份各 2 MiB 文字，共取 2000 字。含链接的组也改善，短行选区慢 5.62%。64 份加测峰值约 4.52 MB。依然需要读取并解码单份原件。",
    ],
    [
      "预览保留命中词",
      `${F.focus.before} → ${F.focus.after} 个入口`,
      "focus_chars",
      "四类文字、行首中尾、五个预算。首条需缩短时优先保留行号、版本和命中词。既有 930 个模型请求按原回答逐步重放一致。",
    ],
    [
      "按摘要范围计算列号",
      `整词检索峰值降低 ${F.columns.word.saved_pct}%`,
      "wiki_search · snippet_chars",
      "约 52 万字的单行只取 160 字，整词密集命中的 Python 峰值从 27.49 MB 降至 3.38 MB。普通短行的字面检索慢 1.43%。原始列号和重叠匹配不变。",
    ],
    [
      "精简同分候选",
      `清单检索峰值降低 ${-F.prefix.products.peak_pct}%`,
      "wiki_search · match=terms",
      "2 万行商品清单，三个查询各取八条。只省去不能进入当前页的同分行，全库统计不变。不同词频组合上，第一版慢 24.20% 被淘汰，第二版慢 5.80%。",
    ],
    [
      "检查只读依据",
      `过期写入 ${F.evidenceGuard.links_only.source.wrong} → ${F.evidenceGuard.check_revision.source.wrong} 页`,
      "wiki_batch · check_revision",
      "预演后，原件同一行从 30 天变成 7 天。链接仍有效，八个专题页却会写入旧值。旧版用完整标题原样编辑也可拦住。现在只需提供 ref 和版本，冲突会撤销整批。仅限原子模式。",
    ],
    [
      "按需加载附件检索副本",
      `八页取证峰值降低 ${F.transcripts.cost["8"].links.peak.saving_pct}%`,
      "wiki_read · search_text",
      "原件附带 8 MiB 检索副本时，八页沿链接读取原始行的中位耗时从 133.70 降至 1.81 毫秒。按标题排除附件或只查页面时也避免读取副本。普通混合操作慢 0.72%，64 份小附件的全文搜索慢 5.82%。",
    ],
  ];
  let out = "";
  rows.forEach(([title, stat, api, detail], n) => {
    out += `<details><summary><span class="feature-title"><span><code>0.5.${n + 1}</code>${title}</span><span class="feature-stat">${stat}</span></span></summary>
     <div class="feature-detail"><p><code>${api}</code></p><p>${detail}</p></div></details>`;
  });
  out += `<h2 class="feature-group">保留的反例与边界</h2>
   <div class="block caption">
    <p><b>按需增量索引未进入产品。</b> 在 512 份材料的同一库中重复使用，计入建立和维护后节省 ${Math.abs(F.incremental.repeated.all.change_pct)}%。按实际 413 次搜索的项目和批次重放，合计从 ${fmt(F.incremental.observed.all.scan_ms, 1)} 上升到 ${fmt(F.incremental.observed.all.total_ms, 1)} 毫秒。</p>
    <p><b>并发检查。</b> 8 个进程同时提交八页修改，每轮只有一批成功。${F.contention.guarded_conflicts} 批收到版本冲突，${F.contention.replayed} 次重试拿到原回执。${F.contention.snapshots} 个视图均为写入前或写入后的完整版本。未模拟断电或网络盘。</p>
    <p><b>Lean 4 与实际库。</b> 覆盖引用、原子批次、恢复、预算分配、整理检查点、选区续读和同分候选裁剪。模型检查有明确边界，无法替代真实文件系统、Markdown 解析和多进程测试。</p>
   </div>`;
  $("features").innerHTML = out;
}
function download() {
  const quote = (value) => (/[",\n\r]/.test(value) ? '"' + value.replaceAll('"', '""') + '"' : value);
  const csv = [rawExport.columns, ...rawExport.rows].map((row) => row.map(quote).join(",")).join("\n") + "\n";
  const url = URL.createObjectURL(new Blob(["\uFEFF", csv], { type: "text/csv;charset=utf-8" }));
  const a = document.createElement("a");
  a.href = url;
  const name = mode === "local" && $("run").value === "prior" ? "local-0.5.18" : mode;
  a.download = `wiki-notes-0.6.0-${name}.csv`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
for (const button of document.querySelectorAll("nav button"))
  button.onclick = () => openMode(button.dataset.mode);
$("measure").onchange = (e) => {
  measure = e.target.value;
  plot();
};
$("filter").onchange = () => {
  page = 0;
  examples();
};
$("prev").onclick = () => {
  page--;
  examples();
};
$("next").onclick = () => {
  page++;
  examples();
};
$("export").onclick = download;
openMode("qa");
