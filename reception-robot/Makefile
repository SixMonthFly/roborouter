PYTHON ?= python3

.PHONY: help demo gateway leaves console test help

help:
	@echo "make demo     起网关 + 五个叶子 + 控制台（推荐）"
	@echo "make gateway  只起网关"
	@echo "make leaves   只起五个叶子"
	@echo "make console  只起控制台"
	@echo "make test     跑全部测试"

demo:
	@bash scripts/demo.sh

gateway:
	$(PYTHON) -m gateway.main

leaves:
	@for leaf in dialogue navigation perception motion manipulation; do \
		$(PYTHON) -m leaves.$$leaf.main & \
	done; wait

console:
	$(PYTHON) -m console.cli

test:
	$(PYTHON) -m unittest discover -s tests -p 'test_*.py' -t .
