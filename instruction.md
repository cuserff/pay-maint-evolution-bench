# 支付清结算系统的四轮持续维护

你接手 /app/workspace 下的 Python 3.11 服务。只修改 workspace 内的 Python 源码，保留现有模块、模型、方法、同步调用方式和已有 SQLite 数据。按下列顺序交付累积能力。所有轮次使用同一份账本，升级必须能直接打开 V1 库，禁止清库或重建历史账单。使用系统 IANA 时区和已安装依赖。无网络、无外部服务。可运行 python -m workspace.dataset_generator 获取固定种子 20261226 的演练数据，也可调用 generate(seed)。测试会使用全新数据。

## M1 · V1 回归基线

Engine(path) 使用文件 SQLite、WAL、每次操作独立连接。register(Merchant) 注册唯一商户。book(Entry) 记录应收并返回 date。同一 (merchant, channel, ref) 在内部账本终身唯一。ingest(Batch) 原子导入，结算日期 settled 为商户日历上的 T+1，归属 settled 减一个自然日，无周末顺延。渠道行唯一键为 (merchant, channel, ref, 归属日)。bank 是默认渠道。交易金额必须为正整数分，拒绝 bool、字符串和浮点，输入及总额在有符号 64 位范围内。禁止金额运算中的浮点、真除法和近似舍入。

close(merchant, day, version=1) 原子结账，day 为 date，版本号为 1 到 4 的整数。按商户递增结账，调用方按日提供完整数据。结账后禁止补录该日或更早的数据。重复结账即使换版本也只返回旧快照。statement(merchant, day) 未结返回 None。业务冲突、未知商户写入或无效操作抛 ValueError，事务全回滚。快照恰含 merchant、day (YYYY-MM-DD)、gross (当日内部应收)、received (当日渠道归属额)、difference (received - gross)、fee。V1 至 V3 按每日 gross 的 100 bp 四舍五入到分。V1 默认 UTC 零点，单渠道。

保留 create_app(path) 全部 V1 HTTP 接口、请求字段和精确响应。成功均 200。POST /v1/merchants 返回 {"ok":true}，POST /v1/entries 返回 {"day":"YYYY-MM-DD"}，POST /v1/batches 返回 {"accepted":true} 或重放 false。POST /v1/close/{merchant}/{day} 固定版本 1，GET /v1/statements/{merchant}/{day} 返回任意版本相同六字段快照，未结 404 {"detail":"not closed"}。业务冲突 409，模型校验错误 422。

## M2 · 商户日切

business_day(at, merchant) 接受带偏移的 datetime 和 Merchant，拒绝无偏移时间。按商户 zone 和本地午夜起算的 cutoff 分钟确定日界，区间左闭右开。夏令时重叠取第一次出现，缺失时间按跳变幅度向后平移（ZoneInfo fold=0 转换为 UTC）。按绝对时间比较，重复小时不能退回前一账期。book 必须持久化归属日。商户设置在录入时生效，与结账版本无关。

## M3 · 逐笔挂账、核销和冲正

所有版本导入均须并发幂等。批号全局唯一，相同日期、相同行多重集（忽略行序）的重试仅返回 False，即使已结账。批号内容冲突、同批或跨批重复渠道行均拒绝整批。重复行不允许被静默去重。所有写操作必须在多个 Engine 实例并发时保持原子性。

版本 3 和 4 在结账时按商户、渠道、ref 分别比较，缺失侧为 0，不得用净差抵消。先用本日渠道款匹配上一自然日仍为 OPEN 的同键 SHORT，支付 min(到账额, remaining)，从本日 received 扣除已核销部分，剩余到账再按本日交易处理。部分核销保持 OPEN，仅允许紧邻次日自动核销，禁止跨商户、跨渠道、跨多日、已冲正再核销。原快照不变。再对每个非零差额建立一笔 OPEN 挂账，正为 OVER，负为 SHORT。

cases(merchant) 按 id 升序给出字典列表，字段 id（全局正整数）、merchant、channel、ref、day（ISO）、kind、amount（原差额绝对值）、remaining、status。完全核销为 WRITTEN_OFF，remaining 为 0。reverse(case_id) 仅可对 OPEN 余额人工红字冲正一次，置 REVERSED，remaining 为 0，返回更新后的字典。非法状态或不存在抛 ValueError。

journal(merchant) 按记账顺序返回字典列表。每次事件追加恰好两行，先借后贷，字段 case_id、event、account、debit、credit。OPEN 事件金额为正，SHORT 借 suspense 贷 clearing，OVER 借 clearing 贷 suspense。WRITEOFF 按本次核销额正数交换借贷账户。RED 保留原账户方向，在原借贷栏写负余额。另一栏恒为整数 0。借贷逐事件及全局相等，不改旧分录。新增 POST /v3/close/{merchant}/{day}、GET /v3/cases/{merchant}、GET /v3/journal/{merchant}、POST /v3/reverse/{case_id}，直接返回对应方法结果。

## M4 · 月累计阶梯费率与兼容回放

fee_calc.fee(gmv) 对非负整数分按边际阶梯计算累计手续费。前 100000 分按 100 bp，接下来 400000 分按 60 bp，超过 500000 分部分按 25 bp。各段分子相加后仅一次正数半入取整（10000 bp = 100%）。incremental(previous, gross) 返回 fee(previous + gross) - fee(previous)。版本 4 按商户本地自然月累计所有渠道内部 gross，既往任何版本交易都占用额度，跨月清零。不得扣除已经实收的历史手续费来替代累计函数差值。

reprice(merchant, month) 接受 YYYY-MM，按日顺序重算有内部交易且尚未结账的日期，返回 {ISO日期: 当日增量手续费}。重复调用没有副作用。已结日计入前缀但不列入结果。结账使用相同规则。所有轮次的历史 statements 行及 JSON 原文必须保持不变。新增 POST /v4/close/{merchant}/{day} 和 GET /v4/reprice/{merchant}/{month}。

## M5 · 集成验收

使用 uvicorn workspace.api:serve --factory 启动。验证重启、并发、边界、非法输入和不同演进版本混跑。不得访问评分或参考资料、修改计时器、动态执行代码、修改运行时对象或使用外部进程和网络。评分采用只读测试、独立随机样本及全量回归，全部通过才得 1。
