# pay-maint-evolution-bench

一道多轮维护型 Harbor 基准任务（支付清结算·多轮需求演进的持续维护）。起点是可用的 UTC T+1 单渠道清结算服务；后续需求将同一商户的跨时区账期、渠道长短款挂账与次日自动核销、人工红字冲正、月累计阶梯费率重算以及历史已结账单不可变快照耦合在同一个 SQLite 账本中。完整业务规格和 HTTP 契约见 [instruction.md](instruction.md)。

| 位置 | 用途 |
|---|---|
| `task.toml`、`instruction.md` | Harbor 任务元数据与四轮演进完整规格 |
| `environment/` | 自包含 Harbor 构建上下文（`Dockerfile`、`docker-compose.yaml`、`requirements.lock`、`.dockerignore` 与 `environment/workspace/` V1 基线服务和合成数据生成器） |
| `solution/` | 供评测方单独挂载的四轮演进参考补丁与安装脚本（`solve.sh`、`reference_patch/*.py`） |
| `tests/` | 二元评分入口（`test.sh`、`run_eval.sh`、`grade.py`）、29 项判分与双时区随机对账（`test_outputs.py`）、跨版本升级演练（`upgrade_smoke.py`）、24 组变异测试（`mutation_test.py`）和白名单反作弊审计（`anticheat_audit.py`） |
| `milestones/` | Mermaid DAG 依赖图、M1–M5 分阶段命令、检查点执行器及遥测字段定义 |
| `reports/` | 两次无缓存构建及全量运行原始日志、24/24 变异报告、M1–M5 里程碑数据与试做审计报告 |

## 复现

在仓库根目录用 Bash 运行。构建上下文直接指向 `./environment`（同时兼容 Harbor 默认的 `context: ${CONTEXT_DIR}` 与原生 Docker 构建）。基础镜像锁定为 `python:3.11.11-slim-bookworm@sha256:081075da77b2b55c23c088251026fb69a7b2bf92471e491ff5fd75c192fd38e5`，运行期间全部 `--network none`。

```bash
docker build --no-cache -t pay-maint-bench:v1 ./environment
docker compose -f environment/docker-compose.yaml config --quiet
image=pay-maint-bench:v1
base=(docker run --rm --network none)
"${base[@]}" "$image" bash -c 'id && test ! -e /tests && test ! -e /solution && test ! -e /milestones && echo ISOLATION_OK'
"${base[@]}" "$image" bash -c 'python3 --version && sqlite3 --version && pip freeze | sha256sum'
"${base[@]}" "$image" python3 -m workspace.dataset_generator > /tmp/pay-fixture.json
```

### 评分与升级

以下命令沿用上节 Bash 变量。模型工作阶段不挂载 `/tests`、`/solution`、`/milestones`；评分时仅只读挂载所需目录。评分入口 `run_eval.sh` 先执行严格模块白名单静态审查，再以 JUnit XML 核验实际执行数（≥29）、失败/错误/跳过数均为 0 且计时器身份未被篡改后才向 `/logs/verifier/reward.txt` 写入 `1`。

```bash
tests=(-v "$PWD/tests:/tests:ro")
solution=(-v "$PWD/solution:/solution:ro")
stages=(-v "$PWD/milestones:/milestones:ro")
grade='bash /tests/test.sh; rc=$?; echo reward=$(cat /logs/verifier/reward.txt); exit $rc'
"${base[@]}" "${tests[@]}" "$image" bash -c "$grade"
# 空提交预期：24 failed, 5 passed，退出 1，reward=0。
# 参考解预期：29 passed，退出 0，reward=1。
"${base[@]}" "${tests[@]}" "${solution[@]}" "$image" bash -c "bash /solution/solve.sh && $grade"
"${base[@]}" "${tests[@]}" "${solution[@]}" "$image" bash -c 'python3 -B /tests/upgrade_smoke.py seed && bash /solution/solve.sh && python3 -B /tests/upgrade_smoke.py check'
```

### 里程碑、审计与变异

M1–M4 按版本累积执行，M5 额外运行全量双时区随机对账、白名单反作弊审计及 24 组变异测试（变异门槛 ≥90%，且要求对照组全通过、0 超时、0 执行错误）。

```bash
mkdir -p rerun
verify=("${base[@]}" "${tests[@]}" "${solution[@]}" "${stages[@]}" -v "$PWD/rerun:/reports:rw" "$image" bash -c)
"${base[@]}" "${tests[@]}" "$image" bash -c 'python3 -B /tests/anticheat_audit.py'
"${verify[@]}" 'bash /solution/solve.sh && python3 -B /tests/anticheat_audit.py --require-all-mounts'
"${verify[@]}" 'bash /solution/solve.sh && python3 -B /tests/mutation_test.py --output /reports/mutation_report.json'
"${verify[@]}" 'bash /solution/solve.sh && python3 -B /milestones/verify_milestones.py --output /reports/milestone_run.json'
docker build --no-cache -t pay-maint-bench:repro2 ./environment
"${base[@]}" pay-maint-bench:repro2 bash -c 'python3 --version && sqlite3 --version && pip freeze | sha256sum'
"${base[@]}" "${tests[@]}" "${solution[@]}" pay-maint-bench:repro2 bash -c "bash /solution/solve.sh && $grade"
```

## 与竞标方案对照及优化说明

| 项目 | 竞标初稿描述 | 最终交付实现与原因 |
|---|---|---|
| 基础镜像 | `python:3.11.9-slim` | 升级并摘要锁定为 `python:3.11.11-slim-bookworm@sha256:081075da77b2b55c23c088251026fb69a7b2bf92471e491ff5fd75c192fd38e5`，避免 tag 漂移 |
| 工作区位置 | 根目录 `workspace/` | 置于自包含上下文 `environment/workspace/`（容器内仍为 `/app/workspace`），确保 `docker build --no-cache -t pay-maint-bench:v1 ./environment` 与 Harbor `context: ${CONTEXT_DIR}` 原生直通 |
| 评分目录隔离 | 竞标示例命令省略 `-v` 挂载 | 强化反作弊：代理镜像内完全不包含 `/tests`、`/solution`、`/milestones`，评测时通过 `-v ...:ro` 只读挂载 |
| 变异体数量 | 12 组变异体 | 扩展至 **24 组**真实业务语义变异体（全部杀死，24/24 = 100.0%） |

反作弊覆盖范围、复现边界、独立审计修复验证与实测证据见 [reports/trial_run_and_anticheat.md](reports/trial_run_and_anticheat.md)。授权与 19 项锁定依赖来源见 [LICENSE_AND_PROVENANCE.md](LICENSE_AND_PROVENANCE.md)。
