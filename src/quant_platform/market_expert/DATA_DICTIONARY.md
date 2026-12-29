# 数据字典 · schema 1.0

## 合成输入

唯一外部输入格式为 fixtures/SYN_classroom.json 中的清单。fixture.py 根据 SYN_CLASSROOM_V1 生成 201 个虚构工作日、固定指数及 200 个 SYN_ 代码，不读取行情文件。2030 年是虚构时间，忽略节假日。各随机流独立固定种子，扩展天数不改变已有前缀。内部每个日期一行，数组下标对应 pool 的冻结顺序，每格 50 个代码，10 个行业。形成时间早于首日，每条记录须在当日 15 时后、截至 asof 可用，时区为 +08:00。pool_hash、calendar_hash、industry_snapshot_hash、availability_hash、license_audit_hash 和 data_sha 均由生成器复算。许可标识只描述自制夹具。清单 profile_sha 在评估时绑定已校验的具体版本，因此比较使用独立的 input_sha。

| 字段 | 含义与约束 |
|---|---|
| date, available_at | 交易日和可用时点。日历严格递增且逐行匹配 |
| adj_close, index_close | 人工同口径收盘价（元）、指数点位，必须为有限正数 |
| raw_amount, turnover | 元、供应商百分数单位，正常成交额须为正 |
| trade_status, is_st | NORMAL、SYN_AUDITED_HALT、UNKNOWN 和布尔风险标记。只有内部测试中合成已审计停牌允许零额。未知和风险标的不得填零 |
| industry, cell | 形成行业与固定分格。没有真实行业或规模数据 |
| action_audit_hash, limit_audit_hash | null。上下限、公司行动无可核验证据 |

## 算子与判定

registry.json 列出算法名、单位、输入、窗口、最少观测和上下界。所有内置算子为无前置算子的叶节点，dependencies 只能为空，校验器先查环。没有动态装载。白名单窗口一般 5 到 750，短参考窗必须小于长参考窗。短窗和长窗独立要求完整日历和至少向上取整 5/6 有效值，默认分别为 100/120、625/750。同名单历史分位按小于数加一半相等数再除以有效数。参考窗不含当日，恒值不出分位。十日差使用两日各自参考且名单须一致。质量取有效样本占比与短窗有效比的较小值。低于质量门或缺必要分位则 UNKNOWN。分格下限 40，总数下限 160。

- L 比较当日与过去 20 日共同池平均成交额之比，以及过去 20 日相邻绝对对数变动除以百万元金额的股票均值之中位数。每股至少 18 个有效观测。低额高冲击为压力，反向为宽松，同向极端保留冲突。换手中位与正常占比只列辅助。
- T 比较指数 20 日价格比减一和严格高于前 20 日均线的比例。方向相反或分位极端对立则冲突。R 分别计算指数 20 个相邻对数变动的样本标准差及距含当日 60 日高点回撤。两个极端须一致。
- I 计算行业等权累计对数变动减共同池均值后的四分位距，以及与前一不重叠窗口的平均秩 Spearman。至少 8 个行业、各至少 5 个且覆盖 80%。分开解释。
- AR 固定 200 列，21 个完整价格日。个股减其余同行均值，逐列中心化、样本标准差标准化，LedoitWolf 收缩后转为相关矩阵，对称化求最大四个特征值占迹比例。记录版本、收缩、迹和未收缩对照。缺列、极小标准差或少于五个其他同行拒答。
- 通用 AND、OR、weighted 使用经 direction 调向的分位。对立极端优先报告 DIVERGENT，weighted 才使用可调非负归一权重。专用模板保留各自原始语义。轴可禁用或替换，至少保留一个。缺证据的可选算子不投票。

## 输出与溯源

value 为原始观察，percentile_short、percentile_long 为分位，delta10_raw、delta10_p_short 为同口径变化。null 搭配 unknown_reason、long_unknown、delta_unknown。sample_hash 标识样本，snapshot_hash 是去掉自身字段后整张卡的规范 JSON SHA256。教育文本按 education_id 关联，来源按 source_refs 或 source_citations 关联。中文和英文渲染都从同一张卡读取，英文为基础模板，部分中文术语保留。registry_hash 绑定算法声明，源码字节由 SHA256SUMS.txt 单列。哈希用于复核一致性，不提供签名或防篡改存储。用户须独立审核材料真实性。
