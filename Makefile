# Developer tasks. On Windows without make, run the commands from the right-hand column directly.
PY ?= python
VENV ?= .venv
BIN := $(VENV)/bin
ifeq ($(OS),Windows_NT)
  BIN := $(VENV)/Scripts
endif

.PHONY: help install seed run ask demo test lint config live diagram diagram-svg eval tools docker-build docker-live clean

help:            ## list tasks
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | sed 's/:.*##/\t/'

install:         ## create .venv and install (dev + Bedrock extra)               pip install -e ".[dev,aws]"
	$(PY) -m venv $(VENV)
	$(BIN)/python -m pip install -e ".[dev,aws]"

seed:            ## (re)generate the synthetic bank                             python -m crm_agent seed
	$(BIN)/python -m crm_agent seed

run:             ## interactive RM chat                                          python -m crm_agent
	$(BIN)/python -m crm_agent

ask:             ## one-shot: make ask Q="Find customers for a credit card"      python -m crm_agent --trace ask "..."
	$(BIN)/python -m crm_agent --trace ask "$(Q)"

demo:            ## the scripted demo scenarios (offline)                       python -m crm_agent --llm offline demo
	$(BIN)/python -m crm_agent --llm offline demo

test:            ## unit + end-to-end tests                                     python -m pytest
	$(BIN)/python -m pytest

lint:            ## static analysis (ruff + cfn-lint)                           python -m ruff check .
	$(BIN)/python -m ruff check . --exclude $(VENV)
	$(BIN)/cfn-lint deploy/aws/ec2.yaml

config:          ## show effective configuration (make config ARGS=--test-llm)       python -m crm_agent config
	$(BIN)/python -m crm_agent config $(ARGS)

eval:            ## scorecard sanity check vs simulator ground truth            python -m crm_agent eval
	$(BIN)/python -m crm_agent eval

tools:           ## print tool contracts                                        python -m crm_agent tools
	$(BIN)/python -m crm_agent tools

live:            ## live architecture view on http://127.0.0.1:8765             python -m crm_agent live
	$(BIN)/python -m crm_agent live

diagram:         ## regenerate docs/architecture.drawio + architecture_live.html python -m crm_agent diagram
	$(BIN)/python -m crm_agent diagram

diagram-svg:     ## also re-export docs/architecture.drawio.svg (needs draw.io desktop)
	$(BIN)/python -m crm_agent diagram --export-svg

docker-build:    ## build the image
	docker build -t crm-agent:latest .

docker-live:     ## start the live view container
	docker compose up -d live

clean:           ## remove generated runtime data
	rm -rf var .pytest_cache .ruff_cache
