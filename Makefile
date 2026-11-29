# Test, seed, capture and live targets for azure-devops-v2.
#   make test                                  offline pytest with a coverage gate (no Azure DevOps call)
#   make build-info                            regenerates info.json from typed/models.py
#   make seed ADO_ORG=<organization> ADO_PROJECT=<project>   seeds the lab project (tools/seed_ado.py)
#   make capture                               re-records the live fixtures (needs the lab env, see README)
#   make live INSTANCE=<alias>                 live run on one box (ops, then branches)
# Setup and the environment variables: see README "Setting up a test environment".

VENV ?= .venv
PY ?= python3
PYTHON := $(VENV)/bin/python
PYFSR ?= pyfsr
COV_MIN ?= 80
INSTANCE ?=
LIVE_ENV ?=
ADO_ORG ?=
ADO_PROJECT ?=
ENVRUN := $(if $(LIVE_ENV),envrun $(LIVE_ENV) --,)

.PHONY: setup test build-info seed capture live

setup: $(VENV)/.installed

$(VENV)/.installed: requirements.txt
	$(PY) -m venv $(VENV)
	$(VENV)/bin/pip install -q -r requirements.txt pytest pytest-cov $(PYFSR)
	@touch $@

test: setup
	$(PYTHON) -m pytest -q tests --cov=. --cov-config=.coveragerc --cov-report=term --cov-fail-under=$(COV_MIN)

build-info: setup
	$(PYTHON) tools/build_info.py

seed: setup
	@test -n "$(ADO_ORG)" -a -n "$(ADO_PROJECT)" || { echo "usage: make seed ADO_ORG=<organization> ADO_PROJECT=<project>" >&2; exit 2; }
	$(ENVRUN) $(PYTHON) tools/seed_ado.py --org $(ADO_ORG) --project $(ADO_PROJECT) $(if $(ADO_REVIEWER),--reviewer $(ADO_REVIEWER),)

capture: setup
	$(ENVRUN) $(PYTHON) tools/capture_ado.py

live: setup
	@test -n "$(INSTANCE)" || { echo "usage: make live INSTANCE=<pyfsr-alias>" >&2; exit 2; }
	$(ENVRUN) env ADO_RUN_TAG=$${ADO_RUN_TAG:-$$(date +%H%M%S)} $(PYTHON) -m pyfsr.connector_live --instance $(INSTANCE)
