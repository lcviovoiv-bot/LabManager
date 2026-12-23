.PHONY: help doctor test migrate fe-build ai ai-flash ai-pro ai-plan ai-next progress

help:
	@echo "LabManager V2.0 工程校验与任务推进入口："
	@echo "  make doctor    - 一键自检（依赖命令、.env 强密钥、HTTPS 证书、硬件指纹）"
	@echo "  make test      - 运行 FastAPI 后端 pytest 测试套件"
	@echo "  make migrate   - 执行 Alembic 数据库迁移（alembic upgrade head）"
	@echo "  make fe-build  - 执行 pnpm Monorepo 类型检查与双端构建"
	@echo "  make progress  - 查看 TASKS.md 当前建设进度（已完成 / 待完成）"
	@echo "  make ai-next   - 自动读取 TASKS.md 并按模型标签推进下一个待办任务"
	@echo "  make ai        - 默认 Auto 路由（简单走 Flash，复杂走 Pro）"

doctor:
	@bash deploy/scripts/doctor.sh

test:
	@cd backend && pytest -v

migrate:
	@cd backend && alembic upgrade head

fe-build:
	@pnpm typecheck && pnpm build

progress:
	@echo "=== LabManager 建设进度 ==="
	@printf "已完成: %s 项\n" "$$(grep -c '^- \[x\]' TASKS.md || true)"
	@printf "待完成: %s 项\n" "$$(grep -c '^- \[ \]' TASKS.md || true)"
	@echo "--- 接下来 5 项待办 ---"
	@grep -m 5 '^- \[ \]' TASKS.md || echo "全部任务已完成！"

ai-next:
	gemini -i "请阅读 TASKS.md，认领下一个未完成的 [ ] 任务，严格按其 [Flash]/[Pro] 标签选择对应子代理完成开发与验证，完成后更新 TASKS.md 为 [x]。"

ai:
	gemini

ai-flash:
	gemini --model gemini-2.5-flash

ai-pro:
	gemini --model gemini-2.5-pro

ai-plan:
	gemini --approval-mode plan
