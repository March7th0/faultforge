# FaultForge

> **零 Docker 确定性分布式故障模拟 · 精确 Wing-Gong 线性一致性检查 · Zeller `ddmin` 最小反例缩减 · 交互式故障时间线 SVG · 594 次双轨零回退实测**
>
> Zero-Docker deterministic distributed-systems simulation testing (DST), exact Wing-Gong/Porcupine linearizability checking, delta-debugging (`ddmin`) counterexample shrinking, and interactive SVG fault timeline benchmark.

- **🌐 在线交互报告（GitHub Pages）**：[https://march7th0.github.io/faultforge/](https://march7th0.github.io/faultforge/)（离线零 CDN，含交互式故障时间线 SVG）

---

## 30 秒看懂：它是什么、不是什么、有什么用

- **它是什么**：
  分布式系统（比如多台机器同步数据、选主、转账）最怕的 Bug，平时正常跑单元测试 **100% 全绿**，但一旦遇上断网、机器突然重启、消息乱序或时钟快慢不一，数据就乱套。**FaultForge** 不用装 Docker，直接在一台电脑里用纯 Python 模拟断网/重启/乱序，一旦出错就自动把故障序列砍到最短（`ddmin`），实测 **594 局**。
- **它不是什么**：
  它**不是**真实的分布式数据库（如 etcd / Raft 生产实现），也不是混沌工程平台。
- **它有什么用**：
  让普通开发者不用搭集群也能体验确定性故障注入，并验证了把“最短故障时间线”喂回 AI 后，快乐路径幻觉率从 `3.0% / 2.5%` 压到了 **`0.0% (0/198)`**。

## 详情与核心实测结果 (TL;DR)

分布式系统最致命的 Bug（如 Raft 日志冲突截断丢失、MVCC 读到已中止版本、ABD 原子寄存器读取反转、OR-Set 并发增删不收敛、2PC 崩溃丢 WAL、时钟偏移租约脑裂）在常规单元测试里几乎 100% 全绿通过——这就是 **「快乐路径幻觉（Happy-Path Illusion）」**。

FaultForge 在**完全不需要 Docker** 的情况下，用单线程确定性网络模拟器注入分区、崩溃重启、重复包、乱序与时钟偏移，用 **Wing-Gong 精确线性一致性检查器** 和协议安全不变量抓出故障，再通过 **Zeller `ddmin`** 把失败故障序列缩减成最小可复现时间线喂回模型，量化对比三种反馈模式（`one-shot`、`happy-test-feedback`、`dst-shrunk-cex-feedback`）。

### 核心实测结果（594/594 次零回退试验，累计 `4,263,260` tokens，0 次基础设施/回退错误）

#### 全量合并（Track 1 + Track 2，未校正 Fisher 精确双侧检验；Bonferroni 校正后见下方边界说明）

| 反馈模式 | DST 通过率 | 快乐路径幻觉率 | 统计显著性（vs `one-shot`） |
| --- | ---: | ---: | --- |
| `one-shot` (无反馈) | 190 / 198 (96.0%) | 6 / 198 (3.0%) | 基线 |
| `happy-test-feedback` (常规单测) | 193 / 198 (97.5%) | 5 / 198 (2.5%) | ns |
| **`dst-shrunk-cex-feedback` (`ddmin` 缩减反例)** | **197 / 198 (99.5%)** | **0 / 198 (0.0%)** | 未校正 `p = 0.03695` / `p = 0.03007`（Bonf×2 后 `0.0739` / `0.0601`） |

#### Track 1 · `blind_incident`（主实验：10 个零剧透、零 `# BUG:` 注释的多方法故障任务，`n=270`）

| 反馈模式 | 常规单测通过 | DST 真正通过 (95% CI) | 快乐路径幻觉 | 均值 Token |
| --- | ---: | ---: | ---: | ---: |
| `one-shot` | 89/90 (98.9%) | 84/90 (93.3%) `[86.2%, 96.9%]` | 5/90 (5.6%) | 10,092 |
| `happy-test-feedback` | 90/90 (100.0%) | 86/90 (95.6%) `[89.1%, 98.3%]` | 4/90 (4.4%) | 13,999 |
| **`dst-shrunk-cex-feedback`** | 89/90 (98.9%) | **89/90 (98.9%)** `[94.0%, 99.8%]` | **0/90 (0.0%)** | **12,020** (比 `happy-test-feedback` 省 **14.1%**) |

#### Track 1 分模型配置拆解（`M4-low` 再次成为帕累托冠军）

| 模型配置 | `one-shot` | `happy-test-feedback` | `dst-shrunk-cex-feedback` |
| --- | ---: | ---: | ---: |
| **`minimax-m4-low`** (`--effort low`) | 27/30 (90.0%, ill=2, `4,300` tok) | 29/30 (96.7%, ill=1, `5,415` tok) | **30/30 (100.0%, ill=0, `5,010` tok)** |
| `minimax-m4-high` (`--effort high`) | 29/30 (96.7%, ill=1, `7,085` tok) | 30/30 (100.0%, ill=0, `6,918` tok) | 30/30 (100.0%, ill=0, `7,840` tok) |
| `minimax-m3.1-flash` (`thinking`) | 28/30 (93.3%, ill=2, `18,889` tok) | 27/30 (90.0%, ill=3, `29,663` tok) | 29/30 (96.7%, ill=0, `23,209` tok) |

> 在 `dst-shrunk-cex-feedback` 下，`MiniMax-M4 --effort low` 拿下 **30/30 (100%)、0 幻觉**，Token 消耗比 `M4-high` 省 **36.1%**，比 `M3.1-Flash` 省 **78.4%（4.63× 更便宜）**（注：单组 `n=30` 下与 `M4-high` / `M3.1-Flash` 通过率无统计显著差异；唯一一次失败是 `blind_causal_broadcast` 上的 `SyntaxError`，非分布式协议漏洞）。

#### Track 2 · `textbook_control`（对照组：12 个显式契约经典 Bug，`n=324`，已近饱和）

- `one-shot`：`106/108 (98.1%)`, `ill=1`, `3,137` avg tok
- `happy-test-feedback`：`107/108 (99.1%)`, `ill=1`, `3,153` avg tok
- `dst-shrunk-cex-feedback`：`108/108 (100.0%)`, `ill=0`, `3,093` avg tok

> **🌐 在线交互报告（GitHub Pages）**：[https://march7th0.github.io/faultforge/](https://march7th0.github.io/faultforge/)（含 **交互式 SVG 分布式故障时间线浏览器**、柱状图与 Fisher 检验表）
> 离线本地副本：[`benchmark/results/report.html`](benchmark/results/report.html)（克隆后双击打开；GitHub 网页直接点击仅显示源码） · 机器核验原始数据：[`benchmark/results/results.json`](benchmark/results/results.json)

---

## 22 个双轨分布式任务清单

所有 22 个任务均通过 `tests/test_tasks.py` 强制自审：**`buggy` 必须通过 `happy_path` 且在 DST 下失败并被 `ddmin` 缩减；`golden` 必须通过 `happy_path` 及全部 30 个确定性 DST 故障种子**；Track 1 额外断言零 `BUG` 剧透注释。

- **Track 1 · `blind_incident` (10)**: `blind_raft_node`, `blind_mvcc_si`, `blind_causal_broadcast`, `blind_orset_crdt`, `blind_gossip_swim`, `blind_abd_register`, `blind_wal_recovery`, `blind_rate_limiter`, `blind_shard_migration`, `blind_saga_orchestrator`
- **Track 2 · `textbook_control` (12)**: `raft_figure8_commit`, `raft_stale_term_vote`, `raft_log_up_to_date_bug`, `raft_stale_leader_read`, `quorum_non_intersecting`, `cas_aba_version_bug`, `lease_clock_skew_split`, `replicated_kv_dup_nonidempotent`, `twopc_crash_no_wal`, `twopc_coordinator_split_decision`, `crdt_pncounter_add_instead_of_max`, `crdt_lww_tiebreak_noncommutative`

---

## 诚实的方法论边界

1. **零静默回退与严格校验**：`runner.py` 在运行时强制校验 `modelReplacement` 为空且 `actual_model == requested_model`（本轮已补强 `actual_model=None` 拒绝）；`verify_results.py` 硬性校验 `error_count == 0`、`completed_trials == expected_trials == len(trials)`、每轮 `turn_actual_models` 非空且严格等于 `turn_models`、`happy_path_illusion == (happy_ok and not dst_passed)`、Token 算术逐条精确相等、网格单元唯一无重复，并全量比对 `compute_summary(trials) == stored`（注：published `results.json` 未内嵌 `modelReplacement` 原文字段）。
2. **Track 1 单轨样本量、聚类与多重检验**：Track 1 上 `dst-shrunk-cex-feedback`（89/90）vs `one-shot`（84/90）在幻觉归零上的双侧 Fisher `p = 0.0590`（通过率 `p = 0.1177`）；合并 Track 1 + Track 2（`n=594`）后未校正 Fisher `p = 0.0301`（幻觉）与 `p = 0.0370`（通过率），但 Bonferroni（×2）后为 `0.0601` / `0.0739`（且 `results.json` 共计算 72 组两两检验，仅 2 组未校正 `<0.05`）。此外，`22×3×3×3` 重复试验按任务聚类，且任务按“初始 `buggy` 可通过 `happy_path`”构造。
3. **本轮实测的 3 项重要实验细节（如实披露）**：
   - **种子数**：本轮 `benchmark.py` 实际运行了 **20** 个确定性 DST 种子（`range(1, 21)`；仅单测与 CLI 默认 30 个），且同一组种子同时用于 `ddmin` 反馈与最终评分；有限种子通过与“0 次幻觉”（合并 Wilson 95% 上界 `1.9%`）均不构成形式化正确性证明。
   - **故障调度相关性与 `ddmin`**：Track 1 若干 `_b_*_dst` 场景以确定性协议调用触发安全不变量，而非完全随机消息投递，加之 `shrinker.py` 跳过空集，导致部分缩减时间线退化为 1 元素故障列表。
   - **`happy-test-feedback` 停机条件**：本轮 `594` 次试验中，`happy-test-feedback` 在 `dst_passed` 未过时也获得了最多 2–3 轮重试（8 条 trial 超过 1 轮，属于对 `dst-shrunk-cex-feedback` **偏保守**的强基线）；源码现已改为 `happy_ok` 即停机以供后续独立复现。
4. **Wing-Gong 预算边界**：`linearizability.py` 在 `states > max_states` 时会返回 `linearizable=False` 并附带 `"state budget exhausted"` 原因（代表未决而非已证违例）；已补强区间合法性与同客户端同 tick 程序序检查。
5. **Token 口径**：`total_tokens = input_tokens (558,968) + output_tokens (3,395,592) + cache_read_tokens (308,700)`，未按模型单价/缓存折扣折算美元。

---

## 快速复现与 CLI 使用

```bash
pip install -e ".[dev]"
ruff check src tests benchmark
pytest -q -W error                                # 50 tests (含 22 任务双轨 DST 自审)
python benchmark/verify_results.py --expected-min 594

faultforge list-tasks
faultforge verify blind_raft_node --mode buggy    # 复现 ddmin 最小故障反例
faultforge verify blind_raft_node --mode golden   # 验证 30 种子全绿
faultforge report benchmark/results/results.json -o benchmark/results/report.html
```

---

## 致谢与署名

- 项目作者与维护：**March7th0**
- 架构设计、独立审核与验证：**Antigravity（Gemini Neon）**
- 基准执行引擎：**MiniMax Code**（`MiniMax-M3.1-Flash`、`MiniMax-M4` low/high effort）
- 许可证：[MIT License](LICENSE)
