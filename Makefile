.DEFAULT_GOAL := check

SHELL := /bin/bash -euo pipefail

SHELL_FILES := src/tizen_tool/resources/*.sh

.PHONY: install-deps
install-deps:
	uv sync --all-groups --locked

.PHONY: lint
lint:
	bun fmt --check
	uv run --locked ruff check
	uv run --locked ruff format --check
	shfmt -d $(SHELL_FILES)
	shellcheck $(SHELL_FILES)

.PHONY: lint-fix
lint-fix:
	bun fmt
	uv run --locked ruff check --fix
	uv run --locked ruff format
	shfmt -w $(SHELL_FILES)

.PHONY: check-types
check-types:
	uv run --locked ty check .
	uv run --locked ty check --python-version 3.14 src/tizen_tool/resources/install_tizen_studio.py

.PHONY: check-deps
check-deps:
	uv run --locked deptry .

.PHONY: check-vulns
check-vulns:
	uv tool run --python '>=3.13' --exclude-newer 3d --no-build 'pysentry-rs>=0.5.1' .

.PHONY: check-build
check-build:
	output_dir="$$(mktemp -d)"; \
	trap 'rm -rf "$$output_dir"' EXIT; \
	uv build --out-dir "$$output_dir"

.PHONY: check-static
check-static: lint check-types check-deps
	lefthook validate
	actionlint

.PHONY: check-static-fix
check-static-fix: lint-fix
	$(MAKE) check-static

.PHONY: check
check: check-static check-vulns check-build

.PHONY: check-fix
check-fix: lint-fix
	$(MAKE) check
