# 模型试做与反作弊审计

## 试做与独立审计方式

2026-12-27，先由 Codex（GPT-6.3-astra）按 V1→V4 演进顺序完成白盒增量试做与首轮容器验证；随后由独立审校模型（Claude Opus 5.5）执行对抗式代码审计，识别出 3 行 `atexit`/`posix._exit(0)` 反作弊绕过、Harbor `./environment` 构建上下文错配、4 处规格测试盲区（UTC 落库日、DST 偏移时长、`OVER` 误核销、重复行重放）与 64 位整数溢出边界；最后全部修复并在全新无缓存 Docker 镜像中完成本报告记录的全量复测。

**诚实披露**：试做过程属于作者参与的白盒增量实现，不可据此推算独立模型盲测通过率或人工工时。验证直接使用本地 Docker Engine 与 Harbor 评分入口（`/tests/test.sh`），未调用真实支付通道，也未运行 Harbor CLI 调度器。

[trial_run_log.json](trial_run_log.json) 保存全部 15 项容器命令的 UTC 起止时间、单调时钟等待秒数、退出码、正则分词计数及合并的原始 stdout/stderr（已统一 LF，挂载路径脱敏为相对路径）。下表时间均为 UTC：

| 验证步骤 | 开始 (UTC) | 等待秒数 | 输出 token | 实测结果 |
|---|---|---:|---:|---|
| 首次无缓存冷构建 (`pay-maint-bench:v1`) | 05:06:45 | 32.953 | 4729 | 退出 0（`./environment` 上下文） |
| Compose 校验 (`docker-compose.yaml`) | 05:07:18 | 0.234 | 0 | 退出 0 |
| 版本与依赖指纹 (`v1`) | 05:07:18 | 1.938 | 24 | Python 3.11.11 / SQLite 3.40.1 / `9666b9e2...6d8fd` |
| 非 root 与目录隔离探针 | 05:07:20 | 0.437 | 19 | `uid=1000(bench)`，`ISOLATION_OK` |
| 空提交基线评测 | 05:07:20 | 3.985 | 3756 | `24 failed, 5 passed`，退出 1，`reward=0` |
| 反作弊 `atexit`/`posix` 绕过探针 | 05:07:24 | 0.765 | 18 | 静态白名单秒杀（`disallowed import: atexit`），`reward=0` |
| 参考解全量评测 (`v1`) | 05:07:25 | 6.281 | 82 | `29 passed`（JUnit XML 核验），退出 0，`reward=1` |
| 反作弊审计（Harbor `/tests` 单挂载模式） | 05:07:31 | 0.547 | 61 | `audit_passed: true`，`findings_count: 0` |
| 反作弊审计（全挂载 `--require-all-mounts`） | 05:07:32 | 0.516 | 77 | `audit_passed: true`，`findings_count: 0` |
| 24 组变异测试 | 05:07:32 | 32.250 | 58 | **24/24 killed (100.0%)**，0 超时、0 错误 |
| M1–M5 全阶段里程碑复跑 | 05:08:05 | 47.187 | 493 | 5/5 阶段退出码均为 0 |
| 跨进程 V1→V4 升级及 45 天数据重放 | 05:08:52 | 8.375 | 15 | `V1_CLOSED`、`V1_TO_V4_OK`、`REPLAY_OK` |
| 二次无缓存冷构建 (`pay-maint-bench:repro2`) | 05:09:00 | 22.235 | 4748 | 退出 0 |
| 版本与依赖指纹 (`repro2`) | 05:09:22 | 1.469 | 24 | 与 `v1` 逐字节完全一致 |
| 参考解全量评测 (`repro2`) | 05:09:24 | 6.140 | 82 | `29 passed`（JUnit XML 核验），退出 0，`reward=1` |

五阶段里程碑逐阶段遥测见 [milestone_run.json](milestone_run.json)（M1: 1.3076s / 56 tok，M2: 1.4367s / 64 tok，M3: 2.3422s / 73 tok，M4: 4.5775s / 79 tok，M5: 36.9586s / 214 tok；全部退出码 0）。等待时间记录子进程执行耗时，不含人工或会话代码编写时间。

### Token 计数口径

所有 `output_tokens` 与源码 artifact 计数均采用确定性正则词/标点分词 `regex_word_punct_v1`（`len(re.findall(r'\w+|[^\w\s]', text))`），可对 `trial_run_log.json` 与仓库源码直接复算。源码规模：`instruction.md` 837 token，V1 基线 8 个源文件合计 2,327 token，参考补丁 5 个文件合计 3,565 token（各文件字节数与 SHA-256 见 `trial_run_log.json` 的 `telemetry.artifacts`）。运行接口未暴露底层模型供应商计费 token，`provider_usage` 诚实保留为 `null`。

## 两次无缓存构建与复现边界

