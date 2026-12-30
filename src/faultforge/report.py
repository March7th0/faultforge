"""Chinese-first bilingual offline HTML report with interactive SVG Fault Timeline Viewer."""

from __future__ import annotations

import html
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

__all__ = ["render_html_report", "write_html_report"]

_ARM_COLORS: dict[str, str] = {
    "one-shot": "#64748b",
    "happy-test-feedback": "#d97706",
    "dst-shrunk-cex-feedback": "#059669",
}

_ARM_LABELS: dict[str, tuple[str, str]] = {
    "one-shot": ("one-shot (无反馈)", "one-shot (no feedback)"),
    "happy-test-feedback": ("happy-test-feedback (常规单测)", "happy-test-feedback (happy path)"),
    "dst-shrunk-cex-feedback": ("dst-shrunk-cex-feedback (缩减反例)", "dst-shrunk-cex-feedback (ddmin CEX)"),
}


def _safe_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False).replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def _esc(val: Any) -> str:
    return html.escape(str(val), quote=True)


def _pct(val: float) -> str:
    return f"{val * 100.0:.1f}%"


def _fmt_p(p: float) -> str:
    return f"{p:.3e}" if p < 1e-4 else f"{p:.4f}"


def _build_arm_bar_svg(by_arm: Mapping[str, Mapping[str, Any]]) -> str:
    arms = ["one-shot", "happy-test-feedback", "dst-shrunk-cex-feedback"]
    present = [a for a in arms if a in by_arm]
    if not present:
        return ""
    w, h = 720, 290
    pad_l, pad_r, pad_t, pad_b = 58, 24, 34, 52
    pw, ph = w - pad_l - pad_r, h - pad_t - pad_b
    gw = pw / len(present)
    bw = 44.0

    parts = [
        f'<svg viewBox="0 0 {w} {h}" class="chart-svg" role="img" aria-label="DST Pass vs Happy-Path Illusion">',
        f'<rect x="0" y="0" width="{w}" height="{h}" rx="12" class="chart-bg"/>',
    ]
    for f in (0.0, 0.25, 0.5, 0.75, 1.0):
        y = pad_t + (1.0 - f) * ph
        parts.append(f'<line x1="{pad_l}" y1="{y:.1f}" x2="{w - pad_r}" y2="{y:.1f}" class="grid"/>')
        parts.append(f'<text x="{pad_l - 8}" y="{y + 4:.1f}" text-anchor="end" class="axis-lbl">{int(f * 100)}%</text>')

    for i, arm in enumerate(present):
        st = by_arm[arm]
        dst = float(st.get("dst_rate", 0.0))
        ill = float(st.get("illusion_rate", 0.0))
        cx = pad_l + (i + 0.5) * gw
        x1, x2 = cx - bw - 4, cx + 4
        h1, h2 = dst * ph, ill * ph
        parts.append(
            f'<rect x="{x1:.1f}" y="{pad_t + ph - h1:.1f}" width="{bw}" height="{max(h1, 1):.1f}" rx="4" fill="#059669">'
            f'<title>{_esc(arm)} DST Pass: {st["dst_passed"]}/{st["n"]} ({_pct(dst)})</title></rect>'
        )
        parts.append(
            f'<text x="{x1 + bw / 2:.1f}" y="{pad_t + ph - h1 - 6:.1f}" text-anchor="middle" class="pt-lbl">{_pct(dst)}</text>'
        )
        parts.append(
            f'<rect x="{x2:.1f}" y="{pad_t + ph - h2:.1f}" width="{bw}" height="{max(h2, 1):.1f}" rx="4" fill="#e11d48">'
            f'<title>{_esc(arm)} Happy-Path Illusion: {st["happy_path_illusion"]}/{st["n"]} ({_pct(ill)})</title></rect>'
        )
        parts.append(
            f'<text x="{x2 + bw / 2:.1f}" y="{pad_t + ph - h2 - 6:.1f}" text-anchor="middle" class="pt-lbl">{_pct(ill)}</text>'
        )
        parts.append(f'<text x="{cx:.1f}" y="{h - 20}" text-anchor="middle" class="axis-lbl">{_esc(arm)}</text>')

    parts.append('<rect x="58" y="10" width="12" height="12" rx="3" fill="#059669"/>')
    parts.append('<text x="76" y="20" class="legend-lbl">DST Pass Rate (higher is better)</text>')
    parts.append('<rect x="290" y="10" width="12" height="12" rx="3" fill="#e11d48"/>')
    parts.append('<text x="308" y="20" class="legend-lbl">Happy-Path Illusion (lower is better)</text>')
    parts.append(f'<line x1="{pad_l}" y1="{h - pad_b}" x2="{w - pad_r}" y2="{h - pad_b}" class="axis"/>')
    parts.append("</svg>")
    return "".join(parts)


