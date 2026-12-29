# 市场专家 · 合成课堂
平台首页新增市场专家菜单，点击加载两个内置配置。可以修改声明式JSON、严格验证、生成对照证据卡和同一合成输入的参数教学比较。不会持久化用户草稿，不接受文件路径、上传文件、任意代码或真实行情。真实执行、预测、风险覆盖皆禁用；未知证据保持 UNKNOWN。
本界面与独立CLI和教程共享同一个 market_expert registry/schema/engine。平台用已有 Quant_Factor 解释器独立子进程，1线程、90秒超时、单并发、请求上限128KiB，缺本地依赖时专家功能不可用，不破坏其他模块。无需独立API或任何外网模型。教程只提供共享核心合成入口，不是第二个计算引擎。

    PYTHONPATH=src /path/to/Quant_Factor/.venv/bin/python -B -m quant_platform.market_expert.cli validate --profile src/quant_platform/market_expert/profiles/baseline_market_v1.json
    PYTHONPATH=src /path/to/Quant_Factor/.venv/bin/python -B -m quant_platform.market_expert.cli evaluate --profile src/quant_platform/market_expert/frozen/baseline_market/1.0.0/profile.json --input src/quant_platform/market_expert/fixtures/SYN_classroom.json --format zh
    PYTHONPATH=src /path/to/Quant_Factor/.venv/bin/python -B -m quant_platform.market_expert.tutorial.demo

原42项专家测试可用已有含NumPy/scikit-learn/jsonschema的Factor解释器执行：
    PYTHONPATH=src /path/to/Quant_Factor/.venv/bin/python -B -m unittest discover -s expert_tests -v

主平台回归使用平台Python；新增专家API测试使用环境变量QUANT_EXPERT_TEST_PYTHON指向已存在的Factor解释器（用户不能通过API传路径）。
真实市场、来源真实性、真实交易、外部模型、组合overlay及重新授权均不在本轮范围。不同依赖版本可能导致极小浮点/证据hash差异。原第三方研究出处只作引用，未复制第三方代码/数据。Skill是本地规则文档，未安装或授予工具权限。

可选真实浏览器回归：在隔离loopback dashboard已启动、有本地Chromium/Edge和Python requests/websocket-client的环境中运行以下命令；不会访问外网，使用全新临时浏览器profile，输出两张截图及状态检查JSON。若无浏览器，不将自动测试通过当作实际页面验收。

    python -B tests/verify_market_expert_browser.py --url http://127.0.0.1:18860/ --browser /path/to/chromium --profile-dir /new/isolated/profile --output-dir /new/evidence

该测试检查原有各标签、两个配置同输入对比、教学说明/真实成本未知、证据卡、真实模式拒绝和无运行时JS错误。
