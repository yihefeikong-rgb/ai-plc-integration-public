# AI-PLC v2 常用构建与离线验收命令

.PHONY: help sync lint typecheck test-py test-cs build-tia doctor doctor-py test test-e2e

help:
	@echo "AI-PLC v2 命令清单:"
	@echo "  make sync       同步 runtime-mcp uv 依赖"
	@echo "  make lint       运行 ruff 静态检查"
	@echo "  make typecheck  运行 pyright strict 类型检查"
	@echo "  make test-py    运行 runtime-mcp 单元与安全离线测试（不含双 MCP E2E）"
	@echo "  make test-e2e   运行 skills 模板回归与双 MCP Stdio E2E 闭环测试"
	@echo "  make build-tia  编译 C# tia-mcp 解决方案（net48 + net8.0）"
	@echo "  make test-cs    运行 TiaMcp.Tests 离线 xUnit 测试"
	@echo "  make doctor     运行 TiaMcp.Server --doctor 环境诊断（只读）"
	@echo "  make doctor-py  运行 plc-runtime-mcp --doctor 环境自检（只读）"
	@echo "  make test       运行全仓库离线验收（ruff + pyright + pytest + dotnet test）"

sync:
	cd runtime-mcp && uv sync

lint:
	cd runtime-mcp && uv run ruff check .

typecheck:
	cd runtime-mcp && uv run pyright

test-py:
	cd runtime-mcp && uv run pytest --ignore=tests/test_e2e_dual_mcp_stdio.py

build-tia:
	cd tia-mcp && dotnet build TiaMcp.sln

test-cs:
	cd tia-mcp && dotnet test TiaMcp.sln

doctor:
	cd tia-mcp && ./src/TiaMcp.Server/bin/Debug/net48/TiaMcp.Server.exe --doctor

doctor-py:
	cd runtime-mcp && uv run plc-runtime-mcp --doctor

test-e2e:
	cd runtime-mcp && uv run pytest -v tests/test_skills_templates_regression.py tests/test_e2e_dual_mcp_stdio.py

test: lint typecheck test-py test-cs
