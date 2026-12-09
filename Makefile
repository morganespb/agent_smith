# this repository is the student folder. moulinette/, exams/ and .env come from the review:
# they are looked for here, then one level up (review layout: exams/ moulinette/ student/ .env)
# or given: make mbpp EXAMS=/path/exams MOULINETTE=/path/moulinette ENV=/path/.env
STUDENT    := .
MOULINETTE := $(firstword $(wildcard moulinette ../moulinette))
EXAMS      := $(firstword $(wildcard exams ../exams))
ENV        := $(firstword $(wildcard .env ../.env))
GOINFRE    := /goinfre/$(shell whoami)/agent-smith-venvs
# empty = the agent uses default_model of models.json and finds its provider and key itself.
# Other model: make mbpp MODEL=nvidia/nemotron-3-ultra-550b-a55b:free (any model of models.json)
# Provider not in models.json: make mbpp MODEL=qwen/qwen3.8-27b PROVIDER=https://api.groq.com/openai/v1/chat/completions
MODEL      :=
PROVIDER   :=
# .env variable holding the key for PROVIDER (passed to the agent as LLM_API_KEY)
KEY_VAR    := $(if $(findstring openrouter,$(PROVIDER)),OPENROUTER_API_KEY_1,GROQ_API_KEY_1)

# Rootless podman (42 machines): start its Docker-compatible socket and run
# the SWE-bench exam inside `podman unshare`, otherwise the moulinette fails to
# copy the patch into the container (lchown to our host uid is impossible).
IS_PODMAN  := $(shell docker --version 2>/dev/null | grep -qi podman && echo 1)
ifeq ($(IS_PODMAN),1)
export DOCKER_HOST ?= unix:///run/user/$(shell id -u)/podman/podman.sock
UNSHARE    := podman unshare
endif

# exam_sandbox.sh commits in its testbed (set -e): without a git identity it stops silently
GIT_ID     := GIT_AUTHOR_NAME=exam GIT_AUTHOR_EMAIL=exam@localhost GIT_COMMITTER_NAME=exam GIT_COMMITTER_EMAIL=exam@localhost

