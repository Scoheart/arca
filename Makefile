SHELL := /bin/bash
RUNTIME := $(CURDIR)/apps/runtime
PYTHON := $(RUNTIME)/.venv/bin/python
JOBS ?= 2
SCRATCH ?= $(CURDIR)/apps/macos/.build
.PHONY: dev dependencies build transport test test-runtime test-native test-release package release registry-check
.DEFAULT_GOAL := test

dependencies:
	uv sync --project apps/runtime --frozen --python 3.12

dev:
	npm run dev:desktop

build: dependencies transport
	swift build --package-path apps/macos --scratch-path "$(SCRATCH)" -c release --jobs $(JOBS)

transport: dependencies
	CARGO_BUILD_JOBS=$(JOBS) "$(PYTHON)" -B apps/runtime/transport/build.py

test: test-runtime test-native test-release

test-runtime: dependencies
	@set -eu; temp=$$(mktemp -d /private/tmp/agw.XXXXXXXX); trap 'rm -rf "$$temp"' EXIT; \
	mkdir -m 700 "$$temp/gw"; export HOME="$$temp" AGW_HOME="$$temp/gw" CODEX_HOME="$$temp/codex" PYTHONDONTWRITEBYTECODE=1; \
	"$(PYTHON)" -B -m unittest discover -s apps/macos/Runtime; \
	cd apps/runtime; "$(PYTHON)" -B -m unittest tests.test_registry_source tests.test_native_parity tests.test_runtime tests.test_distribution tests.test_mobile_approval tests.test_gateway_contracts tests.test_pi_write_root; \
	node --test tests/pi_gmail.test.mjs

test-native: dependencies
	@set -eu; temp=$$(mktemp -d); trap 'rm -rf "$$temp"' EXIT; \
	HOME="$$temp" AGW_SOURCE="$(RUNTIME)" AGW_PYTHON="$(PYTHON)" PYTHONDONTWRITEBYTECODE=1 npm run test:native -- --scratch-path "$(SCRATCH)" --jobs $(JOBS)

test-release:
	npm run test:release

registry-check:
	npm run catalog:sync -- --check $(if $(REGISTRY),--source "$(REGISTRY)")

package release:
	@test -n "$(TAG)" || { echo "Provide TAG=vX.Y.Z for an immutable release tag"; exit 2; }
	bash scripts/release-local.sh "$(TAG)" $(if $(filter package,$@),--package-only,--publish)