def render_html_report(bundle: Mapping[str, Any]) -> str:
    summary = bundle.get("summary", {})
    by_arm: Mapping[str, Mapping[str, Any]] = summary.get("by_arm", {})
    by_track: Mapping[str, Mapping[str, Mapping[str, Any]]] = summary.get("by_track", {})
    primary_arm_map: Mapping[str, Mapping[str, Any]] = by_track.get("blind_incident", by_arm)
    by_cfg: Mapping[str, Mapping[str, Mapping[str, Any]]] = summary.get("by_config", {})
    pairwise: list[Mapping[str, Any]] = list(summary.get("pairwise", []))
    timelines: list[Mapping[str, Any]] = list(bundle.get("timelines", []))

    total_trials = int(summary.get("total_trials", 0))
    total_tokens = int(summary.get("total_tokens", 0))
    dst_arm = primary_arm_map.get("dst-shrunk-cex-feedback", {})
    happy_arm = primary_arm_map.get("happy-test-feedback", {})
    one_arm = primary_arm_map.get("one-shot", {})

    arm_rows: list[str] = []
    for arm in ("one-shot", "happy-test-feedback", "dst-shrunk-cex-feedback"):
        st = by_arm.get(arm)
        if not st:
            continue
        zh, en = _ARM_LABELS[arm]
        dot = _ARM_COLORS[arm]
        arm_rows.append(
            f"<tr>"
            f'<td><span class="dot" style="background:{dot}"></span><span data-zh="{_esc(zh)}" data-en="{_esc(en)}">{_esc(zh)}</span></td>'
            f"<td>{int(st['happy_ok'])}/{int(st['n'])} ({_pct(float(st['happy_rate']))})</td>"
            f"<td><strong>{int(st['dst_passed'])}/{int(st['n'])} ({_pct(float(st['dst_rate']))})</strong></td>"
            f"<td><strong>{int(st['happy_path_illusion'])}/{int(st['n'])} ({_pct(float(st['illusion_rate']))})</strong></td>"
            f"<td>{float(st['avg_tokens']):,.0f}</td>"
            f"</tr>"
        )

    cfg_rows: list[str] = []
    for cfg_name, arms_map in sorted(by_cfg.items()):
        cells = [f"<td><code>{_esc(cfg_name)}</code></td>"]
        for arm in ("one-shot", "happy-test-feedback", "dst-shrunk-cex-feedback"):
            st = arms_map.get(arm)
            if st:
                cells.append(f"<td>{st['dst_passed']}/{st['n']} ({_pct(float(st['dst_rate']))}) · ill={st['happy_path_illusion']}</td>")
            else:
                cells.append("<td>—</td>")
        cfg_rows.append(f"<tr>{''.join(cells)}</tr>")

    fisher_rows: list[str] = []
    for r in pairwise:
        badge = '<span class="badge sig">p &lt; 0.05</span>' if r.get("significant_005") else '<span class="badge ns">ns</span>'
        fisher_rows.append(
            f"<tr>"
            f"<td><code>{_esc(r['scope'])}</code></td>"
            f"<td><code>{_esc(r['metric'])}</code></td>"
            f"<td>{_esc(r['arm_a'])} vs {_esc(r['arm_b'])}</td>"
            f"<td>{r['a_k']}/{r['a_n']} ({_pct(float(r['a_rate']))})</td>"
            f"<td>{r['b_k']}/{r['b_n']} ({_pct(float(r['b_rate']))})</td>"
            f"<td><code>{_fmt_p(float(r['fisher_p']))}</code> {badge}</td>"
            f"</tr>"
        )

    bar_svg = _build_arm_bar_svg(primary_arm_map)
    timelines_json = _safe_json(timelines)

    track_cards: list[str] = []
    for tr_name, tr_zh, tr_en in (
        ("blind_incident", "Track 1 · 盲测生产故障（无剧透、无 BUG 注释，主实验）", "Track 1 · Blind Incidents (Zero Spoilers, Primary)"),
        ("textbook_control", "Track 2 · 经典教科书对照组（显式契约）", "Track 2 · Textbook Controls (Explicit Contract)"),
    ):
        tr_map = by_track.get(tr_name)
        if not tr_map:
            continue
        rows = []
        for arm in ("one-shot", "happy-test-feedback", "dst-shrunk-cex-feedback"):
            st = tr_map.get(arm)
            if not st:
                continue
            rows.append(
                f"<tr><td><code>{_esc(arm)}</code></td>"
                f"<td>{st['dst_passed']}/{st['n']} ({_pct(float(st['dst_rate']))})</td>"
                f"<td>{st['happy_path_illusion']}/{st['n']} ({_pct(float(st['illusion_rate']))})</td>"
                f"<td>{float(st['avg_tokens']):,.0f}</td></tr>"
            )
        track_cards.append(
            f'<div class="card"><h2 data-zh="{_esc(tr_zh)}" data-en="{_esc(tr_en)}">{_esc(tr_zh)}</h2>'
            f'<div class="table-wrap"><table><thead><tr><th>Arm</th><th>DST Pass</th><th>Happy-Path Illusion</th><th>Avg Tokens</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div></div>'
        )
    tracks_html = "".join(track_cards)

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>FaultForge · 零 Docker 确定性分布式故障模拟基准报告</title>
<style>
:root {{
  --bg: #f8fafc; --card: #ffffff; --text: #0f172a; --muted: #475569;
  --border: #e2e8f0; --accent: #059669; --accent-soft: #ecfdf5;
  --code-bg: #0f172a; --code-fg: #e2e8f0;
}}
@media (prefers-color-scheme: dark) {{
  :root {{
    --bg: #0b1120; --card: #111827; --text: #f1f5f9; --muted: #94a3b8;
    --border: #1e293b; --accent: #34d399; --accent-soft: #064e3b;
  }}
}}
* {{ box-sizing: border-box; }}
body {{ margin: 0; font-family: system-ui, -apple-system, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif; background: var(--bg); color: var(--text); line-height: 1.6; }}
.wrap {{ max-width: 1120px; margin: 0 auto; padding: 28px 20px 64px; }}
header {{ display: flex; flex-wrap: wrap; justify-content: space-between; align-items: flex-start; gap: 16px; margin-bottom: 24px; }}
h1 {{ margin: 0 0 6px; font-size: 28px; letter-spacing: -0.02em; }}
h2 {{ margin: 0 0 12px; font-size: 20px; }}
.sub {{ margin: 0; color: var(--muted); font-size: 14px; }}
.lang-btn {{ border: 1px solid var(--border); background: var(--card); color: var(--text); padding: 8px 14px; border-radius: 999px; cursor: pointer; font-weight: 600; }}
.card {{ background: var(--card); border: 1px solid var(--border); border-radius: 14px; padding: 20px; margin-bottom: 18px; }}
.guide {{ background: var(--accent-soft); border-color: transparent; }}
.kpis {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 14px; margin-bottom: 18px; }}
.kpi {{ background: var(--card); border: 1px solid var(--border); border-radius: 14px; padding: 16px 18px; }}
.kpi .val {{ font-size: 28px; font-weight: 800; }}
.kpi .lbl {{ font-size: 13px; color: var(--muted); }}
table {{ width: 100%; border-collapse: collapse; font-size: 13.5px; }}
th, td {{ padding: 10px 8px; border-bottom: 1px solid var(--border); text-align: left; white-space: nowrap; }}
th {{ color: var(--muted); font-weight: 600; font-size: 12.5px; }}
.table-wrap {{ overflow-x: auto; }}
.dot {{ display: inline-block; width: 10px; height: 10px; border-radius: 50%; margin-right: 7px; vertical-align: middle; }}
.badge {{ display: inline-block; padding: 2px 7px; border-radius: 999px; font-size: 11px; font-weight: 700; margin-left: 6px; }}
.badge.sig {{ background: #dcfce7; color: #166534; }}
.badge.ns {{ background: #e2e8f0; color: #475569; }}
.chart-svg {{ width: 100%; height: auto; display: block; }}
.chart-bg {{ fill: var(--bg); stroke: var(--border); }}
.grid {{ stroke: var(--border); stroke-dasharray: 4 4; }}
.axis {{ stroke: var(--muted); stroke-width: 1.5; }}
.axis-lbl {{ fill: var(--muted); font-size: 11.5px; }}
.pt-lbl {{ fill: var(--text); font-size: 12px; font-weight: 700; }}
.legend-lbl {{ fill: var(--text); font-size: 11.5px; }}
.pills {{ display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 14px; }}
.pill {{ border: 1px solid var(--border); background: var(--bg); color: var(--text); padding: 6px 12px; border-radius: 999px; cursor: pointer; font-size: 12px; }}
.pill.active {{ background: var(--text); color: var(--card); border-color: var(--text); }}
.muted {{ color: var(--muted); font-size: 12.5px; }}
footer {{ color: var(--muted); font-size: 12.5px; margin-top: 28px; text-align: center; }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1 data-zh="FaultForge · 确定性分布式故障模拟基准报告" data-en="FaultForge · Deterministic Distributed-Systems Simulation Benchmark">FaultForge · 确定性分布式故障模拟基准报告</h1>
      <p class="sub" data-zh="零 Docker · 12 个经典分布式协议 Bug（Raft / Quorum / CAS / Lease / 2PC / CRDT）· Wing-Gong 线性一致性 · ddmin 最小反例缩减" data-en="Zero-Docker · 12 canonical distributed bugs (Raft / Quorum / CAS / Lease / 2PC / CRDT) · Wing-Gong linearizability · ddmin fault shrinking">零 Docker · 12 个经典分布式协议 Bug（Raft / Quorum / CAS / Lease / 2PC / CRDT）· Wing-Gong 线性一致性 · ddmin 最小反例缩减</p>
    </div>
    <button id="langToggle" class="lang-btn" type="button">English / 中文</button>
  </header>

  <div class="card guide">
    <h2 data-zh="30 秒读懂本实验" data-en="30-Second Guide">30 秒读懂本实验</h2>
    <p data-zh="分布式系统的致命 Bug（如 Raft 图 8 旧任期误提交、2PC 崩溃丢 WAL、时钟偏移租约脑裂）在常规单元测试里几乎 100% 全绿通过——我们称之为「快乐路径幻觉（Happy-Path Illusion）」。FaultForge 用零 Docker 的确定性网络模拟器注入分区、崩溃重启、重复包与时钟偏移，用精确线性一致性检查器抓出违背安全不变量的反例，再通过 Zeller ddmin 把故障序列缩减成最小可复现时间线喂回模型，量化验证它到底能把通过率拉高多少。"
       data-en="Classic distributed-systems bugs (Raft Figure-8, 2PC missing WAL, clock-skew lease split-brain) pass normal unit tests almost 100% of the time—the Happy-Path Illusion. FaultForge injects deterministic partitions, crash/restarts, duplicates, and clock skew without Docker, checks exact Wing-Gong linearizability and protocol invariants, shrinks failing traces with Zeller's ddmin into minimal counterexamples, and compares one-shot, happy-path feedback, and shrunk DST counterexample feedback.">
      分布式系统的致命 Bug（如 Raft 图 8 旧任期误提交、2PC 崩溃丢 WAL、时钟偏移租约脑裂）在常规单元测试里几乎 100% 全绿通过——我们称之为「快乐路径幻觉（Happy-Path Illusion）」。FaultForge 用零 Docker 的确定性网络模拟器注入分区、崩溃重启、重复包与时钟偏移，用精确线性一致性检查器抓出违背安全不变量的反例，再通过 Zeller ddmin 把故障序列缩减成最小可复现时间线喂回模型，量化验证它到底能把通过率拉高多少。
    </p>
  </div>

  <div class="kpis">
    <div class="kpi"><div class="val">{total_trials}</div><div class="lbl" data-zh="已完成验证试验" data-en="Completed trials">已完成验证试验</div></div>
    <div class="kpi"><div class="val">{_pct(float(one_arm.get('dst_rate', 0.0)))}</div><div class="lbl" data-zh="one-shot DST 通过率" data-en="one-shot DST pass">one-shot DST 通过率</div></div>
    <div class="kpi"><div class="val">{_pct(float(happy_arm.get('dst_rate', 0.0)))}</div><div class="lbl" data-zh="常规单测反馈 DST 通过率" data-en="happy-test-feedback DST pass">常规单测反馈 DST 通过率</div></div>
    <div class="kpi"><div class="val">{_pct(float(dst_arm.get('dst_rate', 0.0)))}</div><div class="lbl" data-zh="缩减反例反馈 DST 通过率" data-en="dst-shrunk-cex DST pass">缩减反例反馈 DST 通过率</div></div>
    <div class="kpi"><div class="val">{total_tokens / 1e6:.2f}M</div><div class="lbl" data-zh="累计 Token（含缓存）" data-en="Total tokens (incl. cache)">累计 Token（含缓存）</div></div>
  </div>

  <div class="card">
    <h2 data-zh="DST 真正通过率 vs 快乐路径幻觉率" data-en="DST Pass Rate vs Happy-Path Illusion Rate">DST 真正通过率 vs 快乐路径幻觉率</h2>
    {bar_svg}
  </div>

  {tracks_html}

  <div class="card">
    <h2 data-zh="汇总对比（全部模型合并）" data-en="Pooled Summary by Feedback Arm">汇总对比（全部模型合并）</h2>
    <div class="table-wrap"><table>
      <thead><tr>
        <th data-zh="反馈模式" data-en="Arm">反馈模式</th>
        <th data-zh="常规单测通过" data-en="Happy-Path Pass">常规单测通过</th>
        <th data-zh="DST 故障模拟通过" data-en="DST Pass">DST 故障模拟通过</th>
        <th data-zh="快乐路径幻觉" data-en="Happy-Path Illusion">快乐路径幻觉</th>
        <th data-zh="均值 Token" data-en="Avg Tokens">均值 Token</th>
      </tr></thead>
      <tbody>{''.join(arm_rows)}</tbody>
    </table></div>
  </div>

  <div class="card">
    <h2 data-zh="分模型配置拆解" data-en="Breakdown by Native M Plan Config">分模型配置拆解</h2>
    <div class="table-wrap"><table>
      <thead><tr><th>Config</th><th>one-shot</th><th>happy-test-feedback</th><th>dst-shrunk-cex-feedback</th></tr></thead>
      <tbody>{''.join(cfg_rows)}</tbody>
    </table></div>
  </div>

  <div class="card">
    <h2 data-zh="交互式分布式故障时间线浏览器（ddmin 缩减反例）" data-en="Interactive Distributed Fault Timeline Viewer (ddmin-shrunk)">交互式分布式故障时间线浏览器（ddmin 缩减反例）</h2>
    <div id="tlPills" class="pills"></div>
    <div id="tlMeta" class="muted"></div>
    <div id="tlCanvas" style="margin-top:12px;"></div>
  </div>

  <div class="card">
    <h2 data-zh="Fisher 精确双侧检验" data-en="Exact Two-Sided Fisher Tests">Fisher 精确双侧检验</h2>
    <div class="table-wrap"><table>
      <thead><tr><th>Scope</th><th>Metric</th><th>Comparison</th><th>Arm A</th><th>Arm B</th><th>p-value</th></tr></thead>
      <tbody>{''.join(fisher_rows)}</tbody>
    </table></div>
  </div>

  <footer>
    Built by <strong>March7th0</strong> · Designed &amp; audited by <strong>Antigravity（Gemini Neon）</strong> · Executed via <strong>MiniMax Code</strong> (`MiniMax-M3.1-Flash` / `MiniMax-M4` low &amp; high effort) · Offline zero-CDN HTML
  </footer>
</div>

<script>
const TIMELINES = {timelines_json};
let curLang = "zh";
let activeTl = 0;

function esc(s) {{
  return String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}}

function applyLang(lang) {{
  curLang = lang;
  document.documentElement.lang = lang === "zh" ? "zh-CN" : "en";
  document.querySelectorAll("[data-zh]").forEach(el => {{
    el.textContent = el.getAttribute(lang === "zh" ? "data-zh" : "data-en");
  }});
  renderTimeline(activeTl);
}}

function renderPills() {{
  const box = document.getElementById("tlPills");
  box.innerHTML = "";
  TIMELINES.forEach((t, i) => {{
    const btn = document.createElement("button");
    btn.className = "pill" + (i === activeTl ? " active" : "");
    btn.type = "button";
    btn.textContent = t.category.toUpperCase() + " · " + t.task_id;
    btn.onclick = () => {{ activeTl = i; renderPills(); renderTimeline(i); }};
    box.appendChild(btn);
  }});
}}

function renderTimeline(idx) {{
  const tl = TIMELINES[idx];
  const meta = document.getElementById("tlMeta");
  const canvas = document.getElementById("tlCanvas");
  if (!tl) {{ canvas.innerHTML = ""; return; }}
  const title = curLang === "zh" ? tl.title_zh : tl.title_en;
  const faults = tl.shrunk_faults || [];
  meta.innerHTML = "<strong>" + esc(title) + "</strong> — ddmin: " + faults.length + "/" + esc(tl.orig_fault_count) +
    " faults · " + esc(tl.dst_reason);

  const trace = tl.trace || [];
  const nodeSet = new Set();
  trace.forEach(ev => {{
    if (ev.src) String(ev.src).split(",").forEach(n => {{ if (n) nodeSet.add(n); }});
    if (ev.dst) String(ev.dst).split(",").forEach(n => {{ if (n) nodeSet.add(n); }});
  }});
  faults.forEach(f => {{
    (f.args || []).forEach(a => {{
      if (typeof a === "string" && a.length <= 8) nodeSet.add(a);
      if (Array.isArray(a)) a.forEach(x => {{ if (typeof x === "string") nodeSet.add(x); }});
    }});
  }});
  const nodes = Array.from(nodeSet).slice(0, 6);
  if (!nodes.length) nodes.push("n1", "n2", "n3");

  const rows = Math.max(faults.length + trace.length, 4);
  const w = 780, laneGap = 110, padL = 90, topY = 48, rowH = 34;
  const svgW = Math.max(w, padL + nodes.length * laneGap + 40);
  const h = topY + rows * rowH + 40;
  const nodeX = (n) => padL + Math.max(0, nodes.indexOf(n)) * laneGap + 40;

  let svg = '<svg viewBox="0 0 ' + svgW + ' ' + h + '" class="chart-svg">';
  svg += '<rect x="0" y="0" width="' + svgW + '" height="' + h + '" rx="12" class="chart-bg"/>';
  nodes.forEach((n, i) => {{
    const x = padL + i * laneGap + 40;
    svg += '<line x1="' + x + '" y1="' + topY + '" x2="' + x + '" y2="' + (h - 24) + '" stroke="#94a3b8" stroke-dasharray="4 4"/>';
    svg += '<rect x="' + (x - 32) + '" y="14" width="64" height="24" rx="6" fill="#0f172a"/>';
    svg += '<text x="' + x + '" y="30" text-anchor="middle" fill="#f8fafc" font-size="12" font-weight="700">' + esc(n) + '</text>';
  }});

  let row = 0;
  trace.slice(0, 14).forEach(ev => {{
    const y = topY + 18 + row * rowH;
    svg += '<text x="12" y="' + (y + 4) + '" class="axis-lbl">#' + (row + 1) + '</text>';
    const s = String(ev.src || "").split(",")[0];
    const d = String(ev.dst || "").split(",")[0];
    if (ev.kind === "crash") {{
      const x = nodeX(s);
      svg += '<rect x="' + (x - 36) + '" y="' + (y - 10) + '" width="72" height="20" rx="4" fill="#dc2626"/>';
      svg += '<text x="' + x + '" y="' + (y + 4) + '" text-anchor="middle" fill="#fff" font-size="10.5" font-weight="700">CRASH</text>';
    }} else if (ev.kind === "restart") {{
      const x = nodeX(s);
      svg += '<rect x="' + (x - 36) + '" y="' + (y - 10) + '" width="72" height="20" rx="4" fill="#059669"/>';
      svg += '<text x="' + x + '" y="' + (y + 4) + '" text-anchor="middle" fill="#fff" font-size="10.5" font-weight="700">RESTART</text>';
    }} else if (ev.kind === "partition") {{
      svg += '<rect x="' + padL + '" y="' + (y - 9) + '" width="' + (svgW - padL - 20) + '" height="18" rx="4" fill="#f59e0b" fill-opacity="0.28"/>';
      svg += '<text x="' + (padL + 10) + '" y="' + (y + 4) + '" class="pt-lbl">PARTITION ' + esc(ev.src) + ' || ' + esc(ev.dst) + '</text>';
    }} else if (ev.kind === "heal") {{
      svg += '<rect x="' + padL + '" y="' + (y - 9) + '" width="' + (svgW - padL - 20) + '" height="18" rx="4" fill="#10b981" fill-opacity="0.22"/>';
      svg += '<text x="' + (padL + 10) + '" y="' + (y + 4) + '" class="pt-lbl">HEAL</text>';
    }} else if (ev.kind === "clock_skew") {{
      const x = nodeX(s);
      svg += '<rect x="' + (x - 42) + '" y="' + (y - 10) + '" width="84" height="20" rx="4" fill="#7c3aed"/>';
      svg += '<text x="' + x + '" y="' + (y + 4) + '" text-anchor="middle" fill="#fff" font-size="10">' + esc(ev.detail) + '</text>';
    }} else if (s && d && nodes.includes(s) && nodes.includes(d)) {{
      const x1 = nodeX(s), x2 = nodeX(d);
      const col = ev.kind === "drop" ? "#dc2626" : "#2563eb";
      svg += '<line x1="' + x1 + '" y1="' + y + '" x2="' + x2 + '" y2="' + y + '" stroke="' + col + '" stroke-width="2"/>';
      svg += '<circle cx="' + x2 + '" cy="' + y + '" r="4" fill="' + col + '"/>';
      svg += '<text x="' + ((x1 + x2) / 2) + '" y="' + (y - 6) + '" text-anchor="middle" class="axis-lbl">' + esc(ev.detail) + '</text>';
    }} else {{
      svg += '<text x="' + (padL + 8) + '" y="' + (y + 4) + '" class="axis-lbl">' + esc(ev.kind) + ' ' + esc(ev.detail) + '</text>';
    }}
    row += 1;
  }});
  const vy = topY + 18 + row * rowH;
  svg += '<rect x="' + padL + '" y="' + (vy - 10) + '" width="' + (svgW - padL - 20) + '" height="22" rx="5" fill="#e11d48"/>';
  svg += '<text x="' + (padL + 12) + '" y="' + (vy + 5) + '" fill="#fff" font-size="11.5" font-weight="700">INVARIANT VIOLATION: ' + esc(String(tl.dst_reason || "").slice(0, 95)) + '</text>';
  svg += '</svg>';
  canvas.innerHTML = svg;
}}

document.getElementById("langToggle").onclick = () => applyLang(curLang === "zh" ? "en" : "zh");
renderPills();
renderTimeline(0);
</script>
</body>
</html>
"""


def write_html_report(bundle: Mapping[str, Any], output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(render_html_report(bundle), encoding="utf-8")