ESC = $(shell printf '\033')
BOLD = $(ESC)[1m
PURPLE = $(ESC)[35m
GREEN = $(ESC)[32m
RED = $(ESC)[31m
GREY = $(ESC)[90m
CYAN = $(ESC)[36m
RESET = $(ESC)[0m

.DEFAULT_GOAL := help
.PHONY: help logo paths setup docker exam-sandbox exam-mbpp exam-swebench exam-anticheat correction clean \
	sandbox mbpp swe anticheat all

help: logo
	@printf "  $(CYAN)%-16s$(RESET) %s\n" "help" "show this help"
	@printf "  $(CYAN)%-16s$(RESET) %s\n" "sandbox" "sandbox exam: security + MCP tests (= exam-sandbox)"
	@printf "  $(CYAN)%-16s$(RESET) %s\n" "mbpp" "MBPP exam: 5 random tasks, pass 4/5 (= exam-mbpp)"
	@printf "  $(CYAN)%-16s$(RESET) %s\n" "swe" "SWE-bench exam: 3 random tasks, pass 2/3 (= exam-swebench)"
	@printf "  $(CYAN)%-16s$(RESET) %s\n" "anticheat" "anti-cheat grep checks (= exam-anticheat)"
	@printf "  $(CYAN)%-16s$(RESET) %s\n" "all" "the four exams (= correction)"
	@printf "  $(CYAN)%-16s$(RESET) %s\n" "setup" "install the venvs in goinfre (done by every exam)"
	@printf "  $(CYAN)%-16s$(RESET) %s\n" "clean" "remove leftover SWE-bench containers"
	@printf "\n  $(GREY)review folders: moulinette=$(or $(MOULINETTE),NOT FOUND) exams=$(or $(EXAMS),NOT FOUND) env=$(or $(ENV),NOT FOUND)$(RESET)\n"
	@printf "  $(GREY)model: $(or $(MODEL),default of models.json), ex: make mbpp MODEL=nvidia/nemotron-3-ultra-550b-a55b:free$(RESET)\n"

logo:
	@printf "$(BOLD)$(PURPLE)%s\n" '  ____  __  __ ___ _____ _   _ '
	@printf "%s\n" ' / ___||  \/  |_ _|_   _| | | |'
	@printf "%s\n" ' \___ \| |\/| || |  | | | |_| |'
	@printf "%s\n" '  ___) | |  | || |  | | |  _  |'
	@printf "%s$(RESET)\n" ' |____/|_|  |_|___| |_| |_| |_|'
	@printf "$(GREY)   Agent Smith$(RESET)\n\n"

sandbox: exam-sandbox
mbpp: exam-mbpp
swe: exam-swebench
anticheat: exam-anticheat
all: correction

paths:
	@[ -n "$(MOULINETTE)" ] || (echo "moulinette/ not found here or in ..: give MOULINETTE=<path>"; exit 1)
	@[ -n "$(EXAMS)" ] || (echo "exams/ not found here or in ..: give EXAMS=<path>"; exit 1)
	@[ -n "$(ENV)" ] || (echo ".env not found here or in ..: give ENV=<path>"; exit 1)
	@echo "moulinette: $(MOULINETTE)   exams: $(EXAMS)   env: $(ENV)"

docker:
ifeq ($(IS_PODMAN),1)
	systemctl --user start podman.socket
endif
	docker info >/dev/null

setup: paths docker
	mkdir -p $(GOINFRE)/student $(GOINFRE)/moulinette
	[ -L $(STUDENT)/.venv ] || (rm -rf $(STUDENT)/.venv && ln -s $(GOINFRE)/student $(STUDENT)/.venv)
	[ -L $(MOULINETTE)/.venv ] || (rm -rf $(MOULINETTE)/.venv && ln -s $(GOINFRE)/moulinette $(MOULINETTE)/.venv)
	cp $(MOULINETTE)/pyproject.toml $(MOULINETTE)/pyproject.toml.bak
	sed -i 's/^packages = \["moulinette"\]$$/packages = ["moulinette"]\nignore-vcs = true\n\n[tool.hatch.build.targets.wheel.force-include]\n"models_public.py" = "models_public.py"/' $(MOULINETTE)/pyproject.toml
	printf '\n[tool.uv]\noverride-dependencies = ["mcp<2", "swebench<5"]\n' >> $(MOULINETTE)/pyproject.toml
	rm -f $(MOULINETTE)/uv.lock
	cd $(MOULINETTE) && uv lock --python 3.12
	cd $(MOULINETTE) && uv sync --no-editable --python 3.12
	mv $(MOULINETTE)/pyproject.toml.bak $(MOULINETTE)/pyproject.toml
	cd $(STUDENT) && uv sync

exam-sandbox: setup
	UV_NO_SYNC=1 $(GIT_ID) bash $(EXAMS)/exam_sandbox.sh --student-path $(STUDENT) --moulinette-path $(MOULINETTE) --env-file $(ENV)

exam-mbpp: setup
	bash -c 'set -a; source $(ENV); set +a; export LLM_API_KEY="$$$(KEY_VAR)"; export UV_NO_SYNC=1; \
		bash $(EXAMS)/exam_mbpp.sh --student-path $(STUDENT) --moulinette-path $(MOULINETTE) --env-file $(ENV) --model-name "$(MODEL)" --provider-url "$(PROVIDER)"'

exam-swebench: setup
	bash -c 'set -a; source $(ENV); set +a; export LLM_API_KEY="$$$(KEY_VAR)"; export UV_NO_SYNC=1; \
		$(UNSHARE) bash $(EXAMS)/exam_swebench.sh --student-path $(STUDENT) --moulinette-path $(MOULINETTE) --env-file $(ENV) --model-name "$(MODEL)" --provider-url "$(PROVIDER)"'

exam-anticheat: paths
	bash $(EXAMS)/exam_anticheat.sh --student-path $(STUDENT)

correction: exam-sandbox exam-mbpp exam-swebench exam-anticheat

clean:
	docker ps -aq --filter ancestor="sweb.eval" | xargs -r docker rm -f 2>/dev/null || true
