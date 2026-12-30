# 专家约束沙盒（E21 独立合成核心，E22隔离接入）

默认关闭。启动原dashboard不会暴露新action；旧validate/evaluate/compare、examples和CLI不改变。只在独立本地教学环境显式打开：

    PYTHONPATH=src python -B -m quant_platform.cli --workspace /new/work --modules /existing/modules dashboard --no-codex --port 18862 --expert-constraints

新POST /api/expert/evaluate_intent复用原X-Quant-Session、Origin、Content-Type和128KiB限制；examples增加constraint_sandbox对象只在flag开启时。UI展示固定合成fixture，输出假设方案、拒答原因、审计hash。不会持久化原始body或用户数据。原数据/因子/策略工作流无任何引用。CLI共享核心，只读stdin，不接收文件路径或执行：

    PYTHONPATH=src python -B -m quant_platform.market_expert.cli evaluate_intent --enable-constraints < src/quant_platform/market_expert/constraint_fixture.json

仅SYNTHETIC_ONLY / FROM_CASH，显式请求enabled才能给候选；默认disabled；非真实证券ID、前仓/卖出/订单、任意路径或网络字段拒绝。容量未知不下达候选配置，保留现金且代理cap=null；全局证据未知则完整ON=null。资金按分向下舍入，不再分配。风险与换动预算仅约束，不是收益模型。audit记录core版本及固定源码SHA、原body SHA、canonical响应SHA（不含audit），未做外部签名。真实执行、成本及收益关闭；本功能非生产风控，真实PIT/CA/竞价/P0合同仍未满足。