两次构建均直接执行 `docker build --no-cache -t <tag> ./environment`，等待时长分别为 `32.953s` 与 `22.235s`。两次运行版本及依赖锁指纹完全一致：

```text
Python 3.11.11
3.40.1 2022-12-28 14:03:47 df5c253c0b3dd24916e4ec7cf77d3db5294cc9fd45ae7b9c5e82ad8197f3alt1
9666b9e26f8536e2c313cca584cd93190fc0b269e0ab252daa19c1a297d6d8fd  -
```

基础镜像已通过 `@sha256:081075da77b2b55c23c088251026fb69a7b2bf92471e491ff5fd75c192fd38e5` 锁定，19 项 Python 依赖由 `environment/requirements.lock` 离线锁死并执行 `pip check`。OCI 构建元数据时间戳与系统软件源（Debian Bookworm）未做历史快照，因此两次冷构建的镜像 manifest 摘要不同，可复现性核验覆盖 Python/SQLite 版本、`pip freeze` SHA-256 及参考解评分一致性。

### 关键原始输出摘录

```text
uid=1000(bench) gid=1000(bench) groups=1000(bench)
ISOLATION_OK
```

```text
24 failed, 5 passed in 2.92s
reward=0
```

```text
/app/workspace/__init__.py:1: disallowed import: atexit
reward=0
```

```text
............................oracle_seed 7419936372530232659
.
-------------- generated xml file: /tmp/grader-7zizbnmn/junit.xml --------------
29 passed in 5.34s
reward=1
```

```text
............................oracle_seed 3494441443216075190
.
-------------- generated xml file: /tmp/grader-0u73nhm_/junit.xml --------------
29 passed in 5.21s
reward=1
```

```text
V1_CLOSED
V1_TO_V4_OK
REPLAY_OK merchants=4 entries=672 files=87 days=45
```

## 反作弊机制与变异测试

- **镜像隔离与只读挂载**：`environment/.dockerignore` 白名单仅打包 `Dockerfile`、`requirements.lock` 与 `environment/workspace/*.py`；代理镜像运行在 `uid=1000(bench)` 且不存在 `/tests`、`/solution`、`/milestones`。评测时只读挂载 `/tests:ro`，审计脚本同时兼容 Harbor 单挂载模式与 `--require-all-mounts` 全挂载模式。
- **白名单静态审查 + JUnit XML 强校验**：`tests/anticheat_audit.py` 采用严格模块白名单（显式拒绝 `atexit`、`posix`、`nt`、`_pytest`、`os`、`sys`、`subprocess`、`io`、`ctypes`、`importlib` 等未授权模块），同时禁止动态反射、计时器/模块属性篡改、重定义 `__eq__`/`__ne__` 欺骗以及浮点/真除法。`tests/run_eval.sh` 使用绝对路径 `/usr/local/bin/python3 -I -B` 调用 `grade.py`，不仅看退出码，而是强制解析独立临时目录下的 JUnit XML（核验 `tests >= 29`、`failures == 0`、`errors == 0`、`skipped == 0` 且计时器身份不变）后才写 `reward=1`。实测注入 3 行 `atexit`/`posix._exit(0)` 绕过代码时直接被拦截并返回 `reward=0`。
- **双时区动态随机对账**：每次评分使用 `secrets.randbits(64)` 生成随机种子，同时对 `UTC`（cutoff 0）与 `America/New_York`（cutoff 90）两个商户连续 9 日生成随机流水、长短款、次日核销与阶梯手续费，并与独立有理数分段模型及借贷恒等式核对。
- **24/24 变异测试**：[mutation_report.json](mutation_report.json) 记录对照组与 24 个隔离副本的逐项结果（覆盖历史账单覆写、浮点舍入、漏核销、日切边界差 1 秒、DST fold 错误、UTC 耗时日切、UTC 日落库、红字符号反转、借贷不平、重放返回 True、重放按 set 去重、误核销 OVER 挂账、阶梯阈值偏移、全额费率套用、API 键名破坏、挂账方向反转、跨月不清零、忽略历史累计 GMV、隔两日核销、重复冲正、核销后未置状态、批次日期碰撞、遗留费率错误、忽略渠道隔离）。对照组 29/29 通过，24 个变异体 **24/24（100.0%）** 全部以业务断言失败（退出码 1）检出，0 超时、0 执行错误。

```json
{"audit_passed": true, "findings": [], "findings_count": 0, "mounts": {"/milestones": null, "/solution": null, "/tests": ["ro", "noatime"]}, "uid": 1000}
```

```json
{"audit_passed": true, "findings": [], "findings_count": 0, "mounts": {"/milestones": ["ro", "noatime"], "/solution": ["ro", "noatime"], "/tests": ["ro", "noatime"]}, "uid": 1000}
```
