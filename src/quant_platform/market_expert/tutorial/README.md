# 市场专家教学入口
此入口与市场专家证据卡共享同一 registry/schema/engine，不含第二套计算。
平台的市场专家页可加载同一合成输入和两个配置，编辑JSON后验证、生成证据卡并对照。页面仅临时求值，不写入冻结配置。
命令行从独立 Quant_Platform 工作树设置 PYTHONPATH=src 后，使用已含 NumPy/scikit-learn 的独立解释器运行：
    python -B -m quant_platform.market_expert.tutorial.demo
演示L轴低分位0.20→0.01、同输入状态变化、未知实际成本、禁用风险覆盖以及1万元虚拟费率万三/万六算例。
不是实际市场分析或投资建议，不开放真实数据、订单、收益或模型调用。
