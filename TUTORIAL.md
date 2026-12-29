# Quant Platform · Tutorial branch

- [市场专家研究课堂（中文）](docs/tutorial/README.md)
- [练习记录](docs/tutorial/WORKSHEET.md)
- [研究自检与同伴评审](docs/tutorial/RUBRIC.md)

The tutorial branch shares the core MarketExpert engine with main. The guided course uses only deterministic synthetic examples, not live market data, returns, trade recommendations, or execution. After following the main repository setup, run:

```bash
PYTHONPATH=src python -B -m quant_platform.market_expert.tutorial.course
```

For machine-readable output and deterministic replay, add `--json --verify-replay`. Replay is not independent market validation.
